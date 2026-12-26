from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

DEFAULT_HOME = Path.home() / ".voxvault"
DEFAULT_CONFIG_PATH = DEFAULT_HOME / "config.yaml"


def expand_path(raw: str | Path) -> Path:
    return Path(os.path.expanduser(str(raw))).resolve()


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


DEFAULT_CONFIG: dict[str, Any] = {
    "server": {
        "host": "127.0.0.1",
        "port": 18765,
        "launch_menubar": True,
    },
    "lifecycle": {
        "idle_auto_shutdown_minutes": 15,
        "unload_refiner_immediately": True,
        "single_flight_gpu_queue": True,
        "clear_mlx_cache_every_n_batches": 5,
    },
    "audio": {
        "default_mode": "dual_track",  # mic_only | dual_track
        "sample_rate": 16000,
        "ring_buffer_seconds": 30,
        "system_tap_binary": "~/.voxvault/bin/voxvault-audio-tap",
        "fallback_virtual_device": "BlackHole 2ch",
        "silence_watchdog_sec": 180,
        "archive_flac": True,
    },
    "vad": {
        "engine": "silero_onnx",
        "model_path": "~/.voxvault/models/silero_vad.onnx",
        "threshold": 0.45,
        "min_speech_ms": 350,
        "min_silence_ms": 650,
        "max_utterance_sec": 12.0,
        "pre_speech_pad_ms": 250,
    },
    "diarization": {
        "enabled": True,
        "engine": "campp_onnx",
        "model_path": "~/.voxvault/models/3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
        "my_voiceprint_path": "~/.voxvault/my_voiceprint.npy",
        "my_voice_cosine_threshold": 0.72,
        "cluster_cosine_threshold": 0.58,
        "min_segment_sec_for_new_spk": 1.2,
        "post_session_spectral_recluster": True,
    },
    "asr": {
        "model": "mlx-community/Qwen3-ASR-1.7B-6bit",
        "fallback_model": "mlx-community/Qwen3-ASR-1.7B-8bit",
        "language": "Chinese",
        "max_context_hotwords": 120,
        "unload_idle_minutes": 15,
    },
    "local_refiner": {
        "enabled": True,
        "model": "mlx-community/Qwen3-8B-4bit",
        "low_battery_fallback": "mlx-community/Qwen3-4B-8bit",
        "enable_thinking": False,
        "temperature": 0.0,
        "diff_only_protocol": True,
        "quantized_prefix_kv_cache": "q8",
        "fast_path_logprob_threshold": -0.18,
        "context_window_utterances": 8,
        "power_adaptive": {
            "ac_batch_utterances": 3,
            "ac_batch_interval_sec": 15,
            "battery_batch_utterances": 6,
            "battery_batch_interval_sec": 30,
            "low_battery_pause_pct": 20,
        },
        "fidelity_guard": {
            "enforce_number_conservation": True,
            "min_length_ratio": 0.65,
            "max_length_ratio": 1.18,
        },
    },
    "lexicon_forge": {
        "corpus_roots": [
            "~/Documents",
        ],
        "include_extensions": [".md", ".pdf", ".docx", ".html", ".txt"],
        "exclude_dirs": [
            ".venv",
            "venv",
            "node_modules",
            ".git",
            "__pycache__",
            "_archive",
            "_backup",
            "site-packages",
            "logs",
            "data",
            ".obsidian",
        ],
        "pdf_max_pages_per_file": 15,
        "max_files_per_refresh": 250,
        "time_decay_half_life_days": 90,
        "default_provider": "local_8b",
        "providers": {
            "lan_llm": {
                "base_url": "http://127.0.0.1:11434/v1",
                "api_key_env": "LAN_LLM_API_KEY",
                "model": "qwen3:32b",
                "timeout_sec": 45.0,
            },
            "cloud": {
                "base_url": "https://api.deepseek.com/v1",
                "api_key_env": "LEXICON_CLOUD_API_KEY",
                "model": "deepseek-chat",
                "timeout_sec": 60.0,
            },
            "local_8b": {
                "model": "mlx-community/Qwen3-8B-4bit",
            },
        },
        "output_report_dir": "~/.voxvault/reports",
    },
    "writer": {
        "mode": "companion_embed",
        "coalesce_flush_sec": 2.5,
        "onedrive_safe_write": True,
    },
    "safety": {
        "prevent_sleep": True,
        "stop_double_press_window_sec": 3.0,
    },
}


@dataclass
class VoxVaultConfig:
    raw: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_CONFIG))
    config_path: Path = DEFAULT_CONFIG_PATH

    @property
    def home_dir(self) -> Path:
        return DEFAULT_HOME

    @property
    def sessions_dir(self) -> Path:
        p = self.home_dir / "sessions"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def logs_dir(self) -> Path:
        p = self.home_dir / "logs"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def models_dir(self) -> Path:
        p = self.home_dir / "models"
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def glossary_auto_path(self) -> Path:
        return self.home_dir / "glossary_auto.yaml"

    @property
    def glossary_pinned_path(self) -> Path:
        return self.home_dir / "glossary_pinned.yaml"

    @property
    def manifest_db_path(self) -> Path:
        return self.home_dir / "lexicon_manifest.sqlite"

    def get(self, *keys: str, default: Any = None) -> Any:
        cur: Any = self.raw
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur


def load_config(path: str | Path | None = None) -> VoxVaultConfig:
    env_path = os.environ.get("VOXVAULT_CONFIG")
    cfg_path = expand_path(path or env_path or DEFAULT_CONFIG_PATH)
    merged = _deep_merge(DEFAULT_CONFIG, {})
    if cfg_path.exists():
        with cfg_path.open("r", encoding="utf-8") as f:
            user_cfg = yaml.safe_load(f) or {}
        if isinstance(user_cfg, dict):
            merged = _deep_merge(merged, user_cfg)
    DEFAULT_HOME.mkdir(parents=True, exist_ok=True)
    return VoxVaultConfig(raw=merged, config_path=cfg_path)
