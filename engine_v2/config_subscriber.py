"""
Sentinel Vision OS - Edge Configuration Subscriber & In-Memory Policy Cache.
Listens to `config:invalidate` events from Redis (or in-process bus) and hot-reloads
dynamic UV zone policies into edge memory in <50ms without restarting the CV pipeline.
"""

import os
import sys
import json
import time
import logging
import threading
from typing import Dict, Optional, Any
from pathlib import Path

# Add backend directory to path if needed
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from engine_v2.schema import CameraProfileConfig, ZonePolicyConfig, create_default_ipc56_config

logger = logging.getLogger(__name__)

CHANNEL_CONFIG_INVALIDATE = "config:invalidate"
CHANNEL_CONFIG_HEARTBEAT = "config:heartbeat"


class EdgeConfigSubscriber:
    """
    Thread-safe edge configuration subscriber and local policy cache.
    Maintains applied config_version and exposes fast zero-copy reads to pipeline threads.
    """

    def __init__(self, redis_url: Optional[str] = None, camera_id: str = "IPC56"):
        self.camera_id = camera_id
        self.redis_url = redis_url or os.environ.get("REDIS_URL", "")
        self._lock = threading.Lock()
        self._cache: Dict[str, CameraProfileConfig] = {}
        self._running = False
        self._listener_thread: Optional[threading.Thread] = None
        self._heartbeat_thread: Optional[threading.Thread] = None

        # Seed with initial configuration
        self._init_default_config()

    def _init_default_config(self):
        """Loads initial calibrated configuration."""
        with self._lock:
            # Try loading from DB first if available, else use calibrated default
            cfg = self.load_config_from_db(self.camera_id)
            if not cfg:
                cfg = create_default_ipc56_config(reach_mode="ANATOMICAL_TORSO")
            self._cache[self.camera_id] = cfg
            logger.info(f"[EdgeConfig] Initialized config for {self.camera_id} (version {cfg.config_version}) with {len(cfg.zones)} zones")

    def get_current_config(self, camera_id: Optional[str] = None) -> CameraProfileConfig:
        """
        Fast, thread-safe zero-copy fetch of active camera policy.
        Called on every frame by the detection loop (<0.01ms overhead).
        """
        cid = camera_id or self.camera_id
        with self._lock:
            if cid in self._cache:
                return self._cache[cid]
            # Fallback
            cfg = create_default_ipc56_config(reach_mode="ANATOMICAL_TORSO")
            self._cache[cid] = cfg
            return cfg

    def load_config_from_db(self, camera_id: str) -> Optional[CameraProfileConfig]:
        """Loads latest zone definitions directly from PostgreSQL."""
        try:
            from database import SessionLocal
            import models

            db = SessionLocal()
            try:
                db_zones = db.query(models.CameraAssetZone).filter_by(
                    camera_id=camera_id,
                    is_active=True
                ).all()

                if not db_zones:
                    return None

                zones = []
                max_ver = 1
                for dz in db_zones:
                    poly = json.loads(dz.normalized_polygon)
                    policy_params = json.loads(dz.policy_params) if dz.policy_params else {}

                    zone_cfg = ZonePolicyConfig(
                        zone_id=dz.zone_id,
                        name=dz.name,
                        severity=dz.severity,
                        normalized_polygon=poly,
                        reach_mode=dz.reach_mode,
                        reach_factor=dz.reach_factor,
                        min_reach_norm=dz.min_reach_norm,
                        min_bottom_y_norm=policy_params.get("min_bottom_y_norm"),
                        stance_cx_bounds_norm=tuple(policy_params["stance_cx_bounds_norm"]) if policy_params.get("stance_cx_bounds_norm") else None,
                        stance_deck_max_x1_norm=policy_params.get("stance_deck_max_x1_norm"),
                        stance_deck_max_cx_norm=policy_params.get("stance_deck_max_cx_norm"),
                        elevation_gate=tuple(policy_params["elevation_gate"]) if policy_params.get("elevation_gate") else None,
                        wrist_window_norm=tuple(policy_params["wrist_window_norm"]) if policy_params.get("wrist_window_norm") else None,
                    )
                    zones.append(zone_cfg)
                    if dz.config_version > max_ver:
                        max_ver = dz.config_version

                cfg = CameraProfileConfig(
                    camera_id=camera_id,
                    name=f"Camera {camera_id}",
                    config_version=max_ver,
                    zones=zones
                )
                return cfg
            finally:
                db.close()
        except Exception as e:
            logger.warning(f"[EdgeConfig] Could not query database for zones: {e}")
            return None

    def apply_invalidation(self, payload: Dict[str, Any]):
        """Reloads config upon receiving invalidation notification."""
        cid = payload.get("camera_id", self.camera_id)
        ver = payload.get("config_version")
        logger.info(f"[EdgeConfig] Hot-reload triggered for camera {cid} (target v{ver})...")

        new_cfg = self.load_config_from_db(cid)
        if new_cfg:
            with self._lock:
                self._cache[cid] = new_cfg
            logger.info(f"[EdgeConfig] Successfully hot-reloaded {cid}: {len(new_cfg.zones)} active zones, applied v{new_cfg.config_version}")
        else:
            logger.warning(f"[EdgeConfig] Failed to reload config for {cid} from DB; keeping existing.")

    def start(self):
        """Starts background listener and heartbeat threads."""
        if self._running:
            return
        self._running = True

        if self.redis_url:
            self._listener_thread = threading.Thread(target=self._run_redis_listener, daemon=True)
            self._listener_thread.start()
            self._heartbeat_thread = threading.Thread(target=self._run_heartbeat, daemon=True)
            self._heartbeat_thread.start()
            logger.info(f"[EdgeConfig] Redis subscriber started on {self.redis_url}")
        else:
            logger.info("[EdgeConfig] No Redis URL configured; running in standalone local cache mode.")

    def stop(self):
        """Stops background threads."""
        self._running = False

    def _run_redis_listener(self):
        """Synchronous Redis subscriber loop with auto-reconnect."""
        import redis

        while self._running:
            try:
                r = redis.from_url(self.redis_url)
                pubsub = r.pubsub()
                pubsub.subscribe(CHANNEL_CONFIG_INVALIDATE)
                logger.info("[EdgeConfig] Subscribed to Redis channel 'config:invalidate'")

                for message in pubsub.listen():
                    if not self._running:
                        break
                    if message["type"] == "message":
                        try:
                            data = json.loads(message["data"])
                            self.apply_invalidation(data)
                        except Exception as parse_err:
                            logger.error(f"[EdgeConfig] Error processing invalidation payload: {parse_err}")
            except Exception as e:
                logger.warning(f"[EdgeConfig] Redis connection lost: {e}. Retrying in 5s...")
                time.sleep(5)

    def _run_heartbeat(self):
        """Periodic heartbeat reporting applied policy version to Redis."""
        import redis

        while self._running:
            time.sleep(30)
            if not self._running:
                break
            try:
                with self._lock:
                    cfg = self._cache.get(self.camera_id)
                    applied_ver = cfg.config_version if cfg else 1

                payload = {
                    "camera_id": self.camera_id,
                    "applied_version": applied_ver,
                    "timestamp": time.time(),
                    "active_zones_count": len(cfg.zones) if cfg else 0
                }
                r = redis.from_url(self.redis_url)
                r.publish(CHANNEL_CONFIG_HEARTBEAT, json.dumps(payload))
            except Exception as e:
                logger.debug(f"[EdgeConfig] Heartbeat error: {e}")


# Global subscriber instance for engine_v2
edge_config = EdgeConfigSubscriber()
