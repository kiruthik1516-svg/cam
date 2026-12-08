"""GET /api/alerts: severity / acknowledged filters and X-Total-Count.

The filters must apply BEFORE `limit`, otherwise an older open critical alert stays hidden
behind a burst of newer routine ones (the dashboard relies on this to never miss a critical).
"""
import sys
import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from auth import create_access_token
from config import ist_now
from database import SessionLocal
from main import app
from models import Alert, Camera

client = TestClient(app)
PREFIX = f"tf-{uuid.uuid4().hex[:6]}"
CAM = f"{PREFIX}-cam"


def _headers():
    token = create_access_token({"sub": "viewer_test", "role": "viewer", "user_id": "vw-123"})
    return {"Authorization": f"Bearer {token}"}


def _get(**params):
    # camera_id scopes every query to this module's own rows.
    return client.get("/api/alerts", params={"camera_id": CAM, **params}, headers=_headers())


@pytest.fixture(scope="module", autouse=True)
def seeded():
    db = SessionLocal()
    try:
        db.add(Camera(id=CAM, name="Filter Test Cam", zone="t", ip_address="10.0.0.9", rtsp_url="rtsp://x"))
        db.flush()
        base = ist_now()
        rows = []

        def add(tag, severity, minutes_ago, acknowledged):
            rows.append(
                Alert(
                    id=f"{PREFIX}-{tag}",
                    camera_id=CAM,
                    timestamp=base - timedelta(minutes=minutes_ago),
                    severity=severity,
                    reason="r",
                    acknowledged=acknowledged,
                )
            )

        # The only critical is OLDER than 60 newer open mediums.
        for i in range(60):
            add(f"med-{i}", "medium", 1 + i * 0.01, False)
        add("crit-open", "critical", 500, False)
        add("crit-acked", "critical", 400, True)
        add("high-open", "high", 300, False)
        add("high-null", "HIGH", 301, None)  # legacy: upper-case, NULL acknowledged
        add("med-acked", "medium", 200, True)
        db.add_all(rows)
        db.commit()
        yield
    finally:
        db.query(Alert).filter(Alert.camera_id == CAM).delete()
        db.query(Camera).filter(Camera.id == CAM).delete()
        db.commit()
        db.close()


def test_unfiltered_behaviour_is_unchanged_and_reports_total():
    r = _get(limit=10)
    assert r.status_code == 200
    assert len(r.json()) == 10
    assert r.headers["X-Total-Count"] == "65"  # 60 + crit x2 + high x2 + med-acked ... = 65
    assert "X-Total-Count" in r.headers["Access-Control-Expose-Headers"]


def test_without_filter_an_old_critical_is_hidden_by_limit():
    ids = {a["id"] for a in _get(limit=50).json()}
    assert f"{PREFIX}-crit-open" not in ids  # the problem the filter solves


def test_severity_filter_applies_before_limit():
    r = _get(severity="critical,high", acknowledged="false", limit=5)
    assert r.status_code == 200
    ids = {a["id"] for a in r.json()}
    assert ids == {f"{PREFIX}-crit-open", f"{PREFIX}-high-open", f"{PREFIX}-high-null"}
    assert r.headers["X-Total-Count"] == "3"


def test_severity_is_case_insensitive_on_both_sides():
    assert {a["id"] for a in _get(severity="HIGH").json()} == {f"{PREFIX}-high-open", f"{PREFIX}-high-null"}


def test_acknowledged_false_includes_null_rows_and_true_excludes_them():
    open_ids = {a["id"] for a in _get(severity="high", acknowledged="false").json()}
    assert f"{PREFIX}-high-null" in open_ids
    acked = {a["id"] for a in _get(acknowledged="true").json()}
    assert acked == {f"{PREFIX}-crit-acked", f"{PREFIX}-med-acked"}


def test_total_count_ignores_limit_but_respects_filters():
    r = _get(severity="medium", acknowledged="false", limit=3)
    assert len(r.json()) == 3
    assert r.headers["X-Total-Count"] == "60"


def test_offset_pages_do_not_overlap_or_skip():
    everything = [a["id"] for a in _get(limit=500).json()]
    assert len(everything) == 65
    pages = []
    for off in range(0, 65, 20):
        pages += [a["id"] for a in _get(limit=20, offset=off).json()]
    assert pages == everything  # same order, no duplicates, nothing missing


def test_offset_composes_with_filters_and_total_is_unchanged():
    first = _get(severity="medium", acknowledged="false", limit=25, offset=0)
    second = _get(severity="medium", acknowledged="false", limit=25, offset=25)
    ids1 = [a["id"] for a in first.json()]
    ids2 = [a["id"] for a in second.json()]
    assert not set(ids1) & set(ids2)
    assert first.headers["X-Total-Count"] == second.headers["X-Total-Count"] == "60"
    assert len(_get(severity="medium", acknowledged="false", limit=25, offset=50).json()) == 10


def test_negative_offset_is_rejected():
    assert _get(offset=-1).status_code == 422


def test_results_stay_newest_first():
    ts = [a["timestamp"] for a in _get(severity="critical,high", acknowledged="false").json()]
    assert ts == sorted(ts, reverse=True)


def test_acknowledge_survives_legacy_null_camera_id():
    """alerts.camera_id is nullable in the real database (1.6k legacy rows). The ack is
    committed before the response is built, so a validation error there would report a
    saved acknowledgement as a failure."""
    from types import SimpleNamespace

    from routers.logs import acknowledge_alert
    from schemas import AlertAcknowledgeRequest

    alert = SimpleNamespace(
        id="legacy", detection_id=None, camera_id=None, camera=None, timestamp=ist_now(),
        severity="critical", reason="r", profile_id=None, profile=None, detection=None, acknowledged=False,
    )

    class _Query:
        def filter(self, *_):
            return self

        def first(self):
            return alert

    class _Db:
        committed = False

        def query(self, *_):
            return _Query()

        def commit(self):
            self.committed = True

    db = _Db()
    out = acknowledge_alert("legacy", AlertAcknowledgeRequest(acknowledged=True), db)
    assert db.committed and out.acknowledged is True and out.camera_id == ""


@pytest.mark.parametrize("bad", ["urgent", "critical,bogus", ",", " "])
def test_unknown_severity_is_rejected(bad):
    assert _get(severity=bad).status_code == 422
