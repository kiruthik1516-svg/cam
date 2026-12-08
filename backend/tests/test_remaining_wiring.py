"""Unit and integration tests for the remaining pipeline & gallery wiring."""
from __future__ import annotations

import datetime
import json
import threading
from types import SimpleNamespace

import cv2
import numpy as np
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
import models
from auth import create_access_token
from engine_v2 import pipeline_layers
from engine_v2 import ppe_detector as ppe_mod
from engine_v2.person_stage import PersonObservation, PersonSummary
from engine_v2.ppe_track import TrackPPEVerdict
from engine_v2.vision_registry import DetectorConfig, VisionModelRegistry
from engine_v2.vision_rules import VisionRule, VisionRuleEngine
from engine_v2.yolo_onnx import YoloDetection
from engine_v2.zone_membership import ZoneIndex
from facial_recognition.recognizer import Recognizer


class _StubPredictor:
    def __init__(self, boxes):
        self._boxes = boxes

    def predict(self, _img, conf=0.25):
        return [YoloDetection(0, name, sc, xyxy) for name, sc, xyxy in self._boxes if sc >= conf]


def test_recognizer_rejects_untagged_legacy_npz_and_clears_on_empty_sync(tmp_path):
    npz_path = tmp_path / "gallery.npz"
    np.savez(
        npz_path,
        labels=np.asarray(["LegacyUser", "LegacyUser"], dtype=str),
        embeddings=np.ones((2, 512), dtype=np.float32),
    )

    def _offline(_model):
        raise RuntimeError("offline during startup")

    # 1. Versioned recognizer must ignore legacy untagged w600k .npz fallback
    rec_legacy = Recognizer(
        str(npz_path),
        threshold=0.48,
        embedding_model_version="omz_reid_0095_v1",
        sync_fn=_offline,
    )
    try:
        assert rec_legacy.labels == []
        assert rec_legacy.embeddings.shape == (0, 512)
    finally:
        rec_legacy.close()

    # 2. Untagged (None model version) legacy caller retains backward compatibility
    rec_unversioned = Recognizer(
        str(npz_path),
        threshold=0.48,
        embedding_model_version=None,
        sync_fn=_offline,
    )
    try:
        assert rec_unversioned.labels == ["LegacyUser", "LegacyUser"]
        assert rec_unversioned.embeddings.shape == (2, 512)
    finally:
        rec_unversioned.close()

    # 3. Sync populates cache with model_version; subsequent authoritative empty sync clears memory
    vec = np.zeros(512, dtype=np.float32)
    vec[0] = 1.0
    payload = {"labels": ["Alice"], "embeddings": [vec.tolist()]}
    rec = Recognizer(
        str(npz_path),
        threshold=0.48,
        embedding_model_version="omz_reid_0095_v1",
        sync_fn=lambda _m: payload,
    )
    try:
        assert rec.labels == ["Alice"]
        payload["labels"] = []
        payload["embeddings"] = []
        assert rec._fetch_gallery_from_api(str(npz_path)) is True
        assert rec.labels == []
        assert rec.embeddings.shape == (0, 512)
    finally:
        rec.close()


