"""Person-first stage: keypoint crops, pose tiling merge, tracker + static look-alikes, per-track PPE verdicts,
camera profiles, and resolution independence (the same scene at different resolutions gives the same answers)."""

import json
import sys
from pathlib import Path

import numpy as np
import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from engine_v2 import ppe_detector as ppe
from engine_v2.camera_profile import CameraProfile, build_profile, load_camera_profile
from engine_v2.keypoint_crops import head_box, head_visible, torso_box, torso_visible
from engine_v2.person_stage import MotionGate, PersonStage, is_grayscale
from engine_v2.person_tracker import PersonTracker
from engine_v2.pose_onnx import PersonPose, containment, detect_tiled, find_pose_model, merge_people
from engine_v2.ppe_track import TrackPPE

RESOLUTIONS = [(360, 640), (1080, 1920), (1620, 2880)]


@pytest.fixture(autouse=True)
def _no_real_ppe_model(monkeypatch):
    monkeypatch.setenv("PPE_MODEL_DISABLED", "1")


def _kpts(nbox, shape, head=True, torso=True):
    """COCO-17 keypoints for an upright person in a normalised box, scaled to the frame."""
    h, w = shape[:2]
    x1, y1, x2, y2 = nbox
    bw, bh = x2 - x1, y2 - y1
    cx = x1 + bw / 2
    k = np.zeros((17, 3), np.float32)
    pts = {0: (cx, y1 + 0.07 * bh), 1: (cx - 0.04 * bw, y1 + 0.06 * bh), 2: (cx + 0.04 * bw, y1 + 0.06 * bh),
           3: (cx - 0.09 * bw, y1 + 0.07 * bh), 4: (cx + 0.09 * bw, y1 + 0.07 * bh),
           5: (cx - 0.25 * bw, y1 + 0.2 * bh), 6: (cx + 0.25 * bw, y1 + 0.2 * bh),
           11: (cx - 0.15 * bw, y1 + 0.52 * bh), 12: (cx + 0.15 * bw, y1 + 0.52 * bh)}
    for j, (x, y) in pts.items():
        vis = (head if j <= 4 else torso)
        k[j] = (x * w, y * h, 0.9 if vis else 0.05)
    return k


def _person(nbox, shape, conf=0.9, **kw):
    h, w = shape[:2]
    return PersonPose((nbox[0] * w, nbox[1] * h, nbox[2] * w, nbox[3] * h), conf, _kpts(nbox, shape, **kw))


def _norm(box, shape):
    h, w = shape[:2]
    return tuple(round(v, 2) for v in (box[0] / w, box[1] / h, box[2] / w, box[3] / h))


# ---------------------------------------------------------------- keypoint crops

@pytest.mark.parametrize("shape", RESOLUTIONS)
def test_head_and_torso_regions_are_resolution_independent(shape):
    nb = (0.40, 0.20, 0.55, 0.90)
    p = _person(nb, shape)
    hb, tb = head_box(p.kpts, p.box, shape), torso_box(p.kpts, p.box, shape)
    ref_shape = RESOLUTIONS[0]
    ref = _person(nb, ref_shape)
    assert _norm(hb, shape) == _norm(head_box(ref.kpts, ref.box, ref_shape), ref_shape)
    assert _norm(tb, shape) == _norm(torso_box(ref.kpts, ref.box, ref_shape), ref_shape)
    # the head region contains the head keypoints and room above them for a hard hat
    assert hb[1] < p.kpts[0, 1] - 0.03 * shape[0] and hb[0] < p.kpts[3, 0] and hb[2] > p.kpts[4, 0]
    assert tb[1] < p.kpts[5, 1] and tb[3] > p.kpts[11, 1]


def test_hidden_body_parts_give_no_region():
    shape = RESOLUTIONS[1]
    p = _person((0.4, 0.2, 0.55, 0.9), shape, head=False, torso=False)
    assert head_box(p.kpts, p.box, shape) is None and torso_box(p.kpts, p.box, shape) is None
    assert not head_visible(p.kpts) and not torso_visible(p.kpts)


# ---------------------------------------------------------------- pose tiling merge

