"""
Unified ONNX object detector on CUDA / OpenVINO (Intel iGPU) / CPU (zero PyTorch / ultralytics).

Supports:
  1. Megvii YOLOX ONNX exports (Apache 2.0, e.g. yolox_s.onnx):
     input [1, 3, H, W] float32 BGR (0..255), output [1, 8400, 5 + nc] grid-decoded.
     Uses COCO-80 labels automatically when ONNX metadata has no 'names' map and nc == 80.
  2. Standard YOLO-layout ONNX exports:
     input [1, 3, H, W] float32 RGB (0..1), output [1, 4 + nc, N] with 'names' metadata.
  3. RF-DETR ONNX exports:
     input 'image' [1, 3, H, W] float32 RGB (0..255), output 'dets6' [1, N, 6].
"""
from __future__ import annotations

import ast
import contextlib
import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np

from .inference_runtime import OpenVinoParallelSession, create_onnx_session

logger = logging.getLogger(__name__)

COCO80_NAMES: Dict[int, str] = {
    0: "person", 1: "bicycle", 2: "car", 3: "motorcycle", 4: "airplane", 5: "bus", 6: "train", 7: "truck",
    8: "boat", 9: "traffic light", 10: "fire hydrant", 11: "stop sign", 12: "parking meter", 13: "bench",
    14: "bird", 15: "cat", 16: "dog", 17: "horse", 18: "sheep", 19: "cow", 20: "elephant", 21: "bear",
    22: "zebra", 23: "giraffe", 24: "backpack", 25: "umbrella", 26: "handbag", 27: "tie", 28: "suitcase",
    29: "frisbee", 30: "skis", 31: "snowboard", 32: "sports ball", 33: "kite", 34: "baseball bat",
    35: "baseball glove", 36: "skateboard", 37: "surfboard", 38: "tennis racket", 39: "bottle",
    40: "wine glass", 41: "cup", 42: "fork", 43: "knife", 44: "spoon", 45: "bowl", 46: "banana",
    47: "apple", 48: "sandwich", 49: "orange", 50: "broccoli", 51: "carrot", 52: "hot dog", 53: "pizza",
    54: "donut", 55: "cake", 56: "chair", 57: "couch", 58: "potted plant", 59: "bed", 60: "dining table",
    61: "toilet", 62: "tv", 63: "laptop", 64: "mouse", 65: "remote", 66: "keyboard", 67: "cell phone",
    68: "microwave", 69: "oven", 70: "toaster", 71: "sink", 72: "refrigerator", 73: "book", 74: "clock",
    75: "vase", 76: "scissors", 77: "teddy bear", 78: "hair drier", 79: "toothbrush",
}


@dataclass
class YoloDetection:
    cls_id: int
    name: str
    conf: float
    xyxy: Tuple[float, float, float, float]  # in the input image's pixel coordinates


CACHED_PICTURES = 32


def _create_session(model_path: Path, providers: Optional[List[str]], threads: int) -> Any:
    """onnxruntime by default. With YOLOX_RUNTIME=openvino, YOLOX models run on OpenVINO instead."""
    if (providers is None and "yolox" in model_path.name.lower()
            and os.environ.get("YOLOX_RUNTIME", "").strip().lower() == "openvino"):
        try:
            streams = int(os.environ.get("RTSP_MAX_CONCURRENT_AI") or 4)
            session = OpenVinoParallelSession(model_path, streams)
            logger.info("%s runs on OpenVINO, %d pictures at once", model_path.name, streams)
            return session
        except Exception as exc:
            logger.warning("OpenVINO unavailable for %s (%s); using onnxruntime", model_path.name, exc)
    return create_onnx_session(model_path, providers=providers, threads=threads)


def run_lock(session: Any) -> Any:
    """A lock for session.run, or a no-op for sessions that are safe to run concurrently."""
    if getattr(session, "parallel", False) is True or type(session).__module__.startswith("onnxruntime"):
        return contextlib.nullcontext()
    return threading.Lock()


