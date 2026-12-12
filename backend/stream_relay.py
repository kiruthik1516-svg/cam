"""Optional stream relay (go2rtc) between the cameras and everything that reads them.

With STREAM_RELAY_URL set (e.g. http://relay:1984), each camera is pulled from the DVR once by the relay. The AI
workers read the relay's RTSP copy and browsers get the camera's own compressed video through /ws/live/{id}
(fMP4 over a WebSocket, played with Media Source Extensions), so live view no longer depends on server-side JPEG
encoding. Without the variable, or if the relay is unreachable, cameras are read directly as before.
"""
from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

logger = logging.getLogger(__name__)

_NAME_OK = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def api_base() -> str:
    return os.environ.get("STREAM_RELAY_URL", "").strip().rstrip("/")


def enabled() -> bool:
    return bool(api_base())


def valid_name(camera_id: str) -> bool:
    return bool(_NAME_OK.match(camera_id or ""))


def rtsp_url(camera_id: str) -> str:
    host = urllib.parse.urlparse(api_base()).hostname or "relay"
    port = os.environ.get("STREAM_RELAY_RTSP_PORT", "8554")
    return f"rtsp://{host}:{port}/{camera_id}"


# Browser variants of each camera. "src" is the camera's own stream, untouched (H.265 on the current DVR, which
# many browsers cannot decode). "web" and "hd" are H.264 copies the relay encodes with ffmpeg only while someone
# is watching them: "web" is scaled down for grid tiles, "hd" keeps the camera's size for the single-camera view.
VARIANTS = ("src", "web", "hd")


def _web_width() -> int:
    try:
        return max(320, min(1920, int(os.environ.get("STREAM_RELAY_WEB_WIDTH", "640"))))
    except ValueError:
        return 640


def variant_sources(camera_id: str) -> dict[str, str]:
    """Relay stream name -> source for the H.264 browser copies of `camera_id`."""
    return {
        f"{camera_id}_web": f"ffmpeg:{camera_id}#video=h264#width={_web_width()}",
        f"{camera_id}_hd": f"ffmpeg:{camera_id}#video=h264",
    }


def relay_name(camera_id: str, variant: str = "src") -> str:
    return camera_id if variant == "src" else f"{camera_id}_{variant}"


def ws_url(camera_id: str, variant: str = "src") -> str:
    base = api_base().replace("http://", "ws://", 1).replace("https://", "wss://", 1)
    return f"{base}/api/ws?src={urllib.parse.quote(relay_name(camera_id, variant), safe='')}"


def _patch(name: str, src: str, timeout: float) -> bool:
    query = urllib.parse.urlencode({"name": name, "src": src})
    # PATCH creates or updates the stream in memory only. PUT would also try to save it into go2rtc.yaml, which
    # is mounted read-only so camera passwords never land on disk (PUT then answers 400).
    req = urllib.request.Request(f"{api_base()}/api/streams?{query}", method="PATCH")
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return 200 <= res.status < 300


def register(camera_id: str, source_url: str, timeout: float = 3.0) -> bool:
    """Create or update the relay stream `camera_id` -> `source_url` and its browser copies.

    Returns False if the camera's own stream could not be registered; the browser copies are best effort.
    """
    if not enabled() or not valid_name(camera_id) or not source_url.lower().startswith("rtsp://"):
        return False
    try:
        if not _patch(camera_id, source_url, timeout):
            return False
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.warning("Stream relay unavailable for camera %s, reading it directly: %s", camera_id, exc)
        return False
    for name, src in variant_sources(camera_id).items():
        try:
            _patch(name, src, timeout)
        except (urllib.error.URLError, OSError, ValueError) as exc:
            logger.warning("Stream relay could not add browser copy %s: %s", name, exc)
    return True


def capture_url(camera_id: str, source_url: str) -> str:
    """URL the AI worker should open: the relay copy when the relay accepted the stream, else the source."""
    return rtsp_url(camera_id) if register(camera_id, source_url) else source_url


def stream_info(camera_id: str, timeout: float = 3.0) -> Optional[dict]:
    """Relay's view of one stream (producers and consumers), for diagnostics."""
    if not enabled() or not valid_name(camera_id):
        return None
    try:
        with urllib.request.urlopen(f"{api_base()}/api/streams?src={camera_id}", timeout=timeout) as res:
            return json.loads(res.read() or b"null")
    except Exception:
        return None
