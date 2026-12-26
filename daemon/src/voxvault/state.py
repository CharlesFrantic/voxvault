from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class SessionState(str, Enum):
    IDLE = "IDLE"
    RECORDING = "RECORDING"
    PAUSED = "PAUSED"
    STOP_ARMED = "STOP_ARMED"
    FINALIZING = "FINALIZING"


@dataclass
class ActiveSessionMeta:
    session_id: str
    target_md_path: str
    parent_note: str
    note_title: str
    audio_mode: str
    started_at: float
    started_iso: str
    matched_sectors: list[str] = field(default_factory=list)
    hotwords_count: int = 0
    utterances_total: int = 0
    utterances_fast_path: int = 0
    utterances_refined: int = 0
    utterances_guard_rejected: int = 0
    speakers_count: int = 1
    total_chars: int = 0


class StateMachine:
    """Thread-safe FSM with 3-second anti-misclick stop confirmation gate."""

    def __init__(self, stop_window_sec: float = 3.0) -> None:
        self._lock = threading.RLock()
        self._state: SessionState = SessionState.IDLE
        self._stop_window_sec = stop_window_sec
        self._stop_armed_until: float = 0.0
        self._session: Optional[ActiveSessionMeta] = None
        self._last_activity_ts: float = time.monotonic()

    @property
    def state(self) -> SessionState:
        with self._lock:
            self._expire_stop_arm_locked()
            return self._state

    @property
    def session(self) -> Optional[ActiveSessionMeta]:
        with self._lock:
            return self._session

    @property
    def idle_seconds(self) -> float:
        with self._lock:
            self._expire_stop_arm_locked()
            if self._state != SessionState.IDLE:
                return 0.0
            return max(0.0, time.monotonic() - self._last_activity_ts)

    def touch_activity(self) -> None:
        with self._lock:
            self._last_activity_ts = time.monotonic()

    def _expire_stop_arm_locked(self) -> None:
        if self._state == SessionState.STOP_ARMED and time.monotonic() > self._stop_armed_until:
            self._state = SessionState.RECORDING
            self._stop_armed_until = 0.0

    def try_start(self, meta: ActiveSessionMeta) -> tuple[bool, Optional[ActiveSessionMeta]]:
        with self._lock:
            self._expire_stop_arm_locked()
            if self._state != SessionState.IDLE:
                return False, self._session
            self._session = meta
            self._state = SessionState.RECORDING
            self._last_activity_ts = time.monotonic()
            return True, meta

    def set_pause(self, pause: bool) -> SessionState:
        with self._lock:
            self._expire_stop_arm_locked()
            if pause and self._state in (SessionState.RECORDING, SessionState.STOP_ARMED):
                self._state = SessionState.PAUSED
                self._stop_armed_until = 0.0
            elif not pause and self._state == SessionState.PAUSED:
                self._state = SessionState.RECORDING
            self._last_activity_ts = time.monotonic()
            return self._state

    def request_stop(self, confirm: bool) -> tuple[str, float]:
        """Returns (action, remaining_window_sec):
        - 'not_recording'
        - 'armed' (first press; still recording!)
        - 'confirmed' (second press within window -> enters FINALIZING)
        """
        with self._lock:
            self._expire_stop_arm_locked()
            if self._state == SessionState.IDLE:
                return "not_recording", 0.0
            if self._state == SessionState.FINALIZING:
                return "already_finalizing", 0.0

            now = time.monotonic()
            if not confirm:
                self._state = SessionState.STOP_ARMED
                self._stop_armed_until = now + self._stop_window_sec
                return "armed", self._stop_window_sec

            if self._state == SessionState.STOP_ARMED and now <= self._stop_armed_until:
                self._state = SessionState.FINALIZING
                self._stop_armed_until = 0.0
                return "confirmed", 0.0

            # If confirm=True was called after window expired, re-arm safely instead of killing
            self._state = SessionState.STOP_ARMED
            self._stop_armed_until = now + self._stop_window_sec
            return "armed", self._stop_window_sec

    def force_finalize(self) -> bool:
        with self._lock:
            if self._state == SessionState.IDLE:
                return False
            self._state = SessionState.FINALIZING
            self._stop_armed_until = 0.0
            return True

    def finish_to_idle(self) -> Optional[ActiveSessionMeta]:
        with self._lock:
            old = self._session
            self._session = None
            self._state = SessionState.IDLE
            self._stop_armed_until = 0.0
            self._last_activity_ts = time.monotonic()
            return old

    def can_shutdown(self) -> bool:
        with self._lock:
            self._expire_stop_arm_locked()
            return self._state == SessionState.IDLE
