"""A lone weak liveness heuristic must not flag a detection or raise a critical presentation-attack alert."""

import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from config import IST
from database import SessionLocal
from liveness import classify_spoof_kinds, spoof_is_corroborated
from main import app
from models import Alert, AuditLog, Camera

client = TestClient(app)
EDGE_KEY = os.environ.get("EDGE_API_KEY", "test-edge-api-key")

MONO = "Monochrome or low-saturation paper printout detected"
GLARE = "Specular screen/paper glare reflection detected (5.7% pixels)"
FLAT = "Flat/textureless printed medium detected (variance: 3.0)"
EDGE = "Edge liveness below threshold (0.22 < 0.45)"
MOIRE = "Screen moiré / halftone grid harmonic detected (ratio: 7.0)"
MISMATCH = "Client-server liveness mismatch: Edge reported 0.95 but server detected spoof artifacts (0.20)"


def test_classify_kinds():
    assert classify_spoof_kinds(MONO) == {"monochrome"}
    assert classify_spoof_kinds(f"{MONO}; {FLAT}; {MISMATCH}") == {"monochrome", "flat", "mismatch"}
    assert classify_spoof_kinds(MOIRE) == {"moire"}
    assert classify_spoof_kinds("") == set()
    assert classify_spoof_kinds(None) == set()


@pytest.mark.parametrize("reason", [GLARE, FLAT, f"{GLARE}", "Liveness score below threshold (0.40 < 0.45)", ""])
def test_single_weak_signal_is_not_corroborated(reason):
    assert spoof_is_corroborated(reason, True) is False


@pytest.mark.parametrize(
    "reason",
    [MOIRE, MONO, EDGE, f"{FLAT}; {GLARE}", f"{GLARE}; {MISMATCH}", f"{MONO}; {FLAT}; {MISMATCH}"],
)
def test_corroborated_signals(reason):
    assert spoof_is_corroborated(reason, True) is True


def test_not_spoof_is_never_corroborated():
    assert spoof_is_corroborated(f"{MONO}; {FLAT}", False) is False


@pytest.fixture
def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _post(cam_id, reason, db_session, monkeypatch):
    import routers.detections as det

    monkeypatch.setattr(det, "verify_server_liveness_and_image", lambda *a, **k: (0.28, True, reason, None))
    payload = {
        "camera_id": cam_id,
        "identity": "Unknown",
        "confidence": 80.0,
        "bbox": [10, 10, 100, 100],
        "timestamp": datetime.now(IST).isoformat(),
        "event_id": f"evt_corr_{uuid.uuid4().hex}",
        "clock_source": "edge_pc",
    }
    resp = client.post("/api/detections", json=payload, headers={"X-API-Key": EDGE_KEY})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _camera(db_session):
    cam_id = f"cam_corr_{uuid.uuid4().hex[:6]}"
    db_session.add(Camera(id=cam_id, name="Corroboration Cam", status="online"))
    db_session.commit()
    return cam_id


def test_weak_signal_keeps_status_and_raises_no_spoof_alert(db_session, monkeypatch):
    cam_id = _camera(db_session)
    data = _post(cam_id, GLARE, db_session, monkeypatch)
    assert data["status"] != "flagged"
    alerts = db_session.query(Alert).filter(Alert.camera_id == cam_id).all()
    assert not any("Presentation Attack" in (a.reason or "") for a in alerts)
    assert not any(a.severity == "critical" for a in alerts)
    assert db_session.query(AuditLog).filter(AuditLog.resource_id == data["id"]).count() == 0


def test_corroborated_signal_flags_and_alerts_once_per_minute(db_session, monkeypatch):
    cam_id = _camera(db_session)
    first = _post(cam_id, f"{FLAT}; {GLARE}", db_session, monkeypatch)
    second = _post(cam_id, f"{FLAT}; {GLARE}", db_session, monkeypatch)
    assert first["status"] == "flagged" and second["status"] == "flagged"
    crit = [
        a for a in db_session.query(Alert).filter(Alert.camera_id == cam_id).all()
        if "Presentation Attack" in (a.reason or "")
    ]
    assert len(crit) == 1 and crit[0].severity == "critical"
    # every flagged detection still leaves an audit row
    for d in (first, second):
        assert db_session.query(AuditLog).filter(
            AuditLog.action == "security.spoof_suspected", AuditLog.resource_id == d["id"]
        ).count() == 1


def test_saturated_smooth_skin_crop_is_not_monochrome():
    """Regression: a small, smooth, saturated skin-tone crop has tiny Cr/Cb spread but is NOT grey."""
    import cv2
    import numpy as np

    from liveness import verify_server_liveness_and_image

    rng = np.random.default_rng(0)
    img = np.zeros((34, 34, 3), dtype=np.uint8)
    img[:] = (90, 120, 200)  # BGR warm skin tone, clearly saturated
    img = np.clip(img.astype(np.int16) + rng.integers(-6, 7, img.shape), 0, 255).astype(np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    import base64

    _, _, reason, _ = verify_server_liveness_and_image(base64.b64encode(buf.tobytes()).decode(), 0.0)
    assert "onochrome" not in reason


def test_truly_grey_crop_is_still_monochrome():
    import base64

    import cv2
    import numpy as np

    from liveness import verify_server_liveness_and_image

    img = np.full((112, 112, 3), 128, dtype=np.uint8)
    ok, buf = cv2.imencode(".jpg", img)
    _, is_spoof, reason, _ = verify_server_liveness_and_image(base64.b64encode(buf.tobytes()).decode(), 0.0)
    assert is_spoof and "onochrome" in reason and spoof_is_corroborated(reason, is_spoof)
