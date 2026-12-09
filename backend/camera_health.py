"""Camera feed health: which cameras should be streaming, heartbeat, and "feed lost" alerts.

A camera is *expected* when it is switched ON (status online) and has a usable stream source. Whether it is actually
streaming is read from the live frame store (state.streaming_camera_ids). Cameras that are switched OFF on purpose are
neither expected nor alerted on, so a pilot running 2 of 13 cameras can be healthy.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from datetime import timedelta
from typing import Any, Callable, Dict, List, Optional, Set

logger = logging.getLogger(__name__)

# No frames for this long (and the camera is expected) -> "feed lost" alert.
DOWN_AFTER_SECONDS = float(os.environ.get("CAMERA_DOWN_AFTER_SECONDS", "90"))
CHECK_INTERVAL_SECONDS = float(os.environ.get("CAMERA_HEALTH_INTERVAL_SECONDS", "30"))
# After a backend start, workers need time to connect before a missing feed counts as lost.
STARTUP_GRACE_SECONDS = float(os.environ.get("CAMERA_STARTUP_GRACE_SECONDS", "120"))
# Same outage is never re-alerted inside this window, even across backend restarts.
REALERT_AFTER_SECONDS = float(os.environ.get("CAMERA_REALERT_AFTER_SECONDS", "1800"))

ALERT_PREFIX = "Camera feed lost"


def expected_camera_ids(db) -> Set[str]:
    """Cameras switched ON that have a stream source a worker is started for (same rule as start_all_from_db)."""
    from models import Camera, CameraStatus
    from rtsp_stream_manager import parse_capture_source

    expected: Set[str] = set()
    for cam in db.query(Camera).filter(Camera.status == CameraStatus.online).all():
        url = (cam.rtsp_url or "").strip()
        if parse_capture_source(url, cam.id) is not None:
            expected.add(cam.id)
    return expected


def system_health_for(expected: Set[str], streaming: Set[str]) -> str:
    """green: every expected camera streams; yellow: some do (or none are configured); red: expected but none stream."""
    if not expected:
        return "yellow"
    up = len(expected & streaming)
    if up == len(expected):
        return "green"
    return "yellow" if up > 0 else "red"


class CameraHealthMonitor:
    def __init__(self, started_at: Optional[float] = None) -> None:
        self._started_at = time.time() if started_at is None else started_at
        self._missing_since: Dict[str, float] = {}
        self._down: Set[str] = set()

    def check_once(self, db, streaming: Set[str], now: Optional[float] = None) -> List[Dict[str, Any]]:
        """One pass: refresh heartbeats, raise one alert per new outage. Returns the events that happened."""
        from models import Alert, Camera
        from config import ist_now

        now = time.time() if now is None else now
        events: List[Dict[str, Any]] = []
        expected = expected_camera_ids(db)
        in_grace = (now - self._started_at) < STARTUP_GRACE_SECONDS

        # Cameras no longer expected (switched OFF / removed) leave no outage state behind.
        for cid in list(self._missing_since):
            if cid not in expected:
                self._missing_since.pop(cid, None)
        self._down &= expected

        for cid in expected:
            if cid in streaming:
                self._missing_since.pop(cid, None)
                if cid in self._down:
                    self._down.discard(cid)
                    events.append({"type": "recovered", "camera_id": cid})
                    logger.info("Camera feed recovered: %s", cid)
                continue

            first_missing = self._missing_since.setdefault(cid, now)
            if in_grace or cid in self._down or (now - first_missing) < DOWN_AFTER_SECONDS:
                continue

            self._down.add(cid)
            cam = db.query(Camera).filter(Camera.id == cid).first()
            name = (cam.name if cam else None) or cid
            pattern = f"{ALERT_PREFIX}:%({cid})%"
            cutoff = ist_now() - timedelta(seconds=REALERT_AFTER_SECONDS)
            existing = db.query(Alert.id).filter(
                Alert.camera_id == cid,
                Alert.reason.ilike(pattern),
                (Alert.acknowledged == False) | (Alert.timestamp >= cutoff),  # noqa: E712
            ).first()
            if existing is None:
                db.add(Alert(
                    id=str(uuid.uuid4()),
                    camera_id=cid,
                    timestamp=ist_now(),
                    severity="high",
                    reason=f"{ALERT_PREFIX}: {name} ({cid}) - no frames for {int(now - first_missing)}s",
                    acknowledged=False,
                ))
                db.commit()
                events.append({"type": "down", "camera_id": cid})
                logger.warning("Camera feed lost: %s (%s)", name, cid)

        beating = expected & streaming
        if beating:
            db.query(Camera).filter(Camera.id.in_(beating)).update(
                {Camera.last_heartbeat: ist_now()}, synchronize_session=False
            )
            db.commit()
        return events


async def camera_health_background_worker(
    session_factory: Callable[[], Any],
    streaming_fn: Callable[[], Set[str]],
    notify: Optional[Callable[[], Any]] = None,
    interval: float = CHECK_INTERVAL_SECONDS,
) -> None:
    """Run the monitor forever (cancel on shutdown). `notify` is awaited when an alert was created/recovered."""
    monitor = CameraHealthMonitor()

    def _pass(streaming: Set[str]) -> List[Dict[str, Any]]:
        db = session_factory()
        try:
            return monitor.check_once(db, streaming)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    while True:
        await asyncio.sleep(interval)
        try:
            events = await asyncio.to_thread(_pass, streaming_fn())
            if events and notify is not None:
                await notify()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # never let monitoring kill the API
            logger.warning("Camera health check failed: %s", exc)
