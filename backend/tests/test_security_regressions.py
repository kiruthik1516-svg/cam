"""Regression tests for the 2026-11 security review (backdoor token, public evidence routes, RBAC, reports)."""

import os
import sys
from pathlib import Path

import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import auth
from auth import create_access_token
from main import app
from middleware import required_role

client = TestClient(app)


def _headers(role: str):
    token = create_access_token({"sub": f"{role}_sec", "role": role, "user_id": f"{role}-sec"})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _clean():
    client.cookies.clear()
    auth._failed_logins.clear()
    yield
    client.cookies.clear()


# ---------------------------------------------------------------- dev-token backdoor

def test_dev_token_is_not_accepted_anywhere():
    bad = {"Authorization": "Bearer dev-token"}
    assert client.get("/api/users", headers=bad).status_code == 401
    assert client.get("/api/profiles", headers=bad).status_code == 401
    assert TestClient(app, cookies={"sentinel_token": "dev-token"}).get("/api/profiles").status_code == 401
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/alerts?token=dev-token"):
            pass
    assert exc_info.value.code == 4001


def test_websocket_has_no_debug_bypass(monkeypatch):
    monkeypatch.setenv("DEBUG", "true")
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/ws/kpis"):
            pass
    assert exc_info.value.code == 4001


# ---------------------------------------------------------------- formerly public routes

@pytest.mark.parametrize("path", [
    "/api/reports",
    "/api/reports/summary/metrics",
    "/api/reports/30_day_security_audit.pdf/download",
    "/api/hoi/evidence/incidents",
    "/api/hoi/evidence/video/1/clip.mp4",
    "/api/hoi/evidence/snapshot/1/snap.jpg",
    "/api/sentinel/evidence/some-id/file",
    "/api/sentinel/hazards/evidence/crop.jpg",
])
def test_evidence_and_report_routes_require_login(path):
    assert client.get(path).status_code == 401


def test_evidence_media_accepts_query_token_for_img_tags():
    token = create_access_token({"sub": "viewer_media", "role": "viewer"})
    # Authenticated: the file does not exist, so the route itself answers 404 (not 401).
    assert client.get(f"/api/sentinel/hazards/evidence/missing.jpg?token={token}").status_code == 404


def test_report_download_never_serves_non_report_files():
    h = _headers("admin")
    for name in (".env", "docker-compose.yml", "CLAUDE.md", "main.py", "..%5C.env"):
        r = client.get(f"/api/reports/{name}/download", headers=h)
        assert r.status_code in (400, 404), name


def test_hoi_evidence_rejects_traversal_names():
    h = _headers("viewer")
    for name in ("..%5C..%5C.env", ".env", "a..b.mp4"):
        r = client.get(f"/api/hoi/evidence/video/1/{name}", headers=h)
        assert r.status_code in (400, 404), name


# ---------------------------------------------------------------- RBAC on writes

def test_role_policy_table():
    assert required_role("GET", "/api/unregistered-subjects") == "viewer"
    assert required_role("POST", "/api/cameras/cam-1/stream-ticket") == "viewer"
    assert required_role("POST", "/api/forensic/search") == "viewer"
    assert required_role("DELETE", "/api/unregistered-subjects/x") == "operator"
    assert required_role("POST", "/api/sentinel/attendance/clock") == "operator"
    assert required_role("POST", "/api/topology/edges") == "operator"
    assert required_role("DELETE", "/api/video-audit/batches/b1") == "admin"
    assert required_role("POST", "/api/sentinel/hazards/simulate") == "admin"
    assert required_role("DELETE", "/api/cameras/cam-1") == "admin"
    assert required_role("PUT", "/api/cameras/cam-1/config") == "operator"


@pytest.mark.parametrize("method,path", [
    ("DELETE", "/api/unregistered-subjects/does-not-exist"),
    ("POST", "/api/sentinel/attendance/clock"),
    ("POST", "/api/topology/edges"),
    ("DELETE", "/api/topology/edges?from_camera_id=a&to_camera_id=b"),
    ("DELETE", "/api/video-audit/batches/nope"),
    ("POST", "/api/sentinel/hazards/simulate"),
    ("POST", "/api/pipeline/jobs/clear-finished"),
])
def test_viewer_cannot_write(method, path):
    r = client.request(method, path, headers=_headers("viewer"), json={})
    assert r.status_code == 403, (method, path, r.status_code)


def test_operator_cannot_do_admin_writes_but_can_do_operator_writes():
    op = _headers("operator")
    assert client.delete("/api/video-audit/batches/nope", headers=op).status_code == 403
    assert client.post("/api/sentinel/hazards/simulate", headers=op, json={}).status_code == 403
    # Operator write passes RBAC and reaches the route (404: subject does not exist).
    assert client.delete("/api/unregistered-subjects/does-not-exist", headers=op).status_code == 404


def test_tokens_without_role_are_viewers_unless_root_admin():
    plain = create_access_token({"sub": "someone"})
    r = client.delete("/api/unregistered-subjects/x", headers={"Authorization": f"Bearer {plain}"})
    assert r.status_code == 403
    root = create_access_token({"sub": os.environ.get("ADMIN_USERNAME", "admin")})
    r = client.delete("/api/unregistered-subjects/x", headers={"Authorization": f"Bearer {root}"})
    assert r.status_code == 404


# ---------------------------------------------------------------- login

def test_disabled_account_is_not_revealed_without_password(monkeypatch):
    from database import SessionLocal
    from models import User, UserRole
    import uuid

    username = f"test_disabled_{uuid.uuid4().hex[:6]}"
    with SessionLocal() as db:
        db.add(User(
            id=str(uuid.uuid4()), username=username, hashed_password=auth.hash_password("right-pass"),
            role=UserRole.viewer, is_active=False,
        ))
        db.commit()
    try:
        wrong = client.post("/api/auth/login", data={"username": username, "password": "wrong"})
        assert wrong.status_code == 401 and "disabled" not in wrong.text.lower()
        right = client.post("/api/auth/login", data={"username": username, "password": "right-pass"})
        assert right.status_code == 401 and "disabled" in right.text.lower()
    finally:
        with SessionLocal() as db:
            db.query(User).filter(User.username == username).delete()
            db.commit()