def test_registry_polygon_zone_person_crop_full_frame_and_rule_isolation(tmp_path):
    cfg_file = tmp_path / "detectors.json"
    rules_file = tmp_path / "rules.json"
    cfg_file.write_text("[]", encoding="utf-8")
    rules_file.write_text("[]", encoding="utf-8")

    reg = VisionModelRegistry(config_file=cfg_file)
    reg.detectors = {
        "ppe_safety": DetectorConfig(
            id="ppe_safety", name="PPE", description="", category="safety",
            target="person_crop", model_path="ppe_rfdetr_small_v1.onnx",
            labels=["helmet", "vest"], enabled=True,
        ),
        "fire_smoke": DetectorConfig(
            id="fire_smoke", name="Fire", description="", category="hazard",
            target="full_frame", model_path="fire_smoke_yolox.onnx",
            labels=["smoke", "fire"], confidence_threshold=0.4, enabled=True,
        ),
        "mobile_distraction": DetectorConfig(
            id="mobile_distraction", name="Phone", description="", category="compliance",
            target="person_crop", model_path="yolox_s.onnx",
            labels=["cell phone"], confidence_threshold=0.4, enabled=True,
        ),
        "pest_perimeter": DetectorConfig(
            id="pest_perimeter", name="Pest", description="", category="perimeter",
            target="polygon_zone", model_path="pest_yolox.onnx",
            labels=["rat", "rodent"], confidence_threshold=0.35, enabled=True,
        ),
    }
    reg._loaded_models["fire_smoke"] = _StubPredictor([("smoke", 0.88, (10.0, 12.0, 40.0, 45.0))])
    reg._loaded_models["mobile_distraction"] = _StubPredictor([("cell phone", 0.91, (5.0, 5.0, 20.0, 25.0))])
    reg._loaded_models["pest_perimeter"] = _StubPredictor([("rat", 0.77, (4.0, 6.0, 24.0, 26.0))])

    eng = VisionRuleEngine(config_file=rules_file)
    eng.rules = {
        "rule_ppe_mandatory": VisionRule(
            id="rule_ppe_mandatory", name="PPE", description="", camera_ids=["all"],
            zone_ids=["ZONE_MAIN"], rule_type="REQUIRED_OBJECTS",
            target_detector="ppe_safety", required_labels=["helmet", "vest"],
            severity="high", cooldown_sec=10.0, enabled=True,
        ),
        "rule_fire": VisionRule(
            id="rule_fire", name="Fire", description="", camera_ids=["all"],
            zone_ids=["all"], rule_type="HAZARD_PRESENCE",
            target_detector="fire_smoke", hazard_labels=["smoke", "fire"],
            severity="critical", cooldown_sec=10.0, enabled=True,
        ),
        "rule_phone": VisionRule(
            id="rule_phone", name="No Phone", description="", camera_ids=["all"],
            zone_ids=["ZONE_MAIN"], rule_type="PROHIBITED_OBJECTS",
            target_detector="mobile_distraction", prohibited_labels=["phone", "cell phone"],
            severity="high", cooldown_sec=10.0, enabled=True,
        ),
        "rule_pest": VisionRule(
            id="rule_pest", name="No Pests", description="", camera_ids=["all"],
            zone_ids=["TRENCH_SANITARY"], rule_type="HAZARD_PRESENCE",
            target_detector="pest_perimeter", hazard_labels=["rat"],
            severity="medium", cooldown_sec=10.0, enabled=True,
        ),
    }

    zones = ZoneIndex(lambda _cam: [
        ("TRENCH_SANITARY", [(0.5, 0.5), (1.0, 0.5), (1.0, 1.0), (0.5, 1.0)])
    ])
    frame = np.zeros((200, 200, 3), dtype=np.uint8)
    objs, alert_specs = pipeline_layers.evaluate_registry_layers(
        camera_id="cam-1",
        camera_zone="ZONE_MAIN",
        frame=frame,
        person_crops=[{"person_id": "trk_7", "bbox": [20, 30, 80, 150]}],
        zone_index=zones,
        source="live",
        now=500.0,
        registry=reg,
        rule_engine=eng,
    )

    assert {o.detector_id for o in objs} == {"fire_smoke", "mobile_distraction", "pest_perimeter"}

    pest_obj = next(o for o in objs if o.detector_id == "pest_perimeter")
    assert pest_obj.bbox[0] >= 94 and pest_obj.bbox[1] >= 96
    assert pest_obj.metadata.get("zone_id") == "TRENCH_SANITARY"

    reasons = " | ".join(a["reason"] for a in alert_specs)
    assert "Missing Required Safety Equipment" not in reasons
    assert "SMOKE" in reasons
    assert "RAT" in reasons
    assert "Phone" in reasons

    # Cooldown debounces repeat detections 1s later
    _, repeat_specs = pipeline_layers.evaluate_registry_layers(
        camera_id="cam-1",
        camera_zone="ZONE_MAIN",
        frame=frame,
        person_crops=[{"person_id": "trk_7", "bbox": [20, 30, 80, 150]}],
        zone_index=zones,
        source="live",
        now=501.0,
        registry=reg,
        rule_engine=eng,
    )
    assert repeat_specs == []


