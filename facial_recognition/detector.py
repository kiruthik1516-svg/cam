from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, cast
import contextlib
import os
import logging

import cv2
import numpy as np

import threading

try:
    from engine_v2.inference_runtime import create_onnx_session, create_openvino_session
except Exception:
    create_onnx_session = None
    create_openvino_session = None

ARCFACE_REFERENCE_LANDMARKS_112 = np.array([
    [38.2946, 51.6963],  # left eye
    [73.5318, 51.5014],  # right eye
    [56.0252, 71.7366],  # nose tip
    [41.5493, 92.3655],  # left mouth corner
    [70.7299, 92.2041],  # right mouth corner
], dtype=np.float32)


def enhance_cctv_illumination(img: np.ndarray, clip_limit: float = 2.0) -> np.ndarray:
    """
    Universal CCTV Illumination & Shadow Normalizer.
    Mitigates ceiling spotlight shadows, window backlight, and underexposure
    by applying CLAHE on the luminance channel in LAB color space.
    """
    if img is None or img.size == 0:
        return img
    try:
        lab = cv2.cvtColor(img, cv2.COLOR_BGR2LAB)
        l, a, b = cv2.split(lab)
        clahe = cv2.createCLAHE(clipLimit=clip_limit, tileGridSize=(4, 4))
        cl = clahe.apply(l)
        enhanced_lab = cv2.merge((cl, a, b))
        return cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2BGR)
    except Exception:
        return img


def align_face_crop(
    frame: np.ndarray,
    bbox: List[int],
    kps: Optional[np.ndarray] = None,
    target_size: Tuple[int, int] = (112, 112),
    normalize_illumination: bool = True,
) -> Optional[np.ndarray]:
    """
    Perform 5-point landmark similarity transformation face alignment (ArcFace standard),
    or aspect-preserving squared crop if landmarks are unavailable.
    Applies universal CCTV illumination enhancement to normalize harsh overhead shadows.
    """
    aligned: Optional[np.ndarray] = None
    if kps is not None and len(kps) == 5:
        try:
            kps_arr = np.asarray(kps, dtype=np.float32)
            ref_pts = ARCFACE_REFERENCE_LANDMARKS_112
            if target_size != (112, 112):
                scale_x = target_size[0] / 112.0
                scale_y = target_size[1] / 112.0
                ref_pts = ref_pts * np.array([scale_x, scale_y], dtype=np.float32)
            M, _ = cv2.estimateAffinePartial2D(kps_arr, ref_pts)
            if M is not None:
                aligned = cv2.warpAffine(frame, M, target_size, borderValue=0.0)
        except Exception as e:
            logging.getLogger(__name__).debug("5-point landmark alignment failed: %s", e)

    if aligned is None:
        # Fallback: Aspect-ratio preserving square crop with 15% margin
        x0, y0, x1, y1 = [int(v) for v in bbox]
        w = x1 - x0
        h = y1 - y0
        if w <= 0 or h <= 0:
            return None

        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        side = max(w, h) * 1.15
        half = side / 2.0

        sq_x0 = int(round(cx - half))
        sq_y0 = int(round(cy - half))
        sq_x1 = int(round(cx + half))
        sq_y1 = int(round(cy + half))

        pad_top = max(0, -sq_y0)
        pad_left = max(0, -sq_x0)
        pad_bottom = max(0, sq_y1 - frame.shape[0])
        pad_right = max(0, sq_x1 - frame.shape[1])

        crop_y0 = max(0, sq_y0)
        crop_y1 = min(frame.shape[0], sq_y1)
        crop_x0 = max(0, sq_x0)
        crop_x1 = min(frame.shape[1], sq_x1)

        crop = frame[crop_y0:crop_y1, crop_x0:crop_x1]
        if crop.size == 0:
            return None

        if pad_top > 0 or pad_bottom > 0 or pad_left > 0 or pad_right > 0:
            crop = cv2.copyMakeBorder(crop, pad_top, pad_bottom, pad_left, pad_right, cv2.BORDER_CONSTANT, value=[0, 0, 0])

        aligned = cv2.resize(crop, target_size, interpolation=cv2.INTER_LINEAR)

    if aligned is not None and normalize_illumination:
        aligned = enhance_cctv_illumination(aligned)

    return aligned


