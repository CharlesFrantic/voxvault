from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf


@dataclass
class UtteranceRecord:
    utt_id: str
    seq: int
    ts_str: str
    start_sec: float
    end_sec: float
    track: str          # mic | sys
    speaker_id: str     # ME | SPK_A | SPK_B ...
    raw_text: str
    refined_text: Optional[str]
    status: str         # draft | fast_path | refined | guard_fallback | bookmark | pause_marker
    avg_logprob: float = 0.0


class SessionWALStore:
    """Durable local SQLite WAL + 16kHz FLAC rolling archive outside OneDrive."""

    def __init__(self, session_dir: Path, sample_rate: int = 16000, archive_flac: bool = True) -> None:
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.sample_rate = sample_rate
        self.archive_flac = archive_flac
        self.db_path = self.session_dir / "wal.sqlite"
        self.mic_flac_path = self.session_dir / "audio_mic.flac"
        self.sys_flac_path = self.session_dir / "audio_sys.flac"
        self._lock = threading.RLock()
        self._seq = 0

        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()

        self._mic_sf: Optional[sf.SoundFile] = None
        self._sys_sf: Optional[sf.SoundFile] = None
        self._last_flush_ts = time.monotonic()

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS session_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS utterances (
                utt_id TEXT PRIMARY KEY,
                seq INTEGER NOT NULL,
                ts_str TEXT NOT NULL,
                start_sec REAL NOT NULL,
                end_sec REAL NOT NULL,
                track TEXT NOT NULL,
                speaker_id TEXT NOT NULL,
                raw_text TEXT NOT NULL,
                refined_text TEXT,
                status TEXT NOT NULL,
                avg_logprob REAL DEFAULT 0.0,
                embedding BLOB
            );
            CREATE TABLE IF NOT EXISTS speaker_map (
                speaker_id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL
            );
            """
        )
        self._conn.commit()
        row = self._conn.execute("SELECT COALESCE(MAX(seq), 0) FROM utterances").fetchone()
        self._seq = int(row[0]) if row else 0

    def set_meta(self, **kwargs: object) -> None:
        with self._lock:
            for k, v in kwargs.items():
                val = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
                self._conn.execute(
                    "INSERT OR REPLACE INTO session_meta(key, value) VALUES (?, ?)",
                    (k, val),
                )
            self._conn.commit()

    def get_meta(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM session_meta").fetchall()
            return {k: v for k, v in rows}

    def set_speaker_name(self, speaker_id: str, display_name: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO speaker_map(speaker_id, display_name) VALUES (?, ?)",
                (speaker_id, display_name),
            )
            self._conn.commit()

    def get_speaker_map(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT speaker_id, display_name FROM speaker_map").fetchall()
            return {k: v for k, v in rows}

    def append_audio(self, track: str, pcm_f32: np.ndarray) -> None:
        if not self.archive_flac or pcm_f32.size == 0:
            return
        with self._lock:
            try:
                if track == "mic":
                    if self._mic_sf is None:
                        self._mic_sf = sf.SoundFile(
                            str(self.mic_flac_path),
                            mode="w",
                            samplerate=self.sample_rate,
                            channels=1,
                            format="FLAC",
                            subtype="PCM_16",
                        )
                    self._mic_sf.write(pcm_f32)
                else:
                    if self._sys_sf is None:
                        self._sys_sf = sf.SoundFile(
                            str(self.sys_flac_path),
                            mode="w",
                            samplerate=self.sample_rate,
                            channels=1,
                            format="FLAC",
                            subtype="PCM_16",
                        )
                    self._sys_sf.write(pcm_f32)
                now = time.monotonic()
                if now - self._last_flush_ts >= 30.0:
                    if self._mic_sf:
                        self._mic_sf.flush()
                    if self._sys_sf:
                        self._sys_sf.flush()
                    self._last_flush_ts = now
            except Exception:
                pass

    def add_utterance(
        self,
        ts_str: str,
        start_sec: float,
        end_sec: float,
        track: str,
        speaker_id: str,
        raw_text: str,
        status: str = "draft",
        avg_logprob: float = 0.0,
        embedding: Optional[np.ndarray] = None,
    ) -> UtteranceRecord:
        with self._lock:
            self._seq += 1
            utt_id = f"u_{self._seq:04d}"
            emb_bytes = embedding.astype(np.float32).tobytes() if embedding is not None else None
            refined = raw_text if status in ("fast_path", "bookmark", "pause_marker") else None
            self._conn.execute(
                """
                INSERT INTO utterances(
                    utt_id, seq, ts_str, start_sec, end_sec, track, speaker_id,
                    raw_text, refined_text, status, avg_logprob, embedding
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    utt_id,
                    self._seq,
                    ts_str,
                    start_sec,
                    end_sec,
                    track,
                    speaker_id,
                    raw_text,
                    refined,
                    status,
                    avg_logprob,
                    emb_bytes,
                ),
            )
            self._conn.commit()
            return UtteranceRecord(
                utt_id=utt_id,
                seq=self._seq,
                ts_str=ts_str,
                start_sec=start_sec,
                end_sec=end_sec,
                track=track,
                speaker_id=speaker_id,
                raw_text=raw_text,
                refined_text=refined,
                status=status,
                avg_logprob=avg_logprob,
            )

    def update_refined(self, utt_id: str, refined_text: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE utterances SET refined_text = ?, status = ? WHERE utt_id = ?",
                (refined_text, status, utt_id),
            )
            self._conn.commit()

    def bulk_update_speakers(self, mapping: dict[str, str]) -> None:
        """Update utterance speaker_id values after post-session global spectral re-clustering."""
        if not mapping:
            return
        with self._lock:
            for utt_id, spk_id in mapping.items():
                self._conn.execute(
                    "UPDATE utterances SET speaker_id = ? WHERE utt_id = ?",
                    (spk_id, utt_id),
                )
            self._conn.commit()

    def list_utterances(self) -> list[UtteranceRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT utt_id, seq, ts_str, start_sec, end_sec, track, speaker_id,
                       raw_text, refined_text, status, avg_logprob
                FROM utterances ORDER BY seq ASC
                """
            ).fetchall()
            return [UtteranceRecord(*r) for r in rows]

    def list_embeddings(self) -> list[tuple[str, str, str, float, float, Optional[np.ndarray]]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT utt_id, track, speaker_id, start_sec, end_sec, embedding
                FROM utterances
                WHERE status NOT IN ('bookmark', 'pause_marker')
                ORDER BY seq ASC
                """
            ).fetchall()
            out = []
            for utt_id, track, spk, s, e, blob in rows:
                vec = np.frombuffer(blob, dtype=np.float32).copy() if blob else None
                out.append((utt_id, track, spk, s, e, vec))
            return out

    def close(self) -> None:
        with self._lock:
            for handle in (self._mic_sf, self._sys_sf):
                if handle is not None:
                    try:
                        handle.flush()
                        handle.close()
                    except Exception:
                        pass
            self._mic_sf = None
            self._sys_sf = None
            try:
                self._conn.close()
            except Exception:
                pass