def test_api_vision_layers_marks_all_builtin_layers_connected():
    client = TestClient(main.app)
    hdr = {"Authorization": "Bearer " + create_access_token({"sub": "viewer_test", "role": "viewer"})}
    resp = client.get("/api/vision-layers", headers=hdr)
    assert resp.status_code == 200
    by_id = {x["id"]: x for x in resp.json()}
    for layer_id in ("ppe_safety", "fire_smoke", "industrial_vehicles", "mobile_distraction", "pest_perimeter"):
        assert layer_id in by_id
        assert by_id[layer_id]["pipeline_connected"] is True


def test_rtsp_worker_person_stage_faceless_and_layer_alerts(tmp_path, monkeypatch):
    from rtsp_stream_manager import RtspCameraWorker

    db_file = tmp_path / "rtsp_wiring.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)

    with SessionLocal() as db:
        db.add(models.Camera(id="cam-live-1", name="Boiler Bay", zone="ZONE_MAIN_POWER"))
        db.commit()

    verdict_bad = TrackPPEVerdict(
        items={"helmet": False, "vest": True},
        compliant=False,
        required=["helmet", "vest"],
        missing=["helmet"],
        undetermined=[],
        possibly_missing=[],
        evaluations=4,
    )
    verdict_static = TrackPPEVerdict(
        items={"helmet": False, "vest": False},
        compliant=False,
        required=["helmet", "vest"],
        missing=["helmet", "vest"],
        undetermined=[],
        possibly_missing=[],
        evaluations=4,
    )
    fake_obs = [
        PersonObservation(
            track_id=11,
            box=(100.0, 80.0, 220.0, 380.0),
            conf=0.92,
            head_visible=True,
            torso_visible=True,
            suppressed=False,
            static=False,
            frame_ppe=None,
            verdict=verdict_bad,
        ),
        PersonObservation(
            track_id=12,
            box=(300.0, 100.0, 380.0, 340.0),
            conf=0.45,
            head_visible=False,
            torso_visible=True,
            suppressed=True,
            static=True,
            frame_ppe=None,
            verdict=verdict_static,
        ),
    ]

    class _FakeStage:
        def process(self, _frame, _t):
            return list(fake_obs)

    monkeypatch.setattr(
        pipeline_layers,
        "required_ppe",
        lambda _cam, _zones, source="live": SimpleNamespace(required=["helmet", "vest"], severity="critical"),
    )
    monkeypatch.setattr(
        pipeline_layers,
        "evaluate_registry_layers",
        lambda **_kw: (
            [SimpleNamespace(bbox=[10, 20, 60, 70], label="smoke", confidence=0.9)],
            [{
                "camera_id": "cam-live-1",
                "severity": "critical",
                "reason": "Hazard Sighting: SMOKE Confirmed",
                "timestamp": datetime.datetime(2026, 11, 27, 14, 0, 0),
            }],
        ),
    )

    worker = RtspCameraWorker(
        camera_id="cam-live-1",
        rtsp_url="rtsp://127.0.0.1/mock",
        camera_name="Boiler Bay",
        zone="ZONE_MAIN_POWER",
        detector=None,
        recognizer=None,
        det_logger=None,
        db_session_factory=SessionLocal,
    )
    worker._person_stage = _FakeStage()
    worker._person_stage_init = True
    worker._motion_gate = None

    frame = np.zeros((480, 640, 3), dtype=np.uint8)
    worker._process_ai_frame(frame, now=1000.0)
    worker._process_ai_frame(frame, now=1001.0)

    with SessionLocal() as db:
        alerts = db.query(models.Alert).filter(models.Alert.camera_id == "cam-live-1").all()
        reasons = [a.reason for a in alerts]
        assert any("body track #11" in r and "helmet" in r for r in reasons)
        assert not any("body track #12" in r for r in reasons)
        assert any("SMOKE Confirmed" in r for r in reasons)
        assert sum(1 for r in reasons if "body track #11" in r) == 1
        assert all(a.source == models.DataSource.live and a.detection_id is None for a in alerts)


