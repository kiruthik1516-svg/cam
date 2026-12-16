"""
Sentinel Vision OS - Module D: Environmental, Pest & Foreign Activity Shield Engine.
Implements:
  1. Native High-Res Zone Cropper: Solves the "3-Pixel Rat" collapse by cropping
     native-resolution patches directly from unscaled 3K frames (2880x1620) inside
     designated trench/sanitary polygons.
  2. Temporal Confirmation Gate: Enforces multi-frame persistence (>= 2 detections in 3s)
     to eliminate fleeting dust, moth, or IR reflection false alarms.
  3. After-Hours Perimeter Schedule: Flags unauthorized foreign activity during
     restricted hours (e.g. 20:00 - 06:00).
  4. Native Evidence Archiving: Saves zoomed forensic crops with SHA-256 cryptographic hashes.
"""

import json
import os
import time
import hashlib
import logging
import threading
from typing import Dict, List, Tuple, Optional, Any, Callable
from datetime import datetime, time as dt_time
from pathlib import Path
import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
HAZARD_DIR = REPO_ROOT / "incident_evidence_v2" / "hazards"
HAZARD_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger(__name__)


def compute_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _point_in_polygon_uv(pt: Tuple[float, float], polygon: List[Tuple[float, float]]) -> bool:
    x, y = pt
    inside = False
    n = len(polygon)
    if n < 3:
        return False
    p1x, p1y = polygon[0]
    for i in range(1, n + 1):
        p2x, p2y = polygon[i % n]
        if y > min(p1y, p2y) and y <= max(p1y, p2y) and x <= max(p1x, p2x):
            xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x if p1y != p2y else p1x
            if p1x == p2x or x <= xinters:
                inside = not inside
        p1x, p1y = p2x, p2y
    return inside


COCO_HAZARD_SPECIES_MAP = {
    "bird": "bird",
    "cat": "stray_animal",
    "dog": "stray_animal",
}


class NativeZoneCropper:
    """
    Extracts native-resolution bounding box patches from unscaled CCTV frames.
    Preserves small targets (16x16 - 48x48 px) that would otherwise collapse to 3x3 px.
    """

    @staticmethod
    def crop_native_polygon_patch(
        native_frame: np.ndarray,
        polygon_uv: List[Tuple[float, float]],
        margin_pct: float = 0.05
    ) -> Tuple[np.ndarray, Tuple[int, int, int, int]]:
        """
        Crops unscaled sub-region corresponding to polygon bounds with safety margin.
        Returns: (cropped_patch, (xmin, ymin, xmax, ymax)) in native pixel coordinates.
        """
        h_native, w_native = native_frame.shape[:2]

        xs = [p[0] for p in polygon_uv]
        ys = [p[1] for p in polygon_uv]

        min_x = min(xs)
        max_x = max(xs)
        min_y = min(ys)
        max_y = max(ys)

        margin_w = (max_x - min_x) * margin_pct
        margin_h = (max_y - min_y) * margin_pct

        px_x1 = max(0, int(round((min_x - margin_w) * w_native)))
        px_y1 = max(0, int(round((min_y - margin_h) * h_native)))
        px_x2 = min(w_native, int(round((max_x + margin_w) * w_native)))
        px_y2 = min(h_native, int(round((max_y + margin_h) * h_native)))

        patch = native_frame[px_y1:px_y2, px_x1:px_x2].copy()
        return patch, (px_x1, px_y1, px_x2, px_y2)


class HazardZoneConfig:
    """Configuration for a pest shield or high-security perimeter zone."""
    def __init__(
        self,
        zone_id: str,
        name: str,
        zone_type: str,  # PEST_SHIELD | CABLE_TRENCH | PERIMETER_INTRUSION | SANITARY_ROOM
        polygon_uv: List[Tuple[float, float]],
        target_species: Optional[List[str]] = None,
        severity: str = "CRITICAL",
        use_native_crop: bool = True,
        schedule_active_hours: Optional[Tuple[str, str]] = None  # ("20:00", "06:00")
    ):
        self.zone_id = zone_id
        self.name = name
        self.zone_type = zone_type
        self.polygon_uv = polygon_uv
        self.target_species = set(target_species or ["rodent", "snake", "stray_animal", "bird"])
        self.severity = severity
        self.use_native_crop = use_native_crop
        self.schedule_active_hours = schedule_active_hours