def test_tile_duplicates_merge_by_containment():
    k = np.zeros((17, 3), np.float32)
    full = PersonPose((100, 100, 200, 300), 0.9, k.copy())
    clipped_tile = PersonPose((100, 100, 200, 220), 0.6, k.copy())     # same person cut by a tile edge
    other = PersonPose((400, 100, 480, 300), 0.8, k.copy())
    assert containment(full.box, clipped_tile.box) == 1.0
    merged = merge_people([clipped_tile, full, other])
    assert len(merged) == 2 and any(m.box == (100, 100, 200, 300) for m in merged)


@pytest.mark.parametrize("shape", RESOLUTIONS)
def test_tiling_finds_small_people_and_reports_frame_coordinates(shape):
    target = (0.70, 0.70, 0.74, 0.80)                 # a small person in the lower right
    H, W = shape
    frame = np.zeros((H, W, 3), np.uint8)
    frame[H - 1, W - 1] = 255                          # only the lower right tile contains this pixel
    calls = []

    def tile_aware(img, conf=0.35):
        calls.append(img.shape[:2])
        h, w = img.shape[:2]
        if (h, w) == (H, W):
            return []                                  # too small for the full-frame pass
        if img[-1, -1, 0] == 255:                      # the lower right tile (tiles run side by side)
            x1, y1, x2, y2 = target
            ox, oy = W - w, H - h
            p = _person(target, shape)
            k = p.kpts.copy(); k[:, 0] -= ox; k[:, 1] -= oy
            return [PersonPose((x1 * W - ox, y1 * H - oy, x2 * W - ox, y2 * H - oy), 0.8, k)]
        return []

    people = detect_tiled(tile_aware, frame, (2, 2), 0.2)
    assert len(calls) == 5 and len(people) == 1
    assert _norm(people[0].box, shape) == tuple(round(v, 2) for v in target)


# ---------------------------------------------------------------- tracker + static look-alikes

@pytest.mark.parametrize("shape", RESOLUTIONS)
def test_tracker_keeps_one_id_for_a_walking_person(shape):
    tr = PersonTracker()
    ids = set()
    for i in range(20):
        x = 0.1 + i * 0.02
        seen = tr.update([_person((x, 0.2, x + 0.1, 0.8), shape)], shape, i * 0.5)
        ids |= {s.track_id for s in seen}
    assert ids == {1}
    assert not tr.tracks[1].static


@pytest.mark.parametrize("shape", RESOLUTIONS)
def test_poster_becomes_static_and_is_remembered(shape):
    tr = PersonTracker(static_window_sec=10)
    poster = (0.7, 0.1, 0.8, 0.6)
    for i in range(25):
        tr.update([_person(poster, shape)], shape, i * 0.5)
    trk = next(iter(tr.tracks.values()))
    assert trk.static and trk.suppressed
    assert tr.static_spots
    tr.pop_ended(100.0)
    # found again later: suppressed immediately, until it moves
    again = tr.update([_person(poster, shape)], shape, 200.0)[0]
    assert again.on_static_spot and again.suppressed
    moved = tr.update([_person((0.6, 0.1, 0.7, 0.6), shape)], shape, 200.5)[0]
    assert moved.track_id == again.track_id and not moved.suppressed


def _still(shape, n, head_found, conf=0.9, window=10):
    tr = PersonTracker(static_window_sec=window)
    nb = (0.4, 0.2, 0.5, 0.8)
    for i in range(n):
        p = _person(nb, shape, conf=conf)
        p.head_found = head_found
        tr.update([p], shape, i * 0.5)
    return next(iter(tr.tracks.values())), tr


@pytest.mark.parametrize("shape", RESOLUTIONS)
def test_a_worker_standing_still_is_not_a_look_alike(shape):
    """Plant camera: the old rule suppressed 13 real workers who stood or sat still for 20 s."""
    worker, tr = _still(shape, 25, head_found=True)
    assert worker.still and not worker.static and not worker.suppressed and tr.static_spots == []