def test_batch_ingest_faceless_person_stage_and_registry_alerts(tmp_path, monkeypatch):
    from facial_recognition.batch_video_ingest import BatchVideoIngestEngine
    from facial_recognition.video_auditor import VideoClipMetadata

    db_file = tmp_path / "batch_wiring.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)

    with SessionLocal() as db:
        db.add(models.Camera(id="cam-arch-1", name="East Trench", zone="TRENCH_EAST"))
        db.add(models.CameraAssetZone(
            id="z-row-1",
            camera_id="cam-arch-1",
            zone_id="TRENCH_SANITARY",
            name="Sanitary Trench",
            normalized_polygon=json.dumps([[0.5, 0.5], [1.0, 0.5], [1.0, 1.0], [0.5, 1.0]]),
            is_active=True,
        ))
        db.commit()

    clip_path = tmp_path / "clip.avi"
    writer = cv2.VideoWriter(str(clip_path), cv2.VideoWriter_fourcc(*"MJPG"), 2.0, (160, 120))
    assert writer.isOpened()
    for i in range(4):
        writer.write(np.full((120, 160, 3), 40 * (i % 3 + 1), dtype=np.uint8))
    writer.release()

    clip = VideoClipMetadata(
        file_path=str(clip_path),
        file_name="clip.avi",
        camera_id="cam-arch-1",
        file_size_bytes=clip_path.stat().st_size,
        sha256_hash="0" * 64,
        width=160,
        height=120,
        fps=2.0,
        frame_count=4,
        duration_seconds=2.0,
        start_time="2026-11-27T10:00:00",
        end_time="2026-11-27T10:00:02",
    )

    verdict_bad = TrackPPEVerdict(
        items={"helmet": False, "vest": False},
        compliant=False,
        required=["helmet", "vest"],
        missing=["helmet", "vest"],
        undetermined=[],
        possibly_missing=[],
        evaluations=4,
    )

    class _FakeStage:
        def process(self, _frame, _t):
            return [
                PersonObservation(
                    track_id=21,
                    box=(10.0, 10.0, 90.0, 110.0),
                    conf=0.90,
                    head_visible=True,
                    torso_visible=True,
                    suppressed=False,
                    static=False,
                    frame_ppe=None,
                    verdict=verdict_bad,
                )
            ]

        def finish(self):
            return [
                PersonSummary(
                    track_id=31,
                    first_t=0.5,
                    last_t=1.5,
                    sightings=3,
                    best_box=(20.0, 20.0, 100.0, 115.0),
                    suppressed=False,
                    static=False,
                    excluded=False,
                    max_height_frac=0.8,
                    ppe=verdict_bad,
                )
            ]

    monkeypatch.setattr(pipeline_layers, "make_person_stage", lambda **_kw: _FakeStage())
    monkeypatch.setattr(
        pipeline_layers,
        "required_ppe",
        lambda _cam, _zones, source="archive": SimpleNamespace(required=["helmet", "vest"], severity="high"),
    )
    monkeypatch.setattr(
        "engine_v2.ppe_policy.required_ppe",
        lambda _cam, _zones, source="archive": SimpleNamespace(required=["helmet", "vest"], severity="high"),
    )
    monkeypatch.setattr(
        pipeline_layers,
        "evaluate_registry_layers",
        lambda **kw: (
            [],
            [{
                "camera_id": kw["camera_id"],
                "batch_id": kw.get("batch_id"),
                "severity": "critical",
                "reason": "Hazard Sighting: SMOKE Confirmed",
                "timestamp": kw.get("event_dt"),
            }],
        ),
    )

    ingestor = BatchVideoIngestEngine.__new__(BatchVideoIngestEngine)
    ingestor.sample_fps = 2.0
    ingestor.scenario = "auto"
    ingestor.threshold = 0.48
    ingestor.detector = SimpleNamespace(detect=lambda _f: [])
    ingestor.recognizer = SimpleNamespace()
    ingestor.stop_event = threading.Event()
    ingestor._ai_lock = threading.Lock()

    with SessionLocal() as db:
        processed, faces_n, alerts_n, _ = ingestor._process_clip(
            clip=clip,
            db=db,
            models_module=models,
            batch_id="batch-test-1",
            motion_gater=None,
        )
        assert processed >= 1
        assert faces_n == 0
        assert alerts_n >= 3
        saved = db.query(models.Alert).filter(models.Alert.batch_id == "batch-test-1").all()
        reasons = [a.reason for a in saved]
        assert all(a.source == models.DataSource.archive for a in saved)
        assert all(a.timestamp is not None for a in saved)
        assert any("body track #21" in r for r in reasons)
        assert any("body track #31" in r for r in reasons)
        assert any("SMOKE Confirmed" in r for r in reasons)


