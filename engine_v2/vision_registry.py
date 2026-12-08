"""
Sentinel Vision OS - Configurable Multi-Model Vision Registry & Pipeline.
Enables plug-and-play object detection layers (PPE, Fire/Smoke, Vehicles, Distraction, Pest)
without modifying code or database schemas.
"""

from __future__ import annotations
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
import numpy as np

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = REPO_ROOT / "backend" / "data"
DETECTORS_FILE = CONFIG_DIR / "vision_detectors.json"
MODELS_DIR = REPO_ROOT / "models"
MODEL_SUFFIXES = {".pt", ".onnx", ".engine"}


def is_safe_model_path(model_path: str) -> bool:
    """A model reference must be a plain relative name/path with a model extension (no '..', no absolute path)."""
    p = Path(model_path or "")
    return bool(model_path) and not p.is_absolute() and ".." not in p.parts and p.suffix.lower() in MODEL_SUFFIXES


def resolve_model_path(model_path: str) -> Optional[Path]:
    """Existing weights file for a model reference, looked up ONLY in models/ and the repo root.

    Loading a .pt file unpickles it, i.e. runs code; arbitrary paths must never be loaded.
    """
    if not is_safe_model_path(model_path):
        return None
    allowed = {MODELS_DIR.resolve(), REPO_ROOT.resolve()}
    p = Path(model_path)
    for cand in (MODELS_DIR / p, MODELS_DIR / p.name, REPO_ROOT / p.name):
        try:
            rc = cand.resolve()
        except OSError:
            continue
        if rc.is_file() and rc.parent in allowed and rc.suffix.lower() in MODEL_SUFFIXES:
            return rc
    return None


@dataclass
class DetectedObject:
    detector_id: str
    category: str
    label: str
    confidence: float
    bbox: List[int]  # [x1, y1, x2, y2]
    parent_person_id: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "detector_id": self.detector_id,
            "category": self.category,
            "label": self.label,
            "confidence": round(self.confidence, 3),
            "bbox": self.bbox,
            "parent_person_id": self.parent_person_id,
            "metadata": self.metadata,
        }


@dataclass
class DetectorConfig:
    id: str
    name: str
    description: str
    category: str
    target: str  # "person_crop", "full_frame", "polygon_zone"
    model_path: str
    labels: List[str]
    confidence_threshold: float = 0.45
    frame_stride: int = 1
    enabled: bool = True          # master switch
    is_builtin: bool = False
    enabled_live: bool = True     # run on live camera streams
    enabled_archive: bool = True  # run during archive (CCTV footage) ingestion

    def enabled_for(self, source: str) -> bool:
        """Whether this layer runs for 'live' or 'archive' processing (master switch AND per-source switch)."""
        if not self.enabled:
            return False
        if source == "archive":
            return bool(self.enabled_archive)
        return bool(self.enabled_live)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled_live": self.enabled_live,
            "enabled_archive": self.enabled_archive,
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "target": self.target,
            "model_path": self.model_path,
            "labels": self.labels,
            "confidence_threshold": self.confidence_threshold,
            "frame_stride": self.frame_stride,
            "enabled": self.enabled,
            "is_builtin": self.is_builtin,
        }


def _label_matches(pred_label: str, configured_labels: Sequence[str]) -> bool:
    """Case-insensitive label match across underscore/space variants and phone aliases."""
    norm_pred = (pred_label or "").strip().lower().replace("_", " ")
    if not norm_pred or not configured_labels:
        return False
    for raw in configured_labels:
        norm_cfg = (raw or "").strip().lower().replace("_", " ")
        if norm_cfg and (norm_cfg in norm_pred or norm_pred in norm_cfg):
            return True
        if norm_cfg in ("phone", "smartphone", "mobile", "cell phone") and "phone" in norm_pred:
            return True
    return False