@pytest.mark.parametrize("head_found,conf", [(False, 0.9), (True, 0.45)])
def test_still_and_headless_or_unsure_is_a_look_alike(head_found, conf):
    shape = RESOLUTIONS[1]
    thing, tr = _still(shape, 25, head_found=head_found, conf=conf)
    assert thing.still and thing.static and thing.suppressed and tr.static_spots


def test_still_person_cut_by_the_frame_edge_is_not_a_look_alike():
    """Someone sitting next to the camera: box cut by the bottom edge, own head not found inside it."""
    shape = RESOLUTIONS[1]
    tr = PersonTracker(static_window_sec=10)
    for i in range(25):
        p = _person((0.80, 0.85, 0.95, 1.0), shape, conf=0.85)
        p.head_found = False
        tr.update([p], shape, i * 0.5)
    t = next(iter(tr.tracks.values()))
    assert t.still and not t.static


def test_without_head_information_stillness_alone_decides_as_before():
    shape = RESOLUTIONS[1]
    thing, _ = _still(shape, 25, head_found=None)
    assert thing.static


def test_weak_detections_continue_a_track_but_never_start_one():
    shape = RESOLUTIONS[1]
    tr = PersonTracker(max_gap_sec=1.0)
    tr.update([_person((0.4, 0.2, 0.5, 0.8), shape)], shape, 0.0)
    weak = _person((0.405, 0.2, 0.505, 0.8), shape, conf=0.2)
    weak.track_only = True
    for i in range(1, 5):                          # partly hidden for 2 s: only weak detections
        seen = tr.update([weak], shape, i * 0.5)
        assert [s.track_id for s in seen] == [1] and seen[0].low_update
    assert tr.tracks[1].hits == 1                  # weak frames are not counted as sightings
    lonely = _person((0.8, 0.2, 0.9, 0.8), shape, conf=0.2)
    lonely.track_only = True
    assert tr.update([lonely], shape, 3.0) == [] and len(tr.tracks) == 1


def test_prediction_keeps_a_fast_walker_on_one_track():
    """At a low frame rate a walking person moves more than a box width between frames: IoU with the last box
    is 0, but the constant-velocity prediction lands on the new position."""
    shape = RESOLUTIONS[1]
    tr = PersonTracker(max_gap_sec=2.0)
    ids = set()
    for i in range(8):
        x = 0.05 + i * 0.08                         # 0.08 per step, box width 0.06
        ids |= {s.track_id for s in tr.update([_person((x, 0.3, x + 0.06, 0.8), shape)], shape, float(i))}
    assert ids == {1}


def test_a_wrong_velocity_guess_does_not_break_a_good_match():
    """A person who walked right, then stopped: the predicted box overshoots, but the last box still fits."""
    shape = RESOLUTIONS[1]
    tr = PersonTracker(max_gap_sec=2.0)
    for i in range(4):
        x = 0.1 + i * 0.1
        tr.update([_person((x, 0.3, x + 0.12, 0.8), shape)], shape, float(i))
    tr.update([_person((0.4, 0.3, 0.52, 0.8), shape)], shape, 4.0)       # stopped: prediction says 0.5
    seen = tr.update([_person((0.4, 0.3, 0.52, 0.8), shape)], shape, 5.0)
    assert [s.track_id for s in seen] == [1] and len(tr.tracks) == 1


def test_no_ppe_check_while_another_person_covers_this_one():
    """In a tight group the box of one person holds parts of the next: no vote from those frames."""
    shape = RESOLUTIONS[1]
    pose, checker = _Pose(shape), _PPE(helmet=True, vest=True)
    stage = PersonStage("cam", CameraProfile(tiling="off", process_fps=0, ppe_eval_interval_sec=0),
                        pose_runner=pose, ppe_detector=checker, required_fn=lambda trk, s: ["helmet", "vest"])
    pose.script = [[((0.30, 0.2, 0.42, 0.85), {}), ((0.34, 0.2, 0.46, 0.85), {})]]    # ~70 % overlap
    obs = stage.process(_noise(shape, 1), 0.0)
    assert len(obs) == 2 and checker.calls == []
    pose.script = [[((0.30, 0.2, 0.42, 0.85), {}), ((0.60, 0.2, 0.72, 0.85), {})]]    # apart again
    stage.process(_noise(shape, 2), 1.0)
    assert len(checker.calls) == 2