def test_ppe_detector_model_none_returns_empty_without_ultralytics():
    det = ppe_mod.PPEDetector(vest_color_heuristic=False)
    det.rfdetr = None
    det.model = None
    assert det._model_detections(np.zeros((64, 64, 3), dtype=np.uint8)) == []


def test_rtsp_direct_db_save_recognized_flagged_and_unknown(tmp_path):
    from rtsp_stream_manager import RtspCameraWorker

    db_file = tmp_path / "rtsp_direct_save.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)

    with SessionLocal() as db:
        db.add(models.Camera(id="lab", name="Laboratory", zone="Research Lab"))
        db.add(models.Profile(id="p-emp", name="kiru", role=models.ProfileRole.employee))
        db.add(models.Profile(id="p-blk", name="kokila", role=models.ProfileRole.blacklist))
        db.commit()

    worker = RtspCameraWorker(
        camera_id="lab",
        rtsp_url="rtsp://127.0.0.1/mock",
        camera_name="Laboratory",
        zone="Research Lab",
        detector=None,
        recognizer=None,
        det_logger=None,
        db_session_factory=SessionLocal,
    )
    worker._save_detection_to_db([10, 10, 60, 70], "kiru", 0.55, [0.1] * 512, "data:image/jpeg;base64,AA==", 28, "male", 65.0)
    worker._save_detection_to_db([20, 20, 70, 80], "kokila", 0.45, [0.2] * 512, "data:image/jpeg;base64,AA==", 27, "female", 60.0)
    worker._save_detection_to_db([30, 30, 80, 90], "Unknown", 0.85, [0.3] * 512, "data:image/jpeg;base64,AA==", None, None, 50.0)

    with SessionLocal() as db:
        rows = db.query(models.Detection).order_by(models.Detection.confidence.asc()).all()
        assert len(rows) == 3
        by_profile = {r.profile_id: r.status for r in rows}
        assert by_profile["p-emp"] == models.DetectionStatus.recognized
        assert by_profile["p-blk"] == models.DetectionStatus.flagged
        assert by_profile[None] == models.DetectionStatus.unknown


def test_parse_capture_source_and_camera_toggle(tmp_path):
    from rtsp_stream_manager import parse_capture_source, rtsp_stream_manager
    from routers.cameras import update_camera
    from schemas import CameraUpdateRequest, CameraStatus as SchemaCamStatus

    assert parse_capture_source("rtsp://192.168.1.16:554/stream") == ("rtsp", "rtsp://192.168.1.16:554/stream")
    assert parse_capture_source("webcam:0") == ("webcam", 0)
    assert parse_capture_source("1") == ("webcam", 1)
    assert parse_capture_source("", camera_id="webcam") == ("webcam", 0)
    assert parse_capture_source("") is None

    db_file = tmp_path / "cam_toggle.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)

    with SessionLocal() as db:
        db.add(models.Camera(id="webcam", name="Laptop Webcam", zone="Workstation", status=models.CameraStatus.offline, rtsp_url=None))
        db.commit()

    calls = []
    orig_reg, orig_unreg = rtsp_stream_manager.register_camera, rtsp_stream_manager.unregister_camera
    rtsp_stream_manager.register_camera = lambda cid, url, **kw: calls.append(("on", cid, url))
    rtsp_stream_manager.unregister_camera = lambda cid: calls.append(("off", cid))
    try:
        with SessionLocal() as db:
            res_on = update_camera("webcam", CameraUpdateRequest(status=SchemaCamStatus.online), db=db)
            assert res_on.status == "online"
            assert res_on.rtsp_url == "webcam:0"
            res_off = update_camera("webcam", CameraUpdateRequest(status=SchemaCamStatus.offline), db=db)
            assert res_off.status == "offline"
    finally:
        rtsp_stream_manager.register_camera = orig_reg
        rtsp_stream_manager.unregister_camera = orig_unreg

    assert calls == [("on", "webcam", "webcam:0"), ("off", "webcam")]


