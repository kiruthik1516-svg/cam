import os
import sys
import types
import numpy as np

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
for p in (BACKEND_DIR, ROOT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

from rtsp_stream_manager import RtspCameraWorker


class _StubStage:
    def __init__(self, obs_fn):
        self._obs_fn = obs_fn

    def process(self, frame, now):
        return self._obs_fn(frame, now)


class _StubDetector:
    def __init__(self, faces_fn):
        self._faces_fn = faces_fn

    def detect_in_person_boxes(self, frame, person_boxes, min_score=0.45, min_size=24):
        return self._faces_fn(frame, min_score, min_size)

    def detect(self, frame, min_score=0.45, min_size=24):
        return self._faces_fn(frame, min_score, min_size)

    def extract_embedding(self, frame, face_dict):
        return face_dict.get("emb")


class _StubRecognizer:
    def __init__(self, rec_fn):
        self._rec_fn = rec_fn

    def recognize(self, emb, pose_meta=None, min_confidence=0.46):
        return self._rec_fn(emb, pose_meta, min_confidence)


def _obs(tid, box):
    return types.SimpleNamespace(track_id=tid, box=list(box), suppressed=False, static=False, hits=3, conf=0.9)


def test_sticky_track_identity_survives_looking_away_and_pops_on_exit(monkeypatch):
    """Once matched, a seated operator keeps their vector name while track remains active."""
    import rtsp_stream_manager as rsm

    monkeypatch.setattr(rsm, "_zone_index", lambda _factory: None)
    monkeypatch.setattr(
        "engine_v2.pipeline_layers.collect_faceless_ppe_alerts",
        lambda **kwargs: [],
    )
    monkeypatch.setattr(
        "engine_v2.pipeline_layers.evaluate_registry_layers",
        lambda **kwargs: ([], []),
    )

    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    state = {"mode": "matched", "present": True}

    def obs_fn(_f, _now):
        return [_obs(4, [420, 110, 560, 300])] if state["present"] else []

    def faces_fn(_f, _min_s, min_size):
        if state["mode"] == "matched" and min_size <= 29:
            return [{
                "bbox": [460, 120, 489, 153],  # 29x33 desk-distance face
                "det_score": 0.95,
                "pose_quality": 0.70,
                "is_steep_scalp": False,
                "emb": np.ones(128, dtype=np.float32),
            }]
        if state["mode"] == "unrecognized":
            return [{
                "bbox": [460, 120, 489, 153],
                "det_score": 0.80,
                "pose_quality": 0.45,
                "is_steep_scalp": False,
                "emb": np.ones(128, dtype=np.float32) * -1.0,
            }]
        return []

    def rec_fn(emb, _pose, _thresh):
        if emb is not None and float(emb[0]) > 0:
            return ("kiru", 0.62)
        return ("Unknown", 0.22)

    worker = RtspCameraWorker(
        camera_id="reception-test",
        rtsp_url="",
        detector=_StubDetector(faces_fn),
        recognizer=_StubRecognizer(rec_fn),
    )
    worker._motion_gate = None
    worker._person_stage = _StubStage(obs_fn)
    worker._person_stage_init = True

    # t=100, t=101: 2 agreeing glances lock identity onto track #4
    worker._process_ai_frame(frame, 100.0)
    worker._process_ai_frame(frame, 101.0)
    assert worker._cached_person_tracks[0]["identity"] == "kiru"
    assert worker._cached_person_tracks[0]["is_recognized"] is True

    # t=125 (> 8s old, < 45s TTL): looking down at laptop (0 Faces) -> identity stays 'kiru'
    state["mode"] = "none"
    worker._process_ai_frame(frame, 125.0)
    assert worker._cached_person_tracks[0]["identity"] == "kiru"
    assert worker._cached_person_tracks[0]["is_recognized"] is True

    # t=140: single partial profile returns 'Unknown' (1 strike < 2) -> MUST NOT overwrite active recognized track
    state["mode"] = "unrecognized"
    worker._process_ai_frame(frame, 140.0)
    assert worker._cached_person_tracks[0]["identity"] == "kiru"
    assert worker._cached_person_tracks[0]["is_recognized"] is True

    # t=145: person leaves camera (track #4 retired) -> identity cleared
    state["present"] = False
    worker._process_ai_frame(frame, 145.0)
    assert 4 not in worker._track_identities


def test_overlapping_person_boxes_assign_face_to_closest_head(monkeypatch):
    """Overlapping desk person boxes must bind a face only to the nearest matching head."""
    import rtsp_stream_manager as rsm

    monkeypatch.setattr(rsm, "_zone_index", lambda _factory: None)
    monkeypatch.setattr(
        "engine_v2.pipeline_layers.collect_faceless_ppe_alerts",
        lambda **kwargs: [],
    )
    monkeypatch.setattr(
        "engine_v2.pipeline_layers.evaluate_registry_layers",
        lambda **kwargs: ([], []),
    )

    frame = np.zeros((360, 640, 3), dtype=np.uint8)

    def obs_fn(_f, _now):
        # Track 3 on left overlapping Track 4 on right (center x=410 vs x=495)
        return [
            _obs(3, [350, 100, 470, 300]),
            _obs(4, [430, 110, 560, 300]),
        ]

    def faces_fn(_f, _min_s, _min_size):
        # Face center is x=465 (inside overlap [430..470], closer to Track 3? Wait: |465-410|=55, |465-495|=30 -> Track 4!)
        return [{
            "bbox": [450, 125, 480, 160],
            "det_score": 0.94,
            "pose_quality": 0.65,
            "is_steep_scalp": False,
            "emb": np.ones(128, dtype=np.float32),
        }]

    worker = RtspCameraWorker(
        camera_id="reception-overlap-test",
        rtsp_url="",
        detector=_StubDetector(faces_fn),
        recognizer=_StubRecognizer(lambda _e, _p, _t: ("selvi", 0.64)),
    )
    worker._motion_gate = None
    worker._person_stage = _StubStage(obs_fn)
    worker._person_stage_init = True

    worker._process_ai_frame(frame, 200.0)
    worker._process_ai_frame(frame, 201.0)
    by_tid = {t["track_id"]: t for t in worker._cached_person_tracks}
    assert by_tid[4]["identity"] == "selvi"
    assert by_tid[3]["identity"] is None


def test_single_marginal_hit_does_not_lock_and_two_tracks_never_duplicate_identity(monkeypatch):
    """Single <0.68 hit must not lock a track, and two active tracks can never hold the same name."""
    import rtsp_stream_manager as rsm

    monkeypatch.setattr(rsm, "_zone_index", lambda _factory: None)
    monkeypatch.setattr("engine_v2.pipeline_layers.collect_faceless_ppe_alerts", lambda **kwargs: [])
    monkeypatch.setattr("engine_v2.pipeline_layers.evaluate_registry_layers", lambda **kwargs: ([], []))

    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    scenario = {"step": 1}

    def obs_fn(_f, _now):
        return [_obs(10, [100, 100, 220, 300]), _obs(11, [260, 100, 380, 300])]

    def faces_fn(_f, _min_s, _min_size):
        if scenario["step"] == 1:
            return [{"bbox": [140, 120, 175, 160], "det_score": 0.95, "pose_quality": 0.65, "is_steep_scalp": False, "emb": np.array([1.0] + [0.0]*127, dtype=np.float32)}]
        if scenario["step"] == 2:
            # Track 11 also claims 'pravin' more strongly while Track 10 holds 'pravin'
            return [{"bbox": [300, 120, 335, 160], "det_score": 0.96, "pose_quality": 0.70, "is_steep_scalp": False, "emb": np.array([2.0] + [0.0]*127, dtype=np.float32)}]
        return []

    def rec_fn(emb, _pose, _thresh):
        val = float(emb[0])
        if val >= 1.5:
            return ("pravin", 0.72)
        if val >= 0.5:
            return ("pravin", 0.59)
        return ("Unknown", 0.25)

    worker = RtspCameraWorker(
        camera_id="lab-exclusivity-test",
        rtsp_url="",
        detector=_StubDetector(faces_fn),
        recognizer=_StubRecognizer(rec_fn),
    )
    worker._motion_gate = None
    worker._person_stage = _StubStage(obs_fn)
    worker._person_stage_init = True

    # Single 0.59 hit must NOT lock Track 10
    worker._process_ai_frame(frame, 10.0)
    by_tid = {t["track_id"]: t for t in worker._cached_person_tracks}
    assert not by_tid[10]["is_recognized"]

    # Second 0.59 hit binds Track 10
    worker._process_ai_frame(frame, 11.0)
    by_tid = {t["track_id"]: t for t in worker._cached_person_tracks}
    assert by_tid[10]["identity"] == "pravin" and by_tid[10]["is_recognized"]

    # Now Track 11 matches 'pravin' at 0.72 -> Track 11 wins exclusivity, Track 10 must be cleared!
    scenario["step"] = 2
    worker._process_ai_frame(frame, 12.0)
    by_tid = {t["track_id"]: t for t in worker._cached_person_tracks}
    assert by_tid[11]["identity"] == "pravin" and by_tid[11]["is_recognized"]
    assert by_tid[10]["identity"] != "pravin" and not by_tid[10]["is_recognized"]


def test_contradiction_eviction_and_ttl_expiry(monkeypatch):
    """2 consecutive good-quality Unknown faces evict a stale lock; 0 faces expire after TTL."""
    import rtsp_stream_manager as rsm

    monkeypatch.setattr(rsm, "_zone_index", lambda _factory: None)
    monkeypatch.setattr("engine_v2.pipeline_layers.collect_faceless_ppe_alerts", lambda **kwargs: [])
    monkeypatch.setattr("engine_v2.pipeline_layers.evaluate_registry_layers", lambda **kwargs: ([], []))

    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    mode = {"v": "match"}

    def obs_fn(_f, _now):
        return [_obs(20, [100, 100, 220, 300])]

    def faces_fn(_f, _min_s, _min_size):
        if mode["v"] == "match":
            return [{"bbox": [140, 120, 175, 160], "det_score": 0.95, "pose_quality": 0.65, "is_steep_scalp": False, "emb": np.ones(128, dtype=np.float32)}]
        if mode["v"] == "unknown":
            return [{"bbox": [140, 120, 175, 160], "det_score": 0.96, "pose_quality": 0.65, "is_steep_scalp": False, "emb": np.ones(128, dtype=np.float32) * -1.0}]
        return []

    worker = RtspCameraWorker(
        camera_id="lab-evict-test",
        rtsp_url="",
        detector=_StubDetector(faces_fn),
        recognizer=_StubRecognizer(lambda e, _p, _t: ("pravin", 0.69) if float(e[0]) > 0 else ("Unknown", 0.30)),
    )
    worker._motion_gate = None
    worker._person_stage = _StubStage(obs_fn)
    worker._person_stage_init = True

    worker._process_ai_frame(frame, 100.0)
    assert worker._cached_person_tracks[0]["identity"] == "pravin"

    # 1st good-quality Unknown: 1 strike -> still kept
    mode["v"] = "unknown"
    worker._process_ai_frame(frame, 102.0)
    assert worker._cached_person_tracks[0]["identity"] == "pravin"

    # 2nd consecutive good-quality Unknown: evicted!
    worker._process_ai_frame(frame, 104.0)
    assert worker._cached_person_tracks[0]["identity"] == "Unknown"
    assert worker._cached_person_tracks[0]["is_recognized"] is False

    # Re-lock at t=200, then 0 faces past 45s TTL -> expires
    mode["v"] = "match"
    worker._process_ai_frame(frame, 200.0)
    assert worker._cached_person_tracks[0]["identity"] == "pravin"
    mode["v"] = "none"
    worker._process_ai_frame(frame, 250.0)
    assert worker._cached_person_tracks[0]["identity"] is None
    assert worker._cached_person_tracks[0]["is_recognized"] is False


def test_pool_outlier_rejection_and_recognizer_guards():
    from facial_recognition.recognizer import Recognizer

    worker = RtspCameraWorker(camera_id="pool-test", rtsp_url="")
    e1 = np.zeros(256, dtype=np.float32); e1[0] = 1.0
    e2 = np.zeros(256, dtype=np.float32); e2[1] = 1.0  # orthogonal neighbor
    assert worker._pool_track_embedding(1, e1, 60.0, 10.0) is None
    assert worker._pool_track_embedding(1, e2, 50.0, 11.0) is None  # rejected outlier
    assert len(worker._track_emb_pools[1]) == 1

    rec = Recognizer(gallery_path="", threshold=0.46, embedding_model_version="omz_reid_0095_v1")
    v_a = np.zeros(512, dtype=np.float32); v_a[0] = 1.0
    v_b = np.zeros(512, dtype=np.float32); v_b[1] = 1.0
    rec.labels = ["pravin", "pravin", "kiru", "kiru"]
    rec.embeddings = rec._normalize_embeddings(np.stack([v_a, v_a, v_b, v_b]))

    # Margin < 0.07 even above 0.55 must return Unknown
    q_ambig = np.zeros(512, dtype=np.float32)
    q_ambig[0] = 0.60
    q_ambig[1] = 0.57
    q_ambig[2] = 0.56
    assert rec.recognize(q_ambig, min_confidence=0.46)[0] == "Unknown"

    # Bad pitch (1.32) with 0.48 similarity must NOT drop below 0.52 floor
    q_low = np.zeros(512, dtype=np.float32)
    q_low[0] = 0.48
    q_low[2] = 0.877
    assert rec.recognize(q_low, pose_meta={"pitch_ratio": 1.32, "is_steep_scalp": False}, min_confidence=0.46)[0] == "Unknown"

    # Steep scalp always rejected even at high cosine similarity
    assert rec.recognize(v_a, pose_meta={"pitch_ratio": 0.25, "is_steep_scalp": True}, min_confidence=0.46)[0] == "Unknown"


def test_apply_config_reads_min_face_size():
    worker = RtspCameraWorker(camera_id="cam-cfg", rtsp_url="")
    worker.apply_config(
        detection_threshold=0.50,
        recognition_threshold=0.44,
        quality_thresholds={"min_quality": 30.0, "min_face_size": 22},
        temporal_window=18.0,
    )
    assert worker._min_det_score == 0.50
    assert worker._rec_threshold == 0.44
    assert worker._min_rec_quality == 30.0
    assert worker._min_face_size == 22
    assert worker._rec_min_size == 22
    assert worker._temporal_window == 18.0
