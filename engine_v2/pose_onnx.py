"""
Commercial Apache-2.0 person + 17-keypoint COCO pose estimation on CUDA / OpenVINO / CPU.

Default pipeline:
  1. Two-stage top-down: Megvii YOLOX (yolox_s.onnx, Apache 2.0) person box detector
     + OpenMMLab RTMPose-S (rtmpose_s.onnx, Apache 2.0, SimCC 192x256 -> 17 keypoints).
  2. Also supports any custom single-stage [1, 5 + 17*3, N] ONNX pose export if configured.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging
import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .inference_runtime import create_onnx_session
from .yolo_onnx import YoloOnnxDetector, get_shared_yolox_detector, run_lock

logger = logging.getLogger(__name__)

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
DEFAULT_POSE_MODEL = "rtmpose_s.onnx"
DEFAULT_POSE_DET_MODEL = "yolox_s.onnx"

_RTMPOSE_MEAN = np.array([123.675, 116.28, 103.53], dtype=np.float32)
_RTMPOSE_STD = np.array([58.395, 57.12, 57.375], dtype=np.float32)


@dataclass
class PersonPose:
    box: Tuple[float, float, float, float]       # x1, y1, x2, y2 in frame pixels
    conf: float
    kpts: np.ndarray                             # (17, 3): x, y, conf in frame pixels
    head_found: Optional[bool] = None
    track_only: bool = False

    @property
    def width(self) -> float:
        return self.box[2] - self.box[0]

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]

    def int_box(self) -> Tuple[int, int, int, int]:
        return (int(round(self.box[0])), int(round(self.box[1])), int(round(self.box[2])), int(round(self.box[3])))


def find_pose_model(name: Optional[str] = None) -> Optional[Path]:
    """Pose weights from models/ or models/candidates/ only (PERSON_POSE_MODEL_PATH, default rtmpose_s.onnx)."""
    name = name or os.environ.get("PERSON_POSE_MODEL_PATH") or DEFAULT_POSE_MODEL
    p = Path(name)
    allowed = {MODELS_DIR.resolve(), (MODELS_DIR / "candidates").resolve()}
    for c in ([p] if p.is_absolute() else [MODELS_DIR / p, MODELS_DIR / "candidates" / p.name]):
        try:
            rc = c.resolve()
        except OSError:
            continue
        if rc.suffix.lower() == ".onnx" and rc.is_file() and rc.parent in allowed:
            return rc
    return None


def find_person_det_model(name: Optional[str] = None) -> Optional[Path]:
    name = name or os.environ.get("PERSON_POSE_DET_MODEL_PATH") or DEFAULT_POSE_DET_MODEL
    p = Path(name)
    allowed = {MODELS_DIR.resolve(), (MODELS_DIR / "candidates").resolve()}
    for c in ([p] if p.is_absolute() else [MODELS_DIR / p, MODELS_DIR / "candidates" / p.name]):
        try:
            rc = c.resolve()
        except OSError:
            continue
        if rc.suffix.lower() == ".onnx" and rc.is_file() and rc.parent in allowed:
            return rc
    return None


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter(a, b) -> float:
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def iou(a, b) -> float:
    i = _inter(a, b)
    u = _area(a) + _area(b) - i
    return i / u if u > 0 else 0.0


def containment(a, b) -> float:
    """Share of the smaller box that lies inside the other one."""
    m = min(_area(a), _area(b))
    return _inter(a, b) / m if m > 0 else 0.0


def merge_people(people: Sequence[PersonPose], iou_thresh: float = 0.5, contain_thresh: float = 0.75) -> List[PersonPose]:
    """Greedy de-duplication (most confident first) by overlap OR containment.

    When a contained duplicate is dropped, the kept box is widened to cover both, so a person whose full-frame
    box was clipped and whose tile box is complete ends up with the complete extent.
    """
    kept: List[PersonPose] = []
    for p in sorted(people, key=lambda d: d.conf, reverse=True):
        dup = None
        for k in kept:
            if iou(p.box, k.box) >= iou_thresh or containment(p.box, k.box) >= contain_thresh:
                dup = k
                break
        if dup is None:
            kept.append(PersonPose(tuple(p.box), p.conf, p.kpts.copy()))
            continue
        better = p.kpts[:, 2] > dup.kpts[:, 2]
        dup.kpts[better] = p.kpts[better]
        dup.box = (min(dup.box[0], p.box[0]), min(dup.box[1], p.box[1]), max(dup.box[2], p.box[2]), max(dup.box[3], p.box[3]))
    return kept


class PoseOnnxRunner:
    def __init__(self, model_path: Path, intra_op_threads: int = 0, det_model_path: Optional[Path] = None):
        self.model_path = Path(model_path)
        self.session = create_onnx_session(self.model_path, threads=intra_op_threads)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape
        self.in_h = int(shape[2]) if isinstance(shape[2], int) else 256
        self.in_w = int(shape[3]) if isinstance(shape[3], int) else 192
        self._lock = run_lock(self.session)

        out_names = {o.name for o in self.session.get_outputs()}
        self._is_simcc = {"simcc_x", "simcc_y"} <= out_names
        self._det: Optional[YoloOnnxDetector] = None
        if self._is_simcc:
            det_p = det_model_path or find_person_det_model()
            if det_p is None:
                raise FileNotFoundError(
                    f"RTMPose requires a companion person detector (expected models/{DEFAULT_POSE_DET_MODEL})"
                )
            self._det = get_shared_yolox_detector(det_p, intra_op_threads=intra_op_threads or 2) or YoloOnnxDetector(
                det_p, intra_op_threads=intra_op_threads
            )

    def estimate_poses_for_boxes(
        self, img: np.ndarray, person_boxes: Sequence[Tuple[Tuple[float, float, float, float], float]]
    ) -> List[PersonPose]:
        """Run RTMPose SimCC on pre-detected (box_xyxy, conf) pairs."""
        if not self._is_simcc:
            return []
        out: List[PersonPose] = []
        dst = np.array(
            [[self.in_w * 0.5, self.in_h * 0.5], [float(self.in_w), self.in_h * 0.5], [self.in_w * 0.5, self.in_h * 0.5 - self.in_w * 0.5]],
            dtype=np.float32,
        )
        aspect = float(self.in_w) / float(self.in_h)
        for box, conf in person_boxes:
            x1, y1, x2, y2 = box
            bw, bh = max(2.0, x2 - x1), max(2.0, y2 - y1)
            cx, cy = (x1 + x2) * 0.5, (y1 + y2) * 0.5
            if bw > bh * aspect:
                bh = bw / aspect
            else:
                bw = bh * aspect
            bw *= 1.25
            bh *= 1.25
            src = np.array([[cx, cy], [cx + bw * 0.5, cy], [cx, cy - bw * 0.5]], dtype=np.float32)
            M = cv2.getAffineTransform(src, dst)
            inv_M = cv2.getAffineTransform(dst, src)
            warp = cv2.warpAffine(img, M, (self.in_w, self.in_h), flags=cv2.INTER_LINEAR)
            rgb = warp[:, :, ::-1].astype(np.float32)
            blob = np.ascontiguousarray(((rgb - _RTMPOSE_MEAN) / _RTMPOSE_STD).transpose(2, 0, 1)[None])
            with self._lock:
                sx, sy = self.session.run(["simcc_x", "simcc_y"], {self.input_name: blob})
            sx0, sy0 = sx[0], sy[0]
            x_loc = np.argmax(sx0, axis=1).astype(np.float32) / 2.0
            y_loc = np.argmax(sy0, axis=1).astype(np.float32) / 2.0
            k_conf = np.minimum(np.max(sx0, axis=1), np.max(sy0, axis=1)).astype(np.float32)
            pts = np.stack([x_loc, y_loc, np.ones_like(x_loc)], axis=1)  # (17, 3)
            frame_xy = pts @ inv_M.T
            kpts = np.zeros((17, 3), dtype=np.float32)
            kpts[:, :2] = frame_xy
            kpts[:, 2] = np.clip(k_conf, 0.0, 1.0)
            out.append(PersonPose((float(x1), float(y1), float(x2), float(y2)), float(conf), kpts))
        return out

    def predict(self, img: np.ndarray, conf: float = 0.35, iou_thresh: float = 0.5) -> List[PersonPose]:
        h, w = img.shape[:2]
        if h == 0 or w == 0:
            return []
        if self._is_simcc and self._det is not None:
            dets = self._det.predict(img, conf=conf, iou=iou_thresh)
            person_boxes = [(d.xyxy, d.conf) for d in dets if d.cls_id == 0 or d.name == "person"]
            return self.estimate_poses_for_boxes(img, person_boxes)

        scale = min(self.in_w / w, self.in_h / h)
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        canvas = np.full((self.in_h, self.in_w, 3), 114, np.uint8)
        px, py = (self.in_w - nw) // 2, (self.in_h - nh) // 2
        canvas[py:py + nh, px:px + nw] = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        blob = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255.0
        with self._lock:
            pred = self.session.run(None, {self.input_name: blob})[0][0].T     # (N, 56)
        pred = pred[pred[:, 4] >= conf]
        if not len(pred):
            return []
        b = pred[:, :4]
        x1 = (b[:, 0] - b[:, 2] / 2 - px) / scale
        y1 = (b[:, 1] - b[:, 3] / 2 - py) / scale
        x2 = (b[:, 0] + b[:, 2] / 2 - px) / scale
        y2 = (b[:, 1] + b[:, 3] / 2 - py) / scale
        rects = [[float(x1[i]), float(y1[i]), float(x2[i] - x1[i]), float(y2[i] - y1[i])] for i in range(len(pred))]
        keep = np.array(cv2.dnn.NMSBoxes(rects, pred[:, 4].astype(float).tolist(), conf, iou_thresh)).reshape(-1)
        out = []
        for i in keep:
            k = pred[i, 5:5 + 51].reshape(17, 3).astype(np.float32).copy()
            k[:, 0] = (k[:, 0] - px) / scale
            k[:, 1] = (k[:, 1] - py) / scale
            out.append(PersonPose((max(0.0, float(x1[i])), max(0.0, float(y1[i])), min(float(w), float(x2[i])), min(float(h), float(y2[i]))),
                                  float(pred[i, 4]), k))
        return out

    def predict_tiled(self, img: np.ndarray, grid: Tuple[int, int] = (2, 2), overlap: float = 0.2,
                      conf: float = 0.35) -> List[PersonPose]:
        """Full frame plus a grid of overlapping tiles (sizes relative to the frame), merged by containment."""
        return detect_tiled(self.predict, img, grid, overlap, conf)


# The pieces of a tiled search run side by side, so a camera with small, distant people is not five times slower.
_TILE_POOL = ThreadPoolExecutor(max_workers=max(1, int(os.environ.get("PERSON_TILE_WORKERS", "4") or 4)),
                                thread_name_prefix="tile")


def detect_tiled(predict, img: np.ndarray, grid: Tuple[int, int] = (2, 2), overlap: float = 0.2,
                 conf: float = 0.35) -> List[PersonPose]:
    h, w = img.shape[:2]
    cols, rows = max(1, int(grid[0])), max(1, int(grid[1]))
    if cols * rows <= 1:
        people = list(predict(img, conf=conf))
    else:
        tw = int(round(w / (cols - (cols - 1) * overlap))) if cols > 1 else w
        th = int(round(h / (rows - (rows - 1) * overlap))) if rows > 1 else h
        xs = [int(round(i * (w - tw) / (cols - 1))) for i in range(cols)] if cols > 1 else [0]
        ys = [int(round(j * (h - th) / (rows - 1))) for j in range(rows)] if rows > 1 else [0]
        offsets = [(x0, y0) for y0 in ys for x0 in xs]
        whole = _TILE_POOL.submit(predict, img, conf=conf)
        pieces = [_TILE_POOL.submit(predict, img[y0:y0 + th, x0:x0 + tw], conf=conf) for x0, y0 in offsets]
        people = list(whole.result())
        for (x0, y0), piece in zip(offsets, pieces):
            for p in piece.result():
                k = p.kpts.copy()
                k[:, 0] += x0
                k[:, 1] += y0
                people.append(PersonPose((p.box[0] + x0, p.box[1] + y0, p.box[2] + x0, p.box[3] + y0), p.conf, k))
    return merge_people(people)


_RUNNER: Optional[PoseOnnxRunner] = None


def get_pose_runner() -> Optional[PoseOnnxRunner]:
    """Shared pose runner, or None when no pose model is installed."""
    global _RUNNER
    if _RUNNER is None:
        path = find_pose_model()
        if path is None:
            logger.warning("No person pose model found (PERSON_POSE_MODEL_PATH / models/%s)", DEFAULT_POSE_MODEL)
            return None
        _RUNNER = PoseOnnxRunner(path, intra_op_threads=int(os.environ.get("PERSON_POSE_THREADS", "2")))
        logger.info("Loaded person pose model %s (input %dx%d)", path, _RUNNER.in_w, _RUNNER.in_h)
    return _RUNNER
