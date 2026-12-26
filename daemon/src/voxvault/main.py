from __future__ import annotations

import asyncio
import json
import logging
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator, Optional

import numpy as np
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import __version__
from .asr_engine import LocalASREngine
from .audio_capture import DualTrackAudioCapture
from .config import VoxVaultConfig, expand_path, load_config
from .diarizer import SpeakerDiarizer
from .fast_path_and_guard import RuleFastPath
from .lexicon.extractor_router import LexiconExtractorRouter
from .lexicon.feedback_learner import extract_manual_correction_pairs
from .lexicon.merger import LexiconStore
from .lexicon.prefilter import extract_candidates
from .lexicon.scanner import CorpusScanner
from .lexicon.session_router import route_session_hotwords
from .local_refiner import LocalRefinerEngine
from .md_writer import AtomicMarkdownWriter
from .power_scheduler import PowerScheduler
from .sleep_guard import SleepGuard
from .state import ActiveSessionMeta, SessionState, StateMachine
from .vad_engine import SpeechSegment, TrackVADSegmenter
from .wal_store import SessionWALStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("voxvault.daemon")


class StartSessionReq(BaseModel):
    target_md_path: str
    parent_note: str = ""
    note_title: str = ""
    note_excerpt: str = ""
    note_hotwords: list[str] = []
    audio_mode: Optional[str] = None


class StopSessionReq(BaseModel):
    confirm: bool = False


class PauseReq(BaseModel):
    action: Optional[str] = None  # pause | resume | None (toggle)


class MarkReq(BaseModel):
    label: str = ""


class GlossaryRefreshReq(BaseModel):
    scope: str = "incremental"  # incremental | full | single_dir
    provider: Optional[str] = None
    target_dir: Optional[str] = None


class MatchPreviewReq(BaseModel):
    note_title: str = ""
    note_excerpt: str = ""
    note_hotwords: list[str] = []


class FeedbackReq(BaseModel):
    wrong: str
    right: str
    sector: str = ""


class DiffCheckReq(BaseModel):
    before_text: str
    after_text: str


class RenameSpeakersReq(BaseModel):
    target_md_path: str
    speakers: dict[str, str]


