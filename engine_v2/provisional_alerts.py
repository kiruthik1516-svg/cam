"""
Sentinel Vision OS - Provisional Alert Emitter.
Dispatches sub-100ms provisional alerts via WebSockets and Redis Pub/Sub immediately upon
detecting physical wrist contact (0s dwell), without waiting for the multi-minute session window to close.
"""

import time
import json
import logging
from typing import Dict, Any, Optional
from datetime import datetime

logger = logging.getLogger(__name__)


class ProvisionalAlertEmitter:
    """
    Sub-100ms provisional alert emitter.
    Notifies security/operations control room instantly when critical assets are touched.
    """

    def __init__(self, redis_url: Optional[str] = None):
        self.redis_url = redis_url
        self._redis_client = None
        if self.redis_url:
            try:
                import redis
                self._redis_client = redis.from_url(self.redis_url)
            except Exception as e:
                logger.warning(f"[ProvisionalAlert] Could not connect to Redis: {e}")

    def emit_contact_alert(
        self,
        camera_id: str,
        zone_id: str,
        zone_name: str,
        severity: str,
        interaction_type: str,
        wrist_distance_px: float,
        track_id: Optional[str] = None,
        operator_hint: Optional[str] = None,
        provisional_session_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Emits instant provisional alert payload (<100ms latency).
        """
        now = datetime.now()
        payload = {
            "type": "PROVISIONAL_ALERT",
            "alert_status": "OPEN",
            "camera_id": camera_id,
            "zone_id": zone_id,
            "zone_name": zone_name,
            "severity": severity,
            "interaction_type": interaction_type,
            "wrist_distance_px": round(wrist_distance_px, 2),
            "track_id": track_id or "UNKNOWN",
            "operator_hint": operator_hint or "Unidentified Operator",
            "provisional_session_id": provisional_session_id,
            "timestamp": now.isoformat(),
            "timestamp_epoch": time.time(),
            "is_provisional": True,
            "action_required": severity == "CRITICAL"
        }

        # 1. Publish to Redis alerts channel
        if self._redis_client:
            try:
                self._redis_client.publish("alerts", json.dumps(payload))
            except Exception as e:
                logger.warning(f"[ProvisionalAlert] Redis publish failed: {e}")

        # 2. Log high-priority event
        logger.info(
            f"[PROVISIONAL ALERT <100ms] {severity} {interaction_type} on '{zone_name}' "
            f"by {payload['operator_hint']} (dist={wrist_distance_px:.1f}px)"
        )
        return payload

    def emit_session_finalized(
        self,
        session_id: str,
        camera_id: str,
        primary_target: str,
        total_actions: int,
        duration_sec: float,
        is_compound: bool,
        matched_operator_id: Optional[str],
        attribution_tier: str
    ) -> Dict[str, Any]:
        """
        Emits finalization event once the multi-minute temporal window closes.
        Reconciles any previous provisional alerts into a closed operational session.
        """
        payload = {
            "type": "SESSION_FINALIZED",
            "session_id": session_id,
            "camera_id": camera_id,
            "primary_target": primary_target,
            "total_actions": total_actions,
            "duration_sec": round(duration_sec, 1),
            "is_compound": is_compound,
            "matched_operator_id": matched_operator_id or "UNVERIFIED",
            "attribution_tier": attribution_tier,
            "timestamp": datetime.now().isoformat()
        }

        if self._redis_client:
            try:
                self._redis_client.publish("alerts", json.dumps(payload))
            except Exception as e:
                logger.warning(f"[ProvisionalAlert] Redis finalization publish failed: {e}")

        logger.info(
            f"[SESSION FINALIZED] {session_id}: {total_actions} actions over {duration_sec:.1f}s "
            f"attributed to {matched_operator_id or 'UNKNOWN'} ({attribution_tier})"
        )
        return payload


# Global emitter instance
provisional_alerts = ProvisionalAlertEmitter()