def test_exclusion_area_suppresses():
    shape = RESOLUTIONS[0]
    tr = PersonTracker(exclusion_areas=[(0.6, 0.0, 1.0, 1.0)])
    a, b = tr.update([_person((0.7, 0.1, 0.8, 0.6), shape), _person((0.1, 0.1, 0.2, 0.6), shape)], shape, 0.0)
    assert {a.excluded, b.excluded} == {True, False}


# ---------------------------------------------------------------- per-track PPE verdict

def _status(helmet=None, vest=None):
    return ppe.PPESafetyStatus(wearing_helmet=helmet, wearing_vest=vest, confidence_scores={})


def test_track_verdict_vest_seen():
    t = TrackPPE(["helmet", "vest"])
    for i in range(10):
        t.add(_status(helmet=True if i % 2 else None, vest=True if i < 3 else None), {"helmet": True, "vest": True})
    v = t.verdict()
    assert v.items["helmet"] is True and v.items["vest"] is True and v.compliant is True and not v.possible_violation


def test_track_verdict_vest_never_seen_is_possible_violation_not_hard_violation():
    t = TrackPPE(["helmet", "vest"], absence_min_visible_evals=6)
    for _ in range(8):
        t.add(_status(helmet=True), {"helmet": True, "vest": True})
    v = t.verdict()
    assert v.items["vest"] is None and v.compliant is None
    assert v.possibly_missing == ["vest"] and v.possible_violation


def test_no_possible_violation_when_person_was_never_seen_well():
    # model decided nothing for this person (blurry / far): no inference about the vest
    t = TrackPPE(["helmet", "vest"])
    for _ in range(10):
        t.add(_status(), {"helmet": True, "vest": True})
    assert t.verdict().possibly_missing == []
    # torso hidden in most checks: not enough clear checks either
    t2 = TrackPPE(["helmet", "vest"], absence_min_visible_evals=6)
    for i in range(10):
        t2.add(_status(helmet=True), {"helmet": True, "vest": i < 3})
    assert t2.verdict().possibly_missing == []


def test_explicit_negative_votes_are_a_violation():
    t = TrackPPE(["helmet", "vest"])
    for _ in range(4):
        t.add(_status(helmet=False, vest=True), {"helmet": True, "vest": True})
    v = t.verdict()
    assert v.items["helmet"] is False and v.compliant is False and v.missing == ["helmet"]


# ---------------------------------------------------------------- PPE detector with keypoints

def _det_with_fake_model(answers):
    """answers(crop) -> list of (label, conf, xyxy); records the crops it was called with."""
    det = ppe.PPEDetector(vest_color_heuristic=False)
    det.model, det.model_loaded = object(), True
    det.model_items = {"helmet", "vest"}
    det.model_negative_items = {"helmet", "vest"}
    det.calls = []

    def fake(crop):
        det.calls.append(crop.shape[:2])
        return answers(crop)
    det._model_detections = fake
    return det


def test_helmet_checked_on_head_crop_when_keypoints_given():
    shape = RESOLUTIONS[1]
    frame = np.zeros((*shape, 3), np.uint8)
    p = _person((0.4, 0.2, 0.55, 0.9), shape)
    box = p.int_box()
    full_h = box[3] - box[1]
    # the model only sees the helmet on the (smaller) head crop, centred on the head
    det = _det_with_fake_model(lambda crop: [("Hardhat", 0.8, _centred(crop, 0.4, 0.3))] if crop.shape[0] < full_h * 0.6 else [])
    without = det.evaluate_person_ppe(frame, box, required_equipment=["helmet", "vest"])
    assert without.wearing_helmet is None and len(det.calls) == 1
    det.calls.clear()
    res = det.evaluate_person_ppe(frame, box, keypoints=p.kpts, required_equipment=["helmet", "vest"])
    assert res.wearing_helmet is True and len(det.calls) == 2
    assert res.details["crops"]["helmet_crop"] == "head" and res.details["visible"] == {"helmet": True, "vest": True}


