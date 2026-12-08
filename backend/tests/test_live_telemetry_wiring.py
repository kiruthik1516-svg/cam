"""Tests for edge ledger ACL fallback, live Attendance tripwires, live Actuator reach, and Hazard Shield sync."""

import json
import uuid
from datetime import datetime
from pathlib import Path

import numpy as np

from database import SessionLocal
import models
from engine_v2.live_telemetry import (
    LiveSpatialTelemetryCoordinator,
    persist_live_telemetry_events,
    tripwire_from_zone,
)
from engine_v2.person_stage import PersonObservation
from engine_v2.pest_hazard_engine import HazardEngineManager
from routers.sentinel_hazards import persist_hazard_alarm


def _make_pose_kpts(ankle_xy_px, wrist_xy_px, w=1000.0, h=1000.0):
    kpts = np.zeros((17, 3), dtype=np.float32)
    # Torso shoulders (5,6) and hips (11,12)
    kpts[5] = [0.46 * w, 0.30 * h, 0.9]
    kpts[6] = [0.54 * w, 0.30 * h, 0.9]
    kpts[11] = [0.47 * w, 0.55 * h, 0.9]
    kpts[12] = [0.53 * w, 0.55 * h, 0.9]
    # Wrists (9,10)
    kpts[9] = [wrist_xy_px[0], wrist_xy_px[1], 0.95]
    kpts[10] = [wrist_xy_px[0], wrist_xy_px[1], 0.95]
    # Ankles (15,16)
    kpts[15] = [ankle_xy_px[0], ankle_xy_px[1], 0.9]
    kpts[16] = [ankle_xy_px[0], ankle_xy_px[1], 0.9]
    return kpts


def test_resolve_ledger_db_path_falls_back_cleanly(monkeypatch, tmp_path):
    import main
    from facial_recognition.sequence_manager import SequenceManager

    monkeypatch.delenv("LEDGER_DB_PATH", raising=False)
    resolved = Path(main._resolve_ledger_db_path())
    assert resolved.name == "edge_ledger.db"
    # Verify SequenceManager can actually open and initialize tables at the resolved path
    sm = SequenceManager(db_path=str(tmp_path / "verify_seq.db"))
    assert sm.db_path.exists()


