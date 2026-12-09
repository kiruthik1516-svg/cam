import sys
import uuid
from pathlib import Path

import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

import camera_health as ch
from camera_health import CameraHealthMonitor, expected_camera_ids, system_health_for
from database import SessionLocal
from models import Alert, Camera, CameraStatus


@pytest.fixture
def db():
    s = SessionLocal()
    try:
        yield s
    finally:
        s.close()


def _cam(db, status=CameraStatus.online, url="rtsp://10.0.0.9/stream1"):
    cid = f"hc_{uuid.uuid4().hex[:8]}"
    db.add(Camera(id=cid, name=f"Health {cid}", status=status, rtsp_url=url))
    db.commit()
    return cid


def _alerts(db, cid):
    return db.query(Alert).filter(Alert.camera_id == cid, Alert.reason.ilike("Camera feed lost%")).all()


def test_system_health_rule():
    assert system_health_for({"a", "b"}, {"a", "b"}) == "green"
    assert system_health_for({"a", "b"}, {"a", "b", "x"}) == "green"
    assert system_health_for({"a", "b"}, {"a"}) == "yellow"
    assert system_health_for({"a", "b"}, set()) == "red"
    assert system_health_for(set(), {"a"}) == "yellow"  # nothing switched on: not "nominal"


def test_expected_cameras_are_only_those_switched_on_with_a_source(db):
    on = _cam(db)
    off = _cam(db, status=CameraStatus.offline)
    no_src = _cam(db, url="")
    exp = expected_camera_ids(db)
    assert on in exp
    assert off not in exp and no_src not in exp


def test_feed_lost_alert_once_per_outage_then_recovery(db, monkeypatch):
    cid = _cam(db)
    monkeypatch.setattr(ch, "expected_camera_ids", lambda _db: {cid})
    mon = CameraHealthMonitor(started_at=0.0)

    assert mon.check_once(db, set(), now=1000.0) == []          # just went missing
    assert _alerts(db, cid) == []
    assert mon.check_once(db, set(), now=1050.0) == []          # still inside the 90 s allowance
    ev = mon.check_once(db, set(), now=1100.0)                  # 100 s without frames
    assert ev == [{"type": "down", "camera_id": cid}]
    alerts = _alerts(db, cid)
    assert len(alerts) == 1 and alerts[0].severity == "high" and not alerts[0].acknowledged

    assert mon.check_once(db, set(), now=1500.0) == []          # same outage: no second alert
    assert len(_alerts(db, cid)) == 1

    ev = mon.check_once(db, {cid}, now=1600.0)
    assert ev == [{"type": "recovered", "camera_id": cid}]


def test_no_alert_during_startup_grace(db, monkeypatch):
    cid = _cam(db)
    monkeypatch.setattr(ch, "expected_camera_ids", lambda _db: {cid})
    mon = CameraHealthMonitor(started_at=1000.0)
    mon.check_once(db, set(), now=1010.0)
    assert mon.check_once(db, set(), now=1100.0) == []          # < 120 s after start
    assert _alerts(db, cid) == []


def test_restart_does_not_duplicate_an_open_alert(db, monkeypatch):
    cid = _cam(db)
    monkeypatch.setattr(ch, "expected_camera_ids", lambda _db: {cid})
    first = CameraHealthMonitor(started_at=0.0)
    first.check_once(db, set(), now=1000.0)
    first.check_once(db, set(), now=1100.0)
    assert len(_alerts(db, cid)) == 1
    second = CameraHealthMonitor(started_at=0.0)                # backend restarted, camera still down
    second.check_once(db, set(), now=2000.0)
    second.check_once(db, set(), now=2100.0)
    assert len(_alerts(db, cid)) == 1


def test_switched_off_camera_is_never_alerted(db, monkeypatch):
    cid = _cam(db, status=CameraStatus.offline)
    mon = CameraHealthMonitor(started_at=0.0)
    mon.check_once(db, set(), now=1000.0)
    mon.check_once(db, set(), now=1200.0)
    assert _alerts(db, cid) == []


def test_heartbeat_updated_for_streaming_camera(db, monkeypatch):
    cid = _cam(db)
    monkeypatch.setattr(ch, "expected_camera_ids", lambda _db: {cid})
    old = db.query(Camera).filter(Camera.id == cid).first().last_heartbeat
    CameraHealthMonitor(started_at=0.0).check_once(db, {cid}, now=1000.0)
    db.expire_all()
    assert db.query(Camera).filter(Camera.id == cid).first().last_heartbeat >= old
