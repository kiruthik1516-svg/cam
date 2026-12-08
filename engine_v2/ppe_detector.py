"""
Sentinel Vision OS - PPE (Personal Protective Equipment) detection.

Per item (helmet, vest, mask, gloves) the result is tri-state:
    True  - item seen
    False - item positively absent (model saw e.g. "NO-Hardhat", or the vest colour check found no hi-vis)
    None  - could not be determined (no capable method, crop too small, ...)

Compliance follows from the items the caller says are required:
    False if any required item is False, None if any is undetermined, True otherwise.
So "we could not tell" is never reported as a violation.

Methods:
  0. With pose keypoints (person-first): helmets are also checked on a head crop, items must sit on this
     person's own head / torso (not a neighbour's), and hidden body parts give "can't tell".
  1. A YOLO PPE model in models/ (PPE_MODEL_PATH; .onnx via onnxruntime, or .pt via ultralytics), confidence
     PPE_MODEL_CONF (default 0.50). Negative classes such as "NO-Hardhat" / "NO-Safety Vest" are understood.
  2. Hi-vis vest colour check (fluorescent orange share of the torso). By default only used when no model is
     loaded (PPE_VEST_COLOR_HEURISTIC overrides): next to the model it mostly mistook orange clothing for vests.
     It only ever says "vest present": on our footage, "no hi-vis colour -> no vest" was wrong for 2 of 3 vest
     wearers, and yellow-green matched ordinary clothing. PPE_VEST_COLOR_NEGATIVES / PPE_VEST_COLOR_LIME re-enable those.
  3. Helmet colour check on the head region. Off by default (PPE_HELMET_COLOR_HEURISTIC): white walls and
     light skin read as a white hard hat, while real hard hats cover too little of the region.
"""

from dataclasses import dataclass, field
import logging
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = REPO_ROOT / "models"
PPE_ITEMS = ("helmet", "vest", "mask", "gloves")

# Label aliases accepted in rules / model class names -> canonical item
_ITEM_KEYWORDS = {
    "helmet": ("helmet", "hardhat", "hard_hat", "hard-hat", "safety_hat"),
    "vest": ("vest", "hi_vis", "hivis", "high_vis", "reflective"),
    "mask": ("mask", "respirator"),
    "gloves": ("glove",),
}
_NEGATIVE_PREFIXES = ("no_", "no-", "no ", "without_", "missing_", "not_")


def _env_flag(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or not v.strip():
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def canonical_item(label: str) -> Optional[str]:
    """Map a rule label or model class name to helmet/vest/mask/gloves (None if not PPE)."""
    name = (label or "").strip().lower().replace("-", "_").replace(" ", "_")
    for item, keys in _ITEM_KEYWORDS.items():
        if any(k.replace("-", "_") in name for k in keys):
            return item
    return None


def classify_model_label(cls_name: str) -> Tuple[Optional[str], bool]:
    """(item, present) for a model class name. "NO-Hardhat" -> ("helmet", False); "Hardhat" -> ("helmet", True).

    The previous substring check treated "no_hardhat" as a helmet, i.e. every violation as compliance.
    """
    raw = (cls_name or "").strip().lower()
    item = canonical_item(raw)
    if item is None:
        return None, False
    norm = raw.replace("-", "_").replace(" ", "_")
    negative = norm.startswith(tuple(p.replace("-", "_").replace(" ", "_") for p in _NEGATIVE_PREFIXES)) or (
        norm.startswith("no") and canonical_item(norm[2:]) == item
    )
    return item, not negative


@dataclass
class PPESafetyStatus:
    wearing_helmet: Optional[bool] = None
    wearing_vest: Optional[bool] = None
    wearing_mask: Optional[bool] = None
    wearing_gloves: Optional[bool] = None
    compliant: Optional[bool] = None
    required_equipment: List[str] = field(default_factory=list)
    equipment_detected: List[str] = field(default_factory=list)
    missing_equipment: List[str] = field(default_factory=list)
    undetermined_equipment: List[str] = field(default_factory=list)
    confidence_scores: Dict[str, float] = field(default_factory=dict)
    details: Dict[str, Any] = field(default_factory=dict)

    def item(self, name: str) -> Optional[bool]:
        return getattr(self, f"wearing_{name}", None)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "wearing_helmet": self.wearing_helmet,
            "wearing_vest": self.wearing_vest,
            "wearing_mask": self.wearing_mask,
            "wearing_gloves": self.wearing_gloves,
            "compliant": self.compliant,
            "required_equipment": list(self.required_equipment),
            "equipment_detected": list(self.equipment_detected),
            "missing_equipment": list(self.missing_equipment),
            "undetermined_equipment": list(self.undetermined_equipment),
            "confidence_scores": dict(self.confidence_scores),
            "details": dict(self.details),
        }