def estimate_face_pose_and_quality(
    bbox: List[int],
    kps: Optional[np.ndarray] = None,
    det_score: float = 0.5,
) -> Dict[str, Any]:
    """
    Universal CCTV 5-Point Landmark Geometric Pose & Quality Estimator.
    Works across any camera angle, ceiling height, distance, or lens distortion:
    1. pitch_ratio: Vertical eye-to-mouth ratio relative to interocular distance.
       - Direct frontal: ~0.85
       - Normal head tilt: 0.50 - 1.20
       - Downward desk viewing: 0.30 - 0.50
       - Extreme top-of-head / blind scalp: < 0.28 or nose <= eye line.
    2. yaw_ratio: Horizontal landmark symmetry around nose tip (1.0 = direct frontal).
    3. roll_angle: In-plane tilt angle in degrees.
    4. forehead_ratio: Forehead proportion of bounding box (high in downward ceiling CCTV).
    5. is_steep_scalp: Flag indicating a blind scalp view lacking identifiable frontal facial geometry.
    6. pose_quality: Normalized 0.0 - 1.0 composite confidence for embedding & clustering.
    """
    x0, y0, x1, y1 = [int(v) for v in bbox]
    w = max(1, x1 - x0)
    h = max(1, y1 - y0)

    if kps is None or len(kps) != 5:
        res_factor = min(1.0, max(0.1, min(w, h) / 60.0))
        return {
            "pitch_ratio": 0.75,
            "yaw_ratio": 0.75,
            "roll_angle": 0.0,
            "forehead_ratio": 0.40,
            "is_steep_scalp": False,
            "pose_quality": round(float(det_score * res_factor * 0.6), 3),
        }

    kps_arr = np.asarray(kps, dtype=np.float32)
    left_eye = kps_arr[0]
    right_eye = kps_arr[1]
    nose = kps_arr[2]
    left_mouth = kps_arr[3]
    right_mouth = kps_arr[4]

    # Inter-ocular distance & roll angle
    eye_dx = float(right_eye[0] - left_eye[0])
    eye_dy = float(right_eye[1] - left_eye[1])
    eye_dist = max(1.0, float(np.sqrt(eye_dx * eye_dx + eye_dy * eye_dy)))
    roll_angle = float(np.degrees(np.arctan2(eye_dy, eye_dx)))

    # Pitch calculation (vertical eye-to-mouth distance)
    eye_y_avg = float(left_eye[1] + right_eye[1]) / 2.0
    mouth_y_avg = float(left_mouth[1] + right_mouth[1]) / 2.0
    vertical_span = mouth_y_avg - eye_y_avg
    pitch_ratio = float(vertical_span / eye_dist)

    # Forehead ratio in bounding box
    forehead_ratio = float(max(0.0, eye_y_avg - y0) / h)

    # Yaw symmetry around nose tip
    left_to_nose = abs(float(nose[0] - left_eye[0]))
    right_to_nose = abs(float(right_eye[0] - nose[0]))
    min_dist = min(left_to_nose, right_to_nose)
    max_dist = max(left_to_nose, right_to_nose)
    yaw_ratio = float(min_dist / (max_dist + 1e-4))

    # Detect blind overhead scalp / downward hair-dominated crops lacking frontal geometry
    is_steep_scalp = (
        (pitch_ratio < 0.34)
        or (forehead_ratio > 0.56 and pitch_ratio < 0.55)
        or (forehead_ratio > 0.65)
        or (float(nose[1]) <= eye_y_avg)
    )

    # Composite pose quality score [0.0 - 1.0]
    pitch_score = max(0.0, min(1.0, 1.0 - abs(pitch_ratio - 0.85) / 0.70))
    yaw_score = max(0.0, min(1.0, yaw_ratio))
    roll_score = max(0.0, min(1.0, 1.0 - abs(roll_angle) / 45.0))
    res_score = min(1.0, max(0.1, min(w, h) / 70.0))

    if is_steep_scalp:
        pose_quality = 0.15 * det_score
    else:
        pose_quality = (pitch_score * 0.40 + yaw_score * 0.30 + roll_score * 0.10 + res_score * 0.20) * det_score
        if forehead_ratio > 0.52:
            pose_quality *= 0.60
        if yaw_ratio < 0.35:
            pose_quality *= 0.70

    return {
        "pitch_ratio": round(pitch_ratio, 3),
        "yaw_ratio": round(yaw_ratio, 3),
        "roll_angle": round(roll_angle, 1),
        "forehead_ratio": round(forehead_ratio, 3),
        "is_steep_scalp": bool(is_steep_scalp),
        "pose_quality": round(float(pose_quality), 3),
    }


OMZ_REFERENCE_LANDMARKS_128 = np.array([
    [30.2946 / 96.0 * 128.0, 51.6963 / 112.0 * 128.0],
    [65.5318 / 96.0 * 128.0, 51.5014 / 112.0 * 128.0],
    [48.0252 / 96.0 * 128.0, 71.7366 / 112.0 * 128.0],
    [33.5493 / 96.0 * 128.0, 92.3655 / 112.0 * 128.0],
    [62.7299 / 96.0 * 128.0, 92.2041 / 112.0 * 128.0],
], dtype=np.float32)

_REPO_ROOT = Path(__file__).resolve().parent.parent
_FACE_MODELS_DIR = _REPO_ROOT / "models" / "face"
_CAND_OMZ_DIR = _REPO_ROOT / "models" / "candidates" / "omz_apache"
_CAND_AURA_DIR = _REPO_ROOT / "models" / "candidates" / "auraface_v1"

_OMZ_PACKS = {"omz_apache", "omz0204_reid0095", "omz0205_reid0095", "yunet_reid"}
_ONNX_PACKS = {"onnx_apache", "yunet_sface", "sface"}
_LEGACY_INSIGHTFACE_PACKS = {"buffalo_s", "buffalo_l"}