class VoxVaultRuntime:
    """Orchestrates zero-idle local ASR + CAM++ diarization + Qwen3-8B Diff-Only smoothing + Lexicon Forge."""

    def __init__(self, cfg: VoxVaultConfig) -> None:
        self.cfg = cfg
        self.gpu_lock = threading.RLock()
        self.fsm = StateMachine(stop_window_sec=float(cfg.get("safety", "stop_double_press_window_sec", default=3.0)))
        self.sleep_guard = SleepGuard()
        self.power = PowerScheduler(
            ac_batch_utterances=int(cfg.get("local_refiner", "power_adaptive", "ac_batch_utterances", default=3)),
            ac_batch_interval_sec=float(cfg.get("local_refiner", "power_adaptive", "ac_batch_interval_sec", default=15)),
            battery_batch_utterances=int(cfg.get("local_refiner", "power_adaptive", "battery_batch_utterances", default=6)),
            battery_batch_interval_sec=float(cfg.get("local_refiner", "power_adaptive", "battery_batch_interval_sec", default=30)),
            low_battery_pause_pct=int(cfg.get("local_refiner", "power_adaptive", "low_battery_pause_pct", default=20)),
        )

        self.lexicon_store = LexiconStore(cfg)
        self.lexicon = self.lexicon_store.load_merged()

        self.asr = LocalASREngine(
            model_id=str(cfg.get("asr", "model", default="mlx-community/Qwen3-ASR-1.7B-6bit")),
            fallback_model_id=str(cfg.get("asr", "fallback_model", default="mlx-community/Qwen3-ASR-1.7B-8bit")),
            language=str(cfg.get("asr", "language", default="Chinese")),
            gpu_lock=self.gpu_lock,
        )
        self.refiner = LocalRefinerEngine(
            model_id=str(cfg.get("local_refiner", "model", default="mlx-community/Qwen3-8B-4bit")),
            enable_thinking=bool(cfg.get("local_refiner", "enable_thinking", default=False)),
            temperature=float(cfg.get("local_refiner", "temperature", default=0.0)),
            clear_cache_every_n=int(cfg.get("lifecycle", "clear_mlx_cache_every_n_batches", default=5)),
            enforce_numbers=bool(cfg.get("local_refiner", "fidelity_guard", "enforce_number_conservation", default=True)),
            min_length_ratio=float(cfg.get("local_refiner", "fidelity_guard", "min_length_ratio", default=0.65)),
            max_length_ratio=float(cfg.get("local_refiner", "fidelity_guard", "max_length_ratio", default=1.18)),
            gpu_lock=self.gpu_lock,
        )
        self.diarizer = SpeakerDiarizer(
            enabled=bool(cfg.get("diarization", "enabled", default=True)),
            model_path=expand_path(cfg.get("diarization", "model_path", default="~/.voxvault/models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx")),
            my_voiceprint_path=expand_path(cfg.get("diarization", "my_voiceprint_path", default="~/.voxvault/my_voiceprint.npy")),
            my_voice_threshold=float(cfg.get("diarization", "my_voice_cosine_threshold", default=0.72)),
            cluster_threshold=float(cfg.get("diarization", "cluster_cosine_threshold", default=0.58)),
            min_segment_sec_for_new_spk=float(cfg.get("diarization", "min_segment_sec_for_new_spk", default=1.2)),
            sample_rate=int(cfg.get("audio", "sample_rate", default=16000)),
        )
        self.fast_path = RuleFastPath(
            logprob_threshold=float(cfg.get("local_refiner", "fast_path_logprob_threshold", default=-0.18)),
            confusion_keys=self.lexicon.confusion_pairs.keys(),
        )

        self._wal: Optional[SessionWALStore] = None
        self._writer: Optional[AtomicMarkdownWriter] = None
        self._capture: Optional[DualTrackAudioCapture] = None
        self._mic_vad: Optional[TrackVADSegmenter] = None
        self._sys_vad: Optional[TrackVADSegmenter] = None

        self._seg_queue: queue.Queue[Optional[SpeechSegment]] = queue.Queue(maxsize=128)
        self._refine_queue: list[dict[str, str]] = []
        self._refine_lock = threading.Lock()
        self._last_refine_ts = time.monotonic()
        self._asr_worker: Optional[threading.Thread] = None
        self._refiner_worker: Optional[threading.Thread] = None
        self._session_stop_ev = threading.Event()
        self._session_context_str = ""
        self._audio_mode = "dual_track"

        # SSE subscribers
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._menubar_proc: Optional[subprocess.Popen[bytes]] = None
        self._shutdown_requested = threading.Event()
        self._refresh_busy = False

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def publish_event(self, event_type: str, payload: dict[str, Any]) -> None:
        msg = f"event: {event_type}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"
        if self._loop is None:
            return
        for q in list(self._subscribers):
            try:
                self._loop.call_soon_threadsafe(q.put_nowait, msg)
            except Exception:
                pass

    def start_menubar_if_enabled(self) -> None:
        if not bool(self.cfg.get("server", "launch_menubar", default=True)):
            return
        sentinel = Path(__file__).resolve().parents[3] / "menubar-sentinel" / "sentinel.py"
        if not sentinel.exists():
            sentinel = self.cfg.home_dir / "bin" / "sentinel.py"
        if not sentinel.exists():
            return
        try:
            self._menubar_proc = subprocess.Popen(
                [sys.executable, str(sentinel), "--port", str(self.cfg.get("server", "port", default=18765))],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("Started MenuBar Sentinel (pid=%s)", self._menubar_proc.pid)
        except Exception as exc:
            logger.warning("MenuBar Sentinel start skipped: %s", exc)

    def stop_menubar(self) -> None:
        if self._menubar_proc is not None:
            try:
                self._menubar_proc.terminate()
                self._menubar_proc.wait(timeout=2)
            except Exception:
                try:
                    self._menubar_proc.kill()
                except Exception:
                    pass
            self._menubar_proc = None

    def start_session(self, req: StartSessionReq) -> ActiveSessionMeta:
        audio_mode = req.audio_mode or str(self.cfg.get("audio", "default_mode", default="dual_track"))
        session_id = f"vv_{time.strftime('%Y%m%d_%H%M%S')}_{os.urandom(2).hex()}"
        started_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z")

        # 50ms session-time 120-word hotword routing
        pack = route_session_hotwords(
            self.lexicon,
            note_title=req.note_title,
            note_excerpt=req.note_excerpt,
            note_hotwords=req.note_hotwords,
            max_hotwords=int(self.cfg.get("asr", "max_context_hotwords", default=120)),
        )
        meta = ActiveSessionMeta(
            session_id=session_id,
            target_md_path=req.target_md_path,
            parent_note=req.parent_note,
            note_title=req.note_title,
            audio_mode=audio_mode,
            started_at=time.monotonic(),
            started_iso=started_iso,
            matched_sectors=pack.matched_sectors,
            hotwords_count=len(pack.hotwords),
        )
        ok, existing = self.fsm.try_start(meta)
        if not ok:
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "already_recording",
                    "session_id": existing.session_id if existing else "",
                    "note_title": existing.note_title if existing else "",
                    "target_md_path": existing.target_md_path if existing else "",
                },
            )

        self._audio_mode = audio_mode
        self._session_context_str = pack.context_string
        self.fast_path.update_confusion_keys(pack.confusion_pairs.keys())
        self.refiner.configure_session(req.note_title, pack.hotwords, pack.confusion_pairs)
        self.diarizer.reset_session()

        session_dir = self.cfg.sessions_dir / session_id
        sr = int(self.cfg.get("audio", "sample_rate", default=16000))
        self._wal = SessionWALStore(
            session_dir=session_dir,
            sample_rate=sr,
            archive_flac=bool(self.cfg.get("audio", "archive_flac", default=True)),
        )
        self._wal.set_meta(
            session_id=session_id,
            target_md_path=req.target_md_path,
            parent_note=req.parent_note,
            note_title=req.note_title,
            audio_mode=audio_mode,
            status="recording",
            started_at=started_iso,
            asr_model=str(self.cfg.get("asr", "model")),
            refiner_model=str(self.cfg.get("local_refiner", "model")),
            matched_sectors=pack.matched_sectors,
        )
        self._wal.set_speaker_name("ME", "我方")

        self._writer = AtomicMarkdownWriter(
            target_path=expand_path(req.target_md_path),
            wal=self._wal,
            coalesce_sec=float(self.cfg.get("writer", "coalesce_flush_sec", default=2.5)),
            onedrive_safe=bool(self.cfg.get("writer", "onedrive_safe_write", default=True)),
        )
        self._writer.start()

        if bool(self.cfg.get("safety", "prevent_sleep", default=True)):
            self.sleep_guard.acquire()

        self._session_stop_ev.clear()
        with self._refine_lock:
            self._refine_queue.clear()
        self._last_refine_ts = time.monotonic()

        vad_path = expand_path(self.cfg.get("vad", "model_path", default="~/.voxvault/models/silero_vad.onnx"))
        vad_kwargs = dict(
            model_path=vad_path,
            sample_rate=sr,
            threshold=float(self.cfg.get("vad", "threshold", default=0.45)),
            min_speech_ms=int(self.cfg.get("vad", "min_speech_ms", default=350)),
            min_silence_ms=int(self.cfg.get("vad", "min_silence_ms", default=650)),
            max_utterance_sec=float(self.cfg.get("vad", "max_utterance_sec", default=12.0)),
            pre_speech_pad_ms=int(self.cfg.get("vad", "pre_speech_pad_ms", default=250)),
            on_segment=self._enqueue_segment,
        )
        self._mic_vad = TrackVADSegmenter(track="mic", **vad_kwargs)
        self._sys_vad = TrackVADSegmenter(track="sys", **vad_kwargs)

        self._asr_worker = threading.Thread(target=self._asr_loop, name="vv-asr", daemon=True)
        self._asr_worker.start()

        if bool(self.cfg.get("local_refiner", "enabled", default=True)):
            self._refiner_worker = threading.Thread(target=self._refiner_loop, name="vv-refiner", daemon=True)
            self._refiner_worker.start()

        self._capture = DualTrackAudioCapture(
            sample_rate=sr,
            ring_seconds=int(self.cfg.get("audio", "ring_buffer_seconds", default=30)),
            system_tap_binary=expand_path(self.cfg.get("audio", "system_tap_binary", default="~/.voxvault/bin/voxvault-audio-tap")),
            fallback_virtual_device=str(self.cfg.get("audio", "fallback_virtual_device", default="BlackHole 2ch")),
            silence_watchdog_sec=int(self.cfg.get("audio", "silence_watchdog_sec", default=180)),
            on_pcm=self._on_pcm,
            on_level=lambda m, s: self.publish_event("level_meter", {"mic": round(m, 4), "sys": round(s, 4)}),
            on_alert=lambda kind, msg: self.publish_event("watchdog_alert", {"kind": kind, "message": msg}),
        )
        self._capture.start(audio_mode=audio_mode)

        self.publish_event("state_changed", self.status_payload())
        return meta

    def _on_pcm(self, track: str, pcm: np.ndarray) -> None:
        if self._wal is not None:
            self._wal.append_audio(track, pcm)
        vad = self._mic_vad if track == "mic" else self._sys_vad
        if vad is not None:
            vad.feed(pcm)

    def _enqueue_segment(self, seg: SpeechSegment) -> None:
        try:
            self._seg_queue.put_nowait(seg)
        except queue.Full:
            logger.warning("ASR segment queue full; dropping oldest")
            try:
                self._seg_queue.get_nowait()
                self._seg_queue.put_nowait(seg)
            except Exception:
                pass

    def _asr_loop(self) -> None:
        sr = int(self.cfg.get("audio", "sample_rate", default=16000))
        try:
            self.asr.load()
        except Exception as exc:
            logger.exception("ASR warmup failed: %s", exc)
        while True:
            try:
                seg = self._seg_queue.get(timeout=0.5)
            except queue.Empty:
                if self._session_stop_ev.is_set():
                    break
                continue
            if seg is None:
                break

            try:
                # Run E-Core/ANE CAM++ speaker embedding in parallel with / ahead of Metal ASR
                spk_id, emb = self.diarizer.assign_speaker(seg.track, seg.pcm_f32, self._audio_mode)
                asr_res = self.asr.transcribe(seg.pcm_f32, sample_rate=sr, context_hotwords=self._session_context_str)
                text = asr_res.text.strip()
                if not text:
                    continue

                # 0.1ms Rule-First Fast Path gate
                pwr = self.power.get_status()
                use_fast = self.fast_path.can_bypass_llm(text, asr_res.avg_logprob)
                if not use_fast and pwr.pause_realtime_refiner:
                    text = self.fast_path.light_clean_fallback(text)
                    use_fast = True

                status = "fast_path" if use_fast else "draft"
                assert self._wal is not None
                rec = self._wal.add_utterance(
                    ts_str=seg.ts_str,
                    start_sec=seg.start_sec,
                    end_sec=seg.end_sec,
                    track=seg.track,
                    speaker_id=spk_id,
                    raw_text=text,
                    status=status,
                    avg_logprob=asr_res.avg_logprob,
                    embedding=emb,
                )

                sess = self.fsm.session
                if sess is not None:
                    sess.utterances_total += 1
                    sess.total_chars += len(text)
                    sess.speakers_count = len(self.diarizer.active_speaker_ids)
                    if use_fast:
                        sess.utterances_fast_path += 1

                if self._writer is not None:
                    self._writer.mark_dirty()

                if not use_fast:
                    with self._refine_lock:
                        self._refine_queue.append({"id": rec.utt_id, "text": rec.raw_text})

                self.publish_event(
                    "utterance_draft",
                    {
                        "utt_id": rec.utt_id,
                        "speaker_id": spk_id,
                        "text": text,
                        "fast_path": use_fast,
                        "ts": seg.ts_str,
                    },
                )
            except Exception as exc:
                logger.exception("ASR/Diarization segment failed: %s", exc)

    def _refiner_loop(self) -> None:
        while not self._session_stop_ev.is_set():
            pwr = self.power.get_status()
            should_run = False
            with self._refine_lock:
                qlen = len(self._refine_queue)
                elapsed = time.monotonic() - self._last_refine_ts
                if qlen >= pwr.batch_utterances or (qlen > 0 and elapsed >= pwr.batch_interval_sec):
                    should_run = True
            if should_run and not pwr.pause_realtime_refiner:
                self._drain_refine_batch()
            else:
                time.sleep(0.5)
        # Final flush before exiting refiner thread
        self._drain_refine_batch(drain_all=True)

    def _drain_refine_batch(self, drain_all: bool = False) -> None:
        with self._refine_lock:
            if not self._refine_queue:
                return
            batch = list(self._refine_queue) if drain_all else self._refine_queue[:6]
            self._refine_queue = [] if drain_all else self._refine_queue[6:]
            self._last_refine_ts = time.monotonic()

        if self._wal is None:
            return
        ctx_win = int(self.cfg.get("local_refiner", "context_window_utterances", default=8))
        all_utts = self._wal.list_utterances()
        done_lines = [
            f"[{u.speaker_id}] {u.refined_text or u.raw_text}"
            for u in all_utts
            if u.status in ("refined", "fast_path")
        ][-ctx_win:]

        try:
            refined_map = self.refiner.refine_batch(done_lines, batch)
            sess = self.fsm.session
            for uid, (final_text, st) in refined_map.items():
                self._wal.update_refined(uid, final_text, st)
                if sess is not None:
                    if st == "refined":
                        sess.utterances_refined += 1
                    else:
                        sess.utterances_guard_rejected += 1
            if self._writer is not None:
                self._writer.mark_dirty()
            self.publish_event("utterance_refined", {"count": len(refined_map)})
        except Exception as exc:
            logger.warning("Local 8B refine batch failed (%s); raw text preserved safely.", exc)

    def pause_or_resume(self, action: Optional[str]) -> SessionState:
        cur = self.fsm.state
        if cur == SessionState.IDLE:
            raise HTTPException(status_code=400, detail="no_active_session")
        want_pause = (action == "pause") if action in ("pause", "resume") else (cur != SessionState.PAUSED)
        new_state = self.fsm.set_pause(want_pause)
        if self._capture:
            self._capture.set_paused(want_pause)
        if self._wal:
            label = "暂停录制" if want_pause else "恢复录制"
            self._wal.add_utterance(time.strftime("%H:%M:%S"), 0.0, 0.0, "mic", "ME", label, status="pause_marker")
            self._wal.set_meta(status="paused" if want_pause else "recording")
        if self._writer:
            self._writer.mark_dirty()
        self.publish_event("state_changed", self.status_payload())
        return new_state

    def add_bookmark(self, label: str = "") -> dict[str, str]:
        if self.fsm.state == SessionState.IDLE or self._wal is None:
            raise HTTPException(status_code=400, detail="no_active_session")
        ts = time.strftime("%H:%M:%S")
        rec = self._wal.add_utterance(ts, 0.0, 0.0, "mic", "ME", label or "重点标记", status="bookmark")
        if self._writer:
            self._writer.mark_dirty()
        self.publish_event("bookmark_added", {"utt_id": rec.utt_id, "ts": ts, "label": label})
        return {"utt_id": rec.utt_id, "ts": ts}

    def request_stop(self, confirm: bool) -> dict[str, Any]:
        action, window = self.fsm.request_stop(confirm=confirm)
        if action == "not_recording":
            return {"action": "not_recording", "state": "IDLE"}
        if action == "armed":
            self.publish_event("state_changed", self.status_payload())
            return {"action": "armed", "window_sec": window, "state": "STOP_ARMED"}
        if action == "already_finalizing":
            return {"action": "already_finalizing", "state": "FINALIZING"}

        # Confirmed -> finalize asynchronously on worker thread so HTTP responds cleanly
        threading.Thread(target=self._finalize_session, name="vv-finalize", daemon=True).start()
        return {"action": "finalizing", "state": "FINALIZING"}

    def _finalize_session(self) -> None:
        logger.info("Finalizing active recording session...")
        try:
            if self._capture:
                self._capture.stop()
            for vad in (self._mic_vad, self._sys_vad):
                if vad is not None:
                    vad.flush()
            self._session_stop_ev.set()
            try:
                self._seg_queue.put_nowait(None)
            except Exception:
                pass
            if self._asr_worker and self._asr_worker.is_alive():
                self._asr_worker.join(timeout=30.0)
            if self._refiner_worker and self._refiner_worker.is_alive():
                self._refiner_worker.join(timeout=45.0)

            # Layer 3: Post-session 2-second global spectral/agglomerative speaker re-clustering
            if self._wal and bool(self.cfg.get("diarization", "post_session_spectral_recluster", default=True)):
                embs = self._wal.list_embeddings()
                updates = self.diarizer.global_recluster(embs, self._audio_mode)
                if updates:
                    self._wal.bulk_update_speakers(updates)

            if self._writer:
                self._writer.stop_and_flush(final_status="finalized")
            if self._wal:
                self._wal.close()
        finally:
            self._capture = None
            self._mic_vad = None
            self._sys_vad = None
            self._writer = None
            self._wal = None
            self.sleep_guard.release()
            # Immediately unload 4.8GB local refiner on stop to reclaim RAM
            if bool(self.cfg.get("lifecycle", "unload_refiner_immediately", default=True)):
                self.refiner.unload()
            self.fsm.finish_to_idle()
            self.publish_event("state_changed", self.status_payload())
            logger.info("Session finalized cleanly. Returning to IDLE (auto-shutdown timer armed).")

    def refresh_glossary(self, req: GlossaryRefreshReq) -> dict[str, Any]:
        if self._refresh_busy:
            raise HTTPException(status_code=409, detail="glossary_refresh_in_progress")
        self._refresh_busy = True
        self.fsm.touch_activity()
        try:
            self.publish_event("glossary_progress", {"stage": "scanning", "scope": req.scope})
            scanner = CorpusScanner(
                manifest_db=self.cfg.manifest_db_path,
                corpus_roots=self.cfg.get("lexicon_forge", "corpus_roots", default=[]),
                include_extensions=self.cfg.get("lexicon_forge", "include_extensions", default=[".md", ".pdf", ".docx", ".html", ".txt"]),
                exclude_dirs=self.cfg.get("lexicon_forge", "exclude_dirs", default=[]),
                pdf_max_pages=int(self.cfg.get("lexicon_forge", "pdf_max_pages_per_file", default=15)),
            )
            override = [req.target_dir] if (req.scope == "single_dir" and req.target_dir) else None
            docs, stats = scanner.scan_changed_docs(
                full=(req.scope == "full"),
                max_files=int(self.cfg.get("lexicon_forge", "max_files_per_refresh", default=250)),
                override_roots=override,
            )
            if not docs:
                self.lexicon = self.lexicon_store.load_merged()
                return {
                    "updated": False,
                    "message": "未检测到新增或修改的文档，已热重载现有词库",
                    "scan_stats": stats,
                    "total_terms": self.lexicon.total_terms,
                }

            self.publish_event("glossary_progress", {"stage": "extracting", "docs": len(docs)})
            pool = extract_candidates(docs)
            router = LexiconExtractorRouter(self.cfg, local_refiner=self.refiner)
            extracted, provider_used = router.extract(pool, provider=req.provider)
            summary = self.lexicon_store.merge_new_extraction(
                extracted,
                provider_used=provider_used,
                scan_stats=stats,
                full_rebuild=(req.scope == "full"),
            )
            scanner.mark_processed(docs)
            # Hot-reload into memory without restarting daemon
            self.lexicon = self.lexicon_store.load_merged()
            self.fast_path.update_confusion_keys(self.lexicon.confusion_pairs.keys())
            self.publish_event("glossary_refreshed", summary)
            return {"updated": True, **summary}
        finally:
            self._refresh_busy = False

    def status_payload(self) -> dict[str, Any]:
        sess = self.fsm.session
        st = self.fsm.state
        pwr = self.power.get_status()
        idle_limit = float(self.cfg.get("lifecycle", "idle_auto_shutdown_minutes", default=15)) * 60.0
        fast_pct = 0
        if sess and sess.utterances_total > 0:
            fast_pct = int(round((sess.utterances_fast_path / sess.utterances_total) * 100))
        return {
            "version": __version__,
            "state": st.value,
            "idle_seconds": round(self.fsm.idle_seconds, 1),
            "idle_auto_shutdown_sec": idle_limit,
            "asr_loaded": self.asr.is_loaded,
            "asr_model": self.asr.loaded_model_name or str(self.cfg.get("asr", "model")),
            "refiner_loaded": self.refiner.is_loaded,
            "refiner_model": str(self.cfg.get("local_refiner", "model")),
            "power_profile": pwr.profile,
            "battery_pct": pwr.battery_pct,
            "glossary_total_terms": self.lexicon.total_terms,
            "glossary_updated_at": self.lexicon.updated_at,
            "session": (
                {
                    "session_id": sess.session_id,
                    "note_title": sess.note_title,
                    "target_md_path": sess.target_md_path,
                    "audio_mode": sess.audio_mode,
                    "elapsed_sec": int(time.monotonic() - sess.started_at),
                    "matched_sectors": sess.matched_sectors,
                    "hotwords_count": sess.hotwords_count,
                    "utterances_total": sess.utterances_total,
                    "utterances_fast_path": sess.utterances_fast_path,
                    "fast_path_pct": fast_pct,
                    "utterances_refined": sess.utterances_refined,
                    "speakers_count": sess.speakers_count,
                    "total_chars": sess.total_chars,
                }
                if sess
                else None
            ),
        }