def test_face_geometry_and_recognizer_consensus_and_lane_poster_profile():
    from facial_recognition.detector import _is_valid_face_geometry
    from facial_recognition.recognizer import Recognizer
    from engine_v2.camera_profile import load_camera_profile
    from engine_v2.person_tracker import PersonTracker
    from engine_v2.pose_onnx import PersonPose

    # 1. Floor tile box (217x145, aspect=1.50) rejected; real face (49x59) accepted
    assert not _is_valid_face_geometry([423, 32, 640, 177], person_box=[400, 10, 680, 350])
    assert _is_valid_face_geometry([556, 272, 605, 331], person_box=[480, 240, 700, 620])

    # 2. Single outlier vector in a multi-vector profile must not trigger a false recognition
    rec = Recognizer(gallery_path="", threshold=0.46)
    e_a1 = np.zeros(512, dtype=np.float32); e_a1[0] = 1.0
    e_a2 = np.zeros(512, dtype=np.float32); e_a2[1] = 1.0
    e_b1 = np.zeros(512, dtype=np.float32); e_b1[2] = 1.0
    e_b2 = np.zeros(512, dtype=np.float32); e_b2[2] = 1.0
    rec.labels = ["dirty_a", "dirty_a", "clean_b", "clean_b"]
    rec.embeddings = rec._normalize_embeddings(np.stack([e_a1, e_a2, e_b1, e_b2]))
    # Query matches e_a1 at ~0.48 while e_a2 is orthogonal (top2_mean ~ 0.24) -> rejected
    q_spike = np.zeros(512, dtype=np.float32); q_spike[0] = 0.48; q_spike[3] = 0.877
    nm, _ = rec.recognize(q_spike, min_confidence=0.46)
    assert nm == "Unknown"
    # Query matches both clean_b vectors strongly -> accepted
    nm_ok, sc_ok = rec.recognize(e_b1, min_confidence=0.46)
    assert nm_ok == "clean_b" and sc_ok >= 0.99

    # 3. Lane camera profile masks the roadside poster box immediately
    prof = load_camera_profile("lane")
    assert prof.pose_conf >= 0.45 and len(prof.exclusion_areas) >= 1
    trk = PersonTracker(exclusion_areas=prof.exclusion_areas)
    obs = trk.update([PersonPose((1074.0, 176.0, 1130.0, 308.0), 0.50, np.zeros((17, 3), dtype=np.float32))], (720, 1280, 3), 100.0)
    assert len(obs) == 1 and obs[0].excluded and obs[0].suppressed