def _resolve_face_asset(filename: str) -> Optional[Path]:
    for folder in (_FACE_MODELS_DIR, _CAND_OMZ_DIR, _CAND_AURA_DIR, _REPO_ROOT / "models"):
        p = folder / filename
        if p.is_file():
            return p
    return None


def _openvino_available() -> bool:
    try:
        import openvino  # noqa: F401
        return True
    except Exception:
        return False


def _pad_and_normalize_512(vec: np.ndarray) -> Optional[np.ndarray]:
    v = np.asarray(vec, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(v))
    if norm <= 1e-8 or not np.isfinite(norm):
        return None
    v = v / norm
    if v.shape[0] < 512:
        v = np.pad(v, (0, 512 - v.shape[0]), mode="constant")
    return v.astype(np.float32)


def _is_valid_face_geometry(
    bbox: Sequence[float],
    person_box: Optional[Sequence[float]] = None,
) -> bool:
    """Reject obvious non-face detections (wide floor tiles, horizontal furniture, giant blobs)."""
    if len(bbox) < 4:
        return False
    w = float(bbox[2]) - float(bbox[0])
    h = float(bbox[3]) - float(bbox[1])
    if w <= 4.0 or h <= 4.0:
        return False
    aspect = w / h
    if aspect < 0.50 or aspect > 1.25:
        return False
    if person_box is not None and len(person_box) >= 4:
        pw = max(1.0, float(person_box[2]) - float(person_box[0]))
        ph = max(1.0, float(person_box[3]) - float(person_box[1]))
        if h > max(140.0, ph * 0.58) or w > max(120.0, pw * 0.90):
            return False
    return True


def _iou_xyxy(a: Sequence[float], b: Sequence[float]) -> float:
    ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
    ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, ix2 - ix1) * max(0.0, iy2 - iy1)
    if inter <= 0.0:
        return 0.0
    ua = max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])
    ub = max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])
    return inter / max(1e-6, ua + ub - inter)