def _phone_near_active_pose(
    det_bbox: Sequence[float],
    person_bbox: Sequence[float],
    keypoints: Any = None,
) -> bool:
    """Filter stationary table phones/objects when 17-kpt pose keypoints are active on a person box.

    Accepts phone detections near head/ears/elbows/wrists or inside the upper torso/hand region;
    when keypoints are absent or all zero (e.g. non-pose frames or stubs), returns True.
    """
    if len(det_bbox) < 4 or len(person_bbox) < 4:
        return False
    px1, py1, px2, py2 = [float(v) for v in person_bbox[:4]]
    pw = max(1.0, px2 - px1)
    ph = max(1.0, py2 - py1)
    cx = (float(det_bbox[0]) + float(det_bbox[2])) * 0.5
    cy = (float(det_bbox[1]) + float(det_bbox[3])) * 0.5

    if keypoints is None:
        return True
    kpts = np.asarray(keypoints, dtype=np.float32)
    if kpts.ndim != 2 or kpts.shape[0] < 11 or kpts.shape[1] < 3:
        return True

    # Upper-body COCO indices: nose(0), eyes(1,2), ears(3,4), elbows(7,8), wrists(9,10)
    upper_indices = (0, 1, 2, 3, 4, 7, 8, 9, 10)
    active_pts = [(float(kpts[i, 0]), float(kpts[i, 1])) for i in upper_indices if float(kpts[i, 2]) >= 0.25]
    if not active_pts:
        return True

    reach_r = max(55.0, 0.38 * ph, 0.90 * pw)
    for kx, ky in active_pts:
        if ((cx - kx) ** 2 + (cy - ky) ** 2) <= (reach_r ** 2):
            return True
    # Allow chest/face level zone fallback for held phones partially occluding wrists
    return cy <= (py1 + 0.65 * ph)