def test_live_roi_zones_sync_into_asset_flow_manager(tmp_path, monkeypatch):
    from database import get_db
    from routers import sentinel_assets
    from engine_v2.asset_flow_engine import AssetFlowManager

    db_file = tmp_path / "asset_roi_wiring.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)

    with TestSession() as db:
        db.add(models.Camera(id="cam-asset-1", name="Lab Desk", zone="Lab"))
        db.commit()

    fresh_mgr = AssetFlowManager(cache_ttl=60.0)
    monkeypatch.setattr(sentinel_assets, "SessionLocal", TestSession)
    monkeypatch.setattr("routers.sentinel_zones.get_asset_flow_manager", lambda: fresh_mgr)
    monkeypatch.setattr("routers.sentinel_assets.get_asset_flow_manager", lambda: fresh_mgr)

    def _override_db():
        s = TestSession()
        try:
            yield s
        finally:
            s.close()

    main.app.dependency_overrides[get_db] = _override_db
    client = TestClient(main.app)
    hdr = {"Authorization": "Bearer " + create_access_token({"sub": "admin_asset", "role": "admin"})}
    try:
        # 1. Create an inventory ROI polygon via /api/sentinel/zones/{camera_id}
        resp = client.post(
            "/api/sentinel/zones/cam-asset-1",
            headers=hdr,
            json={
                "zone_id": "DESK_BAY_1",
                "name": "Lab Worktable",
                "zone_type": "INVENTORY_SHELF",
                "severity": "HIGH",
                "normalized_polygon": [[0.1, 0.2], [0.8, 0.2], [0.8, 0.9], [0.1, 0.9]],
                "max_capacity": 5,
                "max_dwell_seconds": 10.0,
                "target_classes": ["laptop", "backpack"],
            },
        )
        assert resp.status_code == 201

        # 2. Verify bay immediately appears in /api/sentinel/assets/bays
        bays = client.get("/api/sentinel/assets/bays?camera_id=cam-asset-1", headers=hdr).json()
        assert len(bays) == 1
        assert bays[0]["zone_id"] == "DESK_BAY_1"
        assert bays[0]["camera_id"] == "cam-asset-1"
        assert bays[0]["max_capacity"] == 5
        assert bays[0]["current_count"] == 0

        # 3. Weak single-frame flicker (conf 0.50 < 0.65) is ignored; 2nd confirming frame anchors & triggers dwell alarm after 12s
        evs0, anchors0 = fresh_mgr.process_camera_frame(
            "cam-asset-1",
            [{"class": "laptop", "bbox": (0.3, 0.4, 0.5, 0.6), "conf": 0.50}],
            human_detections=[],
            now=999.5,
        )
        assert evs0 == [] and anchors0 == []

        evs1, anchors1 = fresh_mgr.process_camera_frame(
            "cam-asset-1",
            [{"class": "laptop", "bbox": (0.3, 0.4, 0.5, 0.6), "conf": 0.50}],
            human_detections=[],
            now=1000.0,
        )
        assert any(e["type"] == "ASSET_ENTER_ZONE" for e in evs1)
        assert len(anchors1) == 1

        evs2, anchors2 = fresh_mgr.process_camera_frame(
            "cam-asset-1",
            [],
            human_detections=[(0.25, 0.35, 0.55, 0.70)],
            now=1012.0,
        )
        assert anchors2[0]["is_occluded"] is True
        assert any(e["type"] == "ASSET_DWELL_VIOLATION" for e in evs2)

        alarms = client.get("/api/sentinel/assets/alarms?camera_id=cam-asset-1", headers=hdr).json()
        assert len(alarms) == 1 and alarms[0]["asset_class"] == "laptop"

        # 3b. Unoccluded disappearance for >= 5.0s triggers clean time-based exit
        evs3, anchors3 = fresh_mgr.process_camera_frame(
            "cam-asset-1",
            [],
            human_detections=[],
            now=1018.0,
        )
        assert any(e["type"] == "ASSET_EXIT_ZONE" for e in evs3)
        assert anchors3 == []

        # 4. Deactivate zone -> bay disappears cleanly from assets/bays
        del_res = client.delete("/api/sentinel/zones/cam-asset-1/DESK_BAY_1", headers=hdr)
        assert del_res.status_code == 200
        assert client.get("/api/sentinel/assets/bays?camera_id=cam-asset-1", headers=hdr).json() == []
    finally:
        main.app.dependency_overrides.pop(get_db, None)


def test_track_embedding_pool_and_shared_yolox_frame_cache():
    from rtsp_stream_manager import RtspCameraWorker
    from engine_v2.yolo_onnx import get_shared_yolox_detector

    w = RtspCameraWorker(camera_id="cam-pool", rtsp_url="webcam:0")
    e1 = np.zeros(512, dtype=np.float32); e1[0] = 0.9; e1[1] = float(np.sqrt(1.0 - 0.9 ** 2))
    e2 = np.zeros(512, dtype=np.float32); e2[0] = 0.9; e2[1] = -float(np.sqrt(1.0 - 0.9 ** 2))
    # 1st noisy vector alone yields None; 2nd opposing-noise vector averages toward axis-0 cleanly
    assert w._pool_track_embedding(7, e1, 80.0, 10.0) is None
    pooled = w._pool_track_embedding(7, e2, 80.0, 10.5)
    assert pooled is not None
    assert abs(float(pooled[0]) - 1.0) < 1e-4

    # Shared YOLOX detector returns identical cached detections on same frame without re-running ONNX
    det = get_shared_yolox_detector()
    if det is not None:
        img = np.zeros((360, 640, 3), dtype=np.uint8)
        r1 = det.predict(img, conf=0.38)
        calls = []
        orig = det._predict_yolox
        det._predict_yolox = lambda *a, **kw: (calls.append(1), orig(*a, **kw))[1]
        try:
            r2 = det.predict_cached(img, conf=0.38)
            assert calls == [] and r2 == r1
        finally:
            det._predict_yolox = orig
