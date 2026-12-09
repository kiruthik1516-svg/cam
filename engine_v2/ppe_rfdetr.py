"""
PPE with RF-DETR (infra-intelligence/ppe-rfdetr-small, Apache-2.0) plus our retrained helmet decision.

One pass per frame finds people, heads and vests; each head is then classified helmet / no helmet; parts are
assigned to people (larger people first, so the person in front does not take the parts of the person behind).
Per person the result is tri-state, like the rest of the PPE code:
    helmet  True / False / None      vest  True / False / None (None = can't tell)

Files (models/, see models/README.md):
    ppe_rfdetr_small_v1.onnx    detector: [1,3,512,512] RGB 0-255 stretched (no letterbox) -> dets6 [1,300,6]
                                rows (x1,y1,x2,y2 normalised, score, class 0 person / 1 head / 2 vest); no NMS needed
    ppe_head_cls_v1_feat.onnx   head classifier with two extra outputs (DINOv2 feature, SVM score) so that the
                                retrained decision can use them; plain ppe_head_cls_v1.onnx also works
    ppe_helmet_lr_v1.npz        our retrained helmet decision (logistic regression on feature + SVM score),
                                optional; without it the original p_helmet >= 0.5 rule is used

Measured on the labelled PPE dataset (350 test images the model had not seen, 2026-11-21): people found 92 %;
no helmet reported 88 % (original 78 %), helmets worn reported missing 7 %; no vest reported 84 %, vests worn
reported missing 6 %. On the two test videos every person's per-person verdict was right.

The contract (sizes, crop rule, thresholds) is the model author's; the thresholds were chosen on their
validation split. This module re-implements it; the author's code is not used.
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

CLASSES = ("person", "head", "vest")
DETECT_FLOOR = 0.05      # rows below this score are dropped
PERSON_THR = 0.4         # a person
TRACK_LOW_THR = 0.15     # weaker person detections: only used to keep an existing track alive (ByteTrack idea)
PART_THR = 0.3           # a head / vest that may be assigned to a person
HELMET_THR = 0.5         # original classifier: p_helmet >= 0.5 means helmet
MIN_H = 64               # px: vest "off" only for people at least this tall whose head was found
HEAD_MERGE_IOU = 0.5
EDGE_FRAC = 0.01         # a box within 1 % of the frame border is "cut off" by the edge


def _edge_rule_default() -> str:
    """Frame-edge rule, PPE_EDGE_RULE = "vest" (default) | "all" | "off".

    "vest": a "no vest" for a person cut by the left / right frame edge, or by the bottom edge while only the upper
    body is in view (box less than 1.6x as tall as wide), becomes "can't tell": the vest may be out of view.
    Evidence so far (2026-11-23): on a close-up stock clip a worker whose vest was cut by the bottom edge got
    "no vest" for the whole track (voting cannot fix that); on the labelled photos the rule turned 24 correct
    "no vest" answers and 1 wrong one into "can't tell". To be re-checked on real CCTV (plant test set).
    "all" also does this for heads at the edge: on the photos that turned ~37 correct and ~2 wrong answers into
    "can't tell", so it is not the default."""
    v = os.environ.get("PPE_EDGE_RULE", "vest").strip().lower()
    if v in ("0", "off", "false", "no", "none"):
        return "off"
    if v in ("1", "on", "true", "yes", "all"):
        return "all"
    return "vest"

DETECTOR_FILE = "ppe_rfdetr_small_v1.onnx"
HEAD_CLS_FILES = ("ppe_head_cls_v1_feat.onnx", "ppe_head_cls_v1.onnx")
HELMET_HEAD_FILE = "ppe_helmet_lr_v1.npz"
VEST_CHECK_FILE = "ppe_vest_lr_v1.npz"       # optional: is a detected vest box really a hi-vis vest?
# The vest check never rejects a box that is clearly hi-vis coloured (share of fluorescent orange / yellow-green
# pixels in its inner part). On the plant camera the check alone rejected a real orange vest in a crowded scene
# (p 0.06, hi-vis share 0.32); teal / dark shirts it rightly rejected had a share of 0.00. On the labelled test
# images the veto costs 4 of 22 rejected false vest boxes.
VEST_HIVIS_VETO = float(os.environ.get("PPE_VEST_HIVIS_VETO", "0.2"))
# A vest box the detector itself is this sure about is never rejected by the vest check. On the plant camera
# (2026-11-25) the check rejected real orange vests seen from the side (p 0.04-0.30, orange share 0.00-0.18) at detector
# scores 0.55-0.94, while the teal / blue shirts it was added for all scored <= 0.73. Labelled photos: 1 more wrong
# "vest" out of 32 for 1 more real vest kept.
VEST_KEEP_SCORE = float(os.environ.get("PPE_VEST_KEEP_SCORE", "0.8"))


def hivis_share(rgb: np.ndarray, box) -> float:
    """Share of fluorescent orange / yellow-green pixels in the inner 60 % of an [x, y, w, h] box."""
    x, y, bw, bh = box
    x1, y1, x2, y2 = int(x + 0.2 * bw), int(y + 0.2 * bh), int(x + 0.8 * bw), int(y + 0.8 * bh)
    c = rgb[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
    if c.size == 0:
        return 0.0
    hsv = cv2.cvtColor(c, cv2.COLOR_RGB2HSV)
    orange = cv2.inRange(hsv, np.array([5, 140, 140], np.uint8), np.array([22, 255, 255], np.uint8))
    lime = cv2.inRange(hsv, np.array([28, 120, 150], np.uint8), np.array([45, 255, 255], np.uint8))
    return float(cv2.countNonZero(orange | lime)) / float(c.shape[0] * c.shape[1])


from .inference_runtime import OpenVinoSessionWrapper, create_onnx_session


def _OpenVinoSession(path: Path, device: str):
    return OpenVinoSessionWrapper(path, device)


def _make_session(path: Path, threads: int):
    """CUDA / OpenVINO (Intel iGPU) / CPU selector; honors PPE_RUNTIME=openvino & PPE_DEVICE=GPU|CPU."""
    rt = os.environ.get("PPE_RUNTIME")
    dev = os.environ.get("PPE_DEVICE")
    return create_onnx_session(
        path,
        runtime=rt.strip().lower() if rt else None,
        device=dev.strip().upper() if dev else None,
        threads=threads,
    )


@dataclass
class Worker:
    box: Tuple[float, float, float, float]            # x1, y1, x2, y2 frame pixels
    score: float
    helmet: Optional[bool] = None
    vest: Optional[bool] = None
    p_helmet: Optional[float] = None                  # helmet probability used for the decision
    head_box: Optional[Tuple[float, float, float, float]] = None
    vest_box: Optional[Tuple[float, float, float, float]] = None
    vest_score: Optional[float] = None
    head_found: bool = False                          # a detected head (not the stand-in) was assigned
    notes: List[str] = field(default_factory=list)

    @property
    def height(self) -> float:
        return self.box[3] - self.box[1]


# ---------------------------------------------------------------------------------------------- geometry
def _iou_xywh(a, b) -> float:
    iw = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    i = iw * ih
    return i / (a[2] * a[3] + b[2] * b[3] - i + 1e-9)


def _centre(b) -> Tuple[float, float]:
    return b[0] + b[2] / 2, b[1] + b[3] / 2


def _inside(pt, box, top=0.0, bottom=1.0, pad=0.1) -> bool:
    """Point inside the vertical band top..bottom of a person box (10 % slack left, right and above)."""
    x, y, w, h = box
    cx, cy = pt
    return x - pad * w <= cx <= x + (1 + pad) * w and y + top * h - pad * h <= cy <= y + bottom * h


def _xyxy(b) -> Tuple[float, float, float, float]:
    return (b[0], b[1], b[0] + b[2], b[1] + b[3])


def merge_heads(dets: List[dict]) -> List[dict]:
    heads = sorted([d for d in dets if d["label"] == "head"], key=lambda d: -d["score"])
    keep: List[dict] = []
    for d in heads:
        if all(_iou_xywh(d["box"], k["box"]) <= HEAD_MERGE_IOU for k in keep):
            keep.append(d)
    return [d for d in dets if d["label"] != "head"] + keep


def fallback_heads(dets: List[dict]) -> List[dict]:
    """A head box for people without a detected head: a square at the top centre of the person box."""
    heads = [d for d in dets if d["label"] == "head" and d["score"] >= PART_THR]
    add = []
    for p in dets:
        if p["label"] != "person" or p["score"] < PERSON_THR or p["box"][3] < MIN_H:
            continue
        if any(_inside(_centre(h["box"]), p["box"], 0.0, 0.35) for h in heads):
            continue
        x, y, w, h = p["box"]
        s = min(w * 0.7, h * 0.2)
        add.append({"label": "head", "box": [x + w / 2 - s / 2, y, s, s], "score": PART_THR, "fallback": True})
    return add


def crop_head(rgb: np.ndarray, box) -> np.ndarray:
    """224x224 RGB float crop: square of side max(w,h)*1.3 around the head, black outside the frame, bicubic."""
    x, y, w, h = box
    s = max(w, h) * 1.3
    cx, cy = x + w / 2, y + h / 2
    l, t, r, b = int(cx - s / 2), int(cy - s / 2), int(cx + s / 2), int(cy + s / 2)
    H, W = rgb.shape[:2]
    canvas = np.zeros((max(1, b - t), max(1, r - l), 3), np.uint8)
    sl, st, sr, sb = max(0, l), max(0, t), min(W, r), min(H, b)
    if sr > sl and sb > st:
        canvas[st - t:sb - t, sl - l:sr - l] = rgb[st:sb, sl:sr]
    try:
        from PIL import Image                      # the model was trained with PIL's bicubic resize
        return np.asarray(Image.fromarray(canvas).resize((224, 224), Image.BICUBIC), dtype=np.float32)
    except ImportError:
        return cv2.resize(canvas, (224, 224), interpolation=cv2.INTER_CUBIC).astype(np.float32)


def _real_head_below_default() -> float:
    """PPE_REAL_HEAD_BELOW (default 0.7): for "people" with a person score below this, helmet verdicts and
    "no vest" need a head the model actually found (not the stand-in at the top of the box). 0 = never, 1 = always.

    Why: on the plant camera (2026-11-23) a white water tank was taken for a person 5 times in 180 frames
    (person score 0.41-0.48, no head found), each time getting "no helmet, no vest", i.e. a false violation.
    Requiring a found head for everyone removed those, but also ~13 correct "no helmet" verdicts for real
    workers whose head sits at the frame edge (person scores mostly 0.83-0.94), and on the labelled photos cut
    "no helmet" 88 % -> 84 % and "no vest" 78 % -> 73 %. Low-confidence "people" are where look-alikes are."""
    v = os.environ.get("PPE_REAL_HEAD_BELOW", "0.7").strip().lower()
    if v in ("off", "never", "no", "false"):
        return 0.0
    if v in ("on", "always", "yes", "true"):
        return 1.01
    try:
        return float(v)
    except ValueError:
        return 0.7


def assign_parts(dets: List[dict], frame_shape, edge_rule: Optional[str] = None,
                 real_head_below: Optional[float] = None) -> List[Worker]:
    """Heads (with helmet_on / p) and vests -> people. Larger people first; each part used once."""
    mode = _edge_rule_default() if edge_rule is None else edge_rule
    real_head_below = _real_head_below_default() if real_head_below is None else real_head_below
    head_rule, vest_rule = mode == "all", mode in ("all", "vest")
    H, W = frame_shape[:2]
    persons = [d for d in dets if d["label"] == "person" and d["score"] >= PERSON_THR]
    parts = [d for d in dets if d["label"] != "person" and d["score"] >= PART_THR]
    used: set = set()
    out: List[Worker] = []
    ex, ey = EDGE_FRAC * W, EDGE_FRAC * H
    for p in sorted(persons, key=lambda d: -d["box"][3]):
        heads = [(i, d) for i, d in enumerate(parts) if d["label"] == "head" and i not in used
                 and _inside(_centre(d["box"]), p["box"], 0.0, 0.35)]
        vests = [(i, d) for i, d in enumerate(parts) if d["label"] == "vest" and i not in used
                 and _inside(_centre(d["box"]), p["box"], 0.15, 0.75)]
        rejected = [v for v in vests if not v[1].get("vest_ok", True)]
        vests = [v for v in vests if v[1].get("vest_ok", True)]   # boxes the vest check judged not a hi-vis vest
        w = Worker(box=_xyxy(p["box"]), score=p["score"])
        if rejected and not vests:
            w.notes.append("vest box rejected by vest check")
        real_head = False
        real_only = p["score"] < real_head_below          # low-confidence "person": could be a look-alike
        if heads:
            i, d = max(heads, key=lambda t: t[1]["score"])
            used.add(i)
            w.head_box = _xyxy(d["box"])
            real_head = not d.get("fallback", False)
            w.head_found = real_head
            if "helmet_on" in d and (real_head or not real_only):
                w.helmet, w.p_helmet = bool(d["helmet_on"]), d.get("p")
            elif "helmet_on" in d:
                w.notes.append("no head found")
            # head cut by the frame edge (walking in or out of view): too little of it to judge
            hx1, hy1, hx2, _ = w.head_box
            if head_rule and w.helmet is not None and (hx1 <= ex or hy1 <= ey or hx2 >= W - ex):
                w.helmet = None
                w.notes.append("head at frame edge")
        if vests:
            i, d = max(vests, key=lambda t: t[1]["score"])
            used.add(i)
            w.vest, w.vest_box, w.vest_score = True, _xyxy(d["box"]), d["score"]
        elif p["box"][3] >= MIN_H and heads and (real_head or not real_only):
            w.vest = False                               # tall enough and head visible, but no vest found
        if vest_rule and w.vest is False:
            bw, bh = w.box[2] - w.box[0], w.box[3] - w.box[1]
            side_cut = w.box[0] <= ex or w.box[2] >= W - ex
            upper_body_cut = w.box[3] >= H - ey and bh < 1.6 * bw   # only head and shoulders in view
            if side_cut or upper_body_cut:
                w.vest = None                            # the vest may be out of view
                w.notes.append("body at frame edge")
        out.append(w)
    return out


# ---------------------------------------------------------------------------------------------- model
class RfdetrPPE:
    def __init__(self, detector_path: Path, head_cls_path: Optional[Path] = None,
                 helmet_head_path: Optional[Path] = None, threads: int = 2,
                 vest_check_path: Optional[Path] = None):
        self.detector_path = Path(detector_path)
        self.det = _make_session(self.detector_path, threads)
        self.cls = None
        self.cls_has_features = False
        self.head_cls_path = Path(head_cls_path) if head_cls_path else None
        if head_cls_path is not None:
            self.cls = _make_session(self.head_cls_path, threads)
            names = {o.name for o in self.cls.get_outputs()}
            self.cls_has_features = {"/Div_2_output_0", "/Add_1_output_0"} <= names
        self.helmet_head: Optional[Dict[str, Any]] = None
        self.helmet_head_path = Path(helmet_head_path) if helmet_head_path else None
        if helmet_head_path is not None and self.cls_has_features:
            z = np.load(str(helmet_head_path), allow_pickle=False)       # plain arrays only
            self.helmet_head = {k: z[k] for k in ("w", "dec_mu", "dec_sd", "threshold")}
        elif helmet_head_path is not None:
            logger.warning("Retrained helmet decision %s needs the feature-output head classifier; using the original rule",
                           helmet_head_path)
        self.vest_check: Optional[Dict[str, Any]] = None
        self.vest_check_path = Path(vest_check_path) if vest_check_path else None
        if vest_check_path is not None and self.cls_has_features:
            z = np.load(str(vest_check_path), allow_pickle=False)        # plain arrays only
            self.vest_check = {k: z[k] for k in ("w", "threshold")}
        self._cache: "OrderedDict[bytes, List[Worker]]" = OrderedDict()
        self._lock = threading.Lock()

    @classmethod
    def from_sessions(cls_, det_session, cls_session=None, helmet_head: Optional[Dict[str, Any]] = None,
                      vest_check: Optional[Dict[str, Any]] = None) -> "RfdetrPPE":
        """Build around existing (e.g. test) sessions instead of model files."""
        self = cls_.__new__(cls_)
        self.detector_path = Path("<session>")
        self.det, self.cls, self.head_cls_path, self.helmet_head_path = det_session, cls_session, None, None
        names = {o.name for o in cls_session.get_outputs()} if cls_session is not None else set()
        self.cls_has_features = {"/Div_2_output_0", "/Add_1_output_0"} <= names
        self.helmet_head = helmet_head if self.cls_has_features else None
        self.vest_check = vest_check if self.cls_has_features else None
        self.vest_check_path = None
        self._cache, self._lock = OrderedDict(), threading.Lock()
        return self

    @property
    def helmet_rule(self) -> str:
        if self.cls is None:
            return "none (no head classifier)"
        return "retrained" if self.helmet_head is not None else "original"

    def _detect(self, rgb: np.ndarray) -> List[dict]:
        h, w = rgb.shape[:2]
        x = cv2.resize(rgb, (512, 512), interpolation=cv2.INTER_LINEAR).astype(np.float32).transpose(2, 0, 1)[None]
        rows = self.det.run(["dets6"], {"image": x})[0][0]
        rows = rows[rows[:, 4] >= DETECT_FLOOR]
        rows = rows[np.argsort(-rows[:, 4], kind="stable")]
        return [{"label": CLASSES[int(round(c))], "box": [float(x1 * w), float(y1 * h), float((x2 - x1) * w), float((y2 - y1) * h)],
                 "score": float(s)} for x1, y1, x2, y2, s, c in rows if 0 <= int(round(c)) < len(CLASSES)]

    def _classify_heads(self, rgb: np.ndarray, heads: List[dict]) -> None:
        if self.cls is None or not heads:
            return
        outputs = ["p_helmet", "/Div_2_output_0", "/Add_1_output_0"] if self.cls_has_features else ["p_helmet"]
        for k in range(0, len(heads), 16):
            chunk = heads[k:k + 16]
            batch = np.stack([crop_head(rgb, d["box"]) for d in chunk]).transpose(0, 3, 1, 2)
            res = self.cls.run(outputs, {"image": batch})
            for j, d in enumerate(chunk):
                p_orig = float(np.ravel(res[0])[j])
                if self.helmet_head is not None:
                    hh = self.helmet_head
                    x = np.concatenate([np.asarray(res[1][j], np.float64),
                                        [(float(np.ravel(res[2])[j]) - float(hh["dec_mu"])) / float(hh["dec_sd"])], [1.0]])
                    p = float(1 / (1 + np.exp(-(x @ hh["w"]))))
                    d["p"], d["helmet_on"] = p, p >= float(hh["threshold"])
                else:
                    d["p"], d["helmet_on"] = p_orig, p_orig >= HELMET_THR

    def _check_vests(self, rgb: np.ndarray, vests: List[dict]) -> None:
        """Vest check (ppe_vest_lr_v1.npz): DINOv2 feature of the vest box -> is it really a hi-vis vest?
        Rejected boxes get vest_ok=False and are not counted as a vest. Without the file every box counts."""
        if self.vest_check is None or self.cls is None or not vests:
            return
        w, thr = self.vest_check["w"], float(self.vest_check["threshold"])
        for k in range(0, len(vests), 16):
            chunk = vests[k:k + 16]
            batch = np.stack([crop_head(rgb, d["box"]) for d in chunk]).transpose(0, 3, 1, 2)
            feats = self.cls.run(["/Div_2_output_0"], {"image": batch})[0]
            for d, f in zip(chunk, feats):
                p = float(1 / (1 + np.exp(-(np.concatenate([np.asarray(f, np.float64), [1.0]]) @ w))))
                hv = hivis_share(rgb, d["box"])
                d["p_vest"], d["hivis"] = p, hv
                d["vest_ok"] = p >= thr or hv >= VEST_HIVIS_VETO or float(d.get("score", 0.0)) >= VEST_KEEP_SCORE

    def analyse(self, frame_bgr: np.ndarray) -> List[Worker]:
        """All people in a BGR frame with helmet / vest verdicts. Results are cached per frame content, so
        several callers asking about different people in the same frame share one model pass."""
        return self._analyse_cached(frame_bgr)[0]

    def low_persons(self, frame_bgr: np.ndarray) -> List[Tuple[Tuple[float, float, float, float], float]]:
        """(box xyxy, score) of weaker person detections (TRACK_LOW_THR <= score < PERSON_THR) in this frame:
        for keeping existing tracks alive through partial occlusion only (no PPE verdicts)."""
        return self._analyse_cached(frame_bgr)[1]

    def _analyse_cached(self, frame_bgr: np.ndarray):
        key = hashlib.blake2b(np.ascontiguousarray(frame_bgr[::8, ::8]).tobytes() + str(frame_bgr.shape).encode(),
                              digest_size=16).digest()
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
        dets = merge_heads(self._detect(rgb))
        dets = dets + fallback_heads(dets)
        # Helmet / vest verdicts cost a DINOv2 pass per head and vest; skip them when no PPE rule can use them
        # (PPE_LAZY_CLASSIFY=1 and no enabled rule). People, heads and tracks do not depend on them.
        if _classification_needed():
            self._classify_heads(rgb, [d for d in dets if d["label"] == "head" and d["score"] >= PART_THR])
            self._check_vests(rgb, [d for d in dets if d["label"] == "vest" and d["score"] >= PART_THR])
        workers = assign_parts(dets, frame_bgr.shape)
        low = [(_xyxy(d["box"]), d["score"]) for d in dets
               if d["label"] == "person" and TRACK_LOW_THR <= d["score"] < PERSON_THR]
        with self._lock:
            self._cache[key] = (workers, low)
            while len(self._cache) > 8:
                self._cache.popitem(last=False)
        return workers, low


def match_worker(workers: Sequence[Worker], person_box, keypoints: Optional[np.ndarray] = None) -> Optional[Worker]:
    """The detected person that a caller's person box refers to.

    Preference: a worker whose head contains the caller's head keypoints; else the best box overlap (IoU >= 0.3)."""
    if not workers:
        return None
    if keypoints is not None:
        k = np.asarray(keypoints, dtype=np.float32).reshape(-1, 3)
        head = [(float(x), float(y)) for x, y, c in k[:5] if c >= 0.35]
        if head:
            hx, hy = float(np.mean([p[0] for p in head])), float(np.mean([p[1] for p in head]))
            for w in workers:
                if w.head_box and w.head_box[0] <= hx <= w.head_box[2] and w.head_box[1] <= hy <= w.head_box[3]:
                    return w

    def iou(a, b):
        i = max(0.0, min(a[2], b[2]) - max(a[0], b[0])) * max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
        u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
        return i / u if u > 0 else 0.0
    best = max(workers, key=lambda w: iou(w.box, person_box))
    return best if iou(best.box, person_box) >= 0.3 else None


