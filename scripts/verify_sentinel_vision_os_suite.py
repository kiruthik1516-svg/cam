"""
Sentinel Vision OS - Comprehensive Multi-Capability Test Suite & Parity Audit.
Verifies all 4 modules:
  - Module B: Equipment HOI & Dynamic Geometry Engine
  - Module A: Workforce Attendance & Signed Tripwire
  - Module C: Asset Flow & Inventory Dwell Intelligence
  - Module D: Pest & Perimeter Hazard Shield
"""

import os
import sys
import time
from pathlib import Path
from datetime import datetime
import numpy as np
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.main import app
from engine_v2.schema import ZonePolicyConfig
from engine_v2.geometry_dynamic import (
    evaluate_asset_interaction_dynamic,
    compute_operator_scale_norm,
    KPT_LEFT_SHOULDER,
    KPT_RIGHT_SHOULDER,
    KPT_LEFT_HIP,
    KPT_RIGHT_HIP,
    KPT_LEFT_WRIST,
    KPT_RIGHT_WRIST
)
from engine_v2.attendance_engine import AttendanceTripwireEngine
from engine_v2.asset_flow_engine import AssetFlowIntelligenceEngine, BayZoneConfig
from engine_v2.pest_hazard_engine import (
    PestHazardIntelligenceEngine,
    HazardZoneConfig,
    NativeZoneCropper,
    TemporalConfirmationGate
)

client = TestClient(app)
AUTH_HEADERS = {"Authorization": "Bearer " + __import__("auth").create_access_token({"sub": "admin", "role": "admin"})}


def audit_module_b_equipment_hoi():
    print("\n--- Auditing Module B: Equipment HOI & Dynamic Geometry ---")
    zone = ZonePolicyConfig(
        zone_id="ZONE_VALVE_1",
        name="Valve Control Alpha",
        normalized_polygon=[(0.48, 0.48), (0.52, 0.48), (0.52, 0.52), (0.48, 0.52)],
        reach_mode="ANATOMICAL_TORSO",
        reach_factor=0.08,
        min_reach_norm=0.01
    )

    # 17 COCO keypoints: [x, y, conf]
    kpts = np.zeros((17, 3), dtype=float)
    kpts[KPT_LEFT_SHOULDER] = [0.45, 0.35, 0.90]
    kpts[KPT_RIGHT_SHOULDER] = [0.55, 0.35, 0.90]
    kpts[KPT_LEFT_HIP] = [0.45, 0.55, 0.85]
    kpts[KPT_RIGHT_HIP] = [0.55, 0.55, 0.85]
    kpts[KPT_LEFT_WRIST] = [0.50, 0.50, 0.95]  # Direct touch on valve (inside polygon)
    kpts[KPT_RIGHT_WRIST] = [0.10, 0.10, 0.10]

    person_bbox = (0.40, 0.30, 0.60, 0.85)

    res = evaluate_asset_interaction_dynamic(
        person_box_norm=person_bbox,
        keypoints_norm=kpts,
        zone_policy=zone
    )
    assert res["interacted"] is True
    assert res["wrist_contact"] is True
    assert res["normalization_branch"] == "TORSO_MIDPOINT"
    print("  [PASS] Mid-torso normalized touch interaction confirmed.")


def audit_module_a_attendance():
    print("\n--- Auditing Module A: Workforce Attendance & Tripwire Engine ---")
    engine = AttendanceTripwireEngine(
        gate_name="Main Turnstile Gate",
        tripwire_coords=((0.1, 0.5), (0.9, 0.5)),
        hysteresis_delta=0.03,
        cooldown_sec=60.0
    )

    t0 = time.time()
    # Step 1: Outside approaching tripwire (signed_dist < -0.03)
    res1 = engine.process_person_track(
        track_id="trk-101",
        bbox_norm=(0.45, 0.20, 0.55, 0.40),  # bottom Y = 0.40 (above tripwire, outside)
        facial_match_id="EMP-1001",
        facial_similarity=0.92,
        current_time=t0
    )
    assert res1 is None  # Initial state establishment

    # Step 2: Crosses inside tripwire (bottom Y = 0.65 -> inside)
    res2 = engine.process_person_track(
        track_id="trk-101",
        bbox_norm=(0.45, 0.45, 0.55, 0.65),
        facial_match_id="EMP-1001",
        facial_similarity=0.92,
        current_time=t0 + 1.0
    )
    assert res2 is not None
    assert res2["action"] == "CLOCK_IN"
    assert res2["subject_id"] == "EMP-1001"
    assert res2["attribution_tier"] == "DIRECT_MATCH"

    # Step 3: Worker exits through gate facing backwards (no face match) after 75s
    res3 = engine.process_person_track(
        track_id="trk-101",
        bbox_norm=(0.45, 0.20, 0.55, 0.40),  # back outside
        facial_match_id=None,  # Back of head
        facial_similarity=None,
        current_time=t0 + 75.0  # Beyond cooldown
    )
    assert res3 is not None
    assert res3["action"] == "CLOCK_OUT"
    assert res3["subject_id"] == "EMP-1001"
    assert res3["attribution_tier"] == "TRACK_INHERITED"
    print("  [PASS] Signed hysteresis tripwire & identity inheritance confirmed.")


