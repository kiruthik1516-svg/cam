"""
Sentinel Vision OS - Server-Side Configuration Invalidation Publisher.
Publishes config invalidation events to Redis so edge nodes reload policies in <50ms.
Falls back to local thread-safe event signaling when Redis is absent.
"""

import json
import logging
from datetime import datetime
from typing import Optional, Dict, Any, Callable, List
from config import IST, settings

logger = logging.getLogger(__name__)

CHANNEL_CONFIG_INVALIDATE = "config:invalidate"
CHANNEL_CONFIG_HEARTBEAT = "config:heartbeat"


class ConfigInvalidationBus:
    """Manages publishing and in-memory propagation of configuration invalidations."""

    def __init__(self):
        self._local_listeners: List[Callable[[Dict[str, Any]], None]] = []

    def register_local_listener(self, callback: Callable[[Dict[str, Any]], None]):
        """Register an in-process listener for edge engine running in the same process."""
        self._local_listeners.append(callback)

    async def publish_invalidation(
        self,
        camera_id: str,
        config_version: int,
        details: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """
        Publishes config invalidation event to Redis and in-process listeners.
        """
        payload = {
            "channel": CHANNEL_CONFIG_INVALIDATE,
            "camera_id": camera_id,
            "config_version": config_version,
            "timestamp": datetime.now(IST).isoformat(),
            "details": details or {}
        }
        raw_msg = json.dumps(payload)

        # 1. Publish to Redis if configured
        if settings.redis_url:
            try:
                import redis.asyncio as aioredis
                client = aioredis.from_url(settings.redis_url)
                await client.publish(CHANNEL_CONFIG_INVALIDATE, raw_msg)
                await client.aclose()
                logger.info(f"Published config invalidation to Redis for camera {camera_id} (v{config_version})")
            except Exception as e:
                logger.warning(f"Failed to publish config invalidation to Redis: {e}")

        # 2. Local in-process notification
        for cb in self._local_listeners:
            try:
                cb(payload)
            except Exception as e:
                logger.error(f"Error in local config invalidation listener: {e}")

        return payload


# Global bus singleton
invalidation_bus = ConfigInvalidationBus()
