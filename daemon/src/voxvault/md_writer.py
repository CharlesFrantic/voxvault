from __future__ import annotations

import fcntl
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from .wal_store import SessionWALStore, UtteranceRecord

logger = logging.getLogger(__name__)


class AtomicMarkdownWriter:
    """Coalesced (2.5s), OneDrive-safe Markdown renderer for the companion transcript file."""

    def __init__(
        self,
        target_path: Path,
        wal: SessionWALStore,
        coalesce_sec: float = 2.5,
        onedrive_safe: bool = True,
    ) -> None:
        self.target_path = target_path
        self.wal = wal
        self.coalesce_sec = coalesce_sec
        self.onedrive_safe = onedrive_safe or ("OneDrive" in str(target_path))

        self._lock = threading.RLock()
        self._dirty = False
        self._stop_ev = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_rendered = ""

    def start(self) -> None:
        self._stop_ev.clear()
        self._dirty = True
        self._thread = threading.Thread(target=self._loop, name="vv-md-writer", daemon=True)
        self._thread.start()

    def mark_dirty(self) -> None:
        with self._lock:
            self._dirty = True

    def stop_and_flush(self, final_status: str = "finalized") -> None:
        self.wal.set_meta(status=final_status, finalized_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
        self._stop_ev.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self.flush_now(final=(final_status == "finalized"))

    def _loop(self) -> None:
        while not self._stop_ev.is_set():
            if self._dirty:
                try:
                    self.flush_now(final=False)
                except Exception as exc:
                    logger.warning("Markdown flush error: %s", exc)
            self._stop_ev.wait(self.coalesce_sec)

    def render_markdown(self, final: bool = False) -> str:
        meta = self.wal.get_meta()
        spk_map = self.wal.get_speaker_map()
        utterances = self.wal.list_utterances()

        # Ensure every speaker appearing in utterances has a default entry in YAML
        for u in utterances:
            if u.status in ("bookmark", "pause_marker"):
                continue
            if u.speaker_id not in spk_map:
                if u.speaker_id == "ME":
                    spk_map[u.speaker_id] = "我方"
                else:
                    suffix = u.speaker_id.replace("SPK_", "")
                    spk_map[u.speaker_id] = f"发言人-{suffix}"

        status = "finalized" if final else meta.get("status", "recording")
        session_id = meta.get("session_id", "")
        parent_note = meta.get("parent_note", "")
        audio_mode = meta.get("audio_mode", "dual_track")
        asr_model = meta.get("asr_model", "Qwen3-ASR-1.7B-6bit")
        refiner_model = meta.get("refiner_model", "Qwen3-8B-4bit-NoThink")
        started_at = meta.get("started_at", "")
        sectors = meta.get("matched_sectors", "[]")
        audio_archive = str(self.wal.mic_flac_path)

        speech_utts = [u for u in utterances if u.status not in ("bookmark", "pause_marker")]
        refined_cnt = sum(1 for u in speech_utts if u.status in ("refined", "fast_path"))
        total_chars = sum(len((u.refined_text or u.raw_text)) for u in speech_utts)
        now_hm = time.strftime("%H:%M:%S")

        lines: list[str] = [
            "---",
            "type: voxvault-transcript",
            f'session_id: "{session_id}"',
            f'parent_note: "{parent_note}"',
            f"status: {status}",
            f"audio_mode: {audio_mode}",
            f'asr_model: "{asr_model}"',
            f'refiner_model: "{refiner_model}"',
            f"matched_sectors: {sectors}",
            f'started_at: "{started_at}"',
            f'audio_archive: "{audio_archive}"',
            "speakers:",
        ]
        for spk_id, name in spk_map.items():
            safe_name = str(name).replace('"', '\\"')
            lines.append(f'  {spk_id}: "{safe_name}"')
        lines.append("---")
        lines.append("")

        if final:
            lines.append(
                f"> [!success] 语音转录已封版 · 共 {len(speech_utts)} 句 · {total_chars} 字 · {len(spk_map)} 位发言人（修改上方 `speakers` 可一键批量更名）"
            )
        else:
            lines.append(
                f"> [!info] 本机实时转录进行中 · 已录 {len(speech_utts)} 句 · 已顺滑 {refined_cnt} 句 · {total_chars} 字（最后刷新 {now_hm}）"
            )
        lines.append("")

        for u in utterances:
            lines.append(self._format_line(u, spk_map, final=final))

        lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _format_line(u: UtteranceRecord, spk_map: dict[str, str], final: bool) -> str:
        if u.status == "bookmark":
            note = f" *{u.raw_text}*" if u.raw_text else ""
            return f"- **🔖 [{u.ts_str}] [重点标记]**{note}"
        if u.status == "pause_marker":
            return f"\n---\n*⏸ [{u.ts_str}] {u.raw_text}*\n"

        spk_label = spk_map.get(u.speaker_id, u.speaker_id)
        body = (u.refined_text or u.raw_text).strip()
        if not final and u.status == "draft":
            return f"- **[{u.ts_str}] [{spk_label}]** *(顺滑中…)* {body} <!--vv:{u.utt_id}:draft-->"
        return f"- **[{u.ts_str}] [{spk_label}]** {body}"

    def flush_now(self, final: bool = False) -> bool:
        with self._lock:
            content = self.render_markdown(final=final)
            if content == self._last_rendered and not final:
                self._dirty = False
                return False

            self.target_path.parent.mkdir(parents=True, exist_ok=True)
            if self.onedrive_safe:
                # In-place locked write avoids OneDrive misinterpreting rename as delete+create conflict
                mode = "r+" if self.target_path.exists() else "w"
                with self.target_path.open(mode, encoding="utf-8") as f:
                    fcntl.flock(f.fileno(), fcntl.LOCK_EX)
                    try:
                        f.seek(0)
                        f.write(content)
                        f.truncate()
                        f.flush()
                    finally:
                        fcntl.flock(f.fileno(), fcntl.LOCK_UN)
            else:
                fd, tmp_name = tempfile.mkstemp(dir=str(self.target_path.parent), suffix=".tmp")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        f.write(content)
                        f.flush()
                    os.replace(tmp_name, self.target_path)
                except Exception:
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
                    raise

            self._last_rendered = content
            self._dirty = False
            return True