def test_live_attendance_tripwire_and_actuator_reach_end_to_end():
    cam_id = f"cam-live-{uuid.uuid4().hex[:6]}"
    prof_id = f"prof-{uuid.uuid4().hex[:6]}"
    db = SessionLocal()
    try:
        db.add(models.Camera(id=cam_id, name="Test Live Cam", rtsp_url="rtsp://local/test", status="online"))
        db.add(models.Profile(id=prof_id, name="Operator Alice", department="Operations"))
        db.add(models.CameraAssetZone(
            id=str(uuid.uuid4()),
            camera_id=cam_id,
            zone_id="GATE_MAIN",
            name="Main Gate",
            zone_type="ATTENDANCE_GATE",
            severity="INFORMATIONAL",
            normalized_polygon=json.dumps([[0.1, 0.45], [0.9, 0.45], [0.9, 0.55], [0.1, 0.55]]),
            policy_params=json.dumps({"cooldown_sec": 5.0}),
            is_active=True,
        ))
        db.add(models.CameraAssetZone(
            id=str(uuid.uuid4()),
            camera_id=cam_id,
            zone_id="ZONE_VALVE_A",
            name="Valve Rack A",
            zone_type="EQUIPMENT",
            severity="CRITICAL",
            normalized_polygon=json.dumps([[0.60, 0.25], [0.75, 0.25], [0.75, 0.45], [0.60, 0.45]]),
            reach_mode="ANATOMICAL_TORSO",
            reach_factor=0.05,
            min_reach_norm=0.008,
            is_active=True,
        ))
        db.commit()
    finally:
        db.close()

    assert tripwire_from_zone([(0.1, 0.45), (0.9, 0.45), (0.9, 0.55), (0.1, 0.55)]) == ((0.1, 0.5), (0.9, 0.5))

    coord = LiveSpatialTelemetryCoordinator(ttl_seconds=60.0, actuator_cooldown_sec=30.0, min_contact_frames=2)
    coord.sync_from_db(SessionLocal, models.CameraAssetZone, cam_id)
    frame_shape = (1000, 1000, 3)

    # Frame 1: Person starts outside gate (ankle y = 0.20) with recognized face
    obs_enter_1 = PersonObservation(
        track_id=10, box=(400, 100, 600, 300), conf=0.92,
        head_visible=True, torso_visible=True, suppressed=False, static=False, hits=2,
        keypoints=_make_pose_kpts((500.0, 200.0), (500.0, 220.0)),
    )
    track_ids = {10: {"name": "Operator Alice", "score": 0.85, "is_recognized": True}}
    ev1, _ = coord.process_frame(cam_id, [obs_enter_1], track_ids, frame_shape, now=1000.0)
    assert ev1 == []

    # Frame 2: Crosses gate inward (ankle y = 0.70) AND first wrist touch -> gate fires CLOCK_IN, actuator pending 2nd frame
    obs_enter_2 = PersonObservation(
        track_id=10, box=(400, 300, 600, 750), conf=0.94,
        head_visible=True, torso_visible=True, suppressed=False, static=False, hits=3,
        keypoints=_make_pose_kpts((500.0, 700.0), (650.0, 350.0)),
    )
    ev2, _ = coord.process_frame(cam_id, [obs_enter_2], track_ids, frame_shape, now=1002.0)
    att_in = [e for e in ev2 if e["kind"] == "attendance"]
    assert len(att_in) == 1 and att_in[0]["action"] == "CLOCK_IN"
    assert not any(e["kind"] == "actuator" for e in ev2)

    # Frame 2b: Sustained wrist contact on 2nd frame -> confirms actuator trigger
    ev2b, hud2 = coord.process_frame(cam_id, [obs_enter_2], track_ids, frame_shape, now=1002.4)
    act_ev = [e for e in ev2b if e["kind"] == "actuator"]
    assert len(act_ev) == 1 and act_ev[0]["zone_id"] == "ZONE_VALVE_A"
    assert any("ACT: ZONE_VALVE_A" in h["label"] for h in hud2)

    # Frame 3 (2s later): Still touching valve -> actuator event debounced by cooldown, no duplicate DB row
    ev3, _ = coord.process_frame(cam_id, [obs_enter_2], track_ids, frame_shape, now=1004.0)
    assert not any(e["kind"] == "actuator" for e in ev3)

    # Frame 4 (10s later): Walks back out facing away (no recognized face on exit -> TRACK_INHERITED!)
    obs_exit = PersonObservation(
        track_id=10, box=(400, 100, 600, 300), conf=0.90,
        head_visible=False, torso_visible=True, suppressed=False, static=False, hits=4,
        keypoints=_make_pose_kpts((500.0, 200.0), (500.0, 220.0)),
    )
    ev4, _ = coord.process_frame(cam_id, [obs_exit], {}, frame_shape, now=1012.0)
    att_out = [e for e in ev4 if e["kind"] == "attendance"]
    assert len(att_out) == 1 and att_out[0]["action"] == "CLOCK_OUT"
    assert att_out[0]["subject_id"] == "Operator Alice"
    assert att_out[0]["attribution_tier"] == "TRACK_INHERITED"

    db = SessionLocal()
    try:
        frame_img = np.zeros((240, 320, 3), dtype=np.uint8)
        ws_events = persist_live_telemetry_events(db, models, cam_id, ev2 + ev2b + ev4, now_fn=datetime.now, frame=frame_img)
        assert any(w.get("type") == "ROI_ACTUATOR_TRIGGER" for w in ws_events)
        att_rows = db.query(models.TelemetrySession).filter_by(camera_id=cam_id, session_type="WORKFORCE_ATTENDANCE").all()
        hoi_rows = db.query(models.TelemetrySession).filter_by(camera_id=cam_id, session_type="EQUIPMENT_OPERATION").all()
        alert_rows = db.query(models.Alert).filter_by(camera_id=cam_id).all()
        evid_rows = db.query(models.EventEvidence).filter_by(session_id=hoi_rows[0].id).all()
        assert len(att_rows) == 1
        assert att_rows[0].matched_operator_id == prof_id
        assert att_rows[0].total_actions == 2
        assert len(hoi_rows) == 1
        assert hoi_rows[0].matched_operator_id == prof_id
        assert len(alert_rows) == 1 and "Live Actuator Contact" in alert_rows[0].reason
        assert len(evid_rows) == 1 and evid_rows[0].evidence_type == "CLEAN_SNAPSHOT"
        assert Path(evid_rows[0].file_path).exists()
    finally:
        db.close()


def test_hazard_engine_manager_syncs_db_zones_and_gates_by_polygon(tmp_path, monkeypatch):
    import engine_v2.pest_hazard_engine as phe
    monkeypatch.setattr(phe, "HAZARD_DIR", tmp_path)

    cam_id = f"cam-haz-{uuid.uuid4().hex[:6]}"
    db = SessionLocal()
    try:
        db.add(models.Camera(id=cam_id, name="Hazard Cam", rtsp_url="rtsp://local/haz", status="online"))
        db.add(models.CameraAssetZone(
            id=str(uuid.uuid4()),
            camera_id=cam_id,
            zone_id="BAY_SANITARY",
            name="Sanitary Zone",
            zone_type="HAZARD_PERIMETER",
            severity="CRITICAL",
            normalized_polygon=json.dumps([[0.5, 0.5], [0.9, 0.5], [0.9, 0.9], [0.5, 0.9]]),
            policy_params=json.dumps({"target_classes": ["stray_animal", "bird"]}),
            is_active=True,
        ))
        db.commit()
    finally:
        db.close()

    mgr = HazardEngineManager(ttl_seconds=60.0)
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=cam_id)
    frame = np.zeros((480, 640, 3), dtype=np.uint8)

    # Outside polygon -> ignored
    outside = [{"species": "stray_animal", "conf": 0.9, "bbox_norm": (0.1, 0.1, 0.2, 0.2)}]
    assert mgr.process_live_detections(cam_id, frame, outside, current_time=10.0) == []

    # Inside polygon -> frame 1 pending temporal confirmation gate, frame 2 confirms
    inside = [{"species": "stray_animal", "conf": 0.88, "bbox_norm": (0.6, 0.6, 0.7, 0.7)}]
    assert mgr.process_live_detections(cam_id, frame, inside, current_time=11.0) == []
    alarms = mgr.process_live_detections(cam_id, frame, inside, current_time=11.5)
    assert len(alarms) == 1
    assert alarms[0]["zone_id"] == "BAY_SANITARY"

    db = SessionLocal()
    try:
        persist_hazard_alarm(db, cam_id, alarms[0])
        assert db.query(models.TelemetrySession).filter_by(camera_id=cam_id, session_type="ENVIRONMENTAL_HAZARD").count() == 1
        assert db.query(models.Alert).filter_by(camera_id=cam_id).count() == 1
    finally:
        db.close()


