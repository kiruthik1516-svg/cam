import os
import sys

import numpy as np

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
for p in (BACKEND_DIR, ROOT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from soft_identity import SoftIdentityEvidence

THR = 0.52


def _ev(**kw):
    return SoftIdentityEvidence(
        below_threshold=0.06, mean_below_threshold=0.03, min_observations=4,
        window_seconds=10.0, min_margin=0.07, enabled=True, **kw,
    )


def test_borderline_frames_confirm_after_enough_agreeing_frames():
    ev = _ev()
    for i in range(3):
        assert ev.add(1, "selvi", 0.50, 0.12, float(i), THR)
        assert ev.confirmed(1, float(i), THR) is None  # not enough frames yet
    ev.add(1, "selvi", 0.51, 0.10, 3.0, THR)
    name, score = ev.confirmed(1, 3.0, THR)
    assert name == "selvi" and 0.49 <= score <= 0.52


def test_single_frame_never_confirms():
    ev = _ev()
    ev.add(1, "selvi", 0.51, 0.2, 0.0, THR)
    assert ev.confirmed(1, 0.0, THR) is None


def test_weak_frames_are_not_evidence():
    ev = _ev()
    for i in range(6):
        assert not ev.add(1, "selvi", 0.40, 0.2, float(i), THR)
    assert ev.confirmed(1, 6.0, THR) is None


def test_competing_candidate_blocks_confirmation():
    ev = _ev()
    for i in range(5):
        ev.add(1, "selvi", 0.51, 0.10, float(i), THR)
    assert ev.confirmed(1, 5.0, THR) is not None
    ev.add(1, "jenisha", 0.50, 0.10, 5.5, THR)
    assert ev.confirmed(1, 5.5, THR) is None


def test_small_margin_blocks_confirmation():
    ev = _ev()
    for i in range(5):
        ev.add(1, "selvi", 0.51, 0.03, float(i), THR)
    assert ev.confirmed(1, 5.0, THR) is None


def test_low_mean_score_blocks_confirmation():
    ev = _ev()
    for i in range(5):
        ev.add(1, "selvi", 0.47, 0.2, float(i), THR)  # counts as evidence but mean < 0.49
    assert ev.confirmed(1, 5.0, THR) is None


def test_old_observations_expire():
    ev = _ev()
    for i in range(4):
        ev.add(1, "selvi", 0.51, 0.1, float(i), THR)
    assert ev.confirmed(1, 3.0, THR) is not None
    assert ev.confirmed(1, 30.0, THR) is None


def test_tracks_are_independent_and_droppable():
    ev = _ev()
    for i in range(4):
        ev.add(1, "selvi", 0.51, 0.1, float(i), THR)
    assert ev.confirmed(2, 3.0, THR) is None
    ev.drop(1)
    assert ev.confirmed(1, 3.0, THR) is None


def test_supports_latest_candidate_only_when_recent():
    ev = _ev()
    ev.add(1, "selvi", 0.50, 0.1, 10.0, THR)
    assert ev.supports(1, "selvi", 11.0)
    assert not ev.supports(1, "jenisha", 11.0)
    assert not ev.supports(1, "selvi", 14.0)


def test_disabled_never_confirms():
    ev = SoftIdentityEvidence(enabled=False)
    for i in range(10):
        assert not ev.add(1, "selvi", 0.6, 0.3, float(i), THR)
    assert ev.confirmed(1, 9.0, THR) is None


def test_recognizer_candidate_returns_best_label_without_threshold():
    from facial_recognition.recognizer import Recognizer

    rec = Recognizer.__new__(Recognizer)
    import threading

    rec.lock = threading.RLock()
    gallery = np.eye(4, 512, dtype=np.float32)
    rec.embeddings = gallery
    rec.labels = ["a", "a", "b", "c"]
    q = np.zeros(512, dtype=np.float32)
    q[0], q[2] = 0.6, 0.3
    label, score, margin = rec.candidate(q)
    assert label == "a" and score > margin > 0.0
    assert rec.candidate(np.zeros(512, dtype=np.float32)) is None
    rec.embeddings = np.zeros((0, 512), dtype=np.float32)
    rec.labels = []
    assert rec.candidate(q) is None


# --- end-to-end through the live worker ------------------------------------------------------------


def _run_worker(monkeypatch, candidates, emitted=None, layers_fail=False):
    """Feed one borderline face per second; the stub never reaches the per-frame threshold."""
    import types

    import rtsp_stream_manager as rsm

    monkeypatch.setattr(rsm, "_zone_index", lambda _factory: None)
    monkeypatch.setattr("engine_v2.pipeline_layers.collect_faceless_ppe_alerts", lambda **kw: [])
    def _layers(**kw):
        if layers_fail:
            raise RuntimeError("layer stage failure")
        return ([], [])

    monkeypatch.setattr("engine_v2.pipeline_layers.evaluate_registry_layers", _layers)
    monkeypatch.setattr(
        rsm.RtspCameraWorker, "_emit",
        lambda self, record, *a, **k: emitted.append(record["identity"]) if emitted is not None else None,
    )

    class Det:
        def detect_in_person_boxes(self, frame, boxes, min_score=0.45, min_size=24):
            return self.detect(frame, min_score, min_size)

        def detect(self, frame, min_score=0.45, min_size=24):
            return [{"bbox": [440, 110, 490, 170], "det_score": 0.95, "pose_quality": 0.7,
                     "is_steep_scalp": False, "emb": np.ones(128, dtype=np.float32)}]

        def extract_embedding(self, frame, f):
            return f["emb"]

    seq = iter(candidates)

    class Rec:
        def recognize(self, emb, pose_meta=None, min_confidence=0.52):
            return ("Unknown", 0.50)

        def candidate(self, emb, pose_meta=None):
            return next(seq)

    class Stage:
        def process(self, frame, now):
            return [types.SimpleNamespace(track_id=4, box=[420, 110, 560, 300], suppressed=False,
                                          static=False, hits=3, conf=0.9)]

    worker = rsm.RtspCameraWorker(camera_id="soft-test", rtsp_url="", detector=Det(), recognizer=Rec())
    worker._motion_gate = None
    worker._person_stage = Stage()
    worker._person_stage_init = True
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    seen = []
    for i in range(len(candidates)):
        worker._process_ai_frame(frame, 100.0 + i)
        seen.append(worker._cached_person_tracks[0]["identity"] if worker._cached_person_tracks else None)
    return seen


def test_worker_borderline_person_gets_a_stable_name_after_several_frames(monkeypatch):
    seen = _run_worker(monkeypatch, [("selvi", 0.50, 0.12)] * 8)
    assert seen[0] == "Unknown"          # never from one frame
    assert seen[3] == "selvi"            # 4th agreeing frame confirms
    assert seen[-1] == "selvi"           # and it stays


def test_worker_ambiguous_candidates_stay_unknown(monkeypatch):
    flip = [("selvi", 0.50, 0.12), ("jenisha", 0.50, 0.12)] * 4
    seen = _run_worker(monkeypatch, flip)
    assert set(seen) == {"Unknown"}


def test_saved_detections_use_the_confirmed_name(monkeypatch):
    emitted = []
    seen = _run_worker(monkeypatch, [("selvi", 0.50, 0.12)] * 8, emitted)
    assert seen[-1] == "selvi"
    assert emitted[-1] == "selvi"                  # stored name == screen name
    assert emitted.count("Unknown") <= 1           # only the first sighting, before any evidence
    assert "selvi" in emitted


def test_saved_detections_never_guess_when_ambiguous(monkeypatch):
    emitted = []
    flip = [("selvi", 0.50, 0.12), ("jenisha", 0.50, 0.12)] * 4
    _run_worker(monkeypatch, flip, emitted)
    assert "selvi" not in emitted and "jenisha" not in emitted


def test_saved_detections_survive_a_later_stage_failure(monkeypatch):
    emitted = []
    _run_worker(monkeypatch, [("selvi", 0.50, 0.12)], emitted, layers_fail=True)
    assert emitted == ["Unknown"]                  # written by the fallback flush, not lost
