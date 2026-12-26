from __future__ import annotations

import re
import subprocess
import time
from dataclasses import dataclass

PCT_RE = re.compile(r"(\d+)%")


@dataclass
class PowerStatus:
    on_ac: bool = True
    battery_pct: int = 100
    profile: str = "ac"  # ac | battery | low_battery
    batch_utterances: int = 3
    batch_interval_sec: float = 15.0
    pause_realtime_refiner: bool = False


class PowerScheduler:
    """Reads macOS pmset -g batt (cached 30s) to adapt batching and save battery."""

    def __init__(
        self,
        ac_batch_utterances: int = 3,
        ac_batch_interval_sec: float = 15.0,
        battery_batch_utterances: int = 6,
        battery_batch_interval_sec: float = 30.0,
        low_battery_pause_pct: int = 20,
    ) -> None:
        self.ac_batch_utterances = ac_batch_utterances
        self.ac_batch_interval_sec = ac_batch_interval_sec
        self.battery_batch_utterances = battery_batch_utterances
        self.battery_batch_interval_sec = battery_batch_interval_sec
        self.low_battery_pause_pct = low_battery_pause_pct
        self._last_check = 0.0
        self._cached = PowerStatus(
            batch_utterances=ac_batch_utterances,
            batch_interval_sec=ac_batch_interval_sec,
        )

    def get_status(self, force: bool = False) -> PowerStatus:
        now = time.monotonic()
        if not force and (now - self._last_check) < 30.0:
            return self._cached
        self._last_check = now
        try:
            out = subprocess.check_output(
                ["/usr/bin/pmset", "-g", "batt"],
                text=True,
                timeout=1.5,
            )
            on_ac = "AC Power" in out
            m = PCT_RE.search(out)
            pct = int(m.group(1)) if m else 100
            if on_ac:
                self._cached = PowerStatus(
                    on_ac=True,
                    battery_pct=pct,
                    profile="ac",
                    batch_utterances=self.ac_batch_utterances,
                    batch_interval_sec=self.ac_batch_interval_sec,
                    pause_realtime_refiner=False,
                )
            elif pct < self.low_battery_pause_pct:
                self._cached = PowerStatus(
                    on_ac=False,
                    battery_pct=pct,
                    profile="low_battery",
                    batch_utterances=self.battery_batch_utterances,
                    batch_interval_sec=self.battery_batch_interval_sec,
                    pause_realtime_refiner=True,
                )
            else:
                self._cached = PowerStatus(
                    on_ac=False,
                    battery_pct=pct,
                    profile="battery",
                    batch_utterances=self.battery_batch_utterances,
                    batch_interval_sec=self.battery_batch_interval_sec,
                    pause_realtime_refiner=False,
                )
        except Exception:
            pass
        return self._cached
