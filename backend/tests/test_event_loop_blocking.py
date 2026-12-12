"""Routes that make many database calls must run in worker threads, never on the event loop.

As async functions they blocked the event loop for every database round trip: with a remote database
(~65 ms per trip, ~20 trips per detection) every camera stream, page and WebSocket froze while a detection
was saved, connections piled up and the backend stopped responding.
"""
import inspect

from fastapi.testclient import TestClient

import auth
from routers import detections, sentinel_assets


def test_database_heavy_routes_run_in_worker_threads():
    for fn in (
        detections.create_detection,
        detections.create_detections_batch,
        auth.login_for_access_token,
        auth.logout,
        sentinel_assets.record_asset_telemetry,
    ):
        assert not inspect.iscoroutinefunction(fn), f"{fn.__name__} must be a plain def (runs in a thread)"


def test_detection_still_broadcasts_from_worker_thread(monkeypatch):
    from main import app
    from websocket import manager

    sent = []
    monkeypatch.setattr(manager, "broadcast_sync", lambda channel, message: sent.append(channel))
    payload = {
        "camera_id": "loop-test-cam",
        "identity": "Unknown",
        "confidence": 0.9,
        "bbox": [10, 10, 60, 60],
        "timestamp": "2026-12-12T10:00:00+05:30",
        "event_id": "loop-test-event-0001",
    }
    with TestClient(app) as client:
        res = client.post("/api/detections", json=payload, headers={"X-API-Key": "test-edge-api-key"})
    assert res.status_code == 200, res.text
    assert "alerts" in sent and "kpis" in sent
