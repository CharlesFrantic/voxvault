"""VoxVault v3.0 — Zero-idle, 100% local real-time transcription & research lexicon engine."""

import os

# Keep local model loading 100% offline by default so cold start stays ~1.4s with zero network stalls
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

__version__ = "3.0.0"
