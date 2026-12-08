"""
Person tracker for the person stage: keeps one id per person across frames, and flags static look-alikes.

All geometry is normalised by the frame size, so the same settings work at any resolution.

Static look-alikes: in Phase 0 a wall poster, roadside movie posters and bags were found as "people" on every
kind of camera, and an orange poster even passed the vest colour check. A track whose box has not moved or
changed size by more than `static_max_move_frac` of the frame diagonal for `static_window_sec` is marked
static. Static tracks are still reported, but callers must never raise alerts for them. The spot is
remembered, so the same poster is suppressed immediately the next time it is found, until it moves.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .pose_onnx import PersonPose, iou

NormBox = Tuple[float, float, float, float]


def normalise(box, frame_shape) -> NormBox:
    h, w = frame_shape[:2]
    return (box[0] / w, box[1] / h, box[2] / w, box[3] / h)


@dataclass
class PersonTrack:
    track_id: int
    box: Tuple[float, float, float, float]       # frame pixels (latest)
    nbox: NormBox                                 # normalised (latest)
    kpts: np.ndarray = field(repr=False)
    conf: float = 0.0
    first_t: float = 0.0
    last_t: float = 0.0
    hits: int = 1
    still: bool = False                           # has not moved for the static window (real people do this too)
    static: bool = False                          # still AND looks like a look-alike (see PersonTracker)
    on_static_spot: bool = False                  # started on a remembered static spot and has not moved yet
    excluded: bool = False                        # inside an exclusion area from the camera profile
    history: List[Tuple[float, NormBox]] = field(default_factory=list, repr=False)
    max_height_frac: float = 0.0
    vel: Tuple[float, float] = (0.0, 0.0)         # centre velocity (normalised units per second), for prediction
    low_update: bool = False                      # last update came from a weak (track-only) detection
    head_seen: int = 0                            # sightings where the detector found this person's own head
    head_checked: int = 0                         # sightings where that was known (0 = no head information)
    score_sum: float = 0.0                        # sum of person scores over sightings

    @property
    def head_ratio(self) -> Optional[float]:
        return self.head_seen / self.head_checked if self.head_checked else None

    @property
    def mean_score(self) -> float:
        return self.score_sum / max(1, self.hits)

    @property
    def suppressed(self) -> bool:
        """True when no alert may be raised for this track."""
        return self.static or self.on_static_spot or self.excluded

    @property
    def duration(self) -> float:
        return self.last_t - self.first_t


def _centre(b: NormBox) -> Tuple[float, float]:
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def _movement(a: NormBox, b: NormBox, aspect: float) -> float:
    """Centre shift plus size change between two normalised boxes, in units of the frame diagonal."""
    diag = math.hypot(1.0, aspect)                  # normalised diagonal (x in widths, y in heights*aspect)
    (ax, ay), (bx, by) = _centre(a), _centre(b)
    shift = math.hypot(ax - bx, (ay - by) * aspect)
    size = abs((a[3] - a[1]) - (b[3] - b[1])) * aspect + abs((a[2] - a[0]) - (b[2] - b[0]))
    return (shift + size) / diag


class PersonTracker:
    def __init__(self, max_gap_sec: float = 2.0, min_iou: float = 0.25, static_window_sec: float = 20.0,
                 static_max_move_frac: float = 0.01, exclusion_areas: Sequence[NormBox] = (),
                 static_spots: Sequence[NormBox] = (), static_max_head_ratio: float = 0.5,
                 static_max_mean_score: float = 0.6, static_exempt_mean_score: Optional[float] = None):
        self.max_gap_sec = max_gap_sec
        self.min_iou = min_iou
        self.static_window_sec = static_window_sec
        self.static_max_move_frac = static_max_move_frac
        # A still track is only a look-alike when the detector rarely finds its head or is unsure it is a person.
        # On the plant camera (2026-11-23) the old "still for 20 s" rule suppressed 13 real workers (standing at a
        # machine, sitting near the camera) and 1 water tank.
        self.static_max_head_ratio = static_max_head_ratio
        self.static_max_mean_score = static_max_mean_score
        # When set, tracks whose mean detection score meets this threshold are never flagged as static
        # look-alikes even if they sit still at a desk with head keypoints temporarily occluded.
        self.static_exempt_mean_score = static_exempt_mean_score
        self.exclusion_areas = [tuple(b) for b in exclusion_areas]
        self.static_spots: List[NormBox] = [tuple(b) for b in static_spots]
        self.tracks: Dict[int, PersonTrack] = {}
        self._next_id = 1
        self._aspect = 9 / 16

    # ------------------------------------------------------------------ helpers
    def _in_exclusion(self, nb: NormBox) -> bool:
        return any(_overlap_share(nb, ex) >= 0.6 for ex in self.exclusion_areas)

    def _on_static_spot(self, nb: NormBox) -> bool:
        return any(iou(nb, s) >= 0.6 for s in self.static_spots)

    def _remember_static(self, nb: NormBox) -> None:
        if not any(iou(nb, s) >= 0.5 for s in self.static_spots):
            self.static_spots.append(nb)

    def _predict(self, trk: PersonTrack, t: float) -> NormBox:
        """Where the track should be now: last box moved by its centre velocity (size unchanged)."""
        dt = min(max(0.0, t - trk.last_t), self.max_gap_sec)
        dx, dy = trk.vel[0] * dt, trk.vel[1] * dt
        b = trk.nbox
        return (b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy)

    @staticmethod
    def _apply(trk: PersonTrack, p: PersonPose, nb: NormBox, t: float, low: bool) -> None:
        dt = t - trk.last_t
        if dt > 0:
            (ox, oy), (nx, ny) = _centre(trk.nbox), _centre(nb)
            v = ((nx - ox) / dt, (ny - oy) / dt)
            trk.vel = (0.5 * trk.vel[0] + 0.5 * v[0], 0.5 * trk.vel[1] + 0.5 * v[1])
        trk.box, trk.nbox, trk.last_t, trk.low_update = tuple(p.box), nb, t, low
        if not low:
            trk.kpts, trk.conf = p.kpts, p.conf

    @staticmethod
    def _note_evidence(trk: PersonTrack, p: PersonPose) -> None:
        trk.score_sum += float(p.conf)
        found = getattr(p, "head_found", None)
        if found is not None:
            trk.head_checked += 1
            trk.head_seen += int(bool(found))

    def _update_static(self, trk: PersonTrack, t: float) -> None:
        trk.history.append((t, trk.nbox))
        # keep only what the static window needs (plus one sample older than the window)
        while len(trk.history) > 2 and trk.history[1][0] <= t - self.static_window_sec:
            trk.history.pop(0)
        window = [b for ts, b in trk.history if ts >= t - self.static_window_sec]
        moved = max((_movement(trk.nbox, b, self._aspect) for b in window), default=0.0) > self.static_max_move_frac
        if trk.on_static_spot and moved:
            trk.on_static_spot = False
        long_enough = trk.history[0][0] <= t - self.static_window_sec
        if long_enough and not moved:
            trk.still = True
        elif moved:
            trk.still = False
        if self.static_exempt_mean_score is not None and trk.mean_score >= self.static_exempt_mean_score:
            look_alike = False
        elif trk.head_checked == 0:
            look_alike = trk.still                 # no head information (pose model): stillness alone, as before
        else:
            # Headless only counts when the box is not cut by the frame edge: on the plant camera every real person
            # tracked "still and headless" was standing next to the camera, cut by the bottom / side edge (their
            # head outside the box, or the box being just a head), while the look-alike (a water tank) was not.
            nb = trk.nbox
            at_edge = nb[0] <= 0.01 or nb[1] <= 0.01 or nb[2] >= 0.99 or nb[3] >= 0.99
            headless = trk.head_ratio < self.static_max_head_ratio and not at_edge
            look_alike = trk.still and (headless or trk.mean_score < self.static_max_mean_score)
        if look_alike and not trk.static:
            self._remember_static(trk.nbox)
        trk.static = look_alike

    # ------------------------------------------------------------------ update
    def update(self, people: Sequence[PersonPose], frame_shape, t: float) -> List[PersonTrack]:
        """Match this frame's people to tracks; returns the tracks seen in this frame."""
        h, w = frame_shape[:2]
        self._aspect = h / w if w else self._aspect
        dets = [(p, normalise(p.box, frame_shape)) for p in people]
        live = [trk for trk in self.tracks.values() if t - trk.last_t <= self.max_gap_sec]
        pred = {trk.track_id: self._predict(trk, t) for trk in live}

        # ByteTrack idea, round 1: normal detections against each track's PREDICTED position (constant velocity),
        # greedy by IoU, falling back to centre distance relative to the person's height.
        pairs = []
        for di, (p, nb) in enumerate(dets):
            if p.track_only:
                continue
            for trk in live:
                pb = pred[trk.track_id]
                # A wrong velocity guess must not break a good match: take the better of "stayed put" and "moved on".
                if iou(nb, trk.nbox) > iou(nb, pb):
                    pb = trk.nbox
                score = iou(nb, pb)
                if score < self.min_iou:
                    (cx, cy), (tx, ty) = _centre(nb), _centre(pb)
                    ph = max(nb[3] - nb[1], pb[3] - pb[1], 1e-6)
                    dist = math.hypot((cx - tx) / self._aspect, cy - ty) / ph
                    if dist > 0.5:
                        continue
                    score = 0.5 * (1 - dist) * self.min_iou     # always ranks below a real IoU match
                pairs.append((score, di, trk.track_id))
        pairs.sort(reverse=True)
        used_d, used_t, seen = set(), set(), []
        for _, di, tid in pairs:
            if di in used_d or tid in used_t:
                continue
            used_d.add(di)
            used_t.add(tid)
            p, nb = dets[di]
            trk = self.tracks[tid]
            self._apply(trk, p, nb, t, low=False)
            trk.hits += 1
            self._note_evidence(trk, p)
            seen.append(trk)
        # Round 2: weak (track-only) detections may continue the remaining tracks (partly hidden people), with a
        # stricter overlap; they never start a track.
        pairs = sorted(((iou(nb, pred[trk.track_id]), di, trk.track_id) for di, (p, nb) in enumerate(dets)
                        if p.track_only for trk in live if trk.track_id not in used_t), reverse=True)
        for score, di, tid in pairs:
            if score < 0.3 or di in used_d or tid in used_t:
                continue
            used_d.add(di)
            used_t.add(tid)
            p, nb = dets[di]
            trk = self.tracks[tid]
            self._apply(trk, p, nb, t, low=True)
            seen.append(trk)
        for di, (p, nb) in enumerate(dets):
            if di in used_d or p.track_only:
                continue
            trk = PersonTrack(self._next_id, tuple(p.box), nb, p.kpts, p.conf, first_t=t, last_t=t)
            trk.on_static_spot = self._on_static_spot(nb)
            self._note_evidence(trk, p)
            self._next_id += 1
            self.tracks[trk.track_id] = trk
            seen.append(trk)
        for trk in seen:
            trk.excluded = self._in_exclusion(trk.nbox)
            trk.max_height_frac = max(trk.max_height_frac, trk.nbox[3] - trk.nbox[1])
            self._update_static(trk, t)
        return seen

    def pop_ended(self, t: float) -> List[PersonTrack]:
        """Tracks not seen for longer than max_gap_sec (removed from the tracker)."""
        ended = [trk for trk in self.tracks.values() if t - trk.last_t > self.max_gap_sec]
        for trk in ended:
            del self.tracks[trk.track_id]
        return ended

    def pop_all(self) -> List[PersonTrack]:
        ended = list(self.tracks.values())
        self.tracks.clear()
        return ended


def _overlap_share(a: NormBox, b: NormBox) -> float:
    """Share of box a that lies inside box b."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max(1e-9, (a[2] - a[0]) * (a[3] - a[1]))
    return ix * iy / area