def create_app(cfg: Optional[VoxVaultConfig] = None) -> FastAPI:
    config = cfg or load_config()
    rt = VoxVaultRuntime(config)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        rt.bind_loop(asyncio.get_running_loop())
        rt.start_menubar_if_enabled()

        # Idle auto-shutdown watcher: exits cleanly to 0 MB after N minutes in IDLE
        async def _idle_watchdog() -> None:
            limit_sec = float(config.get("lifecycle", "idle_auto_shutdown_minutes", default=15)) * 60.0
            while not rt._shutdown_requested.is_set():
                await asyncio.sleep(10)
                if limit_sec > 0 and rt.fsm.can_shutdown() and not rt._refresh_busy:
                    if rt.fsm.idle_seconds >= limit_sec:
                        logger.info("Idle limit (%.0fs) reached; gracefully exiting to 0 MB.", limit_sec)
                        rt.asr.unload()
                        rt.refiner.unload()
                        rt.stop_menubar()
                        os.kill(os.getpid(), signal.SIGTERM)
                        return

        task = asyncio.create_task(_idle_watchdog())
        yield
        rt._shutdown_requested.set()
        task.cancel()
        if rt.fsm.state != SessionState.IDLE:
            rt.fsm.force_finalize()
            rt._finalize_session()
        rt.asr.unload()
        rt.refiner.unload()
        rt.stop_menubar()

    app = FastAPI(title="VoxVault Local Engine", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.runtime = rt

    @app.get("/v1/health")
    async def health() -> dict[str, Any]:
        return rt.status_payload()

    @app.post("/v1/session/start")
    async def start_session(req: StartSessionReq) -> dict[str, Any]:
        meta = rt.start_session(req)
        return {"ok": True, "session_id": meta.session_id, "matched_sectors": meta.matched_sectors, "hotwords_count": meta.hotwords_count}

    @app.post("/v1/session/stop")
    async def stop_session(req: StopSessionReq) -> dict[str, Any]:
        return rt.request_stop(confirm=req.confirm)

    @app.post("/v1/session/pause")
    async def pause_session(req: PauseReq) -> dict[str, Any]:
        st = rt.pause_or_resume(req.action)
        return {"ok": True, "state": st.value}

    @app.post("/v1/session/mark")
    async def add_mark(req: MarkReq) -> dict[str, str]:
        return rt.add_bookmark(req.label)

    @app.post("/v1/speakers/rename")
    async def rename_speakers(req: RenameSpeakersReq) -> dict[str, Any]:
        """Batch-replace speaker tags inside a transcript Markdown file when user edits YAML speakers map."""
        p = expand_path(req.target_md_path)
        if not p.exists():
            raise HTTPException(status_code=404, detail="file_not_found")
        text = p.read_text(encoding="utf-8")
        replaced = 0
        for spk_id, display in req.speakers.items():
            old_tag = f"[{spk_id}]"
            new_tag = f"[{display}]"
            if old_tag in text and old_tag != new_tag:
                replaced += text.count(old_tag)
                text = text.replace(old_tag, new_tag)
            # Also handle default 发言人-X -> custom name
            short = f"[发言人-{spk_id.replace('SPK_', '')}]"
            if spk_id.startswith("SPK_") and short in text and short != new_tag:
                replaced += text.count(short)
                text = text.replace(short, new_tag)
        if replaced > 0:
            p.write_text(text, encoding="utf-8")
        if rt._wal is not None:
            for spk_id, display in req.speakers.items():
                rt._wal.set_speaker_name(spk_id, display)
        return {"ok": True, "replaced_count": replaced}

    @app.get("/v1/glossary/status")
    async def glossary_status() -> dict[str, Any]:
        lex = rt.lexicon
        return {
            "updated_at": lex.updated_at,
            "provider_used": lex.provider_used,
            "total_terms": lex.total_terms,
            "global_count": len(lex.global_terms),
            "confusion_pairs_count": len(lex.confusion_pairs),
            "sectors": {k: len(v) for k, v in lex.sector_packs.items()},
            "busy": rt._refresh_busy,
        }

    @app.post("/v1/glossary/refresh")
    async def glossary_refresh(req: GlossaryRefreshReq) -> dict[str, Any]:
        return await asyncio.to_thread(rt.refresh_glossary, req)

    @app.post("/v1/glossary/match-preview")
    async def glossary_match_preview(req: MatchPreviewReq) -> dict[str, Any]:
        pack = route_session_hotwords(
            rt.lexicon,
            note_title=req.note_title,
            note_excerpt=req.note_excerpt,
            note_hotwords=req.note_hotwords,
            max_hotwords=int(config.get("asr", "max_context_hotwords", default=120)),
        )
        return {
            "matched_sectors": pack.matched_sectors,
            "hotwords_count": len(pack.hotwords),
            "hotwords": pack.hotwords,
            "confusion_pairs_count": len(pack.confusion_pairs),
        }

    @app.post("/v1/glossary/feedback")
    async def glossary_feedback(req: FeedbackReq) -> dict[str, Any]:
        res = rt.lexicon_store.add_feedback_pair(req.wrong, req.right, req.sector)
        rt.lexicon = rt.lexicon_store.load_merged()
        rt.fast_path.update_confusion_keys(rt.lexicon.confusion_pairs.keys())
        return {"ok": True, **res}

    @app.post("/v1/glossary/diff-suggest")
    async def glossary_diff_suggest(req: DiffCheckReq) -> dict[str, Any]:
        pairs = extract_manual_correction_pairs(req.before_text, req.after_text)
        return {"pairs": [{"wrong": w, "right": r} for w, r in pairs]}

    @app.post("/v1/system/shutdown")
    async def system_shutdown() -> dict[str, Any]:
        if not rt.fsm.can_shutdown():
            raise HTTPException(status_code=409, detail="cannot_shutdown_while_recording")

        def _delayed_exit() -> None:
            time.sleep(0.35)
            rt.asr.unload()
            rt.refiner.unload()
            rt.stop_menubar()
            os.kill(os.getpid(), signal.SIGTERM)

        threading.Thread(target=_delayed_exit, daemon=True).start()
        return {"ok": True, "message": "shutting_down_to_zero_mb"}

    @app.get("/v1/stream/events")
    async def stream_events() -> StreamingResponse:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=64)
        rt._subscribers.add(q)

        async def _gen() -> AsyncIterator[str]:
            try:
                yield f"event: state_changed\ndata: {json.dumps(rt.status_payload(), ensure_ascii=False)}\n\n"
                while True:
                    try:
                        msg = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield msg
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                rt._subscribers.discard(q)

        return StreamingResponse(_gen(), media_type="text/event-stream")

    return app


def main() -> None:
    cfg = load_config()
    host = str(cfg.get("server", "host", default="127.0.0.1"))
    port = int(cfg.get("server", "port", default=18765))
    app = create_app(cfg)
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
