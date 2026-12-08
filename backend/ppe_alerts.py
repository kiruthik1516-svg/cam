"""PPE violation alerts (shared by POST /api/detections and the RTSP worker's direct-DB fallback)."""
from __future__ import annotations

import json
import threading
import time
import uuid
from typing import Any, Dict, Optional, Tuple

from config import ist_now

_last_alert: Dict[Tuple[str, str, Tuple[str, ...]], float] = {}
_lock = threading.Lock()
DEFAULT_COOLDOWN_SEC = 60.0


def _equipment(detection) -> Dict[str, Any]:
    raw = getattr(detection, "safety_equipment", None)
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw:
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except ValueError:
            return {}
    return {}


def build_ppe_violation_alert(detection, camera_id: str, source, batch_id: Optional[str] = None,
                              now: Optional[float] = None):
    """Alert row for a detection that failed a PPE rule, or None (compliant/unknown, or within cooldown).

    The cooldown is per camera + person + missing items, so one person standing in view does not raise an
    alert on every logged frame.
    """
    if getattr(detection, "ppe_compliant", None) is not False:
        return None
    eq = _equipment(detection)
    missing = tuple(sorted(eq.get("missing_equipment") or []))
    if not missing:
        return None
    requirement = eq.get("requirement") or {}
    severity = requirement.get("severity") or "high"
    try:
        cooldown = float(requirement.get("cooldown_sec", DEFAULT_COOLDOWN_SEC))
    except (TypeError, ValueError):
        cooldown = DEFAULT_COOLDOWN_SEC

    person = (getattr(detection, "profile_id", None)
              or getattr(detection, "unregistered_subject_id", None) or "unidentified")
    key = (camera_id, person, missing)
    now = time.time() if now is None else now
    with _lock:
        if now - _last_alert.get(key, 0.0) < cooldown:
            return None
        _last_alert[key] = now

    from models import Alert
    return Alert(
        id=str(uuid.uuid4()),
        source=source,
        batch_id=batch_id,
        detection_id=detection.id,
        camera_id=camera_id,
        profile_id=getattr(detection, "profile_id", None),
        timestamp=getattr(detection, "timestamp", None) or ist_now(),
        severity=severity,
        reason=f"PPE violation: missing {', '.join(missing)}",
        acknowledged=False,
    )
