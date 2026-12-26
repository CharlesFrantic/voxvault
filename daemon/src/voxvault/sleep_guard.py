from __future__ import annotations

import logging
import subprocess
from typing import Optional

logger = logging.getLogger(__name__)


class SleepGuard:
    """Holds macOS caffeinate -di assertion only during active recording."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen[bytes]] = None

    def acquire(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            return
        try:
            self._proc = subprocess.Popen(
                ["/usr/bin/caffeinate", "-di"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("SleepGuard acquired caffeinate -di (pid=%s)", self._proc.pid)
        except Exception as exc:
            logger.warning("Failed to acquire caffeinate: %s", exc)

    def release(self) -> None:
        if self._proc is None:
            return
        try:
            if self._proc.poll() is None:
                self._proc.terminate()
                self._proc.wait(timeout=2)
            logger.info("SleepGuard released caffeinate")
        except Exception:
            try:
                self._proc.kill()
            except Exception:
                pass
        finally:
            self._proc = None