def _centred(crop, cy_frac, size_frac):
    """A detection box centred horizontally in the crop at height cy_frac."""
    h, w = crop.shape[:2]
    s = size_frac * min(h, w)
    return (w / 2 - s / 2, cy_frac * h - s / 2, w / 2 + s / 2, cy_frac * h + s / 2)


def test_no_head_crop_call_when_full_box_already_shows_helmet():
    shape = RESOLUTIONS[0]
    p = _person((0.4, 0.1, 0.6, 0.95), shape)
    det = _det_with_fake_model(lambda crop: [("Hardhat", 0.9, _centred(crop, 0.05, 0.15))])
    res = det.evaluate_person_ppe(np.zeros((*shape, 3), np.uint8), p.int_box(), keypoints=p.kpts)
    assert res.wearing_helmet is True and len(det.calls) == 1


def test_neighbours_helmet_and_vest_inside_the_box_are_not_this_persons():
    """Crowded scenes: another worker's helmet / vest inside this person's box must not count for them."""
    shape = RESOLUTIONS[1]
    p = _person((0.40, 0.20, 0.60, 0.90), shape)
    box = p.int_box()
    bw, bh = box[2] - box[0], box[3] - box[1]
    # helmet and vest at the far right edge of the box, away from this person's head and torso
    beside = [("Hardhat", 0.9, (bw * 0.86, bh * 0.02, bw * 0.99, bh * 0.10)),
              ("Safety Vest", 0.9, (bw * 0.86, bh * 0.20, bw * 0.99, bh * 0.50))]
    det = _det_with_fake_model(lambda crop: beside if crop.shape[0] == bh else [])
    frame = np.zeros((*shape, 3), np.uint8)
    res = det.evaluate_person_ppe(frame, box, keypoints=p.kpts)
    assert res.wearing_helmet is None and res.wearing_vest is None
    # without keypoints (old path) the same detections are wrongly credited to this person
    old = det.evaluate_person_ppe(frame, box)
    assert old.wearing_helmet is True and old.wearing_vest is True
    # the person's own items, on their head and torso, still count
    own = [("Hardhat", 0.9, (bw * 0.42, bh * 0.0, bw * 0.58, bh * 0.08)),
           ("Safety Vest", 0.9, (bw * 0.25, bh * 0.22, bw * 0.75, bh * 0.50))]
    det2 = _det_with_fake_model(lambda crop: own if crop.shape[0] == bh else [])
    r2 = det2.evaluate_person_ppe(frame, box, keypoints=p.kpts)
    assert r2.wearing_helmet is True and r2.wearing_vest is True


def test_hidden_body_part_means_cant_tell():
    shape = RESOLUTIONS[1]
    p = _person((0.4, 0.2, 0.55, 0.9), shape, head=False, torso=False)
    det = _det_with_fake_model(lambda crop: [("NO-Hardhat", 0.9, (2, 2, 20, 15)), ("NO-Safety Vest", 0.9, (2, 40, 60, 120))])
    res = det.evaluate_person_ppe(np.zeros((*shape, 3), np.uint8), p.int_box(), keypoints=p.kpts)
    assert res.wearing_helmet is None and res.wearing_vest is None and res.compliant is None
    assert res.details["methods"] == {"helmet": "not_visible", "vest": "not_visible"}


def test_colour_checks_off_for_infrared():
    img = np.full((200, 120, 3), 90, np.uint8)
    img[60:140, 20:100] = (0, 120, 255)                 # orange torso
    det = ppe.PPEDetector()
    assert det.evaluate_person_ppe(img, (0, 0, 120, 200)).wearing_vest is True
    assert det.evaluate_person_ppe(img, (0, 0, 120, 200), allow_color=False).wearing_vest is None
    gray = np.repeat(np.full((90, 160, 1), 120, np.uint8), 3, axis=2)
    assert is_grayscale(gray) and not is_grayscale(img)


# ---------------------------------------------------------------- camera profiles

