from __future__ import annotations

import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Optional

import numpy as np

logger = logging.getLogger(__name__)


class ZeroCopyRingBuffer:
    """Pre-allocated float32 audio ring buffer to avoid per-chunk allocations and temp files."""

    def __init__(self, capacity_samples: int) -> None:
        self._buf = np.zeros(capacity_samples, dtype=np.float32)
        self._cap = capacity_samples
        self._write_pos = 0
        self._lock = threading.Lock()

    def write(self, data: np.ndarray) -> None:
        n = data.size
        if n == 0:
            return
        with self._lock:
            if n >= self._cap:
                self._buf[:] = data[-self._cap :]
                self._write_pos = 0
                return
            end = self._write_pos + n
            if end <= self._cap:
                self._buf[self._write_pos : end] = data
            else:
                first = self._cap - self._write_pos
                self._buf[self._write_pos :] = data[:first]
                self._buf[: n - first] = data[first:]
            self._write_pos = end % self._cap


class DualTrackAudioCapture:
    """Captures Mic (sounddevice with hot-plug recovery) + System Audio (Swift Core Audio ProcessTap / BlackHole).
    Includes 3-minute zero-energy silence watchdog.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        ring_seconds: int = 30,
        system_tap_binary: Optional[Path] = None,
        fallback_virtual_device: str = "BlackHole 2ch",
        silence_watchdog_sec: int = 180,
        on_pcm: Optional[Callable[[str, np.ndarray], None]] = None,
        on_level: Optional[Callable[[float, float], None]] = None,
        on_alert: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.sample_rate = sample_rate
        self.system_tap_binary = system_tap_binary
        self.fallback_virtual_device = fallback_virtual_device
        self.silence_watchdog_sec = silence_watchdog_sec
        self.on_pcm = on_pcm
        self.on_level = on_level
        self.on_alert = on_alert

        self.mic_ring = ZeroCopyRingBuffer(sample_rate * ring_seconds)
        self.sys_ring = ZeroCopyRingBuffer(sample_rate * ring_seconds)

        self._stop_ev = threading.Event()
        self._paused_ev = threading.Event()
        self._audio_mode = "dual_track"
        self._mic_thread: Optional[threading.Thread] = None
        self._sys_thread: Optional[threading.Thread] = None
        self._wd_thread: Optional[threading.Thread] = None
        self._tap_proc: Optional[subprocess.Popen[bytes]] = None

        self._mic_rms = 0.0
        self._sys_rms = 0.0
        self._last_nonzero_ts = time.monotonic()
        self._watchdog_alerted = False

    def start(self, audio_mode: str = "dual_track") -> None:
        self.stop()
        self._audio_mode = audio_mode
        self._stop_ev.clear()
        self._paused_ev.clear()
        self._last_nonzero_ts = time.monotonic()
        self._watchdog_alerted = False

        self._mic_thread = threading.Thread(target=self._mic_loop, name="vv-mic", daemon=True)
        self._mic_thread.start()

        if audio_mode == "dual_track":
            self._sys_thread = threading.Thread(target=self._sys_loop, name="vv-sys", daemon=True)
            self._sys_thread.start()

        self._wd_thread = threading.Thread(target=self._watchdog_loop, name="vv-watchdog", daemon=True)
        self._wd_thread.start()
        logger.info("Audio capture started (mode=%s, sr=%d)", audio_mode, self.sample_rate)

    def set_paused(self, paused: bool) -> None:
        if paused:
            self._paused_ev.set()
        else:
            self._last_nonzero_ts = time.monotonic()
            self._watchdog_alerted = False
            self._paused_ev.clear()

    def stop(self) -> None:
        self._stop_ev.set()
        if self._tap_proc is not None:
            try:
                self._tap_proc.terminate()
                self._tap_proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._tap_proc.kill()
                except Exception:
                    pass
            self._tap_proc = None
        for t in (self._mic_thread, self._sys_thread, self._wd_thread):
            if t is not None and t.is_alive():
                t.join(timeout=2.0)
        self._mic_thread = None
        self._sys_thread = None
        self._wd_thread = None

    def _emit(self, track: str, pcm: np.ndarray) -> None:
        if self._paused_ev.is_set() or pcm.size == 0:
            return
        rms = float(np.sqrt(np.mean(pcm * pcm) + 1e-12))
        if track == "mic":
            self._mic_rms = rms
            self.mic_ring.write(pcm)
        else:
            self._sys_rms = rms
            self.sys_ring.write(pcm)
        if rms > 1e-4:
            self._last_nonzero_ts = time.monotonic()
            self._watchdog_alerted = False
        if self.on_pcm:
            self.on_pcm(track, pcm)

    def _mic_loop(self) -> None:
        import sounddevice as sd

        blocksize = 1600  # 100ms @ 16kHz
        while not self._stop_ev.is_set():
            try:
                # Re-query PortAudio default device on reconnect for AirPods/USB hot-plug recovery
                def _cb(indata: np.ndarray, frames: int, _t: object, status: object) -> None:
                    if status:
                        logger.debug("Mic stream status: %s", status)
                    mono = indata[:, 0].copy() if indata.ndim > 1 else indata.copy()
                    self._emit("mic", mono)

                with sd.InputStream(
                    samplerate=self.sample_rate,
                    channels=1,
                    dtype="float32",
                    blocksize=blocksize,
                    callback=_cb,
                ):
                    while not self._stop_ev.is_set():
                        time.sleep(0.25)
            except Exception as exc:
                if self._stop_ev.is_set():
                    break
                logger.warning("Mic stream interrupted (%s), hot-plug recovering in 0.5s...", exc)
                if self.on_alert:
                    self.on_alert("device_hotplug", "音频输入设备变化，0.5s 内自动重连内置麦克风")
                try:
                    sd._terminate()
                    sd._initialize()
                except Exception:
                    pass
                time.sleep(0.5)

    def _sys_loop(self) -> None:
        # Priority 1: Native macOS Core Audio ProcessTap CLI (zero virtual driver)
        if self.system_tap_binary and self.system_tap_binary.exists():
            chunk_bytes = 1600 * 4  # 100ms float32 mono @ 16kHz
            while not self._stop_ev.is_set():
                try:
                    self._tap_proc = subprocess.Popen(
                        [str(self.system_tap_binary), "--rate", str(self.sample_rate)],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                    )
                    assert self._tap_proc.stdout is not None
                    while not self._stop_ev.is_set():
                        raw = self._tap_proc.stdout.read(chunk_bytes)
                        if not raw:
                            break
                        if len(raw) % 4 != 0:
                            raw = raw[: len(raw) - (len(raw) % 4)]
                        pcm = np.frombuffer(raw, dtype=np.float32).copy()
                        self._emit("sys", pcm)
                except Exception as exc:
                    logger.warning("ProcessTap helper exited (%s), retrying in 1.5s", exc)
                if not self._stop_ev.is_set():
                    time.sleep(1.5)
            return

        # Priority 2: Fallback to BlackHole virtual input device if installed
        try:
            import sounddevice as sd

            devs = sd.query_devices()
            bh_idx = None
            for i, d in enumerate(devs):
                if self.fallback_virtual_device.lower() in str(d.get("name", "")).lower() and d.get("max_input_channels", 0) > 0:
                    bh_idx = i
                    break
            if bh_idx is None:
                logger.info("No system audio tap helper or BlackHole found; running mic-only gracefully.")
                return

            def _cb(indata: np.ndarray, frames: int, _t: object, _status: object) -> None:
                mono = np.mean(indata, axis=1).astype(np.float32) if indata.ndim > 1 else indata.copy()
                self._emit("sys", mono)

            with sd.InputStream(
                device=bh_idx,
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=1600,
                callback=_cb,
            ):
                while not self._stop_ev.is_set():
                    time.sleep(0.25)
        except Exception as exc:
            logger.warning("System audio fallback unavailable: %s", exc)

    def _watchdog_loop(self) -> None:
        while not self._stop_ev.is_set():
            time.sleep(0.5)
            if self.on_level and not self._paused_ev.is_set():
                self.on_level(self._mic_rms, self._sys_rms)
            if self._paused_ev.is_set():
                continue
            silent_for = time.monotonic() - self._last_nonzero_ts
            if silent_for >= self.silence_watchdog_sec and not self._watchdog_alerted:
                self._watchdog_alerted = True
                msg = f"已连续 {int(silent_for)} 秒无有效音频输入，请检查麦克风静音或系统录音权限！"
                logger.warning("Silence watchdog triggered: %s", msg)
                if self.on_alert:
                    self.on_alert("silence_watchdog", msg)