class VisionModelRegistry:
    """
    Central Model Orchestrator managing multiple concurrent object detection layers.
    Caches models in memory, handles dynamic registration, hot-reloading,
    and dispatches inference according to target crop/frame specs.
    """

    def __init__(self, config_file: Path = DETECTORS_FILE):
        self.config_file = config_file
        self.detectors: Dict[str, DetectorConfig] = {}
        self._loaded_models: Dict[str, Any] = {}
        self._frame_counter: int = 0
        self.load_config()

    def load_config(self) -> None:
        """Loads or reloads detector definitions from JSON configuration."""
        if not self.config_file.exists():
            logger.warning(f"Detectors configuration file not found at {self.config_file}")
            return

        try:
            with open(self.config_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.detectors.clear()
            known = set(DetectorConfig.__dataclass_fields__)
            for item in data:
                cfg = DetectorConfig(**{k: v for k, v in item.items() if k in known})
                self.detectors[cfg.id] = cfg
            logger.info(f"[VisionModelRegistry] Loaded {len(self.detectors)} vision detector specifications.")
        except Exception as e:
            logger.error(f"[VisionModelRegistry] Error loading configuration: {e}")

    def save_config(self) -> None:
        """Flushes in-memory detector specifications to disk."""
        try:
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            data = [d.to_dict() for d in self.detectors.values()]
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
            logger.info("[VisionModelRegistry] Configuration successfully saved to disk.")
        except Exception as e:
            logger.error(f"[VisionModelRegistry] Failed to save configuration: {e}")

    def get_or_load_model(self, detector: DetectorConfig) -> Optional[Any]:
        """Lazy-loads and caches commercial ONNX detectors (CUDA / OpenVINO / CPU)."""
        if detector.id in self._loaded_models:
            return self._loaded_models[detector.id]

        model_path = resolve_model_path(detector.model_path)
        if model_path is None:
            logger.debug(f"[VisionModelRegistry] Model weights not found for '{detector.id}' ({detector.model_path})")
            return None

        try:
            if model_path.suffix.lower() != ".onnx":
                logger.warning(
                    f"[VisionModelRegistry] Refusing unsafe/non-ONNX weights for '{detector.id}': {model_path.name}"
                )
                return None
            from .yolo_onnx import YoloOnnxDetector, get_shared_yolox_detector
            if model_path.name.lower() == "yolox_s.onnx":
                shared = get_shared_yolox_detector()
                if shared is not None:
                    self._loaded_models[detector.id] = shared
                    logger.info(f"[VisionModelRegistry] Reusing shared YOLOX detector for '{detector.id}'")
                    return shared
            model = YoloOnnxDetector(model_path, intra_op_threads=int(os.environ.get("VISION_MODEL_THREADS", "2")))
            self._loaded_models[detector.id] = model
            logger.info(f"[VisionModelRegistry] Initialized ONNX model for '{detector.id}' from {model_path.name}")
            return model
        except Exception as e:
            logger.warning(f"[VisionModelRegistry] Failed to load model for '{detector.id}': {e}")
            return None

    def run_inference(
        self,
        frame: np.ndarray,
        person_crops: Optional[List[Dict[str, Any]]] = None,
        source: str = "live",
        polygon_zones: Optional[Sequence[Tuple[str, Sequence[Tuple[float, float]]]]] = None,
        exclude_detectors: Optional[Sequence[str]] = None,
    ) -> List[DetectedObject]:
        """
        Unified multi-detector inference execution for a single frame.
        Dispatches full_frame, person_crop, and polygon_zone detectors dynamically.
        `source` ("live" / "archive") selects which per-source switch applies.
        """
        self._frame_counter += 1
        all_detections: List[DetectedObject] = []

        if frame is None or frame.size == 0:
            return all_detections

        fh, fw = frame.shape[:2]
        excluded = set(exclude_detectors or ())

        for detector in self.detectors.values():
            if detector.id in excluded:
                continue
            if not detector.enabled_for(source):
                continue

            # Respect frame stride / subsampling rate to preserve FPS
            if self._frame_counter % max(1, detector.frame_stride) != 0:
                continue

            # -----------------------------------------------------------------
            # Target A: Full Frame Detectors (e.g., Fire/Smoke Plumes, Vehicles)
            # -----------------------------------------------------------------
            if detector.target == "full_frame":
                model = self.get_or_load_model(detector)
                if model is not None:
                    try:
                        preds = model.predict(frame, conf=detector.confidence_threshold)
                        for d in preds:
                            name = (d.name or "").lower()
                            if _label_matches(name, detector.labels):
                                bx1, by1, bx2, by2 = [int(round(v)) for v in d.xyxy]
                                all_detections.append(DetectedObject(
                                    detector_id=detector.id,
                                    category=detector.category,
                                    label=name,
                                    confidence=float(d.conf),
                                    bbox=[bx1, by1, bx2, by2],
                                ))
                    except Exception as e:
                        logger.debug(f"[VisionModelRegistry] Inference error on '{detector.id}': {e}")

            # -----------------------------------------------------------------
            # Target B: Person-Crop Detectors (e.g., PPE Gear, Mobile Phones)
            # -----------------------------------------------------------------
            elif detector.target == "person_crop" and person_crops:
                # Special optimization: if PPE detector, delegate to PPEDetector
                if detector.id == "ppe_safety":
                    try:
                        from engine_v2.ppe_detector import get_ppe_detector
                        ppe_det = get_ppe_detector()
                        for p in person_crops:
                            bbox = p.get("bbox")
                            person_id = p.get("person_id")
                            if bbox and len(bbox) == 4:
                                res = ppe_det.evaluate_person_ppe(frame, bbox)
                                for eq in res.equipment_detected:
                                    all_detections.append(DetectedObject(
                                        detector_id=detector.id,
                                        category=detector.category,
                                        label=eq,
                                        confidence=res.confidence_scores.get(eq, 0.85),
                                        bbox=list(bbox),
                                        parent_person_id=person_id,
                                        metadata=res.details,
                                    ))
                    except Exception as e:
                        logger.debug(f"[VisionModelRegistry] PPE detector error: {e}")
                else:
                    model = self.get_or_load_model(detector)
                    if model is not None:
                        is_phone_layer = detector.id == "mobile_distraction"
                        cached_preds = None
                        if len(person_crops) >= 2 and callable(getattr(model, "predict_cached", None)):
                            try:
                                cached_preds = model.predict_cached(frame, conf=detector.confidence_threshold)
                            except Exception:
                                cached_preds = None

                        for p in person_crops:
                            bbox = p.get("bbox")
                            person_id = p.get("person_id")
                            kpts = p.get("keypoints")
                            if not bbox or len(bbox) != 4:
                                continue
                            x1, y1, x2, y2 = [int(v) for v in bbox]
                            x1, y1 = max(0, x1), max(0, y1)
                            x2, y2 = min(fw, x2), min(fh, y2)
                            pw = x2 - x1
                            if pw <= 0 or y2 <= y1:
                                continue

                            # Use cached full-frame predictions when people are >=140px wide to avoid N crop passes.
                            if cached_preds is not None and pw >= 140:
                                for d in cached_preds:
                                    name = (d.name or "").lower()
                                    if not _label_matches(name, detector.labels):
                                        continue
                                    bx1, by1, bx2, by2 = d.xyxy
                                    dcx, dcy = (bx1 + bx2) * 0.5, (by1 + by2) * 0.5
                                    if not (x1 <= dcx <= x2 and y1 <= dcy <= y2):
                                        continue
                                    abs_box = [int(round(bx1)), int(round(by1)), int(round(bx2)), int(round(by2))]
                                    if is_phone_layer and not _phone_near_active_pose(abs_box, [x1, y1, x2, y2], kpts):
                                        continue
                                    all_detections.append(DetectedObject(
                                        detector_id=detector.id,
                                        category=detector.category,
                                        label=name,
                                        confidence=float(d.conf),
                                        bbox=abs_box,
                                        parent_person_id=person_id,
                                    ))
                                continue

                            crop = frame[y1:y2, x1:x2]
                            if crop.size == 0:
                                continue

                            try:
                                preds = model.predict(crop, conf=detector.confidence_threshold)
                                for d in preds:
                                    name = (d.name or "").lower()
                                    if _label_matches(name, detector.labels):
                                        bx1, by1, bx2, by2 = d.xyxy
                                        abs_box = [int(bx1 + x1), int(by1 + y1), int(bx2 + x1), int(by2 + y1)]
                                        if is_phone_layer and not _phone_near_active_pose(abs_box, [x1, y1, x2, y2], kpts):
                                            continue
                                        all_detections.append(DetectedObject(
                                            detector_id=detector.id,
                                            category=detector.category,
                                            label=name,
                                            confidence=float(d.conf),
                                            bbox=abs_box,
                                            parent_person_id=person_id,
                                        ))
                            except Exception as e:
                                logger.debug(f"[VisionModelRegistry] Crop inference error: {e}")

            # -----------------------------------------------------------------
            # Target C: Polygon-Zone ROI Zoom Detectors (e.g., Sanitary/Pest)
            # -----------------------------------------------------------------
            elif detector.target == "polygon_zone" and polygon_zones:
                model = self.get_or_load_model(detector)
                if model is not None:
                    from .pest_hazard_engine import NativeZoneCropper
                    for zone_id, poly_uv in polygon_zones:
                        try:
                            patch, (rx1, ry1, rx2, ry2) = NativeZoneCropper.crop_native_polygon_patch(
                                frame, list(poly_uv), margin_pct=0.05
                            )
                            if patch is None or patch.size == 0:
                                continue
                            preds = model.predict(patch, conf=detector.confidence_threshold)
                            for d in preds:
                                name = (d.name or "").lower()
                                if _label_matches(name, detector.labels):
                                    bx1, by1, bx2, by2 = d.xyxy
                                    all_detections.append(DetectedObject(
                                        detector_id=detector.id,
                                        category=detector.category,
                                        label=name,
                                        confidence=float(d.conf),
                                        bbox=[
                                            int(round(bx1 + rx1)),
                                            int(round(by1 + ry1)),
                                            int(round(bx2 + rx1)),
                                            int(round(by2 + ry1)),
                                        ],
                                        metadata={"zone_id": zone_id, "zone_crop_box": [rx1, ry1, rx2, ry2]},
                                    ))
                        except Exception as e:
                            logger.debug(
                                f"[VisionModelRegistry] Polygon zone inference error ({detector.id}/{zone_id}): {e}"
                            )

        return all_detections

    def register_detector(self, spec: Dict[str, Any]) -> Tuple[bool, str]:
        """Registers a new detection layer into the platform."""
        try:
            cfg = DetectorConfig(**spec)
            self.detectors[cfg.id] = cfg
            self.save_config()
            return True, f"Detector '{cfg.name}' registered successfully."
        except Exception as e:
            return False, f"Failed to register detector: {str(e)}"

    def update_detector(self, detector_id: str, updates: Dict[str, Any]) -> Tuple[bool, str]:
        """Updates parameters (enabled, confidence, stride) of an existing detector."""
        if detector_id not in self.detectors:
            return False, f"Detector '{detector_id}' not found."

        cur = self.detectors[detector_id]
        cur_dict = cur.to_dict()
        for k, v in updates.items():
            if k in cur_dict and k not in ["id", "is_builtin"]:
                cur_dict[k] = v

        self.detectors[detector_id] = DetectorConfig(**cur_dict)
        self.save_config()
        return True, f"Detector '{detector_id}' updated."

    def delete_detector(self, detector_id: str) -> Tuple[bool, str]:
        """Removes a user-defined detector."""
        if detector_id not in self.detectors:
            return False, f"Detector '{detector_id}' not found."
        if self.detectors[detector_id].is_builtin:
            return False, "Built-in core detectors cannot be deleted (they can be disabled)."

        del self.detectors[detector_id]
        if detector_id in self._loaded_models:
            del self._loaded_models[detector_id]
        self.save_config()
        return True, f"Detector '{detector_id}' removed."


# Global singleton registry
_global_vision_registry: Optional[VisionModelRegistry] = None


def get_vision_registry() -> VisionModelRegistry:
    global _global_vision_registry
    if _global_vision_registry is None:
        _global_vision_registry = VisionModelRegistry()
    return _global_vision_registry