def audit_module_c_asset_flow():
    print("\n--- Auditing Module C: Asset Flow & Inventory Dwell ---")
    engine = AssetFlowIntelligenceEngine(camera_id="lane")
    engine.register_zone(BayZoneConfig(
        zone_id="TEST_BAY",
        name="Test Bay",
        zone_type="INVENTORY_BAY",
        polygon_uv=[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
        max_capacity=5,
        max_dwell_seconds=60.0,
        target_classes=["chemical_drum"]
    ))

    t0 = time.time()
    # Frame 1: Asset enters bay
    alarms1 = engine.process_frame(
        asset_detections=[{"class": "chemical_drum", "bbox": (0.2, 0.2, 0.4, 0.4), "conf": 0.90}],
        human_detections=[],
        current_time=t0
    )
    assert len(engine.anchors) == 1
    asset_id = list(engine.anchors.keys())[0]

    # Test Human Occlusion Freeze Safeguard
    engine.process_frame(
        asset_detections=[],  # Camera temporarily cannot see asset
        human_detections=[(0.15, 0.15, 0.45, 0.5)],  # Worker standing in front
        current_time=t0 + 5.0
    )
    assert engine.anchors[asset_id].is_occluded_by_human is True

    # Test Dwell Violation Alarm
    alarms_dwell = engine.process_frame(
        asset_detections=[{"class": "chemical_drum", "bbox": (0.2, 0.2, 0.4, 0.4), "conf": 0.90}],
        human_detections=[],
        current_time=t0 + 65.0  # Exceeds 60s
    )
    assert len(alarms_dwell) >= 1
    assert alarms_dwell[0]["type"] == "ASSET_DWELL_VIOLATION"
    print("  [PASS] Spatial anchors, occlusion freeze & dwell violations confirmed.")


def audit_module_d_hazard_shield():
    print("\n--- Auditing Module D: Pest & Perimeter Hazard Shield ---")
    frame = np.zeros((1620, 2880, 3), dtype=np.uint8)
    patch, bbox = NativeZoneCropper.crop_native_polygon_patch(
        frame, [(0.2, 0.2), (0.6, 0.2), (0.6, 0.6), (0.2, 0.6)], margin_pct=0.0
    )
    assert patch.shape == (648, 1152, 3)

    gate = TemporalConfirmationGate(min_consecutive=2, max_window_sec=2.0)
    assert gate.record_sighting("zone1:rat", 100.0) is False  # Suppressed transient
    assert gate.record_sighting("zone1:rat", 100.5) is True   # Confirmed persistent
    print("  [PASS] Native 3K zone cropper & temporal confirmation gate confirmed.")


def audit_api_endpoints():
    print("\n--- Auditing Full Platform API Endpoints ---")
    # Module B & Platform Sessions Ledger
    r = client.get("/api/sentinel/sessions?limit=5", headers=AUTH_HEADERS)
    assert r.status_code == 200
    print("  [PASS] GET /api/sentinel/sessions -> 200 OK")

    # Module A Attendance
    r = client.get("/api/sentinel/attendance/today", headers=AUTH_HEADERS)
    assert r.status_code == 200
    print("  [PASS] GET /api/sentinel/attendance/today -> 200 OK")

    # Module C Asset Flow
    r = client.get("/api/sentinel/assets/bays", headers=AUTH_HEADERS)
    assert r.status_code == 200
    print("  [PASS] GET /api/sentinel/assets/bays -> 200 OK")

    # Module D Hazard Shield
    r = client.get("/api/sentinel/hazards/summary", headers=AUTH_HEADERS)
    assert r.status_code == 200
    print("  [PASS] GET /api/sentinel/hazards/summary -> 200 OK")


if __name__ == "__main__":
    print("================================================================================")
    print("SENTINEL VISION OS - MULTI-CAPABILITY PLATFORM VERIFICATION AUDIT")
    print("================================================================================")
    audit_module_b_equipment_hoi()
    audit_module_a_attendance()
    audit_module_c_asset_flow()
    audit_module_d_hazard_shield()
    audit_api_endpoints()
    print("\n================================================================================")
    print("ALL MODULE AUDITS PASSED WITH 100% SUCCESS!")
    print("================================================================================")