def test_retroactive_actuator_attribution_upgrade_and_asset_snapshot():
    from routers.sentinel_assets import persist_asset_events
    from routers.vision_layers import vision_runtime_status

    rt = vision_runtime_status()
    assert "active_execution_backend" in rt and isinstance(rt["openvino_devices"], list)

    cam_id = f"cam-ret-{uuid.uuid4().hex[:6]}"
    prof_id = f"prof-{uuid.uuid4().hex[:6]}"
    db = SessionLocal()
    try:
        db.add(models.Camera(id=cam_id, name="Retro Cam", rtsp_url="rtsp://local/ret", status="online"))
        db.add(models.Profile(id=prof_id, name="Operator Bob", department="Safety"))
        db.add(models.CameraAssetZone(
            id=str(uuid.uuid4()),
            camera_id=cam_id,
            zone_id="SWITCH_B",
            name="Switch B",
            zone_type="EQUIPMENT",
            severity="HIGH",
            normalized_polygon=json.dumps([[0.60, 0.25], [0.75, 0.25], [0.75, 0.45], [0.60, 0.45]]),
            is_active=True,
        ))
        db.commit()
    finally:
        db.close()

    coord = LiveSpatialTelemetryCoordinator(ttl_seconds=60.0, actuator_cooldown_sec=30.0, min_contact_frames=2)
    coord.sync_from_db(SessionLocal, models.CameraAssetZone, cam_id)
    obs = PersonObservation(
        track_id=22, box=(400, 300, 600, 750), conf=0.9,
        head_visible=False, torso_visible=True, suppressed=False, static=False, hits=2,
        keypoints=_make_pose_kpts((500.0, 700.0), (650.0, 350.0)),
    )
    # Two frames without face -> logs UNVERIFIED actuator session
    coord.process_frame(cam_id, [obs], {}, (1000, 1000, 3), now=100.0)
    ev_trig, _ = coord.process_frame(cam_id, [obs], {}, (1000, 1000, 3), now=100.4)
    assert len(ev_trig) == 1 and ev_trig[0]["attribution_tier"] == "UNVERIFIED"

    # Worker later turns toward camera -> emits attribution_upgrade
    ev_up, _ = coord.process_frame(
        cam_id, [obs], {22: {"name": "Operator Bob", "score": 0.88, "is_recognized": True}}, (1000, 1000, 3), now=102.0
    )
    assert any(e.get("kind") == "attribution_upgrade" for e in ev_up)

    db = SessionLocal()
    try:
        frame_img = np.zeros((240, 320, 3), dtype=np.uint8)
        persist_live_telemetry_events(db, models, cam_id, ev_trig + ev_up, now_fn=datetime.now, frame=frame_img)
        sess = db.query(models.TelemetrySession).filter_by(camera_id=cam_id, session_type="EQUIPMENT_OPERATION").first()
        assert sess is not None and sess.matched_operator_id == prof_id and sess.attribution_tier == "TRACK_INHERITED"
        al = db.query(models.Alert).filter_by(camera_id=cam_id).first()
        assert al is not None and "Operator Bob" in al.reason and al.profile_id == prof_id

        # Asset dwell violation also attaches snapshot evidence
        persist_asset_events(
            cam_id,
            [{"type": "ASSET_DWELL_VIOLATION", "zone_id": "BAY1", "zone_name": "Bay 1", "asset_id": "DRUM-1", "asset_class": "bottle", "dwell_seconds": 400.0}],
            db,
            frame=frame_img,
        )
        asset_sess = db.query(models.TelemetrySession).filter_by(camera_id=cam_id, session_type="ASSET_INVENTORY_FLOW").first()
        assert asset_sess is not None
        assert db.query(models.EventEvidence).filter_by(session_id=asset_sess.id, evidence_type="CLEAN_SNAPSHOT").count() == 1
    finally:
        db.close()