def _classification_needed() -> bool:
    try:
        from .ppe_policy import ppe_classification_needed
        return ppe_classification_needed()
    except Exception:
        return True


def is_rfdetr_model(path: Optional[Path]) -> bool:
    return path is not None and "rfdetr" in Path(path).name.lower()


def load_rfdetr(detector_path: Path, threads: int = 2) -> RfdetrPPE:
    """Detector plus companion files from the same folder (or PPE_HEAD_CLS_PATH / PPE_HELMET_HEAD_PATH)."""
    folder = Path(detector_path).parent
    # file names only: the companions must sit next to the detector (models/), never elsewhere
    head = Path(os.environ.get("PPE_HEAD_CLS_PATH", "")).name
    head_path = (folder / head) if head else next((folder / f for f in HEAD_CLS_FILES if (folder / f).is_file()), None)
    if head_path is not None and not head_path.is_file():
        head_path = None
    hh = Path(os.environ.get("PPE_HELMET_HEAD_PATH", HELMET_HEAD_FILE)).name
    hh_path = folder / hh if hh and (folder / hh).is_file() else None
    if head_path is None:
        logger.warning("RF-DETR PPE: no head classifier found next to %s; helmets will be 'can't tell'", detector_path)
    vc = Path(os.environ.get("PPE_VEST_CHECK_PATH", VEST_CHECK_FILE)).name
    vc_path = folder / vc if vc and vc.lower() not in ("off", "none") and (folder / vc).is_file() else None
    return RfdetrPPE(detector_path, head_path, hh_path, threads=threads, vest_check_path=vc_path)