class YoloOnnxDetector:
    def __init__(self, model_path: Path, providers: Optional[List[str]] = None, intra_op_threads: int = 0):
        self.model_path = Path(model_path)
        self.session = _create_session(self.model_path, providers, intra_op_threads)
        inp = self.session.get_inputs()[0]
        self.input_name = inp.name
        shape = inp.shape  # [1, 3, H, W]; dims may be symbolic for dynamic exports
        self.input_h = int(shape[2]) if isinstance(shape[2], int) else 640
        self.input_w = int(shape[3]) if isinstance(shape[3], int) else 640

        meta = self.session.get_modelmeta().custom_metadata_map if hasattr(self.session, "get_modelmeta") else {}
        self.names: Dict[int, str] = {}
        if meta.get("names"):
            try:
                self.names = {int(k): str(v) for k, v in ast.literal_eval(meta["names"]).items()}
            except (ValueError, SyntaxError):
                logger.warning("Could not parse class names from %s metadata", model_path)

        out0 = self.session.get_outputs()[0]
        out_names = {o.name for o in self.session.get_outputs()}
        self._format = "rfdetr" if "dets6" in out_names else "standard"
        self._yolox_grids: Optional[np.ndarray] = None
        self._yolox_strides: Optional[np.ndarray] = None

        if self._format == "standard":
            out_shape = getattr(out0, "shape", None)
            # Detect Megvii YOLOX [1, sum(H/s * W/s), 5 + nc] (no metadata 'names', obj score at index 4)
            expected_n = sum((self.input_h // s) * (self.input_w // s) for s in (8, 16, 32))
            if (
                isinstance(out_shape, (list, tuple))
                and len(out_shape) == 3
                and (out_shape[1] == expected_n or "yolox" in self.model_path.name.lower())
                and isinstance(out_shape[2], int)
                and out_shape[2] >= 6
            ):
                self._format = "yolox"
                nc = out_shape[2] - 5
                if not self.names and nc == 80:
                    self.names = dict(COCO80_NAMES)
                self._init_yolox_grid()

        # onnxruntime runs any number of calls on one session at once; only other runtimes need to take turns.
        self._lock = run_lock(self.session)
        self._cache_lock = threading.Lock()
        # results of the last few pictures: many cameras are searched at the same time
        self._recent_cache: "OrderedDict[Tuple[int, Tuple[int, ...], bytes], Tuple[float, float, List[YoloDetection]]]" = OrderedDict()

    @staticmethod
    def _frame_sig(img_bgr: np.ndarray) -> bytes:
        h, w = img_bgr.shape[:2]
        return (
            img_bgr[0, 0].tobytes()
            + img_bgr[h // 2, w // 2].tobytes()
            + img_bgr[h - 1, w - 1].tobytes()
        )

    def _init_yolox_grid(self) -> None:
        grids, strides = [], []
        for s in (8, 16, 32):
            hs, ws = self.input_h // s, self.input_w // s
            yv, xv = np.meshgrid(np.arange(hs), np.arange(ws), indexing="ij")
            g = np.stack((xv, yv), axis=2).reshape(-1, 2)
            grids.append(g)
            strides.append(np.full((len(g), 1), s, dtype=np.float32))
        self._yolox_grids = np.concatenate(grids, axis=0).astype(np.float32)
        self._yolox_strides = np.concatenate(strides, axis=0).astype(np.float32)

    def _letterbox_center(self, img: np.ndarray) -> Tuple[np.ndarray, float, Tuple[int, int]]:
        h, w = img.shape[:2]
        scale = min(self.input_w / w, self.input_h / h)
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.input_h, self.input_w, 3), 114, dtype=np.uint8)
        top, left = (self.input_h - nh) // 2, (self.input_w - nw) // 2
        canvas[top:top + nh, left:left + nw] = resized
        return canvas, scale, (left, top)

    def _letterbox_topleft(self, img: np.ndarray) -> Tuple[np.ndarray, float]:
        h, w = img.shape[:2]
        scale = min(self.input_w / w, self.input_h / h)
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_LINEAR)
        canvas = np.full((self.input_h, self.input_w, 3), 114, dtype=np.uint8)
        canvas[:nh, :nw] = resized
        return canvas, scale

    def predict(self, img_bgr: np.ndarray, conf: float = 0.4, iou: float = 0.45) -> List[YoloDetection]:
        if img_bgr is None or img_bgr.size == 0:
            return []
        if self._format == "yolox":
            res = self._predict_yolox(img_bgr, conf, iou)
        elif self._format == "rfdetr":
            res = self._predict_rfdetr(img_bgr, conf, iou)
        else:
            res = self._predict_standard(img_bgr, conf, iou)
        try:
            import time as _t
            key = (id(img_bgr), tuple(img_bgr.shape), self._frame_sig(img_bgr))
            with self._cache_lock:
                self._recent_cache[key] = (_t.monotonic(), float(conf), list(res))
                self._recent_cache.move_to_end(key)
                while len(self._recent_cache) > CACHED_PICTURES:
                    self._recent_cache.popitem(last=False)
        except Exception:
            pass
        return res

    def predict_cached(self, img_bgr: np.ndarray, conf: float = 0.4, iou: float = 0.45) -> List[YoloDetection]:
        """Reuse raw detections if predict() already ran on this exact frame buffer moments ago."""
        if img_bgr is None or img_bgr.size == 0:
            return []
        try:
            import time as _t
            key = (id(img_bgr), tuple(img_bgr.shape), self._frame_sig(img_bgr))
            with self._cache_lock:
                c = self._recent_cache.get(key)
            if c is not None and (_t.monotonic() - c[0]) < 1.5 and c[1] <= float(conf) + 1e-6:
                return [d for d in c[2] if d.conf >= conf]
        except Exception:
            pass
        return self.predict(img_bgr, conf=conf, iou=iou)

    def _predict_yolox(self, img_bgr: np.ndarray, conf: float, iou: float) -> List[YoloDetection]:
        canvas, scale = self._letterbox_topleft(img_bgr)
        blob = np.ascontiguousarray(canvas.astype(np.float32).transpose(2, 0, 1)[None])
        with self._lock:
            out = self.session.run(None, {self.input_name: blob})[0][0]
        preds = out.copy()
        if self._yolox_grids is None or len(self._yolox_grids) != len(preds):
            return []
        preds[:, :2] = (preds[:, :2] + self._yolox_grids) * self._yolox_strides
        preds[:, 2:4] = np.exp(np.clip(preds[:, 2:4], -20.0, 20.0)) * self._yolox_strides
        scores = preds[:, 4:5] * preds[:, 5:]
        cls_ids = scores.argmax(axis=1)
        confs = scores[np.arange(len(scores)), cls_ids]
        keep = confs >= conf
        if not np.any(keep):
            return []
        boxes, confs, cls_ids = preds[keep, :4], confs[keep], cls_ids[keep]
        h, w = img_bgr.shape[:2]
        x1 = np.clip((boxes[:, 0] - boxes[:, 2] / 2.0) / scale, 0, w)
        y1 = np.clip((boxes[:, 1] - boxes[:, 3] / 2.0) / scale, 0, h)
        x2 = np.clip((boxes[:, 0] + boxes[:, 2] / 2.0) / scale, 0, w)
        y2 = np.clip((boxes[:, 1] + boxes[:, 3] / 2.0) / scale, 0, h)
        return self._nms_per_class(x1, y1, x2, y2, confs, cls_ids, conf, iou)

    def _predict_rfdetr(self, img_bgr: np.ndarray, conf: float, iou: float) -> List[YoloDetection]:
        rgb = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB)
        x = cv2.resize(rgb, (self.input_w, self.input_h), interpolation=cv2.INTER_LINEAR).astype(np.float32).transpose(2, 0, 1)[None]
        with self._lock:
            rows = self.session.run(["dets6"], {self.input_name: x})[0][0]
        rows = rows[rows[:, 4] >= conf]
        if not len(rows):
            return []
        h, w = img_bgr.shape[:2]
        x1 = np.clip(rows[:, 0] * w, 0, w)
        y1 = np.clip(rows[:, 1] * h, 0, h)
        x2 = np.clip(rows[:, 2] * w, 0, w)
        y2 = np.clip(rows[:, 3] * h, 0, h)
        confs = rows[:, 4]
        cls_ids = np.round(rows[:, 5]).astype(int)
        return self._nms_per_class(x1, y1, x2, y2, confs, cls_ids, conf, iou)

    def _predict_standard(self, img_bgr: np.ndarray, conf: float, iou: float) -> List[YoloDetection]:
        canvas, scale, (pad_x, pad_y) = self._letterbox_center(img_bgr)
        blob = cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB).astype(np.float32).transpose(2, 0, 1)[None] / 255.0
        with self._lock:
            out = self.session.run(None, {self.input_name: blob})[0]
        preds = np.squeeze(out, 0)                      # [4 + nc, N]
        if preds.shape[0] < preds.shape[1]:
            preds = preds.T                             # -> [N, 4 + nc]
        boxes, scores = preds[:, :4], preds[:, 4:]
        cls_ids = scores.argmax(axis=1)
        confs = scores[np.arange(len(scores)), cls_ids]
        keep = confs >= conf
        if not np.any(keep):
            return []
        boxes, confs, cls_ids = boxes[keep], confs[keep], cls_ids[keep]

        x1 = (boxes[:, 0] - boxes[:, 2] / 2 - pad_x) / scale
        y1 = (boxes[:, 1] - boxes[:, 3] / 2 - pad_y) / scale
        x2 = (boxes[:, 0] + boxes[:, 2] / 2 - pad_x) / scale
        y2 = (boxes[:, 1] + boxes[:, 3] / 2 - pad_y) / scale
        h, w = img_bgr.shape[:2]
        x1, x2 = np.clip(x1, 0, w), np.clip(x2, 0, w)
        y1, y2 = np.clip(y1, 0, h), np.clip(y2, 0, h)
        return self._nms_per_class(x1, y1, x2, y2, confs, cls_ids, conf, iou)

    def _nms_per_class(self, x1, y1, x2, y2, confs, cls_ids, conf: float, iou: float) -> List[YoloDetection]:
        results: List[YoloDetection] = []
        for c in np.unique(cls_ids):
            idx = np.where(cls_ids == c)[0]
            rects = [[float(x1[i]), float(y1[i]), float(x2[i] - x1[i]), float(y2[i] - y1[i])] for i in idx]
            kept = cv2.dnn.NMSBoxes(rects, [float(confs[i]) for i in idx], conf, iou)
            for k in np.array(kept).reshape(-1):
                i = idx[int(k)]
                results.append(YoloDetection(
                    int(c),
                    self.names.get(int(c), str(int(c))),
                    float(confs[i]),
                    (float(x1[i]), float(y1[i]), float(x2[i]), float(y2[i])),
                ))
        results.sort(key=lambda d: d.conf, reverse=True)
        return results


