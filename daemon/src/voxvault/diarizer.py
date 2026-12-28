from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)


def _l2_normalize(v: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(v))
    if norm < 1e-9:
        return v.astype(np.float32)
    return (v / norm).astype(np.float32)


def _cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


class SpeakerDiarizer:
    """Three-layer local speaker diarization:
    1. Hardware dual-track isolation: mic track -> ME (100% accurate in online meetings)
    2. 3D-Speaker CAM++ ONNX via sherpa-onnx (~35MB, <5ms) + 10s personal voiceprint anchor
    3. Post-session global spectral/agglomerative re-clustering on stored embeddings
    """

    def __init__(
        self,
        enabled: bool = True,
        model_path: Optional[Path] = None,
        my_voiceprint_path: Optional[Path] = None,
        my_voice_threshold: float = 0.72,
        cluster_threshold: float = 0.58,
        min_segment_sec_for_new_spk: float = 1.2,
        sample_rate: int = 16000,
    ) -> None:
        self.enabled = enabled
        self.model_path = model_path
        self.my_voiceprint_path = my_voiceprint_path
        self.my_voice_threshold = my_voice_threshold
        self.cluster_threshold = cluster_threshold
        self.min_segment_sec_for_new_spk = min_segment_sec_for_new_spk
        self.sample_rate = sample_rate

        self._lock = threading.RLock()
        self._extractor = None
        self._my_vec: Optional[np.ndarray] = None
        self._centroids: dict[str, tuple[np.ndarray, int]] = {}
        self._last_spk_by_track: dict[str, str] = {}
        self._next_idx = 0

        self._load_my_voiceprint()

    def _load_my_voiceprint(self) -> None:
        if self.my_voiceprint_path and self.my_voiceprint_path.exists():
            try:
                vec = np.load(str(self.my_voiceprint_path)).astype(np.float32)
                self._my_vec = _l2_normalize(vec)
                logger.info("Loaded personal voiceprint anchor (%d dims)", self._my_vec.size)
            except Exception as exc:
                logger.warning("Failed loading personal voiceprint: %s", exc)

    def _ensure_extractor(self) -> bool:
        if not self.enabled:
            return False
        if self._extractor is not None:
            return True
        if not self.model_path or not self.model_path.exists():
            return False
        try:
            import sherpa_onnx

            cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
                model=str(self.model_path),
                num_threads=2,
                debug=False,
                provider="cpu",
            )
            self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
            logger.info("Loaded 3D-Speaker CAM++ extractor from %s", self.model_path)
            return True
        except Exception as exc:
            logger.warning("Failed initializing sherpa-onnx CAM++: %s", exc)
            return False

    def reset_session(self) -> None:
        with self._lock:
            self._centroids.clear()
            self._last_spk_by_track.clear()
            self._next_idx = 0
            self._load_my_voiceprint()

    def extract_embedding(self, pcm_f32: np.ndarray) -> Optional[np.ndarray]:
        with self._lock:
            if not self._ensure_extractor():
                return None
            if pcm_f32.size < int(self.sample_rate * 0.4):
                return None
            stream = self._extractor.create_stream()
            stream.accept_waveform(self.sample_rate, pcm_f32.astype(np.float32))
            stream.input_finished()
            if not self._extractor.is_ready(stream):
                return None
            emb = np.array(self._extractor.compute(stream), dtype=np.float32)
            return _l2_normalize(emb)

    def enroll_personal_voiceprint(self, pcm_f32: np.ndarray) -> Path:
        """Compute and persist 10-second personal voiceprint anchor."""
        if not self._ensure_extractor():
            raise RuntimeError(f"CAM++ ONNX model not found at {self.model_path}")
        # Split into 2.5s windows and average normalized embeddings for stability
        win = int(self.sample_rate * 2.5)
        vecs: list[np.ndarray] = []
        for start in range(0, max(1, pcm_f32.size - win + 1), win // 2):
            chunk = pcm_f32[start : start + win]
            if chunk.size >= int(self.sample_rate * 1.0):
                e = self.extract_embedding(chunk)
                if e is not None:
                    vecs.append(e)
        if not vecs:
            e = self.extract_embedding(pcm_f32)
            if e is None:
                raise RuntimeError("Audio too short or silent to enroll voiceprint")
            vecs.append(e)
        anchor = _l2_normalize(np.mean(np.stack(vecs, axis=0), axis=0))
        assert self.my_voiceprint_path is not None
        self.my_voiceprint_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(str(self.my_voiceprint_path), anchor)
        self._my_vec = anchor
        return self.my_voiceprint_path

    def _next_label(self) -> str:
        letter = chr(ord("A") + (self._next_idx % 26))
        suffix = "" if self._next_idx < 26 else str(self._next_idx // 26)
        self._next_idx += 1
        return f"SPK_{letter}{suffix}"

    def assign_speaker(
        self,
        track: str,
        pcm_f32: np.ndarray,
        audio_mode: str,
    ) -> tuple[str, Optional[np.ndarray]]:
        """Assign speaker label in real time (<5ms). Returns (speaker_id, embedding)."""
        duration_sec = pcm_f32.size / float(self.sample_rate)

        # Layer 1: In dual-track online meetings, mic track is physically guaranteed to be ME
        if audio_mode == "dual_track" and track == "mic":
            emb = self.extract_embedding(pcm_f32) if duration_sec >= 0.8 else None
            return "ME", emb

        with self._lock:
            emb = self.extract_embedding(pcm_f32)
            if emb is None:
                fallback = self._last_spk_by_track.get(track, "SPK_A")
                if fallback not in self._centroids and fallback != "ME":
                    self._next_idx = max(self._next_idx, 1)
                return fallback, None

            # Layer 2a: Personal voiceprint anchor (critical for offline single-mic roundtables)
            if self._my_vec is not None and _cosine(emb, self._my_vec) >= self.my_voice_threshold:
                self._last_spk_by_track[track] = "ME"
                return "ME", emb

            # Layer 2b: Online cosine similarity clustering
            best_spk: Optional[str] = None
            best_sim = -1.0
            for spk_id, (centroid, _cnt) in self._centroids.items():
                sim = _cosine(emb, centroid)
                if sim > best_sim:
                    best_sim = sim
                    best_spk = spk_id

            if best_spk is not None and best_sim >= self.cluster_threshold:
                old_c, cnt = self._centroids[best_spk]
                new_c = _l2_normalize((old_c * cnt + emb) / (cnt + 1))
                self._centroids[best_spk] = (new_c, cnt + 1)
                self._last_spk_by_track[track] = best_spk
                return best_spk, emb

            # Anti-jitter rule: utterances shorter than 1.2s inherit previous speaker instead of spawning noise cluster
            if duration_sec < self.min_segment_sec_for_new_spk and track in self._last_spk_by_track:
                return self._last_spk_by_track[track], emb

            new_spk = self._next_label()
            self._centroids[new_spk] = (emb, 1)
            self._last_spk_by_track[track] = new_spk
            return new_spk, emb

    def global_recluster(
        self,
        records: list[tuple[str, str, str, float, float, Optional[np.ndarray]]],
        audio_mode: str,
    ) -> dict[str, str]:
        """Layer 3: Post-session global agglomerative re-clustering (<2s) to merge early split clusters.

        Smart in-person fallback: if audio_mode is 'dual_track' but the system audio track received
        virtually no remote speech (<5 utterances), this was an in-person room meeting recorded over
        the single mic — automatically cluster the mic track instead of stamping every line as ME.
        """
        sys_count = sum(1 for (_u, track, _s, _st, _en, vec) in records if track == "sys" and vec is not None)
        include_mic = (audio_mode != "dual_track") or (sys_count < 5)
        if audio_mode == "dual_track" and include_mic:
            logger.info(
                "Detected in-person session in dual_track mode (sys_utts=%d < 5); enabling global mic-track speaker re-clustering.",
                sys_count,
            )

        valid = [
            (utt_id, track, spk, vec)
            for (utt_id, track, spk, _s, _e, vec) in records
            if vec is not None and (include_mic or track != "mic")
        ]
        if len(valid) < 4:
            return {}

        # Separate personal-anchor matched items first
        rem_items = []
        updates: dict[str, str] = {}
        for utt_id, track, spk, vec in valid:
            if self._my_vec is not None and _cosine(vec, self._my_vec) >= self.my_voice_threshold:
                updates[utt_id] = "ME"
            else:
                rem_items.append((utt_id, vec))

        if len(rem_items) < 2:
            return updates

        try:
            from sklearn.cluster import AgglomerativeClustering

            mat = np.stack([v for _, v in rem_items], axis=0)
            dist_thresh = max(0.25, 1.0 - self.cluster_threshold)
            clustering = AgglomerativeClustering(
                n_clusters=None,
                metric="cosine",
                linkage="average",
                distance_threshold=dist_thresh,
            )
            labels = clustering.fit_predict(mat)

            # Build centroids for clusters with >=3 utterances (prevents noise/short-cough clusters)
            unique_lbls, counts = np.unique(labels, return_counts=True)
            major_lbls = [int(u) for u, c in sorted(zip(unique_lbls, counts), key=lambda x: -x[1]) if c >= 3]
            if not major_lbls:
                major_lbls = [int(u) for u, _c in sorted(zip(unique_lbls, counts), key=lambda x: -x[1])[:1]]

            centroids = {
                lbl: _l2_normalize(mat[labels == lbl].mean(axis=0))
                for lbl in major_lbls
            }

            # Reassign every utterance to nearest major centroid and order SPK_A, SPK_B... by first appearance
            assigned_raw: list[tuple[str, int]] = []
            for (utt_id, vec) in rem_items:
                best_lbl = max(centroids.keys(), key=lambda k: _cosine(vec, centroids[k]))
                assigned_raw.append((utt_id, best_lbl))

            canon_map: dict[int, str] = {}
            idx = 0
            for utt_id, raw_lbl in assigned_raw:
                if raw_lbl not in canon_map:
                    letter = chr(ord("A") + (idx % 26))
                    suffix = "" if idx < 26 else str(idx // 26)
                    canon_map[raw_lbl] = f"SPK_{letter}{suffix}"
                    idx += 1
                updates[utt_id] = canon_map[raw_lbl]
            logger.info("Post-session global re-clustering resolved %d speakers across %d utterances", idx, len(rem_items))
        except Exception as exc:
            logger.warning("Global re-clustering skipped: %s", exc)
        return updates

    @property
    def active_speaker_ids(self) -> list[str]:
        with self._lock:
            keys = list(self._centroids.keys())
            if "ME" not in keys:
                return ["ME"] + keys
            return keys
