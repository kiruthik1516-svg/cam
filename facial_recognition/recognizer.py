from typing import Any, Callable, Optional, List, Dict, Tuple
import os
import time
import logging
import threading
import urllib.parse
import urllib.request
import json
import numpy as np

try:
    from .safeio import load_npz
except ImportError:  # running outside the package
    from safeio import load_npz


logger = logging.getLogger(__name__)


class Recognizer:
    def __init__(self, gallery_path: str, threshold: float, hierarchical_engine: Any = None,
                 embedding_model_version: Optional[str] = None,
                 sync_fn: Optional[Callable[[Optional[str]], Dict[str, Any]]] = None) -> None:
        self.threshold = threshold
        self.hierarchical_engine = hierarchical_engine
        # Fingerprint model of the detector feeding this recognizer: the gallery API then returns only
        # fingerprints that can be compared with it.
        self.embedding_model_version = embedding_model_version
        self._sync_fn = sync_fn
        self.labels: list[str] = []
        self.embeddings: np.ndarray = np.zeros((0, 512), dtype=np.float32)
        self.lock = threading.RLock()
        self._stop_event = threading.Event()
        self._sync_thread: Optional[threading.Thread] = None
        self._load_gallery(gallery_path)

    def _normalize_embeddings(self, embs: np.ndarray) -> np.ndarray:
        """Pre-normalize embeddings and right-pad shorter dimensions to 512 for uniform dot products."""
        if embs.shape[0] == 0:
            return np.zeros((0, 512), dtype=np.float32)
        arr = np.asarray(embs, dtype=np.float32)
        if arr.ndim == 1:
            arr = arr.reshape(1, -1)
        if arr.shape[1] < 512:
            arr = np.pad(arr, ((0, 0), (0, 512 - arr.shape[1])), mode="constant")
        norms = np.linalg.norm(arr, axis=1, keepdims=True) + 1e-10
        return (arr / norms).astype(np.float32)

    def _load_gallery(self, gallery_path: str) -> None:
        if not gallery_path and self._sync_fn is None:
            return

        def sync():
            while not self._stop_event.is_set():
                if self._stop_event.wait(300):
                    break
                self._fetch_gallery_from_api(gallery_path)

        success = self._fetch_gallery_from_api(gallery_path)
        if not success:
            self._load_from_file(gallery_path)

        self._sync_thread = threading.Thread(target=sync, daemon=True)
        self._sync_thread.start()

    def stop(self) -> None:
        """Stop background sync thread."""
        self._stop_event.set()

    def close(self) -> None:
        """Alias for stop."""
        self.stop()

    def _cached_model_version(self, gallery_path: str) -> str:
        if not gallery_path or not os.path.exists(gallery_path):
            return ""
        try:
            gallery = load_npz(gallery_path)
            if "model_version" in gallery and len(gallery["model_version"]) > 0:
                return str(gallery["model_version"][0]).strip()
        except Exception:
            pass
        return ""

    def _save_to_file(self, gallery_path: str) -> None:
        if not gallery_path:
            return
        try:
            parent = os.path.dirname(gallery_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            np.savez(
                gallery_path,
                labels=np.asarray(self.labels, dtype=str),
                embeddings=self.embeddings,
                model_version=np.asarray([self.embedding_model_version or ""], dtype=str),
            )
        except Exception as e:
            logger.warning(f"Failed to save gallery cache: {e}")

    def _fetch_gallery_from_api(self, fallback_path: str) -> bool:
        try:
            if self._sync_fn is not None:
                data = self._sync_fn(self.embedding_model_version)
            else:
                api_url = os.environ.get("API_URL", "http://localhost:1223").rstrip('/')
                api_key = (os.environ.get("EDGE_API_KEY") or "").strip()
                url = f"{api_url}/api/internal/gallery"
                if self.embedding_model_version:
                    url += "?" + urllib.parse.urlencode({"model": self.embedding_model_version})
                timeout = float(os.environ.get("GALLERY_SYNC_TIMEOUT", "15.0"))
                req = urllib.request.Request(url, headers={"X-API-Key": api_key})
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    data = json.loads(response.read().decode())

            if not isinstance(data, dict):
                return False

            labels = list(data.get("labels") or [])
            embeddings = data.get("embeddings") or []

            if labels and embeddings:
                norm_embs = self._normalize_embeddings(np.asarray(embeddings, dtype=np.float32))
                with self.lock:
                    self.labels = labels
                    self.embeddings = norm_embs
                self._save_to_file(fallback_path)
                logger.info("Synced gallery: %d identities (model=%s).", len(labels), self.embedding_model_version or "default")
                return True

            # Authoritative empty response: clear any stale vectors in memory rather than
            # falling back to an incompatible legacy .npz file.
            with self.lock:
                self.labels = []
                self.embeddings = np.zeros((0, 512), dtype=np.float32)
            if fallback_path and self._cached_model_version(fallback_path) == (self.embedding_model_version or ""):
                self._save_to_file(fallback_path)
            logger.info("Synced gallery: 0 compatible identities (model=%s).", self.embedding_model_version or "default")
            return True
        except Exception as e:
            logger.warning(f"Failed to sync gallery from API: {e}")
        return False

    def _load_from_file(self, gallery_path: str) -> None:
        if not gallery_path or not os.path.exists(gallery_path):
            with self.lock:
                self.labels = []
                self.embeddings = np.zeros((0, 512), dtype=np.float32)
            return

        try:
            gallery = load_npz(gallery_path)
            cached_model = ""
            if "model_version" in gallery and len(gallery["model_version"]) > 0:
                cached_model = str(gallery["model_version"][0]).strip()
            if self.embedding_model_version and cached_model != self.embedding_model_version:
                logger.warning(
                    "Ignoring cached gallery %s (cached model=%r != active model=%r).",
                    gallery_path,
                    cached_model or "legacy/untagged",
                    self.embedding_model_version,
                )
                with self.lock:
                    self.labels = []
                    self.embeddings = np.zeros((0, 512), dtype=np.float32)
                return

            labels = gallery['labels'].tolist() if 'labels' in gallery else []
            embeddings = gallery['embeddings'] if 'embeddings' in gallery else np.zeros((0, 512), dtype=np.float32)
            norm_embs = self._normalize_embeddings(embeddings)
            with self.lock:
                self.labels = labels
                self.embeddings = norm_embs
            logger.info(f"Loaded gallery from local cache: {len(self.labels)} identities.")
        except Exception as e:
            logger.error(f"Error loading local gallery cache: {e}")
            with self.lock:
                self.labels = []
                self.embeddings = np.zeros((0, 512), dtype=np.float32)

    def recognize(
        self,
        embedding: np.ndarray,
        pose_meta: Optional[Dict[str, Any]] = None,
        min_confidence: Optional[float] = None,
    ) -> tuple[str, float]:
        start = time.perf_counter()
        with self.lock:
            q_norm = np.linalg.norm(embedding)
            if q_norm < 1e-6:
                return 'Unknown', 0.0
            norm_query = (embedding / q_norm).astype(np.float32)

            if self.embeddings.shape[0] == 0 or len(self.labels) == 0:
                logger.debug('No gallery embeddings available')
                if self.hierarchical_engine is not None:
                    try:
                        res = self.hierarchical_engine.search(norm_query)
                        tier_val = getattr(res.search_tier, 'value', str(res.search_tier))
                        if tier_val in ("CLOUD_RESOLVED", "LOCAL_HIGH_CONFIDENCE") and res.identity != "Unknown":
                            return res.identity, float(res.confidence)
                    except Exception as e:
                        logger.warning(f"Hierarchical search fallback failed: {e}")
                return 'Unknown', 0.0

            similarities = np.dot(self.embeddings, norm_query)

            # Universal CCTV Multi-Exemplar Aggregation:
            # Track all scores per identity so we require multi-exemplar consensus rather than 1 noisy outlier spike.
            sims_by_label: Dict[str, List[float]] = {}
            for idx, label in enumerate(self.labels):
                sims_by_label.setdefault(label, []).append(float(similarities[idx]))

            label_stats: List[Tuple[str, float, float, int]] = []
            for label, sims_list in sims_by_label.items():
                sims_sorted = sorted(sims_list, reverse=True)
                max_sim = sims_sorted[0]
                top2_mean = (sims_sorted[0] + sims_sorted[1]) * 0.5 if len(sims_sorted) >= 2 else sims_sorted[0]
                label_stats.append((label, max_sim, top2_mean, len(sims_sorted)))

            label_stats.sort(key=lambda x: x[1], reverse=True)
            if not label_stats:
                return 'Unknown', 0.0

            best_label, best_score, best_top2, best_count = label_stats[0]
            second_score = label_stats[1][1] if len(label_stats) > 1 else -1.0
            margin = best_score - second_score if second_score >= 0 else 1.0

            dur = (time.perf_counter() - start) * 1000.0
            logger.debug(
                'Recognize took %.2f ms, best=%s (%.4f, top2=%.4f, n=%d), margin=%.4f',
                dur, best_label, best_score, best_top2, best_count, margin,
            )

            # 1. Direct standard threshold match with multi-exemplar consensus + unconditional margin separation
            effective_threshold = float(min_confidence) if min_confidence is not None else float(self.threshold)
            if "omz_reid_0095" in (self.embedding_model_version or "").lower():
                effective_threshold = max(effective_threshold, 0.52)

            if pose_meta and bool(pose_meta.get("is_steep_scalp", False)):
                return 'Unknown', best_score

            if best_count >= 2:
                consensus_ok = best_top2 >= (effective_threshold - 0.03)
                margin_ok = margin >= 0.07
            else:
                # Single-photo enrollment requires stronger confidence to guard against noise
                consensus_ok = best_score >= max(effective_threshold + 0.04, 0.52)
                margin_ok = margin >= 0.08

            if best_score >= effective_threshold and consensus_ok and margin_ok:
                return best_label, best_score

            if self.hierarchical_engine is not None:
                try:
                    res = self.hierarchical_engine.search(norm_query)
                    tier_val = getattr(res.search_tier, 'value', str(res.search_tier))
                    if tier_val in ("CLOUD_RESOLVED", "LOCAL_HIGH_CONFIDENCE") and res.identity != "Unknown":
                        return res.identity, float(res.confidence)
                except Exception as e:
                    logger.warning(f"Hierarchical search fallback failed: {e}")

            return 'Unknown', best_score

    def candidate(
        self,
        embedding: np.ndarray,
        pose_meta: Optional[Dict[str, Any]] = None,
    ) -> Optional[Tuple[str, float, float]]:
        """Best gallery identity for this embedding WITHOUT applying the accept threshold.

        Returns (label, best_score, margin_to_second_identity), or None when there is no usable gallery.
        Only for multi-frame confirmation (soft_identity.py): the caller must not treat a single result as a match.
        """
        with self.lock:
            q_norm = float(np.linalg.norm(embedding))
            if q_norm < 1e-6 or self.embeddings.shape[0] == 0 or len(self.labels) == 0:
                return None
            if pose_meta and bool(pose_meta.get("is_steep_scalp", False)):
                return None
            sims = np.dot(self.embeddings, (embedding / q_norm).astype(np.float32))
            best_by_label: Dict[str, float] = {}
            for idx, label in enumerate(self.labels):
                s = float(sims[idx])
                if s > best_by_label.get(label, -2.0):
                    best_by_label[label] = s
            ranked = sorted(best_by_label.items(), key=lambda kv: kv[1], reverse=True)
            if not ranked:
                return None
            best_label, best_score = ranked[0]
            margin = best_score - ranked[1][1] if len(ranked) > 1 else 1.0
            return best_label, best_score, margin

    def match(self, embedding: np.ndarray, pose_meta: Optional[Dict[str, Any]] = None) -> tuple[str, float]:
        """Alias for recognize method."""
        return self.recognize(embedding, pose_meta=pose_meta)