class CommercialFaceDetector:
    """
    Commercially licensed (Apache 2.0 / MIT) multi-site face detector, aligner, embedder, and age/gender estimator.

    Supported packs (`FACE_MODEL_PACK` / `model_name`):
      - "omz_apache" (default when OpenVINO + OMZ IR weights are available):
          face-detection-0204 (Apache 2.0) + landmarks-regression-retail-0009 (Apache 2.0)
          + face-reidentification-retail-0095 (Apache 2.0, 256-d -> zero-padded 512-d)
          + age-gender-recognition-retail-0013 (Apache 2.0)
      - "yunet_reid":
          YuNet (.onnx, MIT) + landmarks-0009 + reid-0095 + age-gender-0013
      - "onnx_apache" / "yunet_sface" (fallback when OpenVINO runtime is absent):
          YuNet (MIT) + SFace (Apache 2.0, 128-d -> zero-padded 512-d) via ONNX Runtime / OpenCV DNN
    """

    def __init__(
        self,
        use_gpu: bool = False,
        det_size: Tuple[int, int] = (640, 640),
        model_name: str = "auto",
        fast_detector: bool = False,
        cascade_path: Optional[str] = None,
    ) -> None:
        self.use_gpu = bool(use_gpu)
        self.use_fast_detector = bool(fast_detector)
        self.det_size = det_size
        self._infer_lock = threading.Lock()

        req_pack = (model_name or os.environ.get("FACE_MODEL_PACK", "auto") or "auto").strip()
        if req_pack == "auto":
            req_pack = os.environ.get("FACE_MODEL_PACK", "auto").strip() or "auto"

        if req_pack in _LEGACY_INSIGHTFACE_PACKS:
            if os.environ.get("ALLOW_NONCOMMERCIAL_INSIGHTFACE", "").strip().lower() not in ("1", "true", "yes"):
                logging.getLogger(__name__).warning(
                    "Legacy non-commercial pack '%s' requested without ALLOW_NONCOMMERCIAL_INSIGHTFACE=1; "
                    "upgrading to commercial pack 'auto'.",
                    req_pack,
                )
                req_pack = "auto"

        self.app: Any = None
        self.cascade: Optional[Any] = None
        self.rec_model: Optional[Any] = None
        self.rec_input_size = 112

        self._omz_det = None
        self._omz_det_size = 448
        self._omz_det_kind = "0204"
        self._omz_lmk = None
        self._omz_reid = None
        self._omz_agegender = None
        self._yunet_det = None
        self._sface_ort = None
        self._sface_cv = None

        self.model_name = self._resolve_pack(req_pack)
        from facial_recognition.version_bundle import DETECTION_MODEL_BY_PACK, embedding_model_version_for
        self.embedding_model_version = embedding_model_version_for(self.model_name)
        self.detection_model_version = DETECTION_MODEL_BY_PACK.get(self.model_name, self.model_name)

        if self.model_name in _LEGACY_INSIGHTFACE_PACKS:
            self._init_legacy_insightface(use_gpu, det_size, self.model_name)
        elif self.model_name in _OMZ_PACKS:
            self._init_omz_stack(self.model_name, use_gpu)
        else:
            self._init_onnx_sface_stack(use_gpu)

        if self.use_fast_detector:
            self._init_haar_fast_detector(cascade_path)

    def _has_omz_core_files(self) -> bool:
        return all(
            _resolve_face_asset(name) is not None
            for name in (
                "face-detection-0204.xml",
                "landmarks-regression-retail-0009.xml",
                "face-reidentification-retail-0095.xml",
            )
        )

    def _resolve_pack(self, pack: str) -> str:
        p = pack.lower()
        if p in _LEGACY_INSIGHTFACE_PACKS:
            return p
        if p in _OMZ_PACKS:
            if _openvino_available() and self._has_omz_core_files():
                return p
            logging.getLogger(__name__).warning(
                "Pack '%s' requested but OpenVINO or OMZ weights unavailable; falling back to onnx_apache (YuNet+SFace)",
                p,
            )
            return "onnx_apache"
        if p in _ONNX_PACKS:
            return p
        # "auto"
        if _openvino_available() and self._has_omz_core_files():
            return "omz_apache"
        return "onnx_apache"

    def _init_legacy_insightface(self, use_gpu: bool, det_size: Tuple[int, int], model_name: str) -> None:
        from insightface.app import FaceAnalysis  # lazy import only when explicitly allowed
        import onnxruntime as ort
        providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if use_gpu else ["CPUExecutionProvider"]
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        self.app = FaceAnalysis(name=model_name, providers=providers, allowed_modules=["detection", "recognition", "genderage"])
        self.app.prepare(ctx_id=0 if use_gpu else -1, det_size=det_size)

    def _load_ov_ir(self, xml_path: Path, use_gpu: bool):
        if create_openvino_session is not None:
            return create_openvino_session(xml_path, device="auto", use_gpu=use_gpu)
        import openvino as ov
        core = ov.Core()
        avail = list(core.available_devices)
        dev = "GPU" if (use_gpu and any(d.startswith("GPU") for d in avail)) else "CPU"
        cfg = {"INFERENCE_PRECISION_HINT": "f32"} if dev.startswith("GPU") else {}
        compiled = core.compile_model(str(xml_path), dev, cfg)
        req = compiled.create_infer_request()
        return (compiled, req)

    @staticmethod
    def _ov_infer(handle, blob: np.ndarray, output_name: Optional[str] = None) -> np.ndarray:
        if hasattr(handle, "run"):
            names = [output_name] if output_name else [o.name for o in handle.get_outputs()[:1]]
            inp_name = handle.get_inputs()[0].name
            return handle.run(names, {inp_name: blob})[0]
        compiled, req = handle
        res = req.infer({0: blob})
        out = compiled.output(output_name) if output_name else compiled.output(0)
        return np.array(res[out])

    def _init_yunet(self) -> None:
        yunet_path = _resolve_face_asset("face_detection_yunet_2023mar.onnx")
        if yunet_path is None:
            raise FileNotFoundError("Commercial YuNet model not found in models/face/")
        self._yunet_det = cv2.FaceDetectorYN.create(str(yunet_path), "", (320, 320), 0.35, 0.3, 100)

    def _init_agegender_optional(self, use_gpu: bool) -> None:
        if not _openvino_available():
            return
        ag_xml = _resolve_face_asset("age-gender-recognition-retail-0013.xml")
        if ag_xml is not None:
            try:
                self._omz_agegender = self._load_ov_ir(ag_xml, use_gpu=use_gpu)
            except Exception as exc:
                logging.getLogger(__name__).debug("Optional age-gender model skipped: %s", exc)

    def _init_omz_stack(self, pack: str, use_gpu: bool) -> None:
        if pack == "yunet_reid":
            self._init_yunet()
        else:
            det_name = "face-detection-0205.xml" if pack == "omz0205_reid0095" else "face-detection-0204.xml"
            det_xml = _resolve_face_asset(det_name) or _resolve_face_asset("face-detection-0204.xml")
            if det_xml is None:
                raise FileNotFoundError(f"OpenVINO face detector {det_name} not found")
            self._omz_det = self._load_ov_ir(det_xml, use_gpu=use_gpu)
            self._omz_det_kind = "0205" if "0205" in det_xml.name else "0204"
            self._omz_det_size = 416 if self._omz_det_kind == "0205" else 448

        lmk_xml = _resolve_face_asset("landmarks-regression-retail-0009.xml")
        reid_xml = _resolve_face_asset("face-reidentification-retail-0095.xml")
        if lmk_xml is None or reid_xml is None:
            raise FileNotFoundError("OMZ landmarks-0009 or reid-0095 model not found in models/face/")
        self._omz_lmk = self._load_ov_ir(lmk_xml, use_gpu=use_gpu)
        self._omz_reid = self._load_ov_ir(reid_xml, use_gpu=use_gpu)
        self._init_agegender_optional(use_gpu=use_gpu)
        handles = (self._omz_det, self._omz_lmk, self._omz_reid, self._omz_agegender)
        if self._omz_det is not None and all(h is None or getattr(h, "parallel", False) is True for h in handles):
            self._infer_lock = contextlib.nullcontext()     # each thread has its own request: cameras need not queue
        logging.getLogger(__name__).info(
            "Initialized commercial OMZ face stack (%s -> %s / %s)",
            self.model_name, self.detection_model_version, self.embedding_model_version,
        )

    def _init_onnx_sface_stack(self, use_gpu: bool) -> None:
        self._init_yunet()
        sface_path = _resolve_face_asset("face_recognition_sface_2021dec.onnx")
        if sface_path is None:
            raise FileNotFoundError("Commercial SFace model not found in models/face/")
        if create_onnx_session is not None:
            self._sface_ort = create_onnx_session(sface_path, threads=2, use_gpu=use_gpu)
        else:
            import onnxruntime as ort
            providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if use_gpu else ["CPUExecutionProvider"]
            self._sface_ort = ort.InferenceSession(str(sface_path), providers=providers)
        self._sface_cv = cv2.FaceRecognizerSF.create(str(sface_path), "")
        self._init_agegender_optional(use_gpu=use_gpu)
        logging.getLogger(__name__).info(
            "Initialized commercial ONNX face stack (%s -> %s / %s)",
            self.model_name, self.detection_model_version, self.embedding_model_version,
        )

    def _init_haar_fast_detector(self, cascade_path: Optional[str]) -> None:
        cv2_any: Any = cv2
        if not hasattr(cv2_any, "CascadeClassifier"):
            self.use_fast_detector = False
            return
        repo_cascade_path = _REPO_ROOT / "cascades" / "haarcascade_frontalface_default.xml"
        if cascade_path is None and repo_cascade_path.exists():
            cascade_path = str(repo_cascade_path)
        if cascade_path is None:
            cascade_path = str(Path(cv2_any.data.haarcascades) / "haarcascade_frontalface_default.xml")
        if not os.path.exists(cascade_path):
            self.use_fast_detector = False
            return
        self.cascade = cv2_any.CascadeClassifier(cascade_path)
        if self.cascade is None or self.cascade.empty():
            self.use_fast_detector = False
            self.cascade = None

    @staticmethod
    def _prep_square_bgr(frame: np.ndarray, target_size: int) -> Tuple[np.ndarray, float, int, int]:
        h, w = frame.shape[:2]
        m = max(h, w)
        # Tight face crops / enrollment portraits (<320 px) need context margin so 0204 detects reliably.
        pad_frac = 0.45 if m < 320 else 0.0
        target_side = max(1, int(round(m * (1.0 + 2.0 * pad_frac))))
        top = (target_side - h) // 2
        bottom = target_side - h - top
        left = (target_side - w) // 2
        right = target_side - w - left
        border_mode = cv2.BORDER_REPLICATE if pad_frac > 0 else cv2.BORDER_CONSTANT
        sq = cv2.copyMakeBorder(frame, top, bottom, left, right, border_mode, value=[0, 0, 0])
        scale = float(target_size) / float(target_side)
        interp = cv2.INTER_CUBIC if scale > 1.0 else cv2.INTER_AREA
        resized = cv2.resize(sq, (target_size, target_size), interpolation=interp)
        return resized, scale, left, top

    def _run_lmk_0009(self, frame: np.ndarray, bbox: Sequence[float], rescale: float = 1.15) -> Optional[np.ndarray]:
        if self._omz_lmk is None:
            return None
        H, W = frame.shape[:2]
        x1, y1, x2, y2 = bbox[:4]
        bw, bh = x2 - x1, y2 - y1
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        nw, nh = bw * rescale, bh * rescale
        rx1 = max(0, int(round(cx - nw / 2.0)))
        ry1 = max(0, int(round(cy - nh / 2.0)))
        rx2 = min(W, int(round(cx + nw / 2.0)))
        ry2 = min(H, int(round(cy + nh / 2.0)))
        if rx2 - rx1 < 4 or ry2 - ry1 < 4:
            return None
        roi = frame[ry1:ry2, rx1:rx2]
        r48 = cv2.resize(roi, (48, 48), interpolation=cv2.INTER_LINEAR).transpose(2, 0, 1)[None].astype(np.float32)
        with self._infer_lock:
            pts = self._ov_infer(self._omz_lmk, r48).reshape(5, 2)
        kps = np.zeros((5, 2), dtype=np.float32)
        kps[:, 0] = rx1 + pts[:, 0] * (rx2 - rx1)
        kps[:, 1] = ry1 + pts[:, 1] * (ry2 - ry1)
        return kps

    def _detect_yunet(self, frame: np.ndarray, min_score: float, min_size: int) -> List[Tuple[List[int], float, np.ndarray]]:
        if self._yunet_det is None:
            return []
        h, w = frame.shape[:2]
        with self._infer_lock:
            self._yunet_det.setInputSize((w, h))
            self._yunet_det.setScoreThreshold(min(0.35, float(min_score)))
            _, faces = self._yunet_det.detect(frame)
        out: List[Tuple[List[int], float, np.ndarray]] = []
        if faces is None or len(faces) == 0:
            return out
        for f in faces:
            x, y, bw, bh = float(f[0]), float(f[1]), float(f[2]), float(f[3])
            score = float(f[14])
            if score < min_score:
                continue
            bx0 = max(0, int(round(x)))
            by0 = max(0, int(round(y)))
            bx1 = min(w, int(round(x + bw)))
            by1 = min(h, int(round(y + bh)))
            if (bx1 - bx0) < min_size or (by1 - by0) < min_size:
                continue
            kps = np.array([
                [f[4], f[5]],
                [f[6], f[7]],
                [f[8], f[9]],
                [f[10], f[11]],
                [f[12], f[13]],
            ], dtype=np.float32)
            out.append(([bx0, by0, bx1, by1], score, kps))
        return out

    def _detect_omz_boxes(self, frame: np.ndarray, min_score: float, min_size: int) -> List[Tuple[List[int], float]]:
        h, w = frame.shape[:2]
        inp, scale, pad_l, pad_t = self._prep_square_bgr(frame, self._omz_det_size)
        blob = inp.transpose(2, 0, 1)[None].astype(np.float32)
        with self._infer_lock:
            if self._omz_det_kind == "0205":
                raw = self._ov_infer(self._omz_det, blob, "boxes").reshape(-1, 5)
            else:
                raw = self._ov_infer(self._omz_det, blob).reshape(-1, 7)

        boxes_out: List[Tuple[List[int], float]] = []
        if self._omz_det_kind == "0205":
            valid = raw[raw[:, 4] >= min_score]
            for r in valid:
                bx0 = int(max(0, round(float(r[0]) / scale - pad_l)))
                by0 = int(max(0, round(float(r[1]) / scale - pad_t)))
                bx1 = int(min(w, round(float(r[2]) / scale - pad_l)))
                by1 = int(min(h, round(float(r[3]) / scale - pad_t)))
                if (bx1 - bx0) >= min_size and (by1 - by0) >= min_size:
                    boxes_out.append(([bx0, by0, bx1, by1], float(r[4])))
        else:
            valid = raw[raw[:, 2] >= min_score]
            sz = float(self._omz_det_size)
            for r in valid:
                bx0 = int(max(0, round(float(r[3]) * sz / scale - pad_l)))
                by0 = int(max(0, round(float(r[4]) * sz / scale - pad_t)))
                bx1 = int(min(w, round(float(r[5]) * sz / scale - pad_l)))
                by1 = int(min(h, round(float(r[6]) * sz / scale - pad_t)))
                if (bx1 - bx0) >= min_size and (by1 - by0) >= min_size:
                    boxes_out.append(([bx0, by0, bx1, by1], float(r[2])))
        boxes_out.sort(key=lambda t: t[1], reverse=True)
        return boxes_out

    def detect(
        self,
        frame: np.ndarray,
        min_score: float = 0.45,
        min_size: int = 20,
    ) -> List[Dict[str, Any]]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return []

        results: List[Dict[str, Any]] = []
        if self.use_fast_detector and self.cascade is not None:
            scale_factor = 320 / max(frame.shape[:2])
            small = cv2.resize(frame, (0, 0), fx=scale_factor, fy=scale_factor, interpolation=cv2.INTER_LINEAR)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            try:
                faces = cast(List[Any], self.cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(30, 30)))
            except Exception:
                faces = []
            for x, y, w, h in faces:
                x0 = max(0, int(x / scale_factor))
                y0 = max(0, int(y / scale_factor))
                x1 = min(frame.shape[1], int((x + w) / scale_factor))
                y1 = min(frame.shape[0], int((y + h) / scale_factor))
                if (x1 - x0) >= min_size and (y1 - y0) >= min_size:
                    kps = self._run_lmk_0009(frame, [x0, y0, x1, y1]) if self._omz_lmk is not None else None
                    pose_meta = estimate_face_pose_and_quality([x0, y0, x1, y1], kps, det_score=0.7)
                    results.append({
                        "bbox": [x0, y0, x1, y1],
                        "det_score": 0.7,
                        "kps": kps,
                        "pose_quality": pose_meta["pose_quality"],
                        "is_steep_scalp": pose_meta["is_steep_scalp"],
                        "pose_meta": pose_meta,
                    })
            return results

        if self.app is not None:
            bboxes, kpss = self.app.models["detection"].detect(frame, max_num=0, metric="default")
            if bboxes.shape[0] > 0:
                for i in range(bboxes.shape[0]):
                    bbox = [int(max(0, v)) for v in bboxes[i, 0:4].tolist()]
                    det_score = float(bboxes[i, 4]) if bboxes.shape[1] > 4 else 0.5
                    if det_score < min_score:
                        continue
                    if (bbox[2] - bbox[0]) < min_size or (bbox[3] - bbox[1]) < min_size:
                        continue
                    kps = kpss[i] if kpss is not None else None
                    pose_meta = estimate_face_pose_and_quality(bbox, kps, det_score=det_score)
                    if pose_meta["is_steep_scalp"] and det_score < 0.65:
                        continue
                    results.append({
                        "bbox": bbox, "det_score": det_score, "kps": kps,
                        "pose_quality": pose_meta["pose_quality"],
                        "is_steep_scalp": pose_meta["is_steep_scalp"],
                        "pose_meta": pose_meta,
                    })
            return results

        if self._yunet_det is not None:
            raw_faces = self._detect_yunet(frame, min_score=min_score, min_size=min_size)
            for bbox, det_score, yunet_kps in raw_faces:
                kps = self._run_lmk_0009(frame, bbox) if self._omz_lmk is not None else yunet_kps
                if kps is None:
                    kps = yunet_kps
                pose_meta = estimate_face_pose_and_quality(bbox, kps, det_score=det_score)
                if pose_meta["is_steep_scalp"] and det_score < 0.65:
                    continue
                results.append({
                    "bbox": bbox, "det_score": det_score, "kps": kps,
                    "pose_quality": pose_meta["pose_quality"],
                    "is_steep_scalp": pose_meta["is_steep_scalp"],
                    "pose_meta": pose_meta,
                })
            return results

        if self._omz_det is not None:
            for bbox, det_score in self._detect_omz_boxes(frame, min_score=min_score, min_size=min_size):
                if not _is_valid_face_geometry(bbox):
                    continue
                kps = self._run_lmk_0009(frame, bbox)
                pose_meta = estimate_face_pose_and_quality(bbox, kps, det_score=det_score)
                if pose_meta["is_steep_scalp"] and det_score < 0.65:
                    continue
                results.append({
                    "bbox": bbox, "det_score": det_score, "kps": kps,
                    "pose_quality": pose_meta["pose_quality"],
                    "is_steep_scalp": pose_meta["is_steep_scalp"],
                    "pose_meta": pose_meta,
                })
            return results

        return results

    def detect_in_person_boxes(
        self,
        frame: np.ndarray,
        person_boxes: Sequence[Sequence[float]],
        min_score: float = 0.45,
        min_size: int = 20,
        min_person_px: int = 80,
    ) -> List[Dict[str, Any]]:
        """
        Stage-2 max-resolution face detection inside Stage-1 person boxes.

        Instead of downscaling a 3K/4K frame to 448x448 or 640x640, slice each person's upper body
        from the unscaled frame so distant doorway/plant faces retain eye distance.
        """
        if frame is None or getattr(frame, "size", 0) == 0:
            return []
        if not person_boxes:
            return self.detect(frame, min_score=min_score, min_size=min_size)

        H, W = frame.shape[:2]
        candidates: List[Dict[str, Any]] = []
        for pbox in person_boxes:
            px1, py1, px2, py2 = [float(v) for v in pbox[:4]]
            pw, ph = px2 - px1, py2 - py1
            if pw < 20 or ph < min_person_px:
                continue
            rx1 = max(0, int(round(px1 - 0.12 * pw)))
            rx2 = min(W, int(round(px2 + 0.12 * pw)))
            ry1 = max(0, int(round(py1 - 0.06 * ph)))
            ry2 = min(H, int(round(py1 + 0.52 * ph)))
            if rx2 - rx1 < min_size or ry2 - ry1 < min_size:
                continue
            roi = frame[ry1:ry2, rx1:rx2]
            for f in self.detect(roi, min_score=min_score, min_size=min_size):
                fb = f["bbox"]
                abs_box = [fb[0] + rx1, fb[1] + ry1, fb[2] + rx1, fb[3] + ry1]
                if not _is_valid_face_geometry(abs_box, person_box=pbox):
                    continue
                f_copy = dict(f)
                f_copy["bbox"] = abs_box
                if f.get("kps") is not None:
                    k = np.asarray(f["kps"], dtype=np.float32).copy()
                    k[:, 0] += rx1
                    k[:, 1] += ry1
                    f_copy["kps"] = k
                f_copy["person_box"] = [int(round(px1)), int(round(py1)), int(round(px2)), int(round(py2))]
                candidates.append(f_copy)

        if not candidates:
            return []
        candidates.sort(key=lambda d: float(d.get("det_score", 0.0)), reverse=True)
        kept: List[Dict[str, Any]] = []
        for cand in candidates:
            if any(_iou_xyxy(cand["bbox"], k["bbox"]) >= 0.45 for k in kept):
                continue
            kept.append(cand)
        return kept

    def estimate_age_gender(self, frame: np.ndarray, face_dict: Dict[str, Any]) -> Tuple[Optional[int], Optional[str]]:
        if self._omz_agegender is None or frame is None:
            return face_dict.get("age"), face_dict.get("gender")
        bbox = face_dict.get("bbox")
        if not bbox or len(bbox) < 4:
            return None, None
        x1, y1, x2, y2 = [float(v) for v in bbox[:4]]
        bw, bh = x2 - x1, y2 - y1
        if bw < 16 or bh < 16:
            return None, None
        H, W = frame.shape[:2]
        cx, cy = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        half = max(bw, bh) * 0.58
        rx1, ry1 = max(0, int(round(cx - half))), max(0, int(round(cy - half)))
        rx2, ry2 = min(W, int(round(cx + half))), min(H, int(round(cy + half)))
        if rx2 - rx1 < 8 or ry2 - ry1 < 8:
            return None, None
        crop = cv2.resize(frame[ry1:ry2, rx1:rx2], (62, 62), interpolation=cv2.INTER_LINEAR)
        blob = crop.transpose(2, 0, 1)[None].astype(np.float32)
        try:
            with self._infer_lock:
                if hasattr(self._omz_agegender, "run"):
                    outs = self._omz_agegender.run(["prob", "age_conv3"], {"data": blob})
                    prob = np.ravel(outs[0])
                    age_raw = float(np.ravel(outs[1])[0])
                else:
                    compiled, req = self._omz_agegender
                    res = req.infer({0: blob})
                    prob = np.ravel(res[compiled.output("prob")])
                    age_raw = float(np.ravel(res[compiled.output("age_conv3")])[0])
            age = int(max(1, min(100, round(age_raw * 100.0))))
            gender = "male" if (len(prob) >= 2 and float(prob[1]) >= float(prob[0])) else "female"
            face_dict["age"] = age
            face_dict["gender"] = gender
            return age, gender
        except Exception:
            return None, None

    def extract_embedding(self, frame: np.ndarray, face_dict: Dict[str, Any]) -> Optional[np.ndarray]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return None

        if self.app is not None:
            return self._extract_legacy_embedding(frame, face_dict)

        bbox = face_dict["bbox"]
        kps = face_dict.get("kps")
        if kps is None and self._omz_lmk is not None:
            kps = self._run_lmk_0009(frame, bbox)
            if kps is not None:
                face_dict["kps"] = kps

        self.estimate_age_gender(frame, face_dict)

        if self._omz_reid is not None:
            crop_128 = None
            if kps is not None and len(kps) == 5:
                M, _ = cv2.estimateAffinePartial2D(
                    np.asarray(kps, dtype=np.float32),
                    OMZ_REFERENCE_LANDMARKS_128,
                    method=cv2.LMEDS,
                )
                if M is not None:
                    crop_128 = cv2.warpAffine(frame, M, (128, 128), borderValue=0.0)
            if crop_128 is None:
                crop_128 = align_face_crop(frame, bbox, kps=None, target_size=(128, 128), normalize_illumination=False)
            if crop_128 is None or crop_128.size == 0:
                return None
            blob = crop_128.transpose(2, 0, 1)[None].astype(np.float32)
            with self._infer_lock:
                feat = self._ov_infer(self._omz_reid, blob)
            return _pad_and_normalize_512(feat)

        if self._sface_ort is not None:
            crop_112 = align_face_crop(frame, bbox, kps=kps, target_size=(112, 112), normalize_illumination=False)
            if crop_112 is None or crop_112.size == 0:
                return None
            # SFace ONNX expects RGB float32 in [0..255] (verified cos_sim=1.0 vs cv2.FaceRecognizerSF).
            blob = crop_112[:, :, ::-1].astype(np.float32).transpose(2, 0, 1)[None]
            inp_name = self._sface_ort.get_inputs()[0].name
            with self._infer_lock:
                feat = self._sface_ort.run(None, {inp_name: blob})[0]
            return _pad_and_normalize_512(feat)

        return None

    def _extract_legacy_embedding(self, frame: np.ndarray, face_dict: Dict[str, Any]) -> Optional[np.ndarray]:
        if "recognition" not in self.app.models:
            return None
        from insightface.app.common import Face
        rec_model = self.app.models["recognition"]
        aligned = align_face_crop(
            frame,
            face_dict["bbox"],
            kps=face_dict.get("kps"),
            target_size=(112, 112),
            normalize_illumination=True,
        )
        if aligned is not None and aligned.size > 0 and hasattr(rec_model, "get_feat"):
            feat = rec_model.get_feat(aligned)
            if feat is not None:
                if "genderage" in self.app.models:
                    try:
                        face_wrap = Face(bbox=np.array(face_dict["bbox"]))
                        self.app.models["genderage"].get(frame, face_wrap)
                        if hasattr(face_wrap, "sex") and face_wrap.sex is not None:
                            face_dict["gender"] = "male" if face_wrap.sex == "M" else "female" if face_wrap.sex == "F" else "unknown"
                        if hasattr(face_wrap, "age") and face_wrap.age is not None:
                            face_dict["age"] = int(face_wrap.age)
                    except Exception:
                        pass
                return np.asarray(feat, dtype=np.float32).flatten()
        return None


# Alias preserved for existing imports across backend/edge scripts.
InsightFaceDetector = CommercialFaceDetector
