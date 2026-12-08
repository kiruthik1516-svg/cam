"""
Shared person stage: find people first, then check PPE on each tracked person.

    frame -> frame-rate + motion gate -> pose model (tiled when people are small) -> size / exclusion filter
          -> tracker (ids, static look-alikes) -> per-track PPE checks on keypoint crops -> per-track verdict

The same class serves live cameras, archive imports and the plant analysis, so all three give the same
answers for the same footage. Nothing here is specific to a camera: per-camera settings come from
engine_v2/camera_profile.py and are relative to the frame size.

Usage:
    stage = PersonStage("cam-1", required_fn=lambda trk, shape: ["helmet", "vest"])
    for t, frame in frames:
        observations = stage.process(frame, t)          # people in this frame (may reuse the last result)
        for summary in stage.pop_finished(t):           # people who have left: final per-person verdict
            ...
    summaries = stage.finish()
"""

from __future__ import annotations

import logging
import statistics
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

import cv2
import numpy as np

from .camera_profile import CameraProfile, load_camera_profile
from .keypoint_crops import head_visible, torso_visible
from .person_tracker import PersonTrack, PersonTracker, _overlap_share
from .pose_onnx import PersonPose, detect_tiled, get_pose_runner
from .ppe_track import TrackPPE, TrackPPEVerdict

logger = logging.getLogger(__name__)

RequiredFn = Callable[[PersonTrack, Any], Optional[Sequence[str]]]


