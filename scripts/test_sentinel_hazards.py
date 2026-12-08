"""
Unit and integration tests for Sentinel Vision OS Module D:
Environmental, Small Pest & Perimeter Hazard Shield Engine and API endpoints.
"""

import os
import sys
import time
from datetime import datetime
from pathlib import Path
import numpy as np
import pytest
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine_v2.pest_hazard_engine import (
    NativeZoneCropper,
    HazardZoneConfig,
    TemporalConfirmationGate,
    PestHazardIntelligenceEngine
)
from backend.main import app

client = TestClient(app)


def test_native_zone_cropper():
    # 3K test canvas: 2880 x 1620
    frame = np.zeros((1620, 2880, 3), dtype=np.uint8)
    frame[500:800, 1000:1500] = (255, 200, 100)

    # UV polygon: (0.35, 0.30) to (0.55, 0.50)
    polygon_uv = [(0.35, 0.30), (0.55, 0.30), (0.55, 0.50), (0.35, 0.50)]

    patch, bbox = NativeZoneCropper.crop_native_polygon_patch(frame, polygon_uv, margin_pct=0.0)
    px_x1, px_y1, px_x2, px_y2 = bbox

    assert px_x1 == int(round(0.35 * 2880))
    assert px_y1 == int(round(0.30 * 1620))
    assert px_x2 == int(round(0.55 * 2880))
    assert px_y2 == int(round(0.50 * 1620))

    h_patch, w_patch = patch.shape[:2]
    assert h_patch == px_y2 - px_y1
    assert w_patch == px_x2 - px_x1
    assert patch.shape == (324, 576, 3)
    print("test_native_zone_cropper passed.")


def test_temporal_confirmation_gate():
    gate = TemporalConfirmationGate(min_consecutive=2, max_window_sec=2.0)
    now = time.time()

    # Sighting 1: Single detection should be filtered
    assert gate.record_sighting("trench:rodent", now) is False

    # Sighting 2: Detection within 2 seconds confirms alarm
    assert gate.record_sighting("trench:rodent", now + 0.5) is True

    # After reset
    gate.reset("trench:rodent")
    assert gate.record_sighting("trench:rodent", now + 1.0) is False

    # Fleeting dust/insect timeout: Detection separated by 3.5s should not confirm
    gate.reset("trench:rodent")
    gate.record_sighting("trench:rodent", now)
    assert gate.record_sighting("trench:rodent", now + 3.5) is False
    print("test_temporal_confirmation_gate passed.")


def test_after_hours_schedule():
    engine = PestHazardIntelligenceEngine()
    zone = HazardZoneConfig(
        zone_id="TEST_SCHEDULE",
        name="Night Perimeter",
        zone_type="PERIMETER_INTRUSION",
        polygon_uv=[(0, 0), (1, 0), (1, 1), (0, 1)],
        schedule_active_hours=("22:00", "05:00")
    )

    # 23:30 should be active
    dt_active = datetime(2026, 11, 13, 23, 30)
    assert engine.is_schedule_active(zone, dt_active) is True

    # 02:15 should be active
    dt_active_am = datetime(2026, 11, 14, 2, 15)
    assert engine.is_schedule_active(zone, dt_active_am) is True

    # 14:00 (midday) should be inactive
    dt_inactive = datetime(2026, 11, 13, 14, 0)
    assert engine.is_schedule_active(zone, dt_inactive) is False
    print("test_after_hours_schedule passed.")


def test_hazard_api_endpoints():
    auth_headers = {"Authorization": "Bearer " + __import__("auth").create_access_token({"sub": "admin", "role": "admin"})}

    # 1. Summary endpoint
    res = client.get("/api/sentinel/hazards/summary", headers=auth_headers)
    assert res.status_code == 200
    data = res.json()
    assert "kpis" in data
    assert "monitored_zones" in data
    assert len(data["monitored_zones"]) >= 3
    assert data["kpis"]["monitored_zones_count"] >= 3

    # 2. Zones endpoint
    res_zones = client.get("/api/sentinel/hazards/zones", headers=auth_headers)
    assert res_zones.status_code == 200
    zones = res_zones.json()
    assert any(z["zone_id"] == "TRENCH_EAST" for z in zones)

    # 3. Simulate detection endpoint
    sim_payload = {
        "zone_id": "TRENCH_EAST",
        "species": "rodent",
        "confidence": 0.96,
        "consecutive_count": 2,
        "force_after_hours": True
    }
    res_sim = client.post("/api/sentinel/hazards/simulate", json=sim_payload, headers=auth_headers)
    assert res_sim.status_code == 201
    sim_data = res_sim.json()
    assert sim_data["status"] == "success"
    alarm = sim_data["alarm"]
    assert alarm["species"] == "rodent"
    assert "native_crop_file" in alarm
    assert "sha256_hash" in alarm

    # 4. Evidence streaming endpoint (public media path, no auth needed)
    crop_fname = alarm["native_crop_file"]
    res_evid = client.get(f"/api/sentinel/hazards/evidence/{crop_fname}")
    assert res_evid.status_code == 200
    assert res_evid.headers["content-type"] == "image/jpeg"
    assert len(res_evid.content) > 0
    print("test_hazard_api_endpoints passed.")


if __name__ == "__main__":
    test_native_zone_cropper()
    test_temporal_confirmation_gate()
    test_after_hours_schedule()
    test_hazard_api_endpoints()
    print("ALL MODULE D TESTS PASSED PERFECTLY!")