OnnxObjectDetector = YoloOnnxDetector

_SHARED_YOLOX_LOCK = threading.Lock()
_SHARED_YOLOX_INSTANCE: Optional[YoloOnnxDetector] = None
_SHARED_YOLOX_INIT = False


def get_shared_yolox_detector(
    model_path: Optional[Path] = None,
    intra_op_threads: int = 2,
) -> Optional[YoloOnnxDetector]:
    """Return a shared thread-safe YOLOX-s ONNX detector from models/yolox_s.onnx, or None."""
    global _SHARED_YOLOX_INSTANCE, _SHARED_YOLOX_INIT
    # One setting for every caller, whoever loads the shared detector first.
    intra_op_threads = int(os.environ.get("YOLOX_THREADS") or intra_op_threads)
    default_path = (Path(__file__).resolve().parent.parent / "models" / "yolox_s.onnx").resolve()
    target = Path(model_path).resolve() if model_path is not None else default_path
    if target != default_path:
        return YoloOnnxDetector(target, intra_op_threads=intra_op_threads) if target.exists() else None
    if _SHARED_YOLOX_INIT:
        return _SHARED_YOLOX_INSTANCE
    with _SHARED_YOLOX_LOCK:
        if _SHARED_YOLOX_INIT:
            return _SHARED_YOLOX_INSTANCE
        if default_path.exists():
            try:
                _SHARED_YOLOX_INSTANCE = YoloOnnxDetector(default_path, intra_op_threads=intra_op_threads)
                logger.info("Initialized shared YOLOX detector from %s", default_path)
            except Exception as exc:
                logger.warning("Failed to load shared YOLOX detector %s: %s", default_path, exc)
                _SHARED_YOLOX_INSTANCE = None
        _SHARED_YOLOX_INIT = True
        return _SHARED_YOLOX_INSTANCE
