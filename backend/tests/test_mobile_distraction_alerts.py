import os
import sys
import numpy as np
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_DIR = os.path.abspath(os.path.join(BACKEND_DIR, ".."))
for p in (BACKEND_DIR, ROOT_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import models
from engine_v2.vision_registry import DetectedObject, DetectorConfig, VisionModelRegistry, _phone_near_active_pose
from engine_v2.vision_rules import VisionRule, VisionRuleEngine
from engine_v2.yolo_onnx import YoloDetection


class _TrackingYoloStub:
    def __init__(self, cached_preds=None, crop_preds=None):
        self.cached_calls = 0
        self.crop_calls = 0
        self._cached_preds = cached_preds or []
        self._crop_preds = crop_preds or []

    def predict_cached(self, _frame, conf=0.5):
        self.cached_calls += 1
        return [d for d in self._cached_preds if d.conf >= conf]

    def predict(self, _crop, conf=0.5):
        self.crop_calls += 1
        return [d for d in self._crop_preds if d.conf >= conf]


def test_pose_proximity_filters_phone_far_below_wrists_and_head():
    kpts = np.zeros((17, 3), dtype=np.float32)
    # Person box [100, 50, 220, 350] (height 300): nose at y=90, wrists at y=160
    kpts[0] = [160.0, 90.0, 0.9]
    kpts[9] = [145.0, 160.0, 0.9]
    kpts[10] = [175.0, 160.0, 0.9]

    assert _phone_near_active_pose([140, 145, 168, 175], [100, 50, 220, 350], kpts) is True
    # False positive near lower table edge / shoes (y=310..340, >150px away from wrists/head and >65% down)
    assert _phone_near_active_pose([135, 310, 165, 340], [100, 50, 220, 350], kpts) is False
    # Zeroed / absent keypoints remain allowed for non-pose frames
    assert _phone_near_active_pose([135, 310, 165, 340], [100, 50, 220, 350], np.zeros((17, 3))) is True


def test_prohibited_objects_temporal_confirmation_gate(tmp_path):
    rules_file = tmp_path / "rules.json"
    rules_file.write_text("[]", encoding="utf-8")
    eng = VisionRuleEngine(config_file=rules_file)
    eng.rules = {
        "rule_phone": VisionRule(
            id="rule_phone",
            name="No Mobile Phones",
            description="",
            camera_ids=["all"],
            zone_ids=["all"],
            rule_type="PROHIBITED_OBJECTS",
            target_detector="mobile_distraction",
            prohibited_labels=["cell phone", "phone"],
            severity="high",
            cooldown_sec=15.0,
            enabled=True,
        )
    }

    mod_obj = [DetectedObject("mobile_distraction", "compliance", "cell phone", 0.58, [10, 10, 30, 35], parent_person_id="trk_2")]
    # Hit 1 at borderline confidence (< 0.72): suppressed pending second frame confirmation
    assert eng.evaluate("cam-1", "Office", mod_obj, person_id="trk_2", now=100.0) == []
    # Hit 2 within 4s confirms distraction and emits alert
    res = eng.evaluate("cam-1", "Office", mod_obj, person_id="trk_2", now=101.5)
    assert len(res) == 1
    assert "Cell Phone" in res[0].reason
    # Within 15s cooldown -> debounced
    assert eng.evaluate("cam-1", "Office", mod_obj, person_id="trk_2", now=105.0) == []


def test_mobile_layer_reuses_shared_cached_full_frame_for_wide_crops(tmp_path):
    cfg_file = tmp_path / "detectors.json"
    cfg_file.write_text("[]", encoding="utf-8")
    reg = VisionModelRegistry(config_file=cfg_file)
    reg.detectors = {
        "mobile_distraction": DetectorConfig(
            id="mobile_distraction",
            name="Mobile Phone / Distraction",
            description="",
            category="compliance",
            target="person_crop",
            model_path="yolox_s.onnx",
            labels=["cell phone"],
            confidence_threshold=0.5,
            frame_stride=1,
            enabled=True,
        )
    }
    stub = _TrackingYoloStub(
        cached_preds=[YoloDetection(67, "cell phone", 0.85, (160.0, 120.0, 190.0, 155.0))],
        crop_preds=[],
    )
    reg._loaded_models["mobile_distraction"] = stub

    frame = np.zeros((480, 840, 3), dtype=np.uint8)
    crops = [
        {"person_id": "trk_1", "bbox": [100, 50, 260, 350]},   # width=160 >= 140 -> cached
        {"person_id": "trk_2", "bbox": [400, 50, 560, 350]},   # width=160 >= 140 -> cached
    ]
    objs = reg.run_inference(frame, person_crops=crops, source="live")
    assert stub.cached_calls == 1
    assert stub.crop_calls == 0
    assert len(objs) == 1
    assert objs[0].parent_person_id == "trk_1"


def test_rtsp_alert_specs_attribute_recognized_operator(tmp_path, monkeypatch):
    from rtsp_stream_manager import RtspCameraWorker

    db_file = tmp_path / "mobile_attr.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    models.Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(bind=engine)

    with SessionLocal() as db:
        db.add(models.Camera(id="reception", name="Reception", zone="Reception"))
        db.add(models.Profile(id="prof-kiru", name="kiru", role=models.ProfileRole.employee))
        db.commit()

    monkeypatch.setattr("engine_v2.live_telemetry.record_evidence_row", lambda *a, **kw: None)
    monkeypatch.setattr(RtspCameraWorker, "_broadcast_ws_alerts", staticmethod(lambda *_a, **_kw: None))

    worker = RtspCameraWorker(camera_id="reception", rtsp_url="", db_session_factory=SessionLocal)
    frame = np.zeros((240, 320, 3), dtype=np.uint8)
    worker._persist_alert_specs(
        [{
            "camera_id": "reception",
            "person_id": "trk_4",
            "rule_id": "rule_no_phones_on_deck",
            "severity": "high",
            "reason": "Live [Reception] Prohibited Object Violation: Cell Phone Detected",
        }],
        frame=frame,
        track_identities={4: {"name": "kiru", "score": 0.64, "is_recognized": True, "ts": 100.0}},
    )

    with SessionLocal() as db:
        alert = db.query(models.Alert).first()
        sess = db.query(models.TelemetrySession).filter(models.TelemetrySession.session_type == "SAFETY_POLICY_ALERT").first()
        assert alert is not None
        assert alert.profile_id == "prof-kiru"
        assert "(Operator: kiru)" in alert.reason
        assert sess is not None
        assert sess.matched_operator_id == "prof-kiru"
        assert sess.attribution_tier == "DIRECT_BIOMETRIC"


def test_default_mobile_rule_enabled_for_all_zones():
    eng = VisionRuleEngine()
    rule = eng.rules.get("rule_no_phones_on_deck")
    assert rule is not None
    assert rule.enabled is True
    assert "all" in rule.zone_ids