class TemporalConfirmationGate:
    """
    Suppresses transient sensor noise (insects on lens, dust in IR illumination)
    by requiring consecutive detections within a temporal window.
    """
    def __init__(self, min_consecutive: int = 2, max_window_sec: float = 3.0):
        self.min_consecutive = min_consecutive
        self.max_window_sec = max_window_sec
        self.history: Dict[str, List[float]] = {}  # key -> list of detection timestamps

    def record_sighting(self, key: str, timestamp: float) -> bool:
        """
        Records detection. Returns True if temporal confirmation criteria is met.
        """
        timestamps = self.history.setdefault(key, [])
        # Prune older than window
        timestamps = [t for t in timestamps if (timestamp - t) <= self.max_window_sec]
        timestamps.append(timestamp)
        self.history[key] = timestamps

        return len(timestamps) >= self.min_consecutive

    def reset(self, key: str):
        if key in self.history:
            del self.history[key]


class PestHazardIntelligenceEngine:
    """
    Module D Runtime: Manages native trench croppers, temporal confirmation gates,
    and forensic evidence archiving for pests and perimeter security.
    """

    def __init__(self, camera_id: str = "lab"):
        self.camera_id = camera_id
        self.zones: Dict[str, HazardZoneConfig] = {}
        self.confirmation_gate = TemporalConfirmationGate(min_consecutive=2, max_window_sec=3.0)
        self.active_incidents: List[Dict[str, Any]] = []

    def register_zone(self, config: HazardZoneConfig):
        self.zones[config.zone_id] = config
        logger.info(f"[PestEngine] Registered hazard zone '{config.name}' ({config.zone_id})")

    def is_schedule_active(self, zone: HazardZoneConfig, check_dt: datetime) -> bool:
        """Checks if current time falls within active surveillance hours."""
        if not zone.schedule_active_hours:
            return True  # 24/7 active

        start_str, end_str = zone.schedule_active_hours
        sh, sm = map(int, start_str.split(':'))
        eh, em = map(int, end_str.split(':'))

        t_now = check_dt.time()
        t_start = dt_time(sh, sm)
        t_end = dt_time(eh, em)

        if t_start <= t_end:
            return t_start <= t_now <= t_end
        else:
            # Over midnight (e.g. 20:00 to 06:00)
            return t_now >= t_start or t_now <= t_end

    def process_native_frame(
        self,
        native_frame: np.ndarray,  # Pristine 3K/2K frame (e.g. 2880x1620)
        simulated_detections: Optional[List[Dict[str, Any]]] = None,
        current_time: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """
        Executes native ROI crop inference across registered hazard zones.
        """
        now_ts = current_time or time.time()
        now_dt = datetime.now()
        confirmed_alarms = []

        for zid, zone in self.zones.items():
            if not self.is_schedule_active(zone, now_dt):
                continue

            # 1. Extract pristine native crop patch
            patch, (px_x1, px_y1, px_x2, px_y2) = NativeZoneCropper.crop_native_polygon_patch(
                native_frame, zone.polygon_uv
            )

            # 2. Sidecar detection (simulated or inference on patch)
            # In production, a lightweight YOLO-nano sidecar runs on `patch`
            detections = simulated_detections or []

            for det in detections:
                species = det.get("species", "rodent")
                conf = det.get("conf", 0.85)
                bbox_norm = det.get("bbox_norm")
                if bbox_norm is not None:
                    cx = (float(bbox_norm[0]) + float(bbox_norm[2])) * 0.5
                    cy = (float(bbox_norm[1]) + float(bbox_norm[3])) * 0.5
                    if not _point_in_polygon_uv((cx, cy), zone.polygon_uv):
                        continue

                if species in zone.target_species:
                    # Form key: zone_id:species
                    key = f"{zid}:{species}"
                    is_confirmed = self.confirmation_gate.record_sighting(key, now_ts)

                    if is_confirmed:
                        # 3. Save forensic native evidence crop with annotation
                        evidence_fname = f"HAZARD_{zone.zone_id}_{species}_{int(now_ts)}.jpg"
                        evidence_path = HAZARD_DIR / evidence_fname

                        annotated_patch = patch.copy()
                        h_p, w_p = annotated_patch.shape[:2]
                        # Draw high-visibility warning box on native crop
                        cv2.rectangle(annotated_patch, (10, 10), (w_p - 10, h_p - 10), (0, 0, 255), 2)
                        cv2.putText(
                            annotated_patch,
                            f"CRITICAL: {species.upper()} ({conf*100:.0f}%)",
                            (16, 32),
                            cv2.FONT_HERSHEY_SIMPLEX,
                            0.7,
                            (0, 0, 255),
                            2,
                            cv2.LINE_AA
                        )
                        cv2.imwrite(str(evidence_path), annotated_patch, [cv2.IMWRITE_JPEG_QUALITY, 90])

                        file_bytes = evidence_path.read_bytes()
                        sha = compute_sha256(file_bytes)

                        alarm_record = {
                            "incident_id": f"HAZ-{int(now_ts)}-{species.upper()}",
                            "type": "ENVIRONMENTAL_HAZARD_ALARM",
                            "severity": zone.severity,
                            "species": species,
                            "confidence": conf,
                            "zone_id": zone.zone_id,
                            "zone_name": zone.name,
                            "zone_type": zone.zone_type,
                            "native_crop_file": evidence_fname,
                            "file_path": str(evidence_path),
                            "file_size_bytes": len(file_bytes),
                            "sha256_hash": sha,
                            "patch_dimensions": f"{w_p}x{h_p}",
                            "timestamp": now_dt.isoformat(),
                            "timestamp_epoch": now_ts
                        }
                        confirmed_alarms.append(alarm_record)
                        self.active_incidents.append(alarm_record)
                        logger.warning(
                            f"[HAZARD CONFIRMED] {species.upper()} detected in '{zone.name}' "
                            f"(patch: {w_p}x{h_p}, conf={conf*100:.1f}%)"
                        )
                        self.confirmation_gate.reset(key)

        return confirmed_alarms

    def get_hazard_summary(self) -> Dict[str, Any]:
        """Returns summary of active hazard shield zones and recent incidents."""
        return {
            "camera_id": self.camera_id,
            "monitored_zones": [
                {
                    "zone_id": z.zone_id,
                    "name": z.name,
                    "zone_type": z.zone_type,
                    "severity": z.severity,
                    "target_species": list(z.target_species),
                    "schedule": z.schedule_active_hours or "24/7 Continuous"
                }
                for z in self.zones.values()
            ],
            "recent_incidents": self.active_incidents[-20:]  # last 20
        }


def register_default_industrial_hazard_zones(engine: PestHazardIntelligenceEngine) -> None:
    """Seed the 3 default plant hazard zones on the primary lab camera when not yet registered.

    Set ``HAZARD_SEED_DEFAULTS=0`` to skip the seed: only zones drawn in the database
    (zone_type HAZARD_PERIMETER) then exist, and cameras without any skip hazard inference.
    """
    if os.environ.get("HAZARD_SEED_DEFAULTS", "1").strip().lower() in ("0", "false", "no", "off"):
        return
    defaults = [
        HazardZoneConfig(
            zone_id="TRENCH_EAST",
            name="East Cable Trench Conduit",
            zone_type="CABLE_TRENCH",
            polygon_uv=[(0.05, 0.70), (0.45, 0.70), (0.45, 0.95), (0.05, 0.95)],
            target_species=["rodent", "snake"],
            severity="CRITICAL",
            use_native_crop=True,
            schedule_active_hours=("20:00", "06:00"),
        ),
        HazardZoneConfig(
            zone_id="CLEAN_ROOM_BAY",
            name="Sterile Packaging Clean Room",
            zone_type="SANITARY_ROOM",
            polygon_uv=[(0.50, 0.20), (0.90, 0.20), (0.90, 0.65), (0.50, 0.65)],
            target_species=["rodent", "bird", "stray_animal"],
            severity="CRITICAL",
            use_native_crop=True,
            schedule_active_hours=None,
        ),
        HazardZoneConfig(
            zone_id="PERIMETER_WALL_NORTH",
            name="North Perimeter Wall & Fence",
            zone_type="PERIMETER_INTRUSION",
            polygon_uv=[(0.10, 0.05), (0.95, 0.05), (0.95, 0.30), (0.10, 0.30)],
            target_species=["stray_animal", "rodent"],
            severity="HIGH",
            use_native_crop=True,
            schedule_active_hours=("19:00", "07:00"),
        ),
    ]
    for z in defaults:
        if z.zone_id not in engine.zones:
            engine.register_zone(z)


class HazardEngineManager:
    """Thread-safe multi-camera coordinator for PestHazardIntelligenceEngine synced with DB ROI zones."""

    def __init__(self, ttl_seconds: float = 30.0):
        self._ttl = ttl_seconds
        self._lock = threading.Lock()
        self._engines: Dict[str, PestHazardIntelligenceEngine] = {}
        self._last_sync: Dict[str, float] = {}
        self._db_zone_ids: Dict[str, set] = {}

    def get_engine(self, camera_id: str = "lab") -> PestHazardIntelligenceEngine:
        with self._lock:
            eng = self._engines.get(camera_id)
            if eng is None:
                eng = PestHazardIntelligenceEngine(camera_id=camera_id)
                if camera_id == "lab":
                    register_default_industrial_hazard_zones(eng)
                self._engines[camera_id] = eng
            return eng

    def invalidate(self, camera_id: Optional[str] = None) -> None:
        with self._lock:
            if camera_id is None:
                self._last_sync.clear()
            else:
                self._last_sync.pop(camera_id, None)
                self._last_sync.pop("__all__", None)

    def sync_from_db(self, session_factory: Callable[[], Any], zone_model: Any, camera_id: Optional[str] = None) -> None:
        now = time.time()
        key = camera_id or "__all__"
        with self._lock:
            if (now - self._last_sync.get(key, 0.0)) < self._ttl:
                return

        db = session_factory()
        try:
            q = db.query(zone_model).filter(
                zone_model.is_active == True,  # noqa: E712
                zone_model.zone_type == "HAZARD_PERIMETER",
            )
            if camera_id:
                q = q.filter(zone_model.camera_id == camera_id)
            rows = q.all()
        except Exception as exc:
            logger.debug("HazardEngineManager DB sync error: %s", exc)
            return
        finally:
            db.close()

        by_cam: Dict[str, List[Any]] = {}
        for r in rows:
            by_cam.setdefault(r.camera_id, []).append(r)
        cams_to_update = [camera_id] if camera_id else sorted(set(by_cam.keys()) | set(self._engines.keys()) | {"lab"})

        with self._lock:
            for cam in cams_to_update:
                eng = self._engines.get(cam)
                if eng is None:
                    eng = PestHazardIntelligenceEngine(camera_id=cam)
                    if cam == "lab":
                        register_default_industrial_hazard_zones(eng)
                    self._engines[cam] = eng
                for old_zid in self._db_zone_ids.get(cam, set()):
                    eng.zones.pop(old_zid, None)
                new_ids = set()
                for r in by_cam.get(cam, []):
                    try:
                        poly = json.loads(r.normalized_polygon) if isinstance(r.normalized_polygon, str) else r.normalized_polygon
                        poly_uv = [(float(p[0]), float(p[1])) for p in (poly or [])]
                        if len(poly_uv) < 3:
                            continue
                        params = json.loads(r.policy_params) if isinstance(r.policy_params, str) and r.policy_params else (r.policy_params or {})
                        if not isinstance(params, dict):
                            params = {}
                        species = params.get("target_classes") or ["rodent", "snake", "stray_animal", "bird", "fire", "smoke"]
                        sched = params.get("schedule_active_hours")
                        sched_tuple = (str(sched[0]), str(sched[1])) if isinstance(sched, (list, tuple)) and len(sched) == 2 else None
                        eng.zones[r.zone_id] = HazardZoneConfig(
                            zone_id=r.zone_id,
                            name=r.name,
                            zone_type=r.zone_type,
                            polygon_uv=poly_uv,
                            target_species=[str(s).lower() for s in species],
                            severity=str(getattr(r, "severity", "CRITICAL") or "CRITICAL").upper(),
                            use_native_crop=True,
                            schedule_active_hours=sched_tuple,
                        )
                        new_ids.add(r.zone_id)
                    except Exception:
                        continue
                self._db_zone_ids[cam] = new_ids
            self._last_sync[key] = now

    def process_live_detections(
        self,
        camera_id: str,
        frame: np.ndarray,
        detections: List[Dict[str, Any]],
        current_time: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        if not detections:
            return []
        eng = self.get_engine(camera_id)
        if not eng.zones:
            return []
        return eng.process_native_frame(frame, simulated_detections=detections, current_time=current_time)


_HAZARD_MANAGER: Optional[HazardEngineManager] = None
_HAZARD_MANAGER_LOCK = threading.Lock()


def get_hazard_engine_manager() -> HazardEngineManager:
    global _HAZARD_MANAGER
    with _HAZARD_MANAGER_LOCK:
        if _HAZARD_MANAGER is None:
            _HAZARD_MANAGER = HazardEngineManager()
        return _HAZARD_MANAGER