def is_grayscale(frame: np.ndarray, tol: float = 4.0) -> bool:
    """True for infrared / monochrome frames, where colour-based checks are meaningless."""
    if frame.ndim < 3 or frame.shape[2] == 1:
        return True
    step = max(1, min(frame.shape[:2]) // 64)
    s = frame[::step, ::step].astype(np.int16)
    return float(np.mean(np.abs(s[..., 0] - s[..., 1])) + np.mean(np.abs(s[..., 1] - s[..., 2]))) / 2 < tol


class MotionGate:
    """Relative motion check on a small grayscale copy (the threshold is a share of the frame)."""

    def __init__(self, frac: float):
        self.frac = frac
        self.prev: Optional[np.ndarray] = None

    def moved(self, frame: np.ndarray) -> bool:
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape[:2]
        scale = 160.0 / max(h, w)
        small = cv2.GaussianBlur(cv2.resize(gray, (max(1, int(w * scale)), max(1, int(h * scale))),
                                            interpolation=cv2.INTER_AREA), (3, 3), 0)
        prev, self.prev = self.prev, small
        if prev is None or prev.shape != small.shape:
            return True
        changed = np.count_nonzero(cv2.absdiff(prev, small) > 25)
        return changed > self.frac * small.size


@dataclass
class PersonObservation:
    track_id: int
    box: tuple
    conf: float
    head_visible: bool
    torso_visible: bool
    suppressed: bool                      # static look-alike / exclusion area: never alert
    static: bool
    frame_ppe: Optional[Dict[str, Any]] = None       # this frame's PPE check, when one ran
    verdict: Optional[TrackPPEVerdict] = None        # running per-track verdict so far
    hits: int = 1
    keypoints: Optional[np.ndarray] = None           # (17, 3) pixel COCO keypoints when available


@dataclass
class PersonSummary:
    track_id: int
    first_t: float
    last_t: float
    sightings: int
    best_box: tuple
    suppressed: bool
    static: bool
    excluded: bool
    max_height_frac: float
    ppe: Optional[TrackPPEVerdict] = None
    best_frame_t: Optional[float] = None
    still: bool = False                       # stood still for the static window (not necessarily a look-alike)
    head_ratio: Optional[float] = None        # share of sightings where the person's own head was found
    mean_score: float = 0.0                   # mean person score

    def to_dict(self) -> Dict[str, Any]:
        return {"track_id": self.track_id, "first_t": round(self.first_t, 3), "last_t": round(self.last_t, 3),
                "sightings": self.sightings, "best_box": [int(v) for v in self.best_box],
                "suppressed": self.suppressed, "static": self.static, "excluded": self.excluded,
                "still": self.still, "head_ratio": None if self.head_ratio is None else round(self.head_ratio, 3),
                "mean_score": round(self.mean_score, 3),
                "max_height_frac": round(self.max_height_frac, 3),
                "ppe": self.ppe.to_dict() if self.ppe else None}


@dataclass
class _TrackState:
    ppe: Optional[TrackPPE] = None
    last_eval_t: float = -1e9
    best_area: float = 0.0
    best_box: tuple = (0, 0, 0, 0)
    best_t: Optional[float] = None
    ever_static: bool = False
    ever_still: bool = False
    extra: Dict[str, Any] = field(default_factory=dict)


class PersonStage:
    def __init__(self, camera_id: str, profile: Optional[CameraProfile] = None, pose_runner: Any = None,
                 ppe_detector: Any = None, required_fn: Optional[RequiredFn] = None):
        self.camera_id = camera_id
        self.profile = profile or load_camera_profile(camera_id)
        if ppe_detector is None and (required_fn is not None or pose_runner is None):
            from .ppe_detector import get_ppe_detector
            ppe_detector = get_ppe_detector()
        self.ppe = ppe_detector
        # Who finds the people: a PPE model that sees whole frames (RF-DETR: person / head / vest) does it in the
        # same pass as PPE, avoiding a redundant person pass. Otherwise the Apache-2.0 YOLOX + RTMPose runner.
        self.frame_model = getattr(ppe_detector, "rfdetr", None) if pose_runner is None else None
        self.person_source = "ppe_model" if self.frame_model is not None else "pose"
        self.pose = pose_runner if pose_runner is not None else (None if self.frame_model is not None else get_pose_runner())
        self.required_fn = required_fn
        p = self.profile
        self.tracker = PersonTracker(max_gap_sec=p.track_max_gap_sec, min_iou=p.track_min_iou,
                                     static_window_sec=p.static_window_sec, static_max_move_frac=p.static_max_move_frac,
                                     exclusion_areas=p.exclusion_areas, static_spots=p.static_spots,
                                     static_max_head_ratio=p.static_max_head_ratio,
                                     static_max_mean_score=p.static_max_mean_score,
                                     static_exempt_mean_score=0.70)
        self.gate = MotionGate(p.motion_gate_frac)
        self.tiling: Optional[bool] = {"on": True, "off": False}.get(p.tiling)     # None = auto, undecided
        self._heights: List[float] = []
        self._state: Dict[int, _TrackState] = {}
        self._last_t: Optional[float] = None
        self._last_obs: List[PersonObservation] = []
        self.stats = {"frames_seen": 0, "frames_processed": 0, "frames_skipped_no_motion": 0, "grayscale_frames": 0}

    # ------------------------------------------------------------------ public state
    def state(self) -> Dict[str, Any]:
        """Learned per-camera state (tiling decision, remembered static spots) for saving into the profile."""
        return {"camera_id": self.camera_id, "person_source": self.person_source,
                "tiling": {True: "on", False: "off", None: "auto"}[self.tiling],
                "static_spots": [list(map(lambda v: round(v, 4), s)) for s in self.tracker.static_spots],
                "stats": dict(self.stats)}

    # ------------------------------------------------------------------ detection
    def _detect(self, frame: np.ndarray) -> List[PersonPose]:
        p = self.profile
        if self.frame_model is not None:
            # People from the PPE model's own pass (cached, so the per-person PPE checks reuse it). No body
            # keypoints: PPE visibility comes from the model (head found, vest found). Tiling is not applied here.
            h = frame.shape[0]
            people = [PersonPose(tuple(w.box), w.score, np.zeros((17, 3), np.float32), head_found=w.head_found)
                      for w in self.frame_model.analyse(frame)]
            if hasattr(self.frame_model, "low_persons"):
                people += [PersonPose(tuple(b), s, np.zeros((17, 3), np.float32), track_only=True)
                           for b, s in self.frame_model.low_persons(frame)]
            return [pp for pp in people if pp.height / h >= p.min_person_height_frac]
        if self.tiling:
            people = detect_tiled(self.pose.predict, frame, p.tiling_grid, p.tiling_overlap, p.pose_conf)
        else:
            people = self.pose.predict(frame, conf=p.pose_conf)
        for pp in people:
            if pp.head_found is None and pp.kpts is not None and len(pp.kpts) > 0:
                # Populate head_found only when pose keypoints were actually estimated (non-zero scores);
                # box-only stubs with all-zero keypoints preserve head_found=None.
                if float(np.max(pp.kpts[:, 2])) > 0.0:
                    pp.head_found = head_visible(pp.kpts, p.keypoint_conf)
        h = frame.shape[0]
        if self.tiling is None:                      # auto: learn whether people here are small
            self._heights += [pp.height / h for pp in people]
            if len(self._heights) >= p.tiling_decide_after:
                self.tiling = statistics.median(self._heights) < p.tiling_small_person_frac
                logger.info("camera %s: tiling %s (median person height %.1f%% of frame)", self.camera_id,
                            "on" if self.tiling else "off", 100 * statistics.median(self._heights))
        return [pp for pp in people if pp.height / h >= p.min_person_height_frac]

    # ------------------------------------------------------------------ PPE
    def _maybe_check_ppe(self, frame: np.ndarray, trk: PersonTrack, st: _TrackState, t: float, gray: bool):
        if self.required_fn is None or self.ppe is None:
            return None
        p = self.profile
        if t - st.last_eval_t < 0.9 * p.ppe_eval_interval_sec:      # 10 % slack for frame-timing jitter
            return None
        if st.ppe is not None and st.ppe.evaluations >= p.ppe_max_evals_per_track:
            return None
        required = self.required_fn(trk, frame.shape)
        if not required:
            return None
        if st.ppe is None:
            st.ppe = TrackPPE(required, absence_items=p.absence_items,
                              absence_min_visible_evals=p.absence_min_visible_evals)
        st.last_eval_t = t
        status = self.ppe.evaluate_person_ppe(frame, tuple(int(v) for v in trk.box),
                                              keypoints=trk.kpts, required_equipment=list(required),
                                              allow_color=not gray, keypoint_conf=p.keypoint_conf)
        vis = (status.details or {}).get("visible") or {}
        big_enough = (trk.box[3] - trk.box[1]) >= p.absence_min_person_px
        st.ppe.add(status, {"helmet": vis.get("helmet", True) and big_enough, "vest": vis.get("vest", True) and big_enough})
        return status.to_dict()

    # ------------------------------------------------------------------ main loop
    def process(self, frame: np.ndarray, t: float) -> List[PersonObservation]:
        """People in this frame. Frames arriving faster than process_fps reuse the previous result."""
        self.stats["frames_seen"] += 1
        p = self.profile
        # 10 % slack: frames arriving every 0.48 s must not halve a 2 fps target
        if self._last_t is not None and p.process_fps > 0 and t - self._last_t < 0.9 / p.process_fps:
            return self._last_obs
        self._last_t = t
        moved = self.gate.moved(frame)
        if not moved and not self.tracker.tracks:
            self.stats["frames_skipped_no_motion"] += 1
            self._last_obs = []
            return []
        self.stats["frames_processed"] += 1
        gray = is_grayscale(frame)
        if gray:
            self.stats["grayscale_frames"] += 1
        people = self._detect(frame)
        seen = self.tracker.update(people, frame.shape, t)
        obs = []
        for trk in seen:
            st = self._state.setdefault(trk.track_id, _TrackState())
            st.ever_static = st.ever_static or trk.static
            st.ever_still = st.ever_still or trk.still
            area = (trk.box[2] - trk.box[0]) * (trk.box[3] - trk.box[1])
            if area > st.best_area:
                st.best_area, st.best_box, st.best_t = area, tuple(int(v) for v in trk.box), t
            # no PPE on a frame where the track was only continued by a weak (track-only) detection
            # no PPE vote while another person covers this one: the crop would mix two people (2026-11-24: a tight
            # group gave an orange-vest worker a false "no vest")
            crowded = any(o is not trk and _overlap_share(trk.nbox, o.nbox) >= p.ppe_max_overlap for o in seen)
            frame_ppe = None if (trk.suppressed or trk.low_update or crowded) else self._maybe_check_ppe(frame, trk, st, t, gray)
            obs.append(PersonObservation(
                track_id=trk.track_id, box=tuple(int(v) for v in trk.box), conf=trk.conf,
                head_visible=head_visible(trk.kpts, p.keypoint_conf), torso_visible=torso_visible(trk.kpts, p.keypoint_conf),
                suppressed=trk.suppressed, static=trk.static, frame_ppe=frame_ppe,
                verdict=st.ppe.verdict() if st.ppe else None, hits=trk.hits, keypoints=trk.kpts))
        self._last_obs = obs
        return obs

    def _summarise(self, trk: PersonTrack) -> PersonSummary:
        st = self._state.pop(trk.track_id, _TrackState())
        static = trk.static or st.ever_static
        return PersonSummary(track_id=trk.track_id, first_t=trk.first_t, last_t=trk.last_t, sightings=trk.hits,
                             best_box=st.best_box, suppressed=trk.suppressed or static, static=static,
                             excluded=trk.excluded, max_height_frac=trk.max_height_frac,
                             ppe=st.ppe.verdict() if st.ppe else None, best_frame_t=st.best_t,
                             still=trk.still or st.ever_still, head_ratio=trk.head_ratio, mean_score=trk.mean_score)

    def pop_finished(self, t: float) -> List[PersonSummary]:
        """Final summaries of people who have left the view."""
        return [self._summarise(trk) for trk in self.tracker.pop_ended(t)]

    def finish(self) -> List[PersonSummary]:
        """Final summaries of everyone still tracked (end of a recording)."""
        return [self._summarise(trk) for trk in self.tracker.pop_all()]