def test_unknown_camera_runs_on_defaults_and_bad_values_are_ignored(tmp_path):
    f = tmp_path / "camera_profiles.json"
    f.write_text(json.dumps({"defaults": {"process_fps": 4},
                             "cameras": {"cam-1": {"tiling": "on", "min_person_height_frac": 7,
                                                   "exclusion_areas": [[0.5, 0.5, 0.9, 0.9]], "bogus": 1}}}))
    p = load_camera_profile("cam-1", f)
    assert p.tiling == "on" and p.process_fps == 4.0 and p.exclusion_areas == [(0.5, 0.5, 0.9, 0.9)]
    assert p.min_person_height_frac == CameraProfile().min_person_height_frac     # 7 is not a fraction
    assert load_camera_profile("never-configured", f).tiling == "auto"
    assert load_camera_profile("x", tmp_path / "missing.json").camera_id == "x"
    assert build_profile("c", {"exclusion_areas": [[100, 100, 300, 300]]}).exclusion_areas == []   # pixels rejected


# ---------------------------------------------------------------- the whole stage

class _Pose:
    """Fake pose runner: people given as normalised boxes for the next frames."""

    def __init__(self, shape):
        self.shape, self.script, self.calls = shape, [], 0

    def predict(self, img, conf=0.35):
        self.calls += 1
        if img.shape[:2] != self.shape:
            return []
        return [_person(nb, self.shape, **kw) for nb, kw in (self.script.pop(0) if self.script else [])]


class _PPE:
    def __init__(self, helmet=True, vest=None):
        self.helmet, self.vest, self.calls = helmet, vest, []

    def evaluate_person_ppe(self, frame, box, keypoints=None, required_equipment=None, allow_color=True, keypoint_conf=0.35):
        self.calls.append((box, allow_color))
        return ppe.PPESafetyStatus(wearing_helmet=self.helmet, wearing_vest=self.vest,
                                   details={"visible": {"helmet": True, "vest": True}})


def _noise(shape, seed):
    return np.random.default_rng(seed).integers(0, 255, (*shape, 3), dtype=np.uint8)


@pytest.mark.parametrize("shape", RESOLUTIONS)
def test_stage_gives_same_per_person_verdicts_at_every_resolution(shape):
    pose, checker = _Pose(shape), _PPE(helmet=True, vest=None)
    # absence_min_person_px=0: this test is about geometry; the pixel rule is tested separately below
    stage = PersonStage("cam", CameraProfile(tiling="off", process_fps=2, ppe_eval_interval_sec=0.5, absence_min_person_px=0),
                        pose_runner=pose, ppe_detector=checker, required_fn=lambda trk, s: ["helmet", "vest"])
    t, out = 0.0, []
    for i in range(16):                                # 8 s at 4 fps: half the frames reuse the last result
        x = 0.1 + i * 0.02
        pose.script = [[((x, 0.2, x + 0.12, 0.85), {})]]
        stage.process(_noise(shape, i), t)
        t += 0.25
    out = stage.finish()
    assert pose.calls == 8 and len(out) == 1
    s = out[0]
    assert s.ppe.items["helmet"] is True and s.ppe.possibly_missing == ["vest"] and not s.suppressed
    assert s.sightings == 8 and len(checker.calls) == 8


@pytest.mark.parametrize("height_px,flagged", [(200, False), (300, True)])
def test_possibly_missing_only_counts_checks_where_the_person_is_big_enough(height_px, flagged):
    """Below ~250 px the PPE model misses most real vests, so "never seen" there is no evidence of absence."""
    shape = RESOLUTIONS[1]
    pose, checker = _Pose(shape), _PPE(helmet=True, vest=None)
    stage = PersonStage("cam", CameraProfile(tiling="off", process_fps=2), pose_runner=pose, ppe_detector=checker,
                        required_fn=lambda trk, s: ["helmet", "vest"])
    hf = height_px / shape[0]
    for i in range(10):
        x = 0.1 + i * 0.01
        pose.script = [[((x, 0.1, x + hf * 0.35, 0.1 + hf), {})]]
        stage.process(_noise(shape, i), i * 0.5)
    s = stage.finish()[0]
    assert s.ppe.items["helmet"] is True
    assert (s.ppe.possibly_missing == ["vest"]) is flagged


