"""
High-Performance Real-Time RTSP Stream Manager & Facial Recognition Worker.

Solves:
1. 45s-1min Buffer Lag: Decoupled zero-latency frame grabber thread continuously
   drains the RTSP socket buffer, ensuring stream latency is strictly < 150ms.
2. Live AI Face Detection & Recognition: Real-time InsightFace detection and ArcFace
   vector recognition with styled HUD bounding boxes, identity tags, and confidence.
3. Event Logging: Records detected faces to the system ledger for live alerts and attendance.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import json
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

import cv2
import numpy as np

from state import get_frame_slot

try:
    from soft_identity import SoftIdentityEvidence
except ImportError:
    from backend.soft_identity import SoftIdentityEvidence

try:
    from config import IST, ist_now
except ImportError:
    try:
        from backend.config import IST, ist_now
    except ImportError:
        IST = timezone(timedelta(hours=5, minutes=30))
        def ist_now():
            return datetime.now(IST).replace(tzinfo=None)

logger = logging.getLogger(__name__)


def parse_capture_source(source: Optional[str], camera_id: str = "") -> Optional[tuple[str, Any]]:
    """Parse an RTSP/HTTP stream URL or local webcam specifier (e.g. 'webcam:0', '0', 'webcam')."""
    raw = (source or "").strip()
    low = raw.lower()
    if low.startswith(("rtsp://", "rtsps://", "http://", "https://")):
        return ("rtsp", raw)
    if low in ("webcam", "local"):
        return ("webcam", 0)
    if low.startswith(("webcam:", "local:")):
        idx_str = raw.split(":", 1)[1].strip()
        if idx_str.isdigit():
            return ("webcam", int(idx_str))
        return None
    if raw.isdigit():
        return ("webcam", int(raw))
    if not raw and (camera_id or "").strip().lower() == "webcam":
        return ("webcam", 0)
    return None

# Twelve cameras already run in parallel, so libraries that also start one thread per core only get in each other's way:
# their idle threads spin and steal the cores from the models (measured 2026-12-16: 2.4 of 8 cores while watched).
cv2.setNumThreads(int(os.environ.get("OPENCV_THREADS", "1") or 1))
# Video decoder threads per camera; 0 = FFmpeg's choice (one per core).
LIVE_DECODE_THREADS = int(os.environ.get("LIVE_DECODE_THREADS", "2") or 0)


def open_network_capture(target):
    """A capture for a camera or relay URL, with a small decoder thread pool."""
    if LIVE_DECODE_THREADS > 0 and "://" in str(target) and hasattr(cv2, "CAP_PROP_N_THREADS"):
        return cv2.VideoCapture(target, cv2.CAP_FFMPEG, [cv2.CAP_PROP_N_THREADS, LIVE_DECODE_THREADS])
    return cv2.VideoCapture(target)


# Camera pictures kept per second while nobody reads the MJPEG stream (every frame is still decoded). 0 = all.
LIVE_FRAME_FPS = float(os.environ.get("LIVE_FRAME_FPS", "10") or 0)
# An empty, still camera is only looked at this often; movement wakes it at once, and it stays at full rate for
# OCCUPIED_HOLD_SECONDS after someone was last seen, so a missed detection does not slow it down.
IDLE_SCAN_SECONDS = float(os.environ.get("RTSP_HEARTBEAT_SCAN_SEC", "2") or 2)
OCCUPIED_HOLD_SECONDS = 10.0


# Live recognition: calibrated separately for crisp identity matching vs unknown crop capture.
LIVE_RECOGNITION_THRESHOLD = float(os.environ.get("LIVE_RECOGNITION_THRESHOLD", "0.52"))
# Max AI frames per second per camera; 0 = unlimited (the AI loop otherwise runs as fast as the CPU allows).
LIVE_AI_MAX_FPS = float(os.environ.get("LIVE_AI_MAX_FPS", "0") or 0)
# Server-drawn MJPEG/snapshot frames: full rate while viewed within this many seconds, else one per interval.
JPEG_VIEWER_GRACE_SECONDS = float(os.environ.get("JPEG_VIEWER_GRACE_SECONDS", "5") or 5)
JPEG_IDLE_INTERVAL_SECONDS = float(os.environ.get("JPEG_IDLE_INTERVAL_SECONDS", "1") or 1)
# How long boxes and names stay on screen after the AI result they came from. It must outlast the time between two AI
# looks at one camera (about 3-4 s for 12 cameras on a CPU server), or every name blinks off between looks.
OVERLAY_HOLD_SECONDS = float(os.environ.get("LIVE_OVERLAY_HOLD_SECONDS", "5") or 5)
LIVE_RECOGNITION_MIN_SIZE = int(os.environ.get("LIVE_RECOGNITION_MIN_SIZE", "24"))
LIVE_RECOGNITION_MIN_DET_SCORE = float(os.environ.get("LIVE_RECOGNITION_MIN_DET_SCORE", "0.60"))
LIVE_RECOGNITION_MIN_QUALITY = float(os.environ.get("LIVE_RECOGNITION_MIN_QUALITY", "32.0"))
LIVE_MIN_FACE_SIZE = int(os.environ.get("LIVE_MIN_FACE_SIZE", "24"))
LIVE_MIN_DET_SCORE = float(os.environ.get("LIVE_MIN_DET_SCORE", "0.52"))
LIVE_UNKNOWN_MIN_SIZE = int(os.environ.get("LIVE_UNKNOWN_MIN_SIZE", "30"))
LIVE_UNKNOWN_MIN_DET_SCORE = float(os.environ.get("LIVE_UNKNOWN_MIN_DET_SCORE", "0.62"))
LIVE_UNKNOWN_MIN_QUALITY = float(os.environ.get("LIVE_UNKNOWN_MIN_QUALITY", "38.0"))
LIVE_TRACK_IDENTITY_TTL_SECONDS = float(os.environ.get("LIVE_TRACK_IDENTITY_TTL_SECONDS", "45.0"))
LIVE_TRACK_SINGLE_HIT_THRESHOLD = float(os.environ.get("LIVE_TRACK_SINGLE_HIT_THRESHOLD", "0.68"))
LIVE_TRACK_CONTRADICTION_STRIKES = int(os.environ.get("LIVE_TRACK_CONTRADICTION_STRIKES", "2"))
LOG_DEBOUNCE_SECONDS = float(os.environ.get("LIVE_LOG_DEBOUNCE_SECONDS", "5.0"))
UNKNOWN_LOG_DEBOUNCE_SECONDS = float(os.environ.get("LIVE_UNKNOWN_LOG_DEBOUNCE_SECONDS", "45.0"))
# Two unknown faces on one camera are the "same person" for debouncing when their embeddings are this close.
UNKNOWN_DEBOUNCE_SIMILARITY = float(os.environ.get("LIVE_UNKNOWN_DEBOUNCE_SIMILARITY", "0.48"))

# PPE runs off the camera threads: a small shared worker pool with a bounded number of pending jobs.
from concurrent.futures import ThreadPoolExecutor  # noqa: E402

def _default_ai_concurrency() -> int:
    raw = os.environ.get("RTSP_MAX_CONCURRENT_AI", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    try:
        from engine_v2.inference_runtime import env_use_gpu
        return 4 if env_use_gpu() else 2
    except Exception:
        return 2


# Zone cameras: while nothing in the picture moves, the last object search is reused for up to this long.
ZONE_RESCAN_SECONDS = float(os.environ.get("LIVE_ZONE_RESCAN_SECONDS", "10") or 10)

_PPE_EXECUTOR = ThreadPoolExecutor(max_workers=int(os.environ.get("PPE_WORKERS", "1")), thread_name_prefix="ppe")
_PPE_SLOTS = threading.BoundedSemaphore(int(os.environ.get("PPE_MAX_PENDING", "4")))
_AI_CONCURRENCY = threading.BoundedSemaphore(_default_ai_concurrency())
_ZONE_INDEX = None
_ZONE_INDEX_FACTORY = None
_ZONE_INDEX_LOCK = threading.Lock()

# Reloading ROI zones is a database round trip (about 0.35 s to a distant database). After the first load it runs
# here, so that no camera's AI turn waits for it.
_ZONE_REFRESH = ThreadPoolExecutor(max_workers=2, thread_name_prefix="zone-refresh")
_ZONE_LOADED: set = set()
_ZONE_REFRESHING: set = set()


def _refresh_zones(key: str, sync, session_factory, *args) -> None:
    """Call sync(session_factory, *args): inline the first time, in the background afterwards. The sync itself
    returns at once while its cache is fresh."""
    token = (key, session_factory)
    with _ZONE_INDEX_LOCK:
        first = token not in _ZONE_LOADED
        if not first and token in _ZONE_REFRESHING:
            return
        _ZONE_REFRESHING.add(token)

    def _run():
        try:
            sync(session_factory, *args)
        except Exception as exc:
            logger.debug("Zone refresh %s failed: %s", key, exc)
        finally:
            with _ZONE_INDEX_LOCK:
                _ZONE_LOADED.add(token)
                _ZONE_REFRESHING.discard(token)

    if first:
        _run()
    else:
        _ZONE_REFRESH.submit(_run)


def _zone_index(session_factory):
    """Shared cache of ROI zone polygons (camera_asset_zones), or None without a database."""
    global _ZONE_INDEX, _ZONE_INDEX_FACTORY
    if session_factory is None:
        return None
    with _ZONE_INDEX_LOCK:
        if _ZONE_INDEX is None or _ZONE_INDEX_FACTORY is not session_factory:
            from engine_v2.zone_membership import ZoneIndex, db_zone_loader
            from models import CameraAssetZone
            _ZONE_INDEX = ZoneIndex(db_zone_loader(session_factory, CameraAssetZone))
            _ZONE_INDEX_FACTORY = session_factory
        return _ZONE_INDEX


class RtspCameraWorker:
    """Decoupled, zero-latency RTSP capture and live AI facial recognition worker."""

    def __init__(
        self,
        camera_id: str,
        rtsp_url: str,
        camera_name: str = "",
        zone: str = "",
        detector: Any = None,
        recognizer: Any = None,
        det_logger: Any = None,
        db_session_factory: Any = None,
        external_push: bool = False,
    ) -> None:
        self.camera_id = camera_id
        self.rtsp_url = rtsp_url
        self.camera_name = camera_name or camera_id
        self.zone = zone
        self.detector = detector
        self.recognizer = recognizer
        self.det_logger = det_logger
        self.db_session_factory = db_session_factory
        self.external_push = external_push

        self._running = False
        self._latest_raw_frame: Optional[np.ndarray] = None
        self._latest_ai_frame: Optional[np.ndarray] = None
        self._latest_ai_frame_at = 0.0         # when that picture arrived
        self._ai_frame_at = 0.0                # the same, for the picture being analysed
        self._cached_frame_at = 0.0            # the same, for the results on screen
        self._layer_dets: Optional[Tuple[float, float, list]] = None    # (when, confidence, objects)
        self._frame_lock = threading.Lock()
        self._hud_lock = threading.Lock()
        self.source_url = rtsp_url             # the camera's own address (rtsp_url may be the relay's copy)
        self._frame_wh: Tuple[int, int] = (0, 0)  # size of the latest frame, for browser-drawn overlays
        self._grab_thread: Optional[threading.Thread] = None
        self._process_thread: Optional[threading.Thread] = None
        self._ai_thread: Optional[threading.Thread] = None

        self._cached_detections: List[Dict[str, Any]] = []
        self._cached_layer_objects: List[Dict[str, Any]] = []
        self._cached_person_tracks: List[Dict[str, Any]] = []
        self._track_identities: Dict[int, Dict[str, Any]] = {}
        self._track_votes: Dict[int, Dict[str, Any]] = {}
        self._track_emb_pools: Dict[int, List[Tuple[float, np.ndarray, float]]] = {}
        self._track_unknown_strikes: Dict[int, int] = {}
        # Near-miss gallery candidates per track, confirmed only when several frames agree (soft_identity.py).
        self._soft_identity = SoftIdentityEvidence()
        self._ai_frames: int = 0
        self._ai_scans: Dict[str, int] = {}     # why the models ran, counted per minute
        self._ai_busy_seconds: float = 0.0
        self._ai_stats_at: float = time.time()
        self._ai_stage_seconds: Dict[str, float] = {}
        self._last_log_time: Dict[str, float] = {}
        self._layer_cooldowns: Dict[str, float] = {}
        self._person_stage = None
        self._person_stage_init = False
        self._last_ai_scan_at: float = 0.0
        self._cached_ai_at: float = 0.0
        self._occupied_until: float = 0.0
        # Runtime AI sensitivity overrides (initialized from calibrated defaults; live-updated by CameraConfig)
        self._config_lock = threading.Lock()
        self._min_det_score: float = LIVE_MIN_DET_SCORE
        self._rec_threshold: float = LIVE_RECOGNITION_THRESHOLD
        self._min_rec_quality: float = LIVE_RECOGNITION_MIN_QUALITY
        self._min_unknown_quality: float = LIVE_UNKNOWN_MIN_QUALITY
        self._min_face_size: int = LIVE_MIN_FACE_SIZE
        self._rec_min_size: int = LIVE_RECOGNITION_MIN_SIZE
        self._temporal_window: float = 15.0
        # Recently logged unknown faces on this camera: (normalised embedding, logged_at)
        self._recent_unknowns: List[Any] = []
        self._motion_gate = None
        if os.environ.get("RTSP_MOTION_GATE", "1").strip().lower() in ("1", "true", "yes", "on"):
            try:
                from engine_v2.person_stage import MotionGate
                self._motion_gate = MotionGate(float(os.environ.get("RTSP_MOTION_FRAC", "0.002")))
            except Exception:
                self._motion_gate = None

    def apply_config(
        self,
        detection_threshold: Optional[float] = None,
        recognition_threshold: Optional[float] = None,
        quality_thresholds: Optional[Dict[str, Any]] = None,
        temporal_window: Optional[float] = None,
    ) -> None:
        """Apply updated per-camera or global AI sensitivity thresholds in real time."""
        with self._config_lock:
            if detection_threshold is not None:
                self._min_det_score = max(0.10, min(0.95, float(detection_threshold)))
            if recognition_threshold is not None:
                self._rec_threshold = max(0.20, min(0.85, float(recognition_threshold)))
            if isinstance(quality_thresholds, dict):
                q_min = quality_thresholds.get("min_quality")
                if q_min is not None:
                    q_val = max(0.0, min(100.0, float(q_min)))
                    self._min_rec_quality = q_val
                    self._min_unknown_quality = max(0.0, q_val - 4.0)
                f_min = quality_thresholds.get("min_face_size")
                if f_min is not None:
                    f_val = max(16, min(128, int(f_min)))
                    self._min_face_size = f_val
                    self._rec_min_size = f_val
            if temporal_window is not None:
                self._temporal_window = max(1.0, min(60.0, float(temporal_window)))

    def _get_person_stage(self):
        if self._person_stage_init:
            return self._person_stage
        self._person_stage_init = True
        try:
            from engine_v2.pipeline_layers import make_person_stage
            self._person_stage = make_person_stage(
                camera_id=self.camera_id,
                camera_zone=self.zone,
                zone_index=_zone_index(self.db_session_factory),
                source="live",
            )
        except Exception as exc:
            logger.debug("Live PersonStage init failed on %s: %s", self.camera_id, exc)
            self._person_stage = None
        return self._person_stage

    @staticmethod
    def _broadcast_ws_alerts(payload: Optional[Dict[str, Any]] = None) -> None:
        try:
            try:
                from websocket import manager as ws_mgr
            except ImportError:
                from backend.websocket import manager as ws_mgr
            ws_mgr.broadcast_sync("alerts", payload or {"refresh": True})
            ws_mgr.broadcast_sync("kpis", {"refresh": True})
        except Exception:
            pass

    def _persist_alert_specs(
        self,
        specs: List[Dict[str, Any]],
        frame: Optional[np.ndarray] = None,
        track_identities: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> None:
        if not specs:
            return
        id_map = dict(track_identities) if track_identities is not None else dict(self._track_identities)

        def _resolve_operator_name(spec: Dict[str, Any]) -> Optional[str]:
            pid = str(spec.get("person_id") or "")
            if pid.startswith("trk_"):
                try:
                    tid = int(pid.split("_", 1)[1])
                    info = id_map.get(tid)
                    if info and info.get("is_recognized") and info.get("name"):
                        return str(info["name"])
                except (TypeError, ValueError):
                    pass
            return None

        def _save(db):
            try:
                import models
                from models import DataSource
            except ImportError:
                from backend import models
                from backend.models import DataSource
            import uuid as _uuid
            from engine_v2.live_telemetry import record_evidence_row
            from engine_v2.pipeline_layers import build_alert_record

            profile_cache: Dict[str, Optional[str]] = {}
            for spec in specs:
                enriched = dict(spec)
                op_name = _resolve_operator_name(enriched)
                matched_pid: Optional[str] = None
                if op_name:
                    if op_name not in profile_cache:
                        prof = (
                            db.query(models.Profile)
                            .filter(models.Profile.name == op_name)
                            .first()
                        )
                        profile_cache[op_name] = str(prof.id) if prof is not None else None
                    matched_pid = profile_cache[op_name]
                    if matched_pid and not enriched.get("profile_id"):
                        enriched["profile_id"] = matched_pid
                    if f"(Operator: {op_name})" not in str(enriched.get("reason") or ""):
                        enriched["reason"] = f"{enriched['reason']} (Operator: {op_name})"

                db.add(build_alert_record(models, enriched, DataSource.live))
                if frame is not None:
                    now_dt = enriched.get("timestamp") or ist_now()
                    sess_id = f"POLICY-{self.camera_id[:12]}-{_uuid.uuid4().hex[:6]}"
                    db.add(models.TelemetrySession(
                        id=sess_id,
                        camera_id=self.camera_id,
                        session_type="SAFETY_POLICY_ALERT",
                        day=1,
                        start_time=now_dt,
                        end_time=now_dt,
                        duration_sec=1.0,
                        total_actions=1,
                        primary_target=str(enriched.get("reason") or "Safety Rule")[:120],
                        all_targets_operated=str(enriched.get("severity") or "high"),
                        is_compound=False,
                        severity=str(enriched.get("severity") or "high").upper(),
                        matched_operator_id=matched_pid,
                        attribution_tier="DIRECT_BIOMETRIC" if matched_pid else "UNVERIFIED",
                        config_version_snapshot=1,
                    ))
                    record_evidence_row(
                        db, models, session_id=sess_id, frame=frame, prefix=sess_id,
                        zone_id=self.camera_id, now_dt=now_dt, label=str(enriched.get("reason") or "Policy Alert"),
                    )
            db.commit()
            self._broadcast_ws_alerts({"type": "VISION_RULE_ALERT", "camera_id": self.camera_id, "count": len(specs)})
        self._run_db_task("Live vision layer alert save", _save)

    def _run_db_task(self, label: str, fn) -> None:
        if self.db_session_factory is None:
            return
        db = self.db_session_factory()
        try:
            fn(db)
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            logger.debug("%s error on %s: %s", label, self.camera_id, exc)
        finally:
            try:
                db.close()
            except Exception:
                pass

    def _persist_asset_events(self, events: List[Dict[str, Any]], frame: Optional[np.ndarray] = None) -> None:
        if not events:
            return
        def _save(db):
            try:
                from routers.sentinel_assets import persist_asset_events
            except ImportError:
                from backend.routers.sentinel_assets import persist_asset_events
            persist_asset_events(self.camera_id, events, db, frame=frame)
            if any(ev.get("type") in ("ASSET_DWELL_VIOLATION", "BAY_CAPACITY_EXCEEDED") for ev in events):
                self._broadcast_ws_alerts({"type": "ASSET_ALERT", "camera_id": self.camera_id})
        self._run_db_task("Live asset event save", _save)

    def _persist_live_telemetry_events(self, events: List[Dict[str, Any]], frame: Optional[np.ndarray] = None) -> None:
        if not events:
            return
        def _save(db):
            try:
                import models
            except ImportError:
                from backend import models
            from engine_v2.live_telemetry import persist_live_telemetry_events
            ws_items = persist_live_telemetry_events(db, models, self.camera_id, events, now_fn=ist_now, frame=frame)
            for ws_msg in ws_items:
                self._broadcast_ws_alerts(ws_msg)
        self._run_db_task("Live spatial telemetry save", _save)

    def _persist_hazard_alarms(self, alarms: List[Dict[str, Any]]) -> None:
        if not alarms:
            return
        def _save(db):
            try:
                from routers.sentinel_hazards import persist_hazard_alarm
            except ImportError:
                from backend.routers.sentinel_hazards import persist_hazard_alarm
            for alarm in alarms:
                persist_hazard_alarm(db, self.camera_id, alarm)
            self._broadcast_ws_alerts({"type": "HAZARD_CONFIRMED", "camera_id": self.camera_id, "count": len(alarms)})
        self._run_db_task("Live hazard alarm save", _save)

    def _pool_track_embedding(
        self,
        tid: int,
        emb: Any,
        pose_q_pct: Optional[float],
        now: float,
    ) -> Optional[np.ndarray]:
        """Append quality-weighted normalized embedding to track pool and return L2-mean if >=2 coherent samples exist."""
        if emb is None:
            return None
        vec = np.asarray(emb, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm <= 0.0:
            return None
        vec = vec / norm
        weight = max(0.25, min(1.0, float(pose_q_pct) / 100.0)) if pose_q_pct is not None else 0.5
        pool = [item for item in self._track_emb_pools.get(tid, []) if (now - item[0]) <= 6.0 and item[1].shape == vec.shape]
        if pool:
            cur_mean = np.sum([v * w for _, v, w in pool], axis=0)
            cm_norm = float(np.linalg.norm(cur_mean))
            if cm_norm > 0.0:
                sim_to_pool = float(np.dot(cur_mean / cm_norm, vec))
                if sim_to_pool < 0.50:
                    # Reject neighbor/outlier embeddings from contaminating the track pool;
                    # only replace if there is a single weak sample and the new sample is higher quality.
                    if len(pool) == 1 and weight > pool[0][2]:
                        pool = [(now, vec, weight)]
                        self._track_emb_pools[tid] = pool
                    return None
        pool.append((now, vec, weight))
        pool = pool[-5:]
        self._track_emb_pools[tid] = pool
        if len(pool) < 2:
            return None
        stacked = np.sum([v * w for _, v, w in pool], axis=0)
        snorm = float(np.linalg.norm(stacked))
        return (stacked / snorm) if snorm > 0.0 else None

    def _unknown_recently_logged(self, emb: Any, now: float) -> bool:
        """True when this unknown face (by embedding) was already logged within the debounce window.

        The old debounce key was one per camera, so only one unknown person per camera was logged every
        5 s however many strangers were in view.
        """
        self._recent_unknowns = [(v, t) for v, t in self._recent_unknowns if now - t <= UNKNOWN_LOG_DEBOUNCE_SECONDS]
        if emb is None:
            return False
        vec = np.asarray(emb, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm <= 0:
            return False
        vec = vec / norm
        for v, _ in self._recent_unknowns:
            if v.shape == vec.shape and float(np.dot(v, vec)) >= UNKNOWN_DEBOUNCE_SIMILARITY:
                return True
        self._recent_unknowns.append((vec, now))
        return False

    def push_frame(self, frame: np.ndarray) -> None:
        """Accept a raw frame from an external capture pusher (e.g. Windows webcam relay)."""
        with self._frame_lock:
            self._latest_raw_frame = frame
            self._latest_ai_frame = frame
            self._latest_ai_frame_at = time.time()

    def start(self) -> None:
        if self._running:
            return
        self._running = True

        # Thread 1: High-speed zero-buffer grabber (skip when fed via external HTTP/WS push)
        if not self.external_push:
            self._grab_thread = threading.Thread(
                target=self._grab_loop,
                name=f"RtspGrabber-{self.camera_id}",
                daemon=True,
            )
            self._grab_thread.start()

        # Thread 2: Non-blocking 20 FPS HUD compositor and MJPEG encoder
        self._process_thread = threading.Thread(
            target=self._process_loop,
            name=f"RtspDisplay-{self.camera_id}",
            daemon=True,
        )
        self._process_thread.start()

        # Thread 3: Decoupled background AI inference (PersonStage + Face + VisionLayers)
        self._ai_thread = threading.Thread(
            target=self._ai_loop,
            name=f"RtspAI-{self.camera_id}",
            daemon=True,
        )
        self._ai_thread.start()

        logger.info(
            f"Started Real-Time RTSP Worker with AI for camera '{self.camera_id}' ({self.camera_name})"
        )

    def stop(self) -> None:
        self._running = False
        if self._grab_thread and self._grab_thread.is_alive():
            self._grab_thread.join(timeout=2.0)
        if self._process_thread and self._process_thread.is_alive():
            self._process_thread.join(timeout=2.0)
        if self._ai_thread and self._ai_thread.is_alive():
            self._ai_thread.join(timeout=2.0)
        logger.info(f"Stopped RTSP worker for camera '{self.camera_id}'")

    def _save_detection_to_db(
        self,
        bbox: list,
        identity: str,
        confidence: float,
        emb: Any,
        thumb_b64: Optional[str],
        age: Optional[int],
        gender: Any,
        quality_score: Optional[float],
        wearing_helmet: Optional[bool] = None,
        wearing_vest: Optional[bool] = None,
        ppe_compliant: Optional[bool] = None,
        safety_equipment: Optional[dict] = None,
    ) -> None:
        """Persist detection directly to database and auto-cluster live unknown persons."""
        if self.db_session_factory is None:
            return
        db = self.db_session_factory()
        try:
            from models import Detection, DetectionStatus, DataSource, Profile
            import uuid
            from routers.unregistered import schedule_unregistered_clustering

            is_unknown = identity == "Unknown" or not identity

            profile_id = None
            is_blacklist = False
            if not is_unknown:
                p = db.query(Profile).filter(Profile.name.ilike(identity)).first()
                if p:
                    profile_id = p.id
                    role_val = getattr(p.role, "value", p.role) if getattr(p, "role", None) is not None else ""
                    is_blacklist = str(role_val).lower() == "blacklist"

            status = (
                DetectionStatus.unknown
                if is_unknown
                else (DetectionStatus.flagged if is_blacklist else DetectionStatus.recognized)
            )

            gender_str = "male" if gender == 1 or gender == "male" else "female" if gender == 0 or gender == "female" else None
            emb_list = emb.tolist() if hasattr(emb, "tolist") else emb

            det = Detection(
                id=str(uuid.uuid4()),
                source=DataSource.live,
                camera_id=self.camera_id,
                profile_id=profile_id,
                timestamp=ist_now(),
                status=status,
                confidence=confidence,
                bbox=f"[{int(bbox[0])}, {int(bbox[1])}, {int(bbox[2])}, {int(bbox[3])}]",
                face_image=thumb_b64,
                embedding_vector=emb_list,
                quality_score=quality_score or round(confidence * 100, 1),
                age=age,
                gender=gender_str,
                wearing_helmet=wearing_helmet,
                wearing_vest=wearing_vest,
                ppe_compliant=ppe_compliant,
                safety_equipment=json.dumps(safety_equipment) if safety_equipment else None,
                priority="normal",
                embedding_model_version=getattr(self.detector, "embedding_model_version", None) or "omz_reid_0095_v1",
                detection_model_version=getattr(self.detector, "detection_model_version", None) or "omz_face_0204_v1",
            )
            db.add(det)

            # PPE violation alert (rule severity + cooldown; shared with POST /api/detections)
            from ppe_alerts import build_ppe_violation_alert
            alert = build_ppe_violation_alert(det, self.camera_id, DataSource.live)
            if alert is not None:
                db.add(alert)

            db.commit()
            if alert is not None:
                self._broadcast_ws_alerts({"type": "PPE_VIOLATION_ALERT", "camera_id": self.camera_id, "reason": alert.reason})

            # If unknown and has embedding, cluster it into an UnregisteredSubject (background thread)
            if is_unknown and emb_list is not None:
                try:
                    schedule_unregistered_clustering()
                except Exception as exc:
                    logger.debug(f"Instant live clustering warning: {exc}")
        except Exception as exc:
            try:
                db.rollback()
            except Exception:
                pass
            logger.warning(f"Direct DB save error on {self.camera_id}: {exc}")
        finally:
            try:
                db.close()
            except Exception:
                pass

    # ------------------------------------------------------------------ PPE + emitting detections
    def _ppe_requirement(self, frame, face_bbox):
        """(requirement or None, ROI zone ids the person is in, body box) for one face."""
        try:
            from engine_v2.ppe_detector import body_box_from_face
            from engine_v2.ppe_policy import required_ppe
            body_box = body_box_from_face(face_bbox, frame.shape)
            zones = []
            index = _zone_index(self.db_session_factory)
            if index is not None:
                zones = index.zones_for_person(self.camera_id, body_box, frame.shape)
            return required_ppe(self.camera_id, [self.zone, *zones], source="live"), zones, body_box
        except Exception as exc:
            logger.debug(f"PPE requirement lookup failed on {self.camera_id}: {exc}")
            return None, [], None

    def _ppe_then_emit(self, frame, body_box, requirement, zones, record) -> None:
        ppe_res, equipment = None, None
        try:
            from engine_v2.ppe_detector import get_ppe_detector
            ppe_res = get_ppe_detector().evaluate_person_ppe(frame, body_box, required_equipment=requirement.required,
                                                             face_box=record.get("bbox"))
            equipment = dict(ppe_res.to_dict(), requirement=requirement.to_dict(), zones=zones)
            if ppe_res is not None and ppe_res.compliant is False and self.db_session_factory is not None:
                def _save_ppe_ev(db):
                    try:
                        import models
                    except ImportError:
                        from backend import models
                    import uuid as _uuid
                    from engine_v2.live_telemetry import record_evidence_row
                    now_dt = ist_now()
                    sess_id = f"PPE-{self.camera_id[:12]}-{_uuid.uuid4().hex[:6]}"
                    missing_txt = ", ".join(ppe_res.missing) if getattr(ppe_res, "missing", None) else "PPE"
                    db.add(models.TelemetrySession(
                        id=sess_id, camera_id=self.camera_id, session_type="SAFETY_POLICY_ALERT", day=1,
                        start_time=now_dt, end_time=now_dt, duration_sec=1.0, total_actions=1,
                        primary_target=f"PPE Violation ({missing_txt})", all_targets_operated=missing_txt,
                        is_compound=False, severity=str(getattr(requirement, "severity", "high")).upper(),
                        matched_operator_id=None, attribution_tier="UNVERIFIED", config_version_snapshot=1,
                    ))
                    record_evidence_row(
                        db, models, session_id=sess_id, frame=frame, prefix=sess_id,
                        zone_id=self.camera_id, now_dt=now_dt, bbox_px=body_box,
                        label=f"PPE MISSING: {missing_txt} ({record.get('identity')})",
                    )
                    db.commit()
                self._run_db_task("Live PPE snapshot save", _save_ppe_ev)
        except Exception as exc:
            logger.warning(f"Live PPE evaluation failed on {self.camera_id}: {exc}")
        finally:
            _PPE_SLOTS.release()
        self._emit(record, ppe_res, equipment)

    def _emit(self, record: Dict[str, Any], ppe_res: Any, equipment: Optional[dict]) -> None:
        """Write one detection through exactly one path.

        det_logger (ledger -> POST /api/detections) is the canonical path: idempotent by event_id and safe
        across network drops. The direct DB insert is only a fallback when no logger is configured; running
        both stored every live detection twice.
        """
        helmet = ppe_res.wearing_helmet if ppe_res else None
        vest = ppe_res.wearing_vest if ppe_res else None
        compliant = ppe_res.compliant if ppe_res else None
        emb = record["emb"]
        if self.det_logger is None and self.db_session_factory is not None:
            self._save_detection_to_db(
                bbox=record["bbox"], identity=record["identity"], confidence=record["confidence"], emb=emb,
                thumb_b64=record["thumb_b64"], age=record["age"], gender=record["gender"],
                quality_score=record["quality_score"], wearing_helmet=helmet, wearing_vest=vest,
                ppe_compliant=compliant, safety_equipment=equipment,
            )
        if self.det_logger is not None:
            g = record["gender"]
            try:
                self.det_logger.log_detection(
                    camera_id=self.camera_id,
                    bbox=record["bbox"],
                    identity=record["identity"],
                    confidence=record["confidence"],
                    age=record["age"],
                    gender="male" if g in (1, "1", "male", "M") else "female" if g in (0, "0", "female", "F") else None,
                    quality_score=record["quality_score"],
                    embedding=emb.tolist() if hasattr(emb, "tolist") else emb,
                    thumbnail=record["thumb_b64"],
                    camera_name=self.camera_name,
                    zone=self.zone,
                    clock_source="live_camera",
                    wearing_helmet=helmet,
                    wearing_vest=vest,
                    ppe_compliant=compliant,
                    safety_equipment=equipment,
                )
            except Exception as exc:
                logger.debug(f"Logger error for {record['identity']}: {exc}")

    def _grab_loop(self) -> None:
        """Continuously pulls frames from RTSP or local webcam to prevent buffer accumulation."""
        parsed = parse_capture_source(self.rtsp_url, self.camera_id)
        is_webcam = parsed is not None and parsed[0] == "webcam"
        capture_target = parsed[1] if parsed is not None else self.rtsp_url

        if not is_webcam:
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = (
                "rtsp_transport;tcp|fflags;nobuffer|flags;low_delay|framedrop;1|max_delay;500000"
            )

        while self._running:
            if not is_webcam and self.rtsp_url != self.source_url:
                # Reading the relay's copy: (re)register first, so a restarted relay gets its streams back.
                import stream_relay
                stream_relay.register(self.camera_id, self.source_url)
            if is_webcam and os.name == "nt":
                cap = cv2.VideoCapture(capture_target, cv2.CAP_DSHOW)
                if not cap.isOpened():
                    cap.release()
                    cap = cv2.VideoCapture(capture_target)
            else:
                cap = open_network_capture(capture_target)
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                if is_webcam:
                    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
                    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
            except Exception:
                pass

            if not cap.isOpened():
                time.sleep(2.0)
                continue

            consecutive_errs = 0
            kept_at = 0.0
            while self._running and cap.isOpened():
                ret = cap.grab()
                if not ret:
                    consecutive_errs += 1
                    if consecutive_errs > 15:
                        break
                    time.sleep(0.01)
                    continue

                if LIVE_FRAME_FPS > 0 and not is_webcam:
                    # The video has to be decoded, but a picture nobody will use need not be converted and copied.
                    watched = time.time() - getattr(get_frame_slot(self.camera_id), "last_view_at", 0.0)
                    if time.monotonic() - kept_at < 1.0 / LIVE_FRAME_FPS and watched > JPEG_VIEWER_GRACE_SECONDS:
                        consecutive_errs = 0
                        continue
                    kept_at = time.monotonic()

                ret, frame = cap.retrieve()
                if not ret or frame is None:
                    continue

                consecutive_errs = 0
                with self._frame_lock:
                    self._latest_raw_frame = frame
                    self._latest_ai_frame = frame
                    self._latest_ai_frame_at = time.time()
                    self._frame_wh = (int(frame.shape[1]), int(frame.shape[0]))

                if is_webcam:
                    time.sleep(0.015)

            cap.release()
            if self._running:
                time.sleep(1.0)

    def _should_scan(self, moved: bool, now: float) -> bool:
        """Whether the models run on this picture: something moved, someone is (or just was) there, or it is time."""
        if self._cached_detections or self._cached_person_tracks:
            self._occupied_until = now + OCCUPIED_HOLD_SECONDS
        return moved or now < self._occupied_until or (now - self._last_ai_scan_at) >= IDLE_SCAN_SECONDS

    def _zone_objects(self, yolox: Any, frame: np.ndarray, conf: float, moved: bool) -> list:
        """Objects for the zone layers. A still picture keeps its last result instead of being searched again."""
        now = time.time()
        cached = self._layer_dets
        if not moved and cached is not None and now - cached[0] < ZONE_RESCAN_SECONDS and cached[1] <= conf:
            return [d for d in cached[2] if d.conf >= conf]
        found = yolox.predict_cached(frame, conf=min(conf, 0.35))
        self._layer_dets = (now, min(conf, 0.35), found)
        return [d for d in found if d.conf >= conf]

    def _process_ai_frame(self, frame: np.ndarray, now: float) -> None:
        """Run MotionGate, PersonStage, Face detection/recognition, and VisionModelRegistry layers for one frame."""
        pending_logs: List[Dict[str, Any]] = []
        try:
            with self._config_lock:
                min_det_score = self._min_det_score
                rec_threshold = self._rec_threshold
                min_rec_quality = self._min_rec_quality
                min_unknown_quality = self._min_unknown_quality
                min_face_size = self._min_face_size
                rec_min_size = self._rec_min_size
                temporal_window = self._temporal_window

            emb_ver = (getattr(self.detector, "embedding_model_version", None) or "").lower()
            if "omz_reid_0095" in emb_ver:
                rec_threshold = max(rec_threshold, 0.52)

            stage1_min_score = max(0.30, min(0.45, min_det_score - 0.10))
            rec_min_det_score = max(min_det_score, min(0.75, min_det_score + 0.05))

            moved = True if self._motion_gate is None else self._motion_gate.moved(frame)
            active_ai = self._should_scan(moved, now)
            if active_ai:
                why = "moved" if moved else ("someone" if now < self._occupied_until else "idle")
                self._ai_scans[why] = self._ai_scans.get(why, 0) + 1
                self._last_ai_scan_at = now
            stage = self._get_person_stage()
            person_obs = []
            _tm0 = time.perf_counter()
            if active_ai and stage is not None:
                try:
                    person_obs = stage.process(frame, now)
                except Exception as pexc:
                    logger.debug("PersonStage error on %s: %s", self.camera_id, pexc)
            _tm1 = _tm2 = _tm3 = time.perf_counter()  # stage timers, see the "AI cadence" log line

            new_dets: List[Dict[str, Any]] = []
            det_extras: List[Tuple[Any, Optional[float], bool]] = []
            face_bboxes: List[List[int]] = []

            if self.detector is not None and active_ai:
                person_boxes = None
                if person_obs:
                    person_boxes = [obs.box for obs in person_obs if not getattr(obs, "suppressed", False)]
                elif (
                    # When the person stage looked and found nobody, asking the much slower PPE model for people
                    # again found no extra face in live measurement (2026-12-16) and cost half a second a look.
                    (stage is None or os.environ.get("FACE_SECOND_PERSON_SEARCH", "").strip().lower() in ("1", "true", "yes", "on"))
                    and os.environ.get("FACE_STAGE1_PERSON_CROP", "1").strip().lower() in ("1", "true", "yes", "on")
                    and callable(getattr(self.detector, "detect_in_person_boxes", None))
                    and not os.environ.get("PPE_MODEL_DISABLED", "").strip().lower() in ("1", "true", "yes", "on")
                ):
                    try:
                        from engine_v2.ppe_detector import get_ppe_detector
                        ppe_det = get_ppe_detector()
                        if getattr(ppe_det, "rfdetr", None) is not None:
                            person_boxes = [w.box for w in ppe_det.rfdetr.analyse(frame)]
                    except Exception:
                        person_boxes = None
                if person_boxes:
                    faces = self.detector.detect_in_person_boxes(
                        frame,
                        person_boxes,
                        min_score=stage1_min_score,
                        min_size=min_face_size,
                    )
                else:
                    faces = self.detector.detect(
                        frame,
                        min_score=stage1_min_score,
                        min_size=min_face_size,
                    )
                _tm2 = time.perf_counter()

                for f in faces:
                    bbox = [int(v) for v in f.get("bbox", [])]
                    if len(bbox) != 4:
                        continue
                    l, t, r, b = bbox
                    w, h = r - l, b - t
                    if w < min_face_size or h < min_face_size:
                        continue
                    aspect = float(w) / float(max(1, h))
                    if aspect < 0.50 or aspect > 1.25:
                        continue
                    if f.get("is_steep_scalp"):
                        continue

                    score = float(f.get("det_score", 0.8))
                    # Reject low-confidence detections on background textures
                    if score < min_det_score:
                        continue

                    pose_q_pct = (
                        float(f["pose_quality"]) * 100.0
                        if f.get("pose_quality") is not None
                        else None
                    )
                    can_recognize = (
                        w >= rec_min_size
                        and h >= rec_min_size
                        and score >= rec_min_det_score
                        and (pose_q_pct is None or pose_q_pct >= min_rec_quality)
                    )

                    face_bboxes.append(bbox)
                    name = "Unknown"
                    rec_score = 0.0
                    emb = None

                    try:
                        emb = self.detector.extract_embedding(frame, f)
                    except Exception:
                        pass

                    if can_recognize and self.recognizer is not None and emb is not None:
                        try:
                            n, sc = self.recognizer.recognize(
                                emb,
                                pose_meta=f.get("pose_meta"),
                                min_confidence=rec_threshold,
                            )
                            if n and n != "Unknown":
                                name = n
                                rec_score = float(sc)
                        except Exception:
                            pass

                    is_recognized = bool(name and name != "Unknown")
                    fg = f.get("gender")
                    gender_str = "male" if fg in (1, "1", "male", "M") else "female" if fg in (0, "0", "female", "F") else None
                    new_dets.append({
                        "bbox": bbox,
                        "name": name,
                        "score": rec_score if is_recognized else score,
                        "is_recognized": is_recognized,
                        "age": f.get("age"),
                        "gender": gender_str,
                    })
                    det_extras.append((emb, pose_q_pct, can_recognize, f.get("pose_meta"), score))

                    # Only log valid human detections: verified recognized identity or high-confidence, decent-quality unknown
                    quality_ok = pose_q_pct is None or pose_q_pct >= min_unknown_quality
                    unknown_size_ok = w >= LIVE_UNKNOWN_MIN_SIZE and h >= LIVE_UNKNOWN_MIN_SIZE
                    unknown_loggable = bool(
                        unknown_size_ok and score >= max(min_det_score, LIVE_UNKNOWN_MIN_DET_SCORE) and quality_ok
                    )
                    # The write is deferred until the track identity is settled (multi-frame confirmation), so the
                    # stored name matches what the screen shows. See _flush_face_logs().
                    pending_logs.append({
                        "det": new_dets[-1],
                        "face": f,
                        "emb": emb,
                        "det_score": score,
                        "unknown_loggable": unknown_loggable,
                    })

            _tm3 = time.perf_counter()

            # Evaluate faceless workers (PersonStage) + active VisionModelRegistry layers
            # pictures that are not scanned keep the zone layers' last objects on screen
            layer_hud: List[Dict[str, Any]] = [] if active_ai else list(self._cached_layer_objects)
            pending_alert_specs: List[Dict[str, Any]] = []
            if active_ai:
                from engine_v2.pipeline_layers import (
                    build_person_crops,
                    collect_faceless_ppe_alerts,
                    evaluate_registry_layers,
                )
                _l0 = time.perf_counter()
                zone_idx = _zone_index(self.db_session_factory)
                if person_obs:
                    pending_alert_specs.extend(
                        collect_faceless_ppe_alerts(
                            camera_id=self.camera_id,
                            camera_zone=self.zone,
                            frame_shape=frame.shape,
                            observations=person_obs,
                            face_bboxes=face_bboxes,
                            zone_index=zone_idx,
                            source="live",
                            cooldown_state=self._layer_cooldowns,
                            now=now,
                        )
                    )
                _l1 = time.perf_counter()
                person_crops = build_person_crops(frame.shape, person_obs, face_bboxes)
                layer_objs, rule_specs = evaluate_registry_layers(
                    camera_id=self.camera_id,
                    camera_zone=self.zone,
                    frame=frame,
                    person_crops=person_crops,
                    zone_index=zone_idx,
                    source="live",
                    now=now,
                )
                pending_alert_specs.extend(rule_specs)
                for obj in layer_objs:
                    if obj.bbox and len(obj.bbox) == 4:
                        layer_hud.append({"bbox": obj.bbox, "label": obj.label, "conf": obj.confidence})

                _l2 = time.perf_counter()
                # Live Asset Flow & Bay Dwell tracking for cameras with active ROI bay zones
                try:
                    from engine_v2.asset_flow_engine import get_asset_flow_manager
                    from engine_v2.yolo_onnx import get_shared_yolox_detector
                    try:
                        from models import CameraAssetZone
                    except ImportError:
                        from backend.models import CameraAssetZone

                    asset_mgr = get_asset_flow_manager()
                    if self.db_session_factory is not None:
                        _refresh_zones("asset", asset_mgr.sync_from_db, self.db_session_factory, CameraAssetZone)

                    bay_targets = asset_mgr.target_classes_for_camera(self.camera_id)
                    if bay_targets:
                        fh_f, fw_f = float(max(1, frame.shape[0])), float(max(1, frame.shape[1]))
                        asset_dets: List[Dict[str, Any]] = []
                        seen_sigs = set()
                        for obj in layer_objs:
                            if obj.label in bay_targets and obj.bbox and len(obj.bbox) == 4:
                                ox1, oy1, ox2, oy2 = [float(v) for v in obj.bbox[:4]]
                                asset_dets.append({
                                    "class": obj.label,
                                    "bbox": (ox1 / fw_f, oy1 / fh_f, ox2 / fw_f, oy2 / fh_f),
                                    "conf": float(obj.confidence),
                                })
                                seen_sigs.add((obj.label, int(ox1 // 16), int(oy1 // 16)))

                        yolox = get_shared_yolox_detector()
                        if yolox is not None:
                            for yd in self._zone_objects(yolox, frame, 0.38, moved):
                                if yd.name == "person" or yd.name not in bay_targets:
                                    continue
                                yx1, yy1, yx2, yy2 = yd.xyxy
                                if (yd.name, int(yx1 // 16), int(yy1 // 16)) in seen_sigs:
                                    continue
                                asset_dets.append({
                                    "class": yd.name,
                                    "bbox": (yx1 / fw_f, yy1 / fh_f, yx2 / fw_f, yy2 / fh_f),
                                    "conf": float(yd.conf),
                                })

                        human_dets = [
                            (
                                float(obs.box[0]) / fw_f,
                                float(obs.box[1]) / fh_f,
                                float(obs.box[2]) / fw_f,
                                float(obs.box[3]) / fh_f,
                            )
                            for obs in person_obs
                            if not getattr(obs, "suppressed", False) and len(obs.box) >= 4
                        ]
                        asset_events, asset_anchors = asset_mgr.process_camera_frame(
                            self.camera_id, asset_dets, human_dets, now=now
                        )
                        self._persist_asset_events(asset_events, frame=frame)
                        for anc in asset_anchors:
                            bx1, by1, bx2, by2 = anc["bbox_norm"]
                            tag = f"{anc['asset_id']} ({anc['dwell_seconds']:.0f}s)"
                            if anc.get("is_occluded"):
                                tag += " FROZEN"
                            layer_hud.append({
                                "bbox": [int(bx1 * fw_f), int(by1 * fh_f), int(bx2 * fw_f), int(by2 * fh_f)],
                                "label": tag,
                                "conf": 1.0,
                            })
                except Exception as aexc:
                    logger.debug("Live AssetFlow step error on %s: %s", self.camera_id, aexc)

                _l3 = time.perf_counter()
                # Live Hazard Shield evaluation (syncs HAZARD_PERIMETER DB zones + COCO/layer detections)
                try:
                    from engine_v2.pest_hazard_engine import COCO_HAZARD_SPECIES_MAP, get_hazard_engine_manager
                    from engine_v2.yolo_onnx import get_shared_yolox_detector
                    try:
                        from models import CameraAssetZone
                    except ImportError:
                        from backend.models import CameraAssetZone

                    haz_mgr = get_hazard_engine_manager()
                    if self.db_session_factory is not None:
                        _refresh_zones("hazard", haz_mgr.sync_from_db, self.db_session_factory, CameraAssetZone)
                    haz_eng = haz_mgr.get_engine(self.camera_id)
                    if haz_eng.zones:
                        fh_f, fw_f = float(max(1, frame.shape[0])), float(max(1, frame.shape[1]))
                        haz_dets: List[Dict[str, Any]] = []
                        for obj in layer_objs:
                            if obj.detector_id in ("pest_perimeter", "fire_smoke") and obj.bbox and len(obj.bbox) == 4:
                                ox1, oy1, ox2, oy2 = [float(v) for v in obj.bbox[:4]]
                                haz_dets.append({
                                    "species": str(obj.label).lower(),
                                    "conf": float(obj.confidence),
                                    "bbox_norm": (ox1 / fw_f, oy1 / fh_f, ox2 / fw_f, oy2 / fh_f),
                                })
                        yolox = get_shared_yolox_detector()
                        if yolox is not None:
                            for yd in self._zone_objects(yolox, frame, 0.35, moved):
                                mapped = COCO_HAZARD_SPECIES_MAP.get(str(yd.name).lower())
                                if mapped:
                                    yx1, yy1, yx2, yy2 = yd.xyxy
                                    haz_dets.append({
                                        "species": mapped,
                                        "conf": float(yd.conf),
                                        "bbox_norm": (yx1 / fw_f, yy1 / fh_f, yx2 / fw_f, yy2 / fh_f),
                                    })
                        haz_alarms = haz_mgr.process_live_detections(self.camera_id, frame, haz_dets, current_time=now)
                        self._persist_hazard_alarms(haz_alarms)
                except Exception as hexc:
                    logger.debug("Live Hazard Shield step error on %s: %s", self.camera_id, hexc)
                _l4 = time.perf_counter()
                for _k, _v in (("l_ppe", _l1 - _l0), ("l_reg", _l2 - _l1), ("l_asset", _l3 - _l2), ("l_haz", _l4 - _l3)):
                    self._ai_stage_seconds[_k] = self._ai_stage_seconds.get(_k, 0.0) + max(0.0, _v)

            _tm4 = time.perf_counter()
            for _k, _v in (("person", _tm1 - _tm0), ("facedet", _tm2 - _tm1), ("recog", _tm3 - _tm2), ("layers", _tm4 - _tm3)):
                self._ai_stage_seconds[_k] = self._ai_stage_seconds.get(_k, 0.0) + max(0.0, _v)

            from engine_v2.pipeline_layers import face_matches_person_box

            active_obs = [obs for obs in person_obs if not getattr(obs, "suppressed", False)]
            active_track_ids = {int(obs.track_id) for obs in active_obs}

            # Assign each face uniquely to its closest matching person box so overlapping boxes don't steal names.
            assigned_det_for_tid: Dict[int, int] = {}
            for idx, det in enumerate(new_dets):
                fb = det["bbox"]
                fcx = (float(fb[0]) + float(fb[2])) * 0.5
                fcy = (float(fb[1]) + float(fb[3])) * 0.5
                best_obs = None
                best_dist = float("inf")
                for obs in active_obs:
                    if not face_matches_person_box(fb, obs.box, frame.shape):
                        continue
                    px1, py1, px2, py2 = [float(v) for v in obs.box[:4]]
                    pcx = (px1 + px2) * 0.5
                    head_y = py1 + 0.18 * max(1.0, py2 - py1)
                    dist = ((fcx - pcx) ** 2 + (fcy - head_y) ** 2) ** 0.5
                    if dist < best_dist:
                        best_dist = dist
                        best_obs = obs
                if best_obs is not None:
                    tid = int(best_obs.track_id)
                    if tid not in assigned_det_for_tid or det.get("is_recognized"):
                        assigned_det_for_tid[tid] = idx

            vote_window = max(8.0, float(temporal_window))
            for tid, idx in assigned_det_for_tid.items():
                det = new_dets[idx]
                extra = det_extras[idx] if idx < len(det_extras) else None
                emb_i = extra[0] if extra and len(extra) >= 1 else None
                q_i = extra[1] if extra and len(extra) >= 2 else None
                can_rec_i = extra[2] if extra and len(extra) >= 3 else False
                pose_meta_i = extra[3] if extra and len(extra) >= 4 else None
                det_score_i = float(extra[4]) if extra and len(extra) >= 5 else float(det.get("score", 0.0))

                if can_rec_i and emb_i is not None:
                    pooled = self._pool_track_embedding(tid, emb_i, q_i, now)
                    if not det["is_recognized"] and pooled is not None and self.recognizer is not None:
                        try:
                            pn, psc = self.recognizer.recognize(
                                pooled, pose_meta=pose_meta_i, min_confidence=rec_threshold
                            )
                            if pn and pn != "Unknown":
                                det["name"] = pn
                                det["score"] = float(psc)
                                det["is_recognized"] = True
                        except Exception:
                            pass

                    # Multi-frame confirmation: record this frame's best gallery candidate (including near-misses
                    # below the threshold). A name is only granted when several frames on this track agree.
                    cand_fn = getattr(self.recognizer, "candidate", None)
                    if cand_fn is not None:
                        try:
                            cand = cand_fn(emb_i, pose_meta=pose_meta_i)
                            if cand is not None:
                                self._soft_identity.add(tid, cand[0], cand[1], cand[2], now, rec_threshold)
                        except Exception:
                            pass
                        if not det["is_recognized"]:
                            soft = self._soft_identity.confirmed(tid, now, rec_threshold)
                            if soft is not None:
                                det["name"] = soft[0]
                                det["score"] = float(soft[1])
                                det["is_recognized"] = True
                                det["multi_frame_confirmed"] = True

            # Per-frame face-level exclusivity: only the strongest face box may claim a given identity.
            best_det_by_name: Dict[str, Tuple[int, float]] = {}
            for idx, det in enumerate(new_dets):
                if not det.get("is_recognized") or not det.get("name"):
                    continue
                nm = str(det["name"])
                sc = float(det.get("score", 0.0))
                cur = best_det_by_name.get(nm)
                if cur is None or sc > cur[1]:
                    best_det_by_name[nm] = (idx, sc)
            for idx, det in enumerate(new_dets):
                if not det.get("is_recognized") or not det.get("name"):
                    continue
                winner_idx, _ = best_det_by_name[str(det["name"])]
                if idx != winner_idx:
                    extra = det_extras[idx] if idx < len(det_extras) else None
                    det_score_i = float(extra[4]) if extra and len(extra) >= 5 else 0.0
                    det["name"] = "Unknown"
                    det["is_recognized"] = False
                    det["score"] = det_score_i

            for tid, idx in assigned_det_for_tid.items():
                det = new_dets[idx]
                extra = det_extras[idx] if idx < len(det_extras) else None
                can_rec_i = bool(extra[2]) if extra and len(extra) >= 3 else False
                prev = self._track_identities.get(tid)
                if det["is_recognized"]:
                    cand_name = str(det["name"])
                    cand_score = float(det["score"])
                    votes = self._track_votes.setdefault(tid, {})
                    v = votes.get(cand_name, {"count": 0, "best": 0.0, "ts": now})
                    if (now - float(v["ts"])) > vote_window:
                        v = {"count": 0, "best": 0.0, "ts": now}
                    v["count"] += 1
                    v["best"] = max(float(v["best"]), cand_score)
                    v["ts"] = now
                    votes[cand_name] = v

                    if prev and prev.get("is_recognized") and prev.get("name") != cand_name:
                        strikes = self._track_unknown_strikes.get(tid, 0) + 1
                        self._track_unknown_strikes[tid] = strikes
                        if v["count"] >= 2 or cand_score >= LIVE_TRACK_SINGLE_HIT_THRESHOLD or det.get("multi_frame_confirmed"):
                            self._track_identities[tid] = {
                                "name": cand_name,
                                "score": float(v["best"]),
                                "is_recognized": True,
                                "ts": now,
                            }
                            self._track_unknown_strikes[tid] = 0
                        elif strikes >= LIVE_TRACK_CONTRADICTION_STRIKES:
                            self._track_identities[tid] = {
                                "name": "Unknown",
                                "score": cand_score,
                                "is_recognized": False,
                                "ts": now,
                            }
                            self._track_emb_pools.pop(tid, None)
                            self._track_unknown_strikes[tid] = 0
                    elif v["count"] >= 2 or cand_score >= LIVE_TRACK_SINGLE_HIT_THRESHOLD or det.get("multi_frame_confirmed") or (
                        prev and prev.get("is_recognized") and prev.get("name") == cand_name
                    ):
                        self._track_identities[tid] = {
                            "name": cand_name,
                            "score": float(v["best"]),
                            "is_recognized": True,
                            "ts": now,
                        }
                        self._track_unknown_strikes[tid] = 0
                elif prev and prev.get("is_recognized"):
                    # Contradiction eviction: >=2 consecutive good-quality Unknown faces clear a stale lock.
                    if can_rec_i and self._soft_identity.supports(tid, str(prev.get("name")), now):
                        # Near-miss frame whose best candidate is still the locked person: not a contradiction.
                        self._track_unknown_strikes[tid] = 0
                        prev["ts"] = now
                    elif can_rec_i:
                        strikes = self._track_unknown_strikes.get(tid, 0) + 1
                        self._track_unknown_strikes[tid] = strikes
                        if strikes >= LIVE_TRACK_CONTRADICTION_STRIKES:
                            self._track_identities[tid] = {
                                "name": "Unknown",
                                "score": float(det["score"]),
                                "is_recognized": False,
                                "ts": now,
                            }
                            self._track_votes.pop(tid, None)
                            self._track_emb_pools.pop(tid, None)
                            self._soft_identity.drop(tid)
                            self._track_unknown_strikes[tid] = 0
                else:
                    self._track_identities[tid] = {
                        "name": "Unknown",
                        "score": float(det["score"]),
                        "is_recognized": False,
                        "ts": now,
                    }

            stale_tids = []
            for tid, info in self._track_identities.items():
                if tid not in active_track_ids:
                    stale_tids.append(tid)
                    continue
                age = now - float(info.get("ts", 0.0))
                max_ttl = LIVE_TRACK_IDENTITY_TTL_SECONDS if info.get("is_recognized") else 8.0
                if age > max_ttl:
                    stale_tids.append(tid)
            for tid in stale_tids:
                self._track_identities.pop(tid, None)
                self._track_votes.pop(tid, None)
                self._track_emb_pools.pop(tid, None)
                self._track_unknown_strikes.pop(tid, None)
                self._soft_identity.drop(tid)
            # Tracks that left the scene without ever being locked still leave evidence behind.
            self._soft_identity.clear_except(active_track_ids)

            # 1-to-1 active-track identity exclusivity: never allow two active tracks on one camera
            # to carry the same recognized name simultaneously.
            tids_by_name: Dict[str, List[int]] = {}
            for tid, info in self._track_identities.items():
                if info.get("is_recognized") and info.get("name"):
                    tids_by_name.setdefault(str(info["name"]), []).append(tid)
            for name_key, claim_tids in tids_by_name.items():
                if len(claim_tids) <= 1:
                    continue

                def _claim_rank(t: int) -> Tuple[int, float, float]:
                    info_t = self._track_identities[t]
                    det_idx_t = assigned_det_for_tid.get(t)
                    corroborated = (
                        det_idx_t is not None
                        and bool(new_dets[det_idx_t].get("is_recognized"))
                        and str(new_dets[det_idx_t].get("name")) == name_key
                    )
                    return (1 if corroborated else 0, float(info_t.get("ts", 0.0)), float(info_t.get("score", 0.0)))

                winner_tid = max(claim_tids, key=_claim_rank)
                for loser_tid in claim_tids:
                    if loser_tid == winner_tid:
                        continue
                    det_idx_l = assigned_det_for_tid.get(loser_tid)
                    if det_idx_l is not None:
                        self._track_identities[loser_tid] = {
                            "name": "Unknown",
                            "score": float(new_dets[det_idx_l]["score"]),
                            "is_recognized": False,
                            "ts": now,
                        }
                    else:
                        self._track_identities.pop(loser_tid, None)
                    self._track_votes.pop(loser_tid, None)
                    self._track_emb_pools.pop(loser_tid, None)
                    self._track_unknown_strikes.pop(loser_tid, None)
                    self._soft_identity.drop(loser_tid)

            # A face that is Unknown on this frame but sits on a track locked to a person shows that person's name on
            # screen (person box), so give the face box and the saved detection the same name. Never over a hard
            # contradiction, and never when another face this frame already claims that name.
            for tid, idx in assigned_det_for_tid.items():
                det = new_dets[idx]
                info = self._track_identities.get(tid)
                if det.get("is_recognized") or not info or not info.get("is_recognized"):
                    continue
                locked_name = str(info.get("name"))
                if self._soft_identity.contradicts(tid, locked_name, now):
                    continue
                if any(o.get("is_recognized") and o.get("name") == locked_name for o in new_dets if o is not det):
                    continue
                det["name"] = locked_name
                det["score"] = float(info.get("score", 0.0))
                det["is_recognized"] = True

            self._flush_face_logs(frame, pending_logs, now)

            if pending_alert_specs:
                self._persist_alert_specs(pending_alert_specs, frame=frame, track_identities=self._track_identities)

            # Live Workforce Attendance Tripwires & Equipment Actuator Reach Telemetry
            if active_ai:
                try:
                    from engine_v2.live_telemetry import get_live_telemetry_coordinator
                    try:
                        from models import CameraAssetZone
                    except ImportError:
                        from backend.models import CameraAssetZone

                    coord = get_live_telemetry_coordinator()
                    if self.db_session_factory is not None:
                        _refresh_zones(f"telemetry:{self.camera_id}", coord.sync_from_db, self.db_session_factory,
                                       CameraAssetZone, self.camera_id)
                    if person_obs:
                        tel_events, tel_hud = coord.process_frame(
                            self.camera_id, person_obs, self._track_identities, frame.shape, now=now
                        )
                        self._persist_live_telemetry_events(tel_events, frame=frame)
                        layer_hud.extend(tel_hud)
                except Exception as texc:
                    logger.debug("Live spatial telemetry step error on %s: %s", self.camera_id, texc)

            person_tracks_hud: List[Dict[str, Any]] = []
            for obs in person_obs:
                if getattr(obs, "suppressed", False):
                    continue
                if getattr(obs, "hits", 2) < 2 and float(getattr(obs, "conf", 0.0)) < 0.58:
                    continue
                bx = [int(round(v)) for v in obs.box[:4]]
                if len(bx) == 4:
                    tid = int(obs.track_id)
                    id_info = self._track_identities.get(tid)
                    person_tracks_hud.append({
                        "bbox": bx,
                        "track_id": tid,
                        "static": bool(getattr(obs, "static", False)),
                        "identity": id_info["name"] if id_info else None,
                        "score": id_info["score"] if id_info else None,
                        "is_recognized": bool(id_info and id_info.get("is_recognized")),
                    })

            with self._hud_lock:
                self._cached_person_tracks = person_tracks_hud
                self._cached_layer_objects = layer_hud
                self._cached_detections = new_dets
                self._cached_ai_at = time.time()
                self._cached_frame_at = self._ai_frame_at
        except Exception as exc:
            logger.debug(f"Detection error on {self.camera_id}: {exc}")
            # Never lose detections because a later stage failed: write what was found with the names settled so far.
            try:
                self._flush_face_logs(frame, pending_logs, now)
            except Exception as fexc:
                logger.debug(f"Fallback detection write failed on {self.camera_id}: {fexc}")

    def _flush_face_logs(self, frame: np.ndarray, pending: List[Dict[str, Any]], now: float) -> None:
        """Write this frame's face detections using their FINAL names (after multi-frame / track confirmation)."""
        items = list(pending)
        pending.clear()
        for it in items:
            det = it["det"]
            f = it["face"]
            emb = it["emb"]
            bbox = det["bbox"]
            l, t, r, b = bbox
            is_recognized = bool(det.get("is_recognized") and det.get("name") and det.get("name") != "Unknown")
            if not (is_recognized or it["unknown_loggable"]):
                continue
            name = str(det["name"]) if is_recognized else "Unknown"
            confidence = float(det.get("score", 0.0)) if is_recognized else float(it["det_score"])

            # Debounce: per identity for recognised people, per face (embedding) for unknowns.
            if is_recognized:
                last_logged = self._last_log_time.get(name, 0.0)
                if now - last_logged <= LOG_DEBOUNCE_SECONDS:
                    continue
                self._last_log_time[name] = now
            elif self._unknown_recently_logged(emb, now):
                continue

            # Extract base64 thumbnail crop for UI face display and clustering
            thumb_b64 = None
            try:
                fh_raw, fw_raw = frame.shape[:2]
                l_c = max(0, min(fw_raw - 1, l))
                r_c = max(0, min(fw_raw - 1, r))
                t_c = max(0, min(fh_raw - 1, t))
                b_c = max(0, min(fh_raw - 1, b))
                if r_c > l_c and b_c > t_c:
                    crop = frame[t_c:b_c, l_c:r_c]
                    if crop.size > 0:
                        ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
                        if ok:
                            import base64
                            thumb_b64 = f"data:image/jpeg;base64,{base64.b64encode(buf.tobytes()).decode('ascii')}"
            except Exception:
                pass

            record = {
                "bbox": bbox,
                "identity": name,
                "confidence": confidence,
                "emb": emb,
                "thumb_b64": thumb_b64,
                "age": f.get("age"),
                "gender": f.get("gender"),
                "quality_score": float(f.get("pose_quality", 0.0) * 100) if f.get("pose_quality") is not None else None,
            }
            # PPE only where a PPE rule covers this camera / the ROI zones the person is in.
            requirement, zones, body_box = self._ppe_requirement(frame, bbox)
            if requirement is None:
                self._emit(record, None, None)
            elif _PPE_SLOTS.acquire(blocking=False):
                _PPE_EXECUTOR.submit(self._ppe_then_emit, frame, body_box, requirement, zones, record)
            else:
                # Evaluator saturated: log now, PPE explicitly "not evaluated" (never a violation)
                self._emit(record, None, {
                    "compliant": None,
                    "required_equipment": requirement.required,
                    "undetermined_equipment": requirement.required,
                    "zones": zones,
                    "requirement": requirement.to_dict(),
                    "details": {"reason": "PPE evaluator busy"},
                })

    def _ai_loop(self) -> None:
        """Background AI worker: runs PersonStage, Face, and VisionLayers without blocking MJPEG FPS."""
        while self._running:
            with self._frame_lock:
                waiting = self._latest_ai_frame is not None

            if not waiting:
                time.sleep(0.005)
                continue

            now = time.time()
            t_start = time.perf_counter()
            _AI_CONCURRENCY.acquire()
            try:
                # Take the picture only now: the wait for a turn would otherwise make every result that much older.
                with self._frame_lock:
                    frame, self._latest_ai_frame = self._latest_ai_frame, None
                    self._ai_frame_at = self._latest_ai_frame_at or time.time()
                if self._running and frame is not None:
                    self._process_ai_frame(frame, time.time())
            finally:
                _AI_CONCURRENCY.release()
            busy = time.perf_counter() - t_start

            # Cadence stats: one log line a minute per camera, to size the machine and tune LIVE_AI_MAX_FPS.
            self._ai_frames += 1
            self._ai_busy_seconds += busy
            if (now - self._ai_stats_at) >= 60.0:
                span = max(1e-6, now - self._ai_stats_at)
                n_frames = max(1, self._ai_frames)
                stages = " ".join(f"{k}={1000.0 * v / n_frames:.0f}ms" for k, v in self._ai_stage_seconds.items())
                logger.info(
                    "AI cadence camera=%s ai_fps=%.2f avg_frame_ms=%.0f cap=%s stages: %s scans: %s",
                    self.camera_id, self._ai_frames / span,
                    1000.0 * self._ai_busy_seconds / n_frames,
                    LIVE_AI_MAX_FPS or "off", stages,
                    " ".join(f"{k}={v}" for k, v in sorted(self._ai_scans.items())) or "none",
                )
                self._ai_scans = {}
                self._ai_frames, self._ai_busy_seconds, self._ai_stats_at = 0, 0.0, now
                self._ai_stage_seconds = {}

            # Optional cap on AI frames per second per camera (0 = unlimited). CPU use scales with this.
            pause = 0.005
            if LIVE_AI_MAX_FPS > 0:
                pause = max(pause, (1.0 / LIVE_AI_MAX_FPS) - busy)
            time.sleep(pause)

    def overlay_snapshot(self) -> Dict[str, Any]:
        """Boxes and labels currently shown for this camera, as plain JSON-ready data.

        Same freshness rules as the server-drawn HUD in _process_loop, so browser overlays match it.
        """
        now = time.time()
        with self._frame_lock:
            w, h = self._frame_wh
        with self._hud_lock:
            ai_age = now - self._cached_ai_at
            # When the picture behind these boxes was taken; expired (empty) results describe the present.
            frame_at = self._cached_frame_at if ai_age <= OVERLAY_HOLD_SECONDS else now
            dets = list(self._cached_detections) if ai_age <= OVERLAY_HOLD_SECONDS else []
            tracks = list(self._cached_person_tracks) if ai_age <= OVERLAY_HOLD_SECONDS else []
            layers = list(self._cached_layer_objects) if ai_age <= OVERLAY_HOLD_SECONDS else []

        def box(b: Any) -> List[int]:
            return [int(v) for v in b]

        zones: List[Dict[str, Any]] = []
        try:
            from engine_v2.live_telemetry import get_live_telemetry_coordinator
            for z in get_live_telemetry_coordinator().overlay_zones(self.camera_id, now=now):
                poly = [[float(p[0]), float(p[1])] for p in (z.get("polygon_uv") or [])]
                if len(poly) >= 2:
                    zones.append({"name": str(z.get("name", "")), "polygon": poly, "triggered": bool(z.get("triggered"))})
        except Exception:
            pass

        return {
            "type": "overlay",
            "frameAt": frame_at or None,
            "w": w,
            "h": h,
            "tracks": [
                {
                    "bbox": box(t["bbox"]),
                    "id": t.get("track_id"),
                    "identity": t.get("identity"),
                    "recognized": bool(t.get("is_recognized")),
                    "score": float(t.get("score") or 0.0),
                    "static": bool(t.get("static")),
                }
                for t in tracks
            ],
            "faces": [
                {
                    "bbox": box(d["bbox"]),
                    "name": str(d.get("name", "")),
                    "score": float(d.get("score") or 0.0),
                    "recognized": bool(d.get("is_recognized")),
                }
                for d in dets
            ],
            "objects": [
                {"bbox": box(o["bbox"]), "label": str(o.get("label", "")), "conf": float(o.get("conf") or 0.0)}
                for o in layers
            ],
            "zones": zones,
        }

    def _process_loop(self) -> None:
        """Fast 20 FPS HUD compositor & JPEG encoder (decoupled from heavy AI inference).

        Drawing and JPEG encoding run at full rate only while someone reads the MJPEG stream or snapshots
        (slot.last_view_at). Otherwise one frame a second is encoded so snapshots, camera status and
        evidence stay fresh, and the CPU goes to detection instead.
        """
        slot = get_frame_slot(self.camera_id)
        fps_counter = 0
        fps_start = time.time()
        current_fps = 20.0
        last_encoded_at = 0.0

        while self._running:
            t0 = time.perf_counter()

            with self._frame_lock:
                frame = self._latest_raw_frame
                self._latest_raw_frame = None

            if frame is None:
                time.sleep(0.01)
                continue

            now = time.time()
            watched = (now - getattr(slot, "last_view_at", 0.0)) <= JPEG_VIEWER_GRACE_SECONDS
            if not watched and (now - last_encoded_at) < JPEG_IDLE_INTERVAL_SECONDS:
                time.sleep(0.02)
                continue
            last_encoded_at = now
            with self._hud_lock:
                ai_age = now - self._cached_ai_at
                hud_dets = list(self._cached_detections) if ai_age <= OVERLAY_HOLD_SECONDS else []
                hud_tracks = list(self._cached_person_tracks) if ai_age <= OVERLAY_HOLD_SECONDS else []
                hud_layers = list(self._cached_layer_objects) if ai_age <= OVERLAY_HOLD_SECONDS else []

            # Draw Real-Time HUD & Bounding Boxes
            display = frame.copy()
            fh, fw = display.shape[:2]

            try:
                from engine_v2.live_telemetry import get_live_telemetry_coordinator
                for z in get_live_telemetry_coordinator().overlay_zones(self.camera_id, now=now):
                    poly_uv = z.get("polygon_uv") or []
                    if len(poly_uv) < 2:
                        continue
                    pts = np.array([[int(round(p[0] * fw)), int(round(p[1] * fh))] for p in poly_uv], np.int32)
                    triggered = bool(z.get("triggered"))
                    z_color = (0, 0, 255) if triggered else (0, 200, 120)
                    cv2.polylines(display, [pts], len(pts) >= 3, z_color, 2 if triggered else 1, cv2.LINE_AA)
                    z_lbl = f"{z['name']} [TRIGGERED]" if triggered else f"ROI: {z['name']}"
                    px0, py0 = int(pts[0][0]), max(16, int(pts[0][1]) - 6)
                    cv2.putText(display, z_lbl, (px0, py0), cv2.FONT_HERSHEY_SIMPLEX, 0.42, z_color, 1, cv2.LINE_AA)
            except Exception:
                pass

            for trk in hud_tracks:
                px1, py1, px2, py2 = [int(v) for v in trk["bbox"]]
                px1, px2 = max(0, min(fw - 1, px1)), max(0, min(fw - 1, px2))
                py1, py2 = max(0, min(fh - 1, py1)), max(0, min(fh - 1, py2))
                is_rec = bool(trk.get("is_recognized"))
                ident = trk.get("identity")
                if is_rec and ident:
                    p_color = (0, 230, 115)
                    pct = int(float(trk.get("score") or 0.0) * 100)
                    p_lbl = f"{ident} (#{trk['track_id']} | {pct}%)"
                elif ident == "Unknown":
                    p_color = (0, 215, 255)
                    p_lbl = f"Unknown (#{trk['track_id']})"
                else:
                    p_color = (160, 160, 160) if trk.get("static") else (235, 195, 50)
                    p_lbl = f"Person #{trk['track_id']}" + (" (static)" if trk.get("static") else "")
                cv2.rectangle(display, (px1, py1), (px2, py2), p_color, 2)
                (ptw, pth), _ = cv2.getTextSize(p_lbl, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
                py_badge = max(pth + 6, py1 - 4)
                cv2.rectangle(display, (px1, py_badge - pth - 4), (px1 + ptw + 8, py_badge + 2), (20, 20, 25), cv2.FILLED)
                cv2.putText(
                    display, p_lbl, (px1 + 4, py_badge - 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, p_color, 1, cv2.LINE_AA
                )

            for obj in hud_layers:
                lx1, ly1, lx2, ly2 = [int(v) for v in obj["bbox"]]
                lx1, lx2 = max(0, min(fw - 1, lx1)), max(0, min(fw - 1, lx2))
                ly1, ly2 = max(0, min(fh - 1, ly1)), max(0, min(fh - 1, ly2))
                cv2.rectangle(display, (lx1, ly1), (lx2, ly2), (0, 140, 255), 2)
                lbl_txt = f"{obj['label']} [{int(obj['conf'] * 100)}%]"
                cv2.putText(
                    display, lbl_txt, (lx1 + 2, max(16, ly1 - 4)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 165, 255), 1, cv2.LINE_AA
                )

            for det in hud_dets:
                l, t, r, b = det["bbox"]
                l, r = max(0, min(fw - 1, l)), max(0, min(fw - 1, r))
                t, b = max(0, min(fh - 1, t)), max(0, min(fh - 1, b))

                # Emerald green for recognized identities, bright amber/cyan for unknown
                color = (0, 230, 115) if det["is_recognized"] else (0, 215, 255)
                cv2.rectangle(display, (l, t), (r, b), color, 2)

                # Modern corner ticks
                tick = min(12, max(4, (r - l) // 4))
                c_accent = (0, 255, 255)
                cv2.line(display, (l, t), (l + tick, t), c_accent, 2)
                cv2.line(display, (l, t), (l, t + tick), c_accent, 2)
                cv2.line(display, (r, t), (r - tick, t), c_accent, 2)
                cv2.line(display, (r, t), (r, t + tick), c_accent, 2)
                cv2.line(display, (l, b), (l + tick, b), c_accent, 2)
                cv2.line(display, (l, b), (l, b - tick), c_accent, 2)
                cv2.line(display, (r, b), (r - tick, b), c_accent, 2)
                cv2.line(display, (r, b), (r, b - tick), c_accent, 2)

                # Name tag and confidence badge
                name_display = det["name"]
                conf_pct = int(det["score"] * 100) if det["score"] <= 1.0 else int(det["score"])
                tag = f"{name_display} [{conf_pct}%]"
                (tw, th), _ = cv2.getTextSize(tag, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)

                badge_y = max(th + 6, t - 6)
                cv2.rectangle(display, (l, badge_y - th - 4), (l + tw + 8, badge_y + 2), (20, 20, 25), cv2.FILLED)
                cv2.rectangle(display, (l, badge_y - th - 4), (l + tw + 8, badge_y + 2), color, 1)
                cv2.putText(
                    display, tag, (l + 4, badge_y - 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, color, 1, cv2.LINE_AA
                )

            # Live HUD Bar (FPS, Stream Latency, IST Time)
            fps_counter += 1
            if now - fps_start >= 1.0:
                current_fps = fps_counter / (now - fps_start)
                fps_counter = 0
                fps_start = now

            ist_now = datetime.now(IST).strftime("%d/%m/%Y %H:%M:%S IST")
            hud = f"LIVE | AI ACTIVE ({len(hud_tracks)} Tracked | {len(hud_dets)} Faces) | {current_fps:.1f} FPS | {ist_now}"
            cv2.putText(display, hud, (16, fh - 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 255, 200), 1, cv2.LINE_AA)

            # Encode JPEG for MJPEG stream and snapshot
            ok, buf = cv2.imencode(".jpg", display, [cv2.IMWRITE_JPEG_QUALITY, 72])
            if ok:
                slot.jpeg = buf.tobytes()
                slot.last_frame_at = now
                slot.frame_seq += 1

            elapsed = time.perf_counter() - t0
            sleep_needed = 0.045 - elapsed  # ~22 FPS target
            if sleep_needed > 0.001:
                time.sleep(sleep_needed)


class RtspStreamManager:
    """Manages low-latency RTSP capture and AI recognition workers for all cameras."""

    def __init__(self) -> None:
        self._workers: Dict[str, RtspCameraWorker] = {}
        self._lock = threading.Lock()
        self.detector: Any = None
        self.recognizer: Any = None
        self.det_logger: Any = None
        self.db_session_factory: Any = None

    def set_ai_models(
        self,
        detector: Any,
        recognizer: Any,
        det_logger: Any,
        db_session_factory: Any = None,
    ) -> None:
        self.detector = detector
        self.recognizer = recognizer
        self.det_logger = det_logger
        self.db_session_factory = db_session_factory
        logger.info("RtspStreamManager AI models configured")

    def register_camera(
        self,
        camera_id: str,
        rtsp_url: str,
        camera_name: str = "",
        zone: str = ""
    ) -> None:
        with self._lock:
            parsed = parse_capture_source(rtsp_url, camera_id)
            if parsed is None:
                return
            if (
                parsed[0] == "webcam"
                and os.environ.get("DISABLE_WEBCAM", "").strip().lower() in ("true", "1", "yes")
            ):
                logger.info(
                    "Skipping local webcam worker for '%s' because DISABLE_WEBCAM is enabled (waiting for external edge frame push)",
                    camera_id,
                )
                return
            normalized_url = rtsp_url.strip() if rtsp_url else ("webcam:0" if camera_id == "webcam" else "")
            if camera_id in self._workers:
                existing = self._workers[camera_id]
                if (
                    getattr(existing, "source_url", existing.rtsp_url) == normalized_url
                    and (not camera_name or existing.camera_name == camera_name)
                ):
                    return
                existing.stop()

            # With a stream relay, the camera is pulled from the DVR once and this worker reads the relay's copy
            # (same video, untouched); browsers play the same copy. Falls back to the camera itself.
            import stream_relay
            capture = stream_relay.capture_url(camera_id, normalized_url) if parsed[0] != "webcam" else normalized_url

            worker = RtspCameraWorker(
                camera_id=camera_id,
                rtsp_url=capture,
                camera_name=camera_name,
                zone=zone,
                detector=self.detector,
                recognizer=self.recognizer,
                det_logger=self.det_logger,
                db_session_factory=self.db_session_factory,
            )
            worker.source_url = normalized_url
            self._load_worker_config_from_db(worker)
            self._workers[camera_id] = worker
            worker.start()

    def overlay_snapshot(self, camera_id: str) -> Optional[Dict[str, Any]]:
        """Current boxes and labels for one camera, for overlays drawn by the browser on live video."""
        with self._lock:
            worker = self._workers.get(camera_id)
        return worker.overlay_snapshot() if worker is not None else None

    def _load_worker_config_from_db(self, worker: RtspCameraWorker) -> None:
        """Apply persisted global ModelThreshold defaults and active CameraConfig row to a worker."""
        if self.db_session_factory is None:
            return
        db = self.db_session_factory()
        try:
            from models import CameraConfig, ModelThreshold as DBModelThreshold
            global_rows = {t.name: t.value for t in db.query(DBModelThreshold).all()}
            g_qt = {"min_quality": global_rows["face_quality_min"]} if "face_quality_min" in global_rows else None
            worker.apply_config(
                detection_threshold=global_rows.get("detection_confidence"),
                recognition_threshold=global_rows.get("recognition_threshold"),
                quality_thresholds=g_qt,
                temporal_window=global_rows.get("temporal_window"),
            )
            cfg = (
                db.query(CameraConfig)
                .filter(CameraConfig.camera_id == worker.camera_id, CameraConfig.is_active == True)
                .order_by(CameraConfig.version.desc())
                .first()
            )
            if cfg is not None:
                qt = json.loads(cfg.quality_thresholds) if cfg.quality_thresholds else None
                worker.apply_config(
                    detection_threshold=cfg.detection_threshold,
                    recognition_threshold=cfg.recognition_threshold,
                    quality_thresholds=qt,
                    temporal_window=cfg.temporal_window,
                )
        except Exception as exc:
            logger.debug("Failed loading DB AI config for %s: %s", worker.camera_id, exc)
        finally:
            db.close()

    def apply_camera_config(
        self,
        camera_id: str,
        detection_threshold: Optional[float] = None,
        recognition_threshold: Optional[float] = None,
        quality_thresholds: Optional[Dict[str, Any]] = None,
        temporal_window: Optional[float] = None,
    ) -> None:
        """Hot-update AI thresholds on a running camera worker (no restart required)."""
        with self._lock:
            worker = self._workers.get(camera_id)
        if worker is not None:
            worker.apply_config(
                detection_threshold=detection_threshold,
                recognition_threshold=recognition_threshold,
                quality_thresholds=quality_thresholds,
                temporal_window=temporal_window,
            )

    def apply_global_thresholds(
        self,
        detection_threshold: Optional[float] = None,
        recognition_threshold: Optional[float] = None,
        quality_thresholds: Optional[Dict[str, Any]] = None,
        temporal_window: Optional[float] = None,
    ) -> None:
        """Hot-update AI thresholds across all active camera workers."""
        with self._lock:
            workers = list(self._workers.values())
        for worker in workers:
            worker.apply_config(
                detection_threshold=detection_threshold,
                recognition_threshold=recognition_threshold,
                quality_thresholds=quality_thresholds,
                temporal_window=temporal_window,
            )

    def has_worker(self, camera_id: str) -> bool:
        with self._lock:
            return camera_id in self._workers

    def push_external_frame(
        self,
        camera_id: str,
        frame: np.ndarray,
        camera_name: str = "",
        zone: str = "",
    ) -> bool:
        """Route a raw frame from an external node into the full RtspCameraWorker AI+HUD pipeline."""
        with self._lock:
            worker = self._workers.get(camera_id)
            if worker is None:
                # Respect explicit OFF state when a DB session factory is present
                if self.db_session_factory is not None:
                    db = self.db_session_factory()
                    try:
                        from models import Camera, CameraStatus
                        cam = db.query(Camera).filter(Camera.id == camera_id).first()
                        if cam is not None:
                            if cam.status == CameraStatus.offline:
                                return False
                            camera_name = camera_name or cam.name or camera_id
                            zone = zone or cam.zone or ""
                    except Exception:
                        pass
                    finally:
                        db.close()

                worker = RtspCameraWorker(
                    camera_id=camera_id,
                    rtsp_url="external:push",
                    camera_name=camera_name or camera_id,
                    zone=zone,
                    detector=self.detector,
                    recognizer=self.recognizer,
                    det_logger=self.det_logger,
                    db_session_factory=self.db_session_factory,
                    external_push=True,
                )
                self._load_worker_config_from_db(worker)
                self._workers[camera_id] = worker
                worker.start()

        worker.push_frame(frame)
        return True

    def unregister_camera(self, camera_id: str) -> None:
        with self._lock:
            worker = self._workers.pop(camera_id, None)
            if worker:
                worker.stop()
            try:
                from state import _frame_store
                _frame_store.pop(camera_id, None)
            except Exception:
                pass

    def start_all_from_db(self, db_session_factory) -> None:
        """Query all online cameras with valid RTSP or webcam sources and start live AI workers."""
        db = db_session_factory()
        try:
            from models import Camera, CameraStatus
            cameras = db.query(Camera).filter(
                Camera.status == CameraStatus.online
            ).all()
            for cam in cameras:
                url = (cam.rtsp_url or "").strip()
                if parse_capture_source(url, cam.id) is not None:
                    self.register_camera(
                        camera_id=cam.id,
                        rtsp_url=url or ("webcam:0" if cam.id == "webcam" else ""),
                        camera_name=cam.name or cam.id,
                        zone=cam.zone or "",
                    )
        except Exception as exc:
            logger.error(f"Failed to auto-start RTSP stream workers from DB: {exc}")
        finally:
            db.close()

    def stop_all(self) -> None:
        with self._lock:
            for worker in self._workers.values():
                worker.stop()
            self._workers.clear()


# Global singleton
rtsp_stream_manager = RtspStreamManager()
