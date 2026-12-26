from __future__ import annotations

import gc
import inspect
import logging
import os
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np
import soundfile as sf

logger = logging.getLogger(__name__)


@dataclass
class ASRResult:
    text: str
    avg_logprob: float
    elapsed_sec: float


class LocalASREngine:
    """100% Local Apple Silicon MLX Qwen3-ASR engine with single-flight GPU lock & dynamic 120-word hotwords."""

    def __init__(
        self,
        model_id: str = "mlx-community/Qwen3-ASR-1.7B-6bit",
        fallback_model_id: str = "mlx-community/Qwen3-ASR-1.7B-8bit",
        language: str = "Chinese",
        gpu_lock: Optional[threading.RLock] = None,
    ) -> None:
        self.model_id = model_id
        self.fallback_model_id = fallback_model_id
        self.language = language
        self._gpu_lock = gpu_lock or threading.RLock()
        self._model = None
        self._loaded_model_id: Optional[str] = None
        self._gen_params: set[str] = set()
        self._calls = 0

    @property
    def is_loaded(self) -> bool:
        return self._model is not None

    @property
    def loaded_model_name(self) -> Optional[str]:
        return self._loaded_model_id

    def load(self) -> str:
        with self._gpu_lock:
            if self._model is not None:
                return self._loaded_model_id or self.model_id
            from huggingface_hub import snapshot_download
            from mlx_audio.stt import load as stt_load

            candidates = [self.model_id]
            if self.fallback_model_id and self.fallback_model_id != self.model_id:
                candidates.append(self.fallback_model_id)

            last_err: Optional[Exception] = None
            for cid in candidates:
                try:
                    t0 = time.monotonic()
                    # Resolve local HF cache first and force offline mode to skip 80s HF network timeouts
                    target = cid
                    try:
                        target = snapshot_download(cid, local_files_only=True)
                        os.environ["HF_HUB_OFFLINE"] = "1"
                        os.environ["TRANSFORMERS_OFFLINE"] = "1"
                    except Exception:
                        pass
                    logger.info("Loading local MLX ASR model: %s (resolved=%s)", cid, target)
                    self._model = stt_load(target)
                    self._loaded_model_id = cid
                    try:
                        sig = inspect.signature(self._model.generate)
                        self._gen_params = set(sig.parameters.keys())
                    except Exception:
                        self._gen_params = set()
                    logger.info("Loaded ASR %s in %.2fs (params=%s)", cid, time.monotonic() - t0, sorted(self._gen_params))
                    return cid
                except Exception as exc:
                    last_err = exc
                    logger.warning("Failed loading ASR %s: %s", cid, exc)
            raise RuntimeError(f"Unable to load any local ASR model ({candidates}): {last_err}")

    def unload(self) -> None:
        with self._gpu_lock:
            if self._model is None:
                return
            self._model = None
            self._loaded_model_id = None
            gc.collect()
            try:
                import mlx.core as mx
                mx.clear_cache()
            except Exception:
                pass
            logger.info("Unloaded local MLX ASR model and cleared Metal cache")

    def transcribe(
        self,
        pcm_f32: np.ndarray,
        sample_rate: int = 16000,
        context_hotwords: str = "",
    ) -> ASRResult:
        t0 = time.monotonic()
        with self._gpu_lock:
            if self._model is None:
                self.load()
            assert self._model is not None

            kwargs: dict[str, object] = {}
            if "language" in self._gen_params:
                kwargs["language"] = self.language
            if context_hotwords:
                if "hotwords" in self._gen_params:
                    kwargs["hotwords"] = context_hotwords
                elif "context" in self._gen_params:
                    kwargs["context"] = context_hotwords
                elif "initial_prompt" in self._gen_params:
                    kwargs["initial_prompt"] = context_hotwords
                elif "prompt" in self._gen_params:
                    kwargs["prompt"] = context_hotwords

            # Try direct zero-copy numpy/mx.array first; fallback to in-memory/tmp WAV only if wrapper demands path
            output = None
            try:
                import mlx.core as mx
                audio_arr = mx.array(pcm_f32.astype(np.float32))
                output = self._model.generate(audio_arr, **kwargs)
            except Exception:
                try:
                    output = self._model.generate(pcm_f32.astype(np.float32), **kwargs)
                except Exception:
                    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
                        sf.write(tmp.name, pcm_f32.astype(np.float32), sample_rate)
                        output = self._model.generate(tmp.name, **kwargs)

            text = ""
            avg_logprob = -0.12
            if isinstance(output, str):
                text = output.strip()
            else:
                text = str(getattr(output, "text", "") or "").strip()
                lp = getattr(output, "avg_logprob", None)
                if lp is not None:
                    avg_logprob = float(lp)
                else:
                    segs = getattr(output, "segments", None)
                    if isinstance(segs, list) and segs:
                        lps = [float(s.get("avg_logprob", -0.15)) for s in segs if isinstance(s, dict) and "avg_logprob" in s]
                        if lps:
                            avg_logprob = sum(lps) / len(lps)

            self._calls += 1
            if self._calls % 10 == 0:
                try:
                    import mlx.core as mx
                    mx.clear_cache()
                except Exception:
                    pass

            return ASRResult(
                text=text,
                avg_logprob=avg_logprob,
                elapsed_sec=time.monotonic() - t0,
            )