def test_stage_auto_tiling_turns_on_for_small_people_and_drops_tiny_ones():
    shape = RESOLUTIONS[1]
    pose = _Pose(shape)
    stage = PersonStage("cam", CameraProfile(process_fps=0, tiling_decide_after=4, min_person_height_frac=0.05),
                        pose_runner=pose)
    for i in range(4):
        pose.script = [[((0.1, 0.5, 0.13, 0.58), {}), ((0.5, 0.5, 0.51, 0.52), {})]]   # 8 % and 2 % tall
        obs = stage.process(_noise(shape, i), float(i))
        assert len(obs) == 1                                                          # the 2 % one is dropped
    assert stage.tiling is True and stage.state()["tiling"] == "on"


def test_stage_no_ppe_for_suppressed_and_no_work_without_motion():
    shape = RESOLUTIONS[0]
    pose, checker = _Pose(shape), _PPE()
    stage = PersonStage("cam", CameraProfile(tiling="off", process_fps=0, exclusion_areas=[(0.5, 0.0, 1.0, 1.0)]),
                        pose_runner=pose, ppe_detector=checker, required_fn=lambda trk, s: ["helmet"])
    pose.script = [[((0.7, 0.1, 0.85, 0.9), {})]]
    obs = stage.process(_noise(shape, 1), 0.0)
    assert obs[0].suppressed and checker.calls == []
    stage.finish()
    still = np.zeros((*shape, 3), np.uint8)            # (random noise averages out to flat grey in the gate)
    still[: shape[0] // 3, : shape[1] // 3] = 255
    stage.process(still, 10.0)
    calls = pose.calls
    stage.process(still.copy(), 11.0)                  # nothing moved, nobody tracked: pose not run
    assert pose.calls == calls and stage.stats["frames_skipped_no_motion"] == 1


def test_motion_gate_is_relative_to_frame_size():
    for shape in RESOLUTIONS:
        g = MotionGate(0.002)
        a = np.zeros((*shape, 3), np.uint8)
        b = a.copy()
        h, w = shape
        b[: h // 10, : w // 10] = 255                   # 1 % of the frame changes, at any resolution
        assert g.moved(a) and g.moved(b) and not g.moved(b.copy())


def test_pose_model_lookup_is_confined_to_models_folder(tmp_path):
    outside = tmp_path / "evil.onnx"
    outside.write_bytes(b"x")
    assert find_pose_model(str(outside)) is None


def test_pose_stage_populates_head_found_and_keeps_seated_people_active():
    """Pose-mode PersonStage tracks with visible heads or high confidence must not be suppressed as static mannequins,
    while low-confidence headless static spots still get suppressed."""
    shape = RESOLUTIONS[1]
    pose = _Pose(shape)
    stage = PersonStage(
        "cam",
        CameraProfile(tiling="off", process_fps=0, static_window_sec=10.0),
        pose_runner=pose,
    )
    for i in range(25):
        pose.script = [[
            ((0.20, 0.20, 0.32, 0.70), {"conf": 0.85, "head": True}),    # seated worker with head visible
            ((0.40, 0.20, 0.52, 0.70), {"conf": 0.80, "head": False}),   # seated worker turned away (high conf)
            ((0.70, 0.20, 0.80, 0.65), {"conf": 0.45, "head": False}),   # low-conf headless static look-alike
        ]]
        obs = stage.process(_noise(shape, i), i * 0.5)
    by_x = {round(o.box[0] / shape[1], 1): o for o in obs}
    assert not by_x[0.2].static and not by_x[0.2].suppressed
    assert not by_x[0.4].static and not by_x[0.4].suppressed
    assert by_x[0.7].static and by_x[0.7].suppressed
    assert stage.tracker.tracks[by_x[0.2].track_id].head_checked == 25
    assert stage.tracker.tracks[by_x[0.2].track_id].head_seen == 25


def test_lab_camera_profile_enables_tiling_and_seated_thresholds():
    prof = load_camera_profile("lab")
    # "auto" lets PersonStage tile only when people are small in frame; the lab
    # camera was switched from "on" because tiling tripled per-frame time.
    assert prof.tiling in ("on", "auto")
    assert prof.pose_conf <= 0.30
    assert prof.static_window_sec >= 60.0
    assert prof.static_max_mean_score <= 0.30

