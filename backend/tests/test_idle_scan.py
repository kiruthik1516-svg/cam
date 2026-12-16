"""An empty, still camera is scanned rarely; movement or a recently seen person brings back the full rate."""
import rtsp_stream_manager as rsm


def _worker(monkeypatch):
    worker = rsm.RtspCameraWorker.__new__(rsm.RtspCameraWorker)
    worker._cached_detections, worker._cached_person_tracks = [], []
    worker._occupied_until, worker._last_ai_scan_at = 0.0, 100.0
    monkeypatch.setattr(rsm, "IDLE_SCAN_SECONDS", 2.0)
    monkeypatch.setattr(rsm, "OCCUPIED_HOLD_SECONDS", 10.0)
    return worker


def test_empty_still_camera_waits_for_the_idle_interval(monkeypatch):
    worker = _worker(monkeypatch)
    assert worker._should_scan(moved=False, now=100.5) is False
    assert worker._should_scan(moved=False, now=102.0) is True


def test_movement_scans_at_once(monkeypatch):
    assert _worker(monkeypatch)._should_scan(moved=True, now=100.1) is True


def test_camera_stays_busy_after_someone_was_seen(monkeypatch):
    worker = _worker(monkeypatch)
    worker._cached_person_tracks = [{"track_id": 1}]
    assert worker._should_scan(moved=False, now=100.1) is True
    worker._cached_person_tracks = []                      # one missed detection
    assert worker._should_scan(moved=False, now=109.0) is True
    assert worker._should_scan(moved=False, now=110.2) is True     # idle interval since the last scan
    worker._last_ai_scan_at = 110.2
    assert worker._should_scan(moved=False, now=110.7) is False
