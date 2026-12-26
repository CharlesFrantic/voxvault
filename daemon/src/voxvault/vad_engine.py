from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import numpy as np

logger = logging.getLogger(__name__)


@dataclass
class SpeechSegment:
    track: str
    pcm_f32: np.ndarray
    start_sec: float
    end_sec: float
    ts_str: str


class _SileroOnnxScorer:
    """Runs Silero-VAD v5 ONNX on CPU/ANE (512 samples @ 16kHz = 32ms per frame)."""

    def __init__(self, model_path: Path) -> None:
        import onnxruntime as ort

        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self._sess = ort.InferenceSession(
            str(model_path),
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        self._input_names = [i.name for i in self._sess.get_inputs()]
        self._sr = np.array(16000, dtype=np.int64)
        self.reset()

    def reset(self) -> None:
        if "state" in self._input_names:
            self._v5 = True
            self._state = np.zeros((2, 1, 128), dtype=np.float32)
            self._context = np.zeros((1, 64), dtype=np.float32)
        else:
            self._v5 = False
            self._h = np.zeros((2, 1, 64), dtype=np.float32)
            self._c = np.zeros((2, 1, 64), dtype=np.float32)

    def prob(self, frame_512: np.ndarray) -> float:
        x = frame_512.astype(np.float32).reshape(1, -1)
        if self._v5:
            x_ctx = np.concatenate([self._context, x], axis=1)
            out, self._state = self._sess.run(
                None,
                {"input": x_ctx, "state": self._state, "sr": self._sr},
            )
            self._context = x[:, -64:]
            return float(out[0][0])
        out, self._h, self._c = self._sess.run(
            None,
            {"input": x, "h": self._h, "c": self._c, "sr": self._sr},
        )
        return float(out[0][0])


class _EnergyFallbackScorer:
    """Adaptive RMS energy VAD fallback if silero_vad.onnx is not yet downloaded."""

    def __init__(self) -> None:
        self._noise_floor = 0.004

    def reset(self) -> None:
        self._noise_floor = 0.004

    def prob(self, frame_512: np.ndarray) -> float:
        rms = float(np.sqrt(np.mean(frame_512 * frame_512) + 1e-12))
        if rms < self._noise_floor * 2.5:
            self._noise_floor = 0.98 * self._noise_floor + 0.02 * max(rms, 0.0015)
        snr = rms / max(self._noise_floor, 0.002)
        return float(min(1.0, max(0.0, (snr - 1.6) / 3.0)))


class TrackVADSegmenter:
    """Per-track low-power VAD segmenter: 0.65s silence split, 12s soft split, 250ms pre-pad."""

    FRAME_SAMPLES = 512  # 32ms @ 16kHz

    def __init__(
        self,
        track: str,
        model_path: Optional[Path],
        sample_rate: int = 16000,
        threshold: float = 0.45,
        min_speech_ms: int = 350,
        min_silence_ms: int = 650,
        max_utterance_sec: float = 12.0,
        pre_speech_pad_ms: int = 250,
        on_segment: Optional[Callable[[SpeechSegment], None]] = None,
    ) -> None:
        self.track = track
        self.sample_rate = sample_rate
        self.threshold = threshold
        self.min_speech_frames = max(1, int(min_speech_ms / 32))
        self.min_silence_frames = max(1, int(min_silence_ms / 32))
        self.max_frames = max(10, int((max_utterance_sec * 1000) / 32))
        self.pre_pad_frames = max(1, int(pre_speech_pad_ms / 32))
        self.on_segment = on_segment

        if model_path and model_path.exists():
            try:
                self._scorer: _SileroOnnxScorer | _EnergyFallbackScorer = _SileroOnnxScorer(model_path)
                logger.info("[%s] Silero-VAD ONNX loaded from %s", track, model_path)
            except Exception as exc:
                logger.warning("[%s] Failed loading Silero-VAD ONNX (%s), using energy fallback", track, exc)
                self._scorer = _EnergyFallbackScorer()
        else:
            logger.info("[%s] Silero-VAD ONNX missing (%s), using adaptive energy fallback", track, model_path)
            self._scorer = _EnergyFallbackScorer()

        self._leftover = np.zeros(0, dtype=np.float32)
        self._pre_ring: deque[np.ndarray] = deque(maxlen=self.pre_pad_frames)
        self._active_frames: list[np.ndarray] = []
        self._in_speech = False
        self._silence_count = 0
        self._seg_start_sec = 0.0
        self._total_samples = 0

    def reset(self) -> None:
        self._scorer.reset()
        self._leftover = np.zeros(0, dtype=np.float32)
        self._pre_ring.clear()
        self._active_frames.clear()
        self._in_speech = False
        self._silence_count = 0

    def feed(self, pcm_f32: np.ndarray) -> list[SpeechSegment]:
        if pcm_f32.size == 0:
            return []
        buf = np.concatenate([self._leftover, pcm_f32.astype(np.float32)])
        emitted: list[SpeechSegment] = []
        idx = 0
        n = buf.size
        while idx + self.FRAME_SAMPLES <= n:
            frame = buf[idx : idx + self.FRAME_SAMPLES]
            idx += self.FRAME_SAMPLES
            self._total_samples += self.FRAME_SAMPLES
            seg = self._process_frame(frame)
            if seg is not None:
                emitted.append(seg)
        self._leftover = buf[idx:]
        return emitted

    def flush(self) -> Optional[SpeechSegment]:
        if not self._in_speech or len(self._active_frames) < self.min_speech_frames:
            self._active_frames.clear()
            self._in_speech = False
            self._silence_count = 0
            return None
        return self._emit_current()

    def _process_frame(self, frame: np.ndarray) -> Optional[SpeechSegment]:
        p = self._scorer.prob(frame)
        is_speech = p >= self.threshold

        if not self._in_speech:
            self._pre_ring.append(frame)
            if is_speech:
                self._in_speech = True
                self._silence_count = 0
                self._active_frames = list(self._pre_ring)
                pad_sec = len(self._pre_ring) * (self.FRAME_SAMPLES / self.sample_rate)
                self._seg_start_sec = max(0.0, (self._total_samples / self.sample_rate) - pad_sec)
            return None

        self._active_frames.append(frame)
        if is_speech:
            self._silence_count = 0
        else:
            self._silence_count += 1

        if self._silence_count >= self.min_silence_frames:
            if len(self._active_frames) - self._silence_count >= self.min_speech_frames:
                return self._emit_current()
            self._active_frames.clear()
            self._in_speech = False
            self._silence_count = 0
            return None

        if len(self._active_frames) >= self.max_frames:
            # Soft split on long monologue without pausing recording
            return self._emit_current(keep_listening=True)
        return None

    def _emit_current(self, keep_listening: bool = False) -> SpeechSegment:
        audio = np.concatenate(self._active_frames)
        end_sec = self._total_samples / self.sample_rate
        seg = SpeechSegment(
            track=self.track,
            pcm_f32=audio,
            start_sec=self._seg_start_sec,
            end_sec=end_sec,
            ts_str=time.strftime("%H:%M:%S"),
        )
        self._active_frames.clear()
        self._silence_count = 0
        if keep_listening:
            self._seg_start_sec = end_sec
            self._in_speech = True
        else:
            self._in_speech = False
        if self.on_segment:
            self.on_segment(seg)
        return seg
