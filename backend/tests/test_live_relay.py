"""Stream relay (go2rtc) wiring: direct-read fallback, authenticated live socket, overlay data."""
import json
import time
import urllib.parse

import numpy as np
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import stream_relay
from auth import create_access_token
from rtsp_stream_manager import RtspCameraWorker

SRC = "rtsp://user:pass@192.0.2.10:554/cam/realmonitor?channel=4&subtype=1"


def test_without_relay_cameras_are_read_directly(monkeypatch):
    monkeypatch.delenv("STREAM_RELAY_URL", raising=False)
    assert not stream_relay.enabled()
    assert stream_relay.capture_url("reception", SRC) == SRC


def test_unreachable_relay_falls_back_to_direct(monkeypatch):
    monkeypatch.setenv("STREAM_RELAY_URL", "http://127.0.0.1:9")  # nothing listens here
    assert stream_relay.capture_url("reception", SRC) == SRC


def test_relay_urls(monkeypatch):
    monkeypatch.setenv("STREAM_RELAY_URL", "http://relay:1984/")
    assert stream_relay.rtsp_url("reception") == "rtsp://relay:8554/reception"
    assert stream_relay.ws_url("reception") == "ws://relay:1984/api/ws?src=reception"
    assert not stream_relay.valid_name("../etc")
    assert not stream_relay.register("bad name", SRC)


def test_relay_registration_is_in_memory_patch(monkeypatch):
    monkeypatch.setenv("STREAM_RELAY_URL", "http://relay:1984")

    class _Res:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append((req.get_method(), urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)))
        return _Res()

    monkeypatch.setattr(stream_relay.urllib.request, "urlopen", fake_urlopen)
    assert stream_relay.capture_url("reception", SRC) == "rtsp://relay:8554/reception"
    assert all(method == "PATCH" for method, _ in calls)
    regs = {q["name"][0]: q["src"][0] for _, q in calls}
    assert regs == {
        "reception": SRC,
        "reception_web": "ffmpeg:reception#video=h264#width=640",
        "reception_hd": "ffmpeg:reception#video=h264",
    }


def test_browser_variants_map_to_relay_streams(monkeypatch):
    monkeypatch.setenv("STREAM_RELAY_URL", "http://relay:1984")
    assert stream_relay.ws_url("lab", "web") == "ws://relay:1984/api/ws?src=lab_web"
    assert stream_relay.ws_url("lab", "hd") == "ws://relay:1984/api/ws?src=lab_hd"
    assert stream_relay.ws_url("lab") == "ws://relay:1984/api/ws?src=lab"


def test_live_socket_rejects_unknown_variant(monkeypatch):
    from main import app

    monkeypatch.setenv("STREAM_RELAY_URL", "http://relay:1984")
    token = create_access_token({"sub": "viewer1", "role": "viewer"})
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(f"/ws/live/reception?v=evil&token={token}") as ws:
                ws.receive_text()
        assert exc.value.code == 4404


def test_live_socket_requires_login(monkeypatch):
    from main import app

    monkeypatch.setenv("STREAM_RELAY_URL", "http://relay:1984")
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect("/ws/live/reception") as ws:
                ws.receive_text()
        assert exc.value.code == 4001


def test_live_socket_without_relay_tells_browser_to_fall_back(monkeypatch):
    from main import app

    monkeypatch.delenv("STREAM_RELAY_URL", raising=False)
    token = create_access_token({"sub": "viewer1", "role": "viewer"})
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc:
            with client.websocket_connect(f"/ws/live/reception?token={token}") as ws:
                ws.receive_text()
        assert exc.value.code == 4404


def test_overlay_snapshot_is_json_ready():
    w = RtspCameraWorker(camera_id="cam-x", rtsp_url=SRC)
    w._frame_wh = (1280, 720)
    w._cached_ai_at = time.time()
    w._cached_person_tracks = [{"bbox": np.array([1, 2, 30, 40]), "track_id": 7, "identity": "Asha",
                                "is_recognized": True, "score": np.float32(0.91)}]
    w._cached_detections = [{"bbox": [5, 6, 15, 16], "name": "Asha", "score": 0.88, "is_recognized": True}]
    w._cached_layer_objects = [{"bbox": [0, 0, 9, 9], "label": "helmet", "conf": np.float64(0.7)}]
    snap = w.overlay_snapshot()
    data = json.loads(json.dumps(snap))
    assert data["type"] == "overlay" and (data["w"], data["h"]) == (1280, 720)
    assert data["tracks"][0] == {"bbox": [1, 2, 30, 40], "id": 7, "identity": "Asha", "recognized": True,
                                 "score": pytest.approx(0.91, abs=1e-6), "static": False}
    assert data["faces"][0]["name"] == "Asha" and data["objects"][0]["label"] == "helmet"


def test_stale_ai_results_are_not_shown():
    w = RtspCameraWorker(camera_id="cam-y", rtsp_url=SRC)
    w._cached_ai_at = time.time() - 10
    w._cached_detections = [{"bbox": [5, 6, 15, 16], "name": "Old", "score": 0.9, "is_recognized": True}]
    assert w.overlay_snapshot()["faces"] == []