def compliance_for(items: Dict[str, Optional[bool]], required: List[str]) -> Tuple[Optional[bool], List[str], List[str]]:
    """(compliant, missing, undetermined) for tri-state item results against the required list."""
    missing = sorted(r for r in required if items.get(r) is False)
    undetermined = sorted(r for r in required if items.get(r) is None)
    if missing:
        return False, missing, undetermined
    if undetermined:
        return None, missing, undetermined
    return True, missing, undetermined


class PPEDetector:
    """PPE detector for one person box (see module docstring for methods and tri-state semantics)."""

    def __init__(
        self,
        model_path: Optional[str] = None,
        conf_threshold: Optional[float] = None,
        device: Optional[str] = None,
        helmet_color_heuristic: Optional[bool] = None,
        vest_color_heuristic: Optional[bool] = None,
    ):
        self.conf_threshold = float(conf_threshold if conf_threshold is not None
                                    else os.environ.get("PPE_MODEL_CONF", "0.50"))
        # 0.50 (was 0.40): on our footage a worker's dark hair was read as "Hardhat" at 0.41.
        self.vest_color_negatives = _env_flag("PPE_VEST_COLOR_NEGATIVES", False)
        self.vest_color_lime = _env_flag("PPE_VEST_COLOR_LIME", False)
        self.helmet_color_heuristic = (helmet_color_heuristic if helmet_color_heuristic is not None
                                       else _env_flag("PPE_HELMET_COLOR_HEURISTIC", False))
        self._vest_color_choice = vest_color_heuristic          # resolved after the model is loaded (below)
        self.model = None
        self.model_loaded = False
        self.model_items: set = set()  # items the loaded model can recognise
        self.model_negative_items: set = set()  # items with an explicit "NO-<item>" class
        self.rfdetr = None             # whole-frame RF-DETR backend (engine_v2/ppe_rfdetr.py), when selected

        self.model_path: Optional[Path] = None
        chosen = None if _env_flag("PPE_MODEL_DISABLED", False) else self._find_weights(
            model_path or os.environ.get("PPE_MODEL_PATH"))
        if chosen:
            try:
                from .ppe_rfdetr import is_rfdetr_model, load_rfdetr
                if is_rfdetr_model(chosen):
                    self.rfdetr = load_rfdetr(chosen, threads=int(os.environ.get("PPE_MODEL_THREADS", "2")))
                    self.model = self.rfdetr
                    self.model_loaded = True
                    self.model_path = chosen
                    # It reports both items explicitly ("off"), like a model with NO-<item> classes
                    self.model_items = {"helmet", "vest"}
                    self.model_negative_items = {"helmet", "vest"}
                    logger.info("[PPEDetector] Loaded RF-DETR PPE model %s (helmet rule: %s)", chosen, self.rfdetr.helmet_rule)
                elif chosen.suffix.lower() == ".onnx":
                    # Preferred: plain-data ONNX on CUDA/OpenVINO/CPU runtime (no PyTorch, no unpickling)
                    from .yolo_onnx import YoloOnnxDetector
                    self.model = YoloOnnxDetector(chosen, intra_op_threads=int(os.environ.get("PPE_MODEL_THREADS", "2")))
                else:
                    raise RuntimeError(
                        f"Unsupported non-ONNX weights '{chosen.name}'. Export the model to .onnx for safe commercial execution."
                    )
                if self.rfdetr is None:
                    self.model_loaded = True
                    self.model_path = chosen
                    names = getattr(self.model, "names", {}) or {}
                    self.model_items = {i for i in (canonical_item(n) for n in names.values()) if i}
                    self.model_negative_items = {
                        item for item, present in (classify_model_label(n) for n in names.values())
                        if item and not present
                    }
                    logger.info("[PPEDetector] Loaded PPE model %s (items: %s)", chosen, sorted(self.model_items))
            except Exception as e:
                logger.warning("[PPEDetector] Could not initialise PPE model %s: %s", chosen, e)

        # Vest colour check: by default only a fallback for when no PPE model is loaded. On the labelled PPE
        # dataset (2026-11-19, 954 people) it produced 14 of 17 wrong "vest yes" answers (orange / yellow
        # clothing) for 20 correct ones, while the model alone was wrong 3 times in 215.
        if self._vest_color_choice is not None:
            self.vest_color_heuristic = bool(self._vest_color_choice)
        else:
            self.vest_color_heuristic = _env_flag("PPE_VEST_COLOR_HEURISTIC", not self.model_loaded)

    @staticmethod
    def _find_weights(model_path: Optional[str]) -> Optional[Path]:
        """Weights are loaded only from the models/ folder or the repo root (.pt files are pickles: loading
        an arbitrary path would run arbitrary code)."""
        allowed_dirs = [MODELS_DIR.resolve(), REPO_ROOT.resolve()]
        candidates: List[Path] = []
        if model_path:
            p = Path(model_path)
            candidates.append(p if p.is_absolute() else MODELS_DIR / p)
            candidates.append(REPO_ROOT / p.name)
        # RF-DETR (Apache-2.0) is the only auto-discovered built-in PPE model; avoid auto-loading AGPL checkpoints.
        candidates += [MODELS_DIR / "ppe_rfdetr_small_v1.onnx"]
        for c in candidates:
            try:
                rc = c.resolve()
            except OSError:
                continue
            if rc.suffix.lower() in (".pt", ".onnx", ".engine") and rc.is_file() and rc.parent in allowed_dirs:
                return rc
        return None

    def _model_detections(self, crop: np.ndarray) -> List[Tuple[str, float, Tuple[float, float, float, float]]]:
        """(class name, confidence, xyxy in crop pixels) from whichever model backend is loaded."""
        if self.rfdetr is not None:
            raise NotImplementedError("the RF-DETR backend works on whole frames (see evaluate_person_ppe)")
        if self.model is None:
            return []
        from .yolo_onnx import YoloOnnxDetector
        if isinstance(self.model, YoloOnnxDetector):
            return [(d.name, d.conf, d.xyxy) for d in self.model.predict(crop, conf=self.conf_threshold)]
        # Duck-typed callable stub supported for in-memory test doubles.
        out = []
        results = self.model(crop, conf=self.conf_threshold)[0]
        for box in results.boxes:
            xyxy = box.xyxy[0].cpu().numpy()
            out.append((self.model.names.get(int(box.cls[0]), ""), float(box.conf[0]),
                        (float(xyxy[0]), float(xyxy[1]), float(xyxy[2]), float(xyxy[3]))))
        return out

    def _helmet_vote_on_head(self, frame: np.ndarray, head: Tuple[int, int, int, int],
                             head_cx: Optional[float] = None) -> Optional[Tuple[bool, float]]:
        """Most confident helmet answer (present, conf) on a head crop, or None. The model's letterbox
        upscales small heads. A helmet whose centre is far to the side of this person's head (head_cx, frame
        pixels) belongs to a neighbour and is ignored."""
        x1, y1, x2, y2 = head
        if x2 - x1 < 8 or y2 - y1 < 8:
            return None
        best = None
        tol = 0.3 * max(x2 - x1, (y2 - y1) / 1.1)
        for label, score, (bx1, _, bx2, _) in self._model_detections(frame[y1:y2, x1:x2]):
            item, present = classify_model_label(label)
            if head_cx is not None and abs(x1 + (bx1 + bx2) / 2 - head_cx) > tol:
                continue
            if item == "helmet" and (best is None or score > best[1]):
                best = (present, score)
        return best

    def _evaluate_rfdetr(self, frame, box, keypoints, required) -> PPESafetyStatus:
        """Whole-frame RF-DETR result for the person this box (and head keypoints, if given) refers to."""
        from .ppe_rfdetr import match_worker
        try:
            workers = self.rfdetr.analyse(frame)
        except Exception as e:
            logger.warning("[PPEDetector] RF-DETR inference failed: %s", e)
            return PPESafetyStatus(compliant=None, required_equipment=required, undetermined_equipment=list(required),
                                   details={"reason": "PPE model failed", "model_loaded": True, "backend": "rfdetr"})
        w = match_worker(workers, box, keypoints)
        items: Dict[str, Optional[bool]] = {i: None for i in PPE_ITEMS}
        conf: Dict[str, float] = {}
        details: Dict[str, Any] = {"backend": "rfdetr", "helmet_rule": self.rfdetr.helmet_rule, "model_loaded": True,
                                   "people_in_frame": len(workers), "matched": w is not None}
        if w is not None:
            items["helmet"], items["vest"] = w.helmet, w.vest
            if w.helmet is not None and w.p_helmet is not None:
                conf["helmet"] = round(w.p_helmet if w.helmet else 1 - w.p_helmet, 3)
            if w.vest is True and w.vest_score is not None:
                conf["vest"] = round(w.vest_score, 3)
            details.update({"person_box": [int(v) for v in w.box], "methods": {"helmet": "rfdetr", "vest": "rfdetr"},
                            "head_box": [int(v) for v in w.head_box] if w.head_box else None,
                            "visible": {"helmet": w.head_box is not None, "vest": w.vest is not None},
                            "notes": list(w.notes)})
        else:
            details["reason"] = "person not found by the PPE model"
            details["visible"] = {"helmet": False, "vest": False}
        compliant, missing, undetermined = compliance_for(items, required)
        return PPESafetyStatus(
            wearing_helmet=items["helmet"], wearing_vest=items["vest"], compliant=compliant, required_equipment=required,
            equipment_detected=sorted(i for i, v in items.items() if v is True), missing_equipment=missing,
            undetermined_equipment=undetermined, confidence_scores=conf, details=details)

    # ------------------------------------------------------------------ evaluation
    def evaluate_person_ppe(
        self,
        frame: np.ndarray,
        person_bbox: Tuple[int, int, int, int],  # (x1, y1, x2, y2)
        keypoints: Optional[np.ndarray] = None,   # (17, 3) COCO pose keypoints in frame pixels, optional
        required_equipment: Optional[List[str]] = None,
        allow_color: bool = True,                 # False for infrared / grayscale frames (no colour to judge)
        keypoint_conf: float = 0.35,
        face_box: Optional[Tuple[int, int, int, int]] = None,   # face-first callers: identifies the person
    ) -> PPESafetyStatus:
        """Single-frame PPE check for one person.

        With keypoints (person-first pipeline): helmets are also checked on a crop around the head, which the
        model sees much larger than in the whole-person box, and an item whose body part is not visible
        (no head keypoints -> helmet, no shoulders -> vest) is "can't tell" rather than a guess.
        """
        required = sorted({canonical_item(r) or r for r in (required_equipment or ["helmet", "vest"])})

        x1, y1, x2, y2 = [int(v) for v in person_bbox]
        fh, fw = frame.shape[:2]
        x1, y1 = max(0, x1), max(0, y1)
        x2, y2 = min(fw, x2), min(fh, y2)
        if x2 - x1 < 24 or y2 - y1 < 48:
            # Too small to judge: undetermined, never a violation.
            return PPESafetyStatus(
                compliant=None,
                required_equipment=required,
                undetermined_equipment=list(required),
                details={"reason": "person box too small for PPE evaluation", "box": [x1, y1, x2, y2]},
            )

        if self.rfdetr is not None:
            if keypoints is None and face_box is not None:
                # the face centre as a "nose" keypoint: the detected person whose head contains it is this person
                fx1, fy1, fx2, fy2 = [float(v) for v in face_box[:4]]
                keypoints = np.zeros((17, 3), np.float32)
                keypoints[0] = ((fx1 + fx2) / 2, (fy1 + fy2) / 2, 1.0)
            return self._evaluate_rfdetr(frame, (x1, y1, x2, y2), keypoints, required)

        crop = frame[y1:y2, x1:x2]
        ch, cw = crop.shape[:2]
        items: Dict[str, Optional[bool]] = {i: None for i in PPE_ITEMS}
        conf: Dict[str, float] = {}
        method: Dict[str, str] = {}
        method_detail: Dict[str, Any] = {}

        head_box_px = torso_box_px = None
        visibility: Optional[Dict[str, bool]] = None
        if keypoints is not None:
            from .keypoint_crops import head_box as _head_box, head_visible, torso_box as _torso_box, torso_visible
            visibility = {"helmet": head_visible(keypoints, keypoint_conf), "vest": torso_visible(keypoints, keypoint_conf)}
            if visibility["helmet"]:
                head_box_px = _head_box(keypoints, (x1, y1, x2, y2), frame.shape, keypoint_conf)
                method_detail["head_box"] = list(head_box_px) if head_box_px else None
            if visibility["vest"]:
                torso_box_px = _torso_box(keypoints, (x1, y1, x2, y2), frame.shape, keypoint_conf)
        head_cx = head_tol = None
        if head_box_px is not None:
            from .keypoint_crops import HEAD_KPTS, visible as _visible
            head_cx = float(np.mean([p[0] for p in _visible(keypoints, HEAD_KPTS, keypoint_conf)]))
            head_tol = 0.3 * max(head_box_px[2] - head_box_px[0], (head_box_px[3] - head_box_px[1]) / 1.1)

        def _centre_in(det_box, region) -> bool:
            """Detection (crop coords) centre inside a frame-coords region: the item belongs to THIS person.
            On the labelled PPE dataset, a neighbour's helmet or vest inside an overlapping person box caused
            about a third of all wrong 'wearing' answers in crowded scenes."""
            if region is None:
                return False
            cx, cy = x1 + (det_box[0] + det_box[2]) / 2, y1 + (det_box[1] + det_box[3]) / 2
            if region is head_box_px and head_cx is not None and abs(cx - head_cx) > head_tol:
                return False                     # the head crop is wide for context; ownership is tighter
            return region[0] <= cx <= region[2] and region[1] <= cy <= region[3]

        # 1. Model (positive and negative classes; the more confident answer wins per item)
        if self.model_loaded and self.model is not None:
            votes: Dict[str, Tuple[bool, float]] = {}
            inference_ok = False
            try:
                detections = self._model_detections(crop)
                inference_ok = True
                for label, score, dbox in detections:
                    _, by1, _, by2 = dbox
                    item, present = classify_model_label(label)
                    if item is None:
                        continue
                    if visibility is not None and item in visibility:
                        # Keypoints: the item must sit on this person's own head / torso
                        region = head_box_px if item == "helmet" else torso_box_px
                        if not _centre_in(dbox, region):
                            continue
                    # Spatial sanity: helmets in the top 40% of the person, vests overlapping the torso
                    elif item == "helmet" and present and by1 > ch * 0.40:
                        continue
                    elif item == "vest" and present and not (by1 < ch * 0.75 and by2 > ch * 0.20):
                        continue
                    if item not in votes or score > votes[item][1]:
                        votes[item] = (present, score)
            except Exception as e:
                logger.warning("[PPEDetector] model inference failed: %s", e)
            # Helmet on the head crop (keypoints only), unless the whole-person box already showed one
            if (inference_ok and head_box_px is not None and "helmet" in self.model_items
                    and not (votes.get("helmet", (False, 0.0))[0])):
                try:
                    hv = self._helmet_vote_on_head(frame, head_box_px, head_cx)
                    method_detail["helmet_crop"] = "head"
                    if hv is not None and ("helmet" not in votes or hv[1] > votes["helmet"][1]):
                        votes["helmet"] = hv
                except Exception as e:
                    logger.warning("[PPEDetector] head-crop inference failed: %s", e)
            if inference_ok:
                for item in self.model_items:
                    if item in votes:
                        items[item], conf[item] = votes[item]
                    elif item not in self.model_negative_items:
                        # Model has no "NO-<item>" class: not finding the item is the only way it says "missing".
                        items[item] = False
                    # else: the model has explicit NO-<item> classes and reported neither -> not visible (None)
                    method[item] = "model"

        # 2. Hi-vis vest colour check (only where the model did not decide).
        # Positive-only and fluorescent-orange-only by default. Measured on our footage (2026-11-18): the old
        # "no hi-vis colour -> no vest" rule marked 2 of 3 orange-vest workers as violations, and lime/yellow-green
        # matched ordinary clothing (a yellow-green dupatta read as a vest).
        hivis_ratio = None
        torso_hidden = visibility is not None and not visibility["vest"]
        if items["vest"] is None and self.vest_color_heuristic and allow_color and not torso_hidden:
            if torso_box_px is not None:
                # this person's own torso from keypoints, inner part (excludes neighbours and background)
                tx1, ty1, tx2, ty2 = torso_box_px
                mx, my = (tx2 - tx1) * 0.15, (ty2 - ty1) * 0.10
                torso = frame[int(ty1 + my):int(ty2 - my), int(tx1 + mx):int(tx2 - mx)]
            else:
                torso = crop[int(ch * 0.18):int(ch * 0.68), int(cw * 0.15):int(cw * 0.85)]
            if torso.size:
                hsv = cv2.cvtColor(torso, cv2.COLOR_BGR2HSV)
                hits = cv2.countNonZero(cv2.inRange(hsv, np.array([5, 110, 110], np.uint8), np.array([24, 255, 255], np.uint8)))
                if self.vest_color_lime:
                    hits += cv2.countNonZero(cv2.inRange(hsv, np.array([28, 70, 90], np.uint8), np.array([85, 255, 255], np.uint8)))
                hivis_ratio = float(hits) / max(1, torso.shape[0] * torso.shape[1])
                if hivis_ratio >= 0.14:
                    items["vest"] = True
                    conf["vest"] = min(0.9, round(0.5 + hivis_ratio, 2))
                    method["vest"] = "color"
                elif self.vest_color_negatives:
                    items["vest"] = False
                    conf["vest"] = round(min(0.9, 0.5 + (0.14 - hivis_ratio) * 2), 2)
                    method["vest"] = "color"
                # else: no hi-vis colour seen is NOT evidence of "no vest" (vest may be hidden or another colour)

        # 3. Helmet colour check (opt-in; see module docstring)
        dome_ratio = None
        if items["helmet"] is None and self.helmet_color_heuristic and allow_color:
            head = crop[0:int(ch * 0.28), int(cw * 0.20):int(cw * 0.80)]
            if head.size:
                hsv = cv2.cvtColor(head, cv2.COLOR_BGR2HSV)
                dome = (cv2.countNonZero(cv2.inRange(hsv, np.array([0, 0, 160], np.uint8), np.array([180, 50, 255], np.uint8)))
                        + cv2.countNonZero(cv2.inRange(hsv, np.array([20, 90, 120], np.uint8), np.array([40, 255, 255], np.uint8)))
                        + cv2.countNonZero(cv2.inRange(hsv, np.array([95, 90, 80], np.uint8), np.array([130, 255, 255], np.uint8))))
                dome_ratio = float(dome) / max(1, head.shape[0] * head.shape[1])
                if dome_ratio >= 0.20:
                    items["helmet"] = True
                    conf["helmet"] = min(0.8, round(0.5 + dome_ratio, 2))
                    method["helmet"] = "color"
                # A low ratio is NOT treated as "no helmet": the check is too weak for negatives.

        # Keypoint gating: an item whose body part is not visible cannot be judged in this frame.
        if visibility is not None:
            for item, seen in visibility.items():
                if not seen:
                    items[item] = None
                    conf.pop(item, None)
                    method[item] = "not_visible"

        compliant, missing, undetermined = compliance_for(items, required)
        return PPESafetyStatus(
            wearing_helmet=items["helmet"],
            wearing_vest=items["vest"],
            wearing_mask=items["mask"],
            wearing_gloves=items["gloves"],
            compliant=compliant,
            required_equipment=required,
            equipment_detected=sorted(i for i, v in items.items() if v is True),
            missing_equipment=missing,
            undetermined_equipment=undetermined,
            confidence_scores={k: round(v, 3) for k, v in conf.items()},
            details={
                "methods": method,
                **({"crops": method_detail} if method_detail else {}),
                **({"visible": visibility} if visibility is not None else {}),
                "color_checks": allow_color,
                "model_loaded": self.model_loaded,
                "high_vis_ratio": round(hivis_ratio, 3) if hivis_ratio is not None else None,
                "dome_ratio": round(dome_ratio, 3) if dome_ratio is not None else None,
            },
        )


def body_box_from_face(face_bbox, frame_shape) -> Tuple[int, int, int, int]:
    """Approximate person box from a face box (the same expansion for live and archive pipelines)."""
    l, t, r, b = [int(v) for v in face_bbox[:4]]
    fh_raw, fw_raw = frame_shape[:2]
    fb_w, fb_h = max(10, r - l), max(10, b - t)
    return (
        max(0, int((l + r) / 2 - fb_w * 1.6)),
        max(0, t - int(fb_h * 0.45)),
        min(fw_raw, int((l + r) / 2 + fb_w * 1.6)),
        min(fh_raw, t + int(fb_h * 5.2)),
    )


# Global singleton instance for high-throughput frame reuse
_global_ppe_detector: Optional[PPEDetector] = None


def get_ppe_detector() -> PPEDetector:
    global _global_ppe_detector
    if _global_ppe_detector is None:
        _global_ppe_detector = PPEDetector()
    return _global_ppe_detector
