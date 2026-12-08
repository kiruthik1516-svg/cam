"""
Sentinel Vision OS - Module C: Asset Flow & Inventory Dwell Intelligence Engine.
Implements:
  1. Spatial Anchor Persistence: Anchors stationary pallets, chemical drums, and totes
     inside storage bays using minute-scale IoU matching.
  2. Human Occlusion Freeze Safeguard: Freezes asset state and Kalman tracking when a worker's
     bounding box overlaps the asset, preventing ByteTrack track-drops and duplicate counts.
  3. Bay Dwell Time Telemetry & Alarms: Tracks dwell durations and triggers alarms when assets
     exceed maximum allowed corridor dwell times (e.g. >300s in transit lanes).
  4. Transit Flow Counting: Directional line crossing counters for vehicles, forklifts, and pallets.
"""

import time
import json
import logging
import threading
from typing import Dict, List, Tuple, Optional, Any, Sequence, Set
from datetime import datetime

logger = logging.getLogger(__name__)

DEFAULT_LIVE_ASSET_CLASSES: Tuple[str, ...] = (
    "backpack",
    "suitcase",
    "handbag",
    "laptop",
    "bottle",
    "chair",
    "car",
    "truck",
    "motorcycle",
    "bus",
    "chemical_drum",
    "pallet",
    "forklift",
    "box",
)

BAY_ZONE_TYPES: Set[str] = {
    "EQUIPMENT",
    "INVENTORY_BAY",
    "INVENTORY_SHELF",
    "LOADING_DOCK",
    "TRANSIT_LANE",
}


def compute_bbox_iou(box1: Tuple[float, float, float, float], box2: Tuple[float, float, float, float]) -> float:
    """Computes Intersection over Union (IoU) between two bounding boxes [x1, y1, x2, y2]."""
    x1 = max(box1[0], box2[0])
    y1 = max(box1[1], box2[1])
    x2 = min(box1[2], box2[2])
    y2 = min(box1[3], box2[3])

    inter_w = max(0.0, x2 - x1)
    inter_h = max(0.0, y2 - y1)
    inter_area = inter_w * inter_h

    area1 = max(0.0, (box1[2] - box1[0]) * (box1[3] - box1[1]))
    area2 = max(0.0, (box2[2] - box2[0]) * (box2[3] - box2[1]))
    union_area = area1 + area2 - inter_area

    if union_area <= 1e-8:
        return 0.0
    return inter_area / union_area


def point_in_polygon_uv(point: Tuple[float, float], polygon: List[Tuple[float, float]]) -> bool:
    """Ray-casting algorithm to test whether a normalized point (x, y) lies inside a polygon."""
    x, y = point
    inside = False
    n = len(polygon)
    if n < 3:
        return False

    p1x, p1y = polygon[0]
    for i in range(1, n + 1):
        p2x, p2y = polygon[i % n]
        if y > min(p1y, p2y):
            if y <= max(p1y, p2y):
                if x <= max(p1x, p2x):
                    if p1y != p2y:
                        xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                    if p1x == p2x or x <= xinters:
                        inside = not inside
        p1x, p1y = p2x, p2y
    return inside


class AssetAnchor:
    """Represents a tracked physical asset locked into a spatial bay."""
    def __init__(
        self,
        asset_id: str,
        asset_class: str,
        bbox_norm: Tuple[float, float, float, float],
        zone_id: str,
        start_time: float
    ):
        self.asset_id = asset_id
        self.asset_class = asset_class
        self.bbox_norm = bbox_norm
        self.zone_id = zone_id
        self.first_seen_time = start_time
        self.last_seen_time = start_time
        self.dwell_seconds = 0.0
        self.is_occluded_by_human = False
        self.is_dwell_alert_triggered = False
        self.consecutive_missed_frames = 0


class BayZoneConfig:
    """Configuration for an inventory bay or transit corridor zone."""
    def __init__(
        self,
        zone_id: str,
        name: str,
        zone_type: str,  # INVENTORY_BAY | LOADING_DOCK | TRANSIT_LANE
        polygon_uv: List[Tuple[float, float]],
        max_capacity: Optional[int] = None,
        max_dwell_seconds: Optional[float] = 300.0,
        target_classes: Optional[List[str]] = None
    ):
        self.zone_id = zone_id
        self.name = name
        self.zone_type = zone_type
        self.polygon_uv = polygon_uv
        self.max_capacity = max_capacity
        self.max_dwell_seconds = max_dwell_seconds
        self.target_classes = set(target_classes or DEFAULT_LIVE_ASSET_CLASSES)


class AssetFlowIntelligenceEngine:
    """
    Asset Flow & Inventory Intelligence Runtime.
    Manages spatial bay occupancy, human occlusion freeze safeguards,
    and corridor dwell alarms.
    """

    def __init__(
        self,
        camera_id: str = "lane",
        min_confirm_frames: int = 1,
        max_missing_seconds: Optional[float] = None,
    ):
        self.camera_id = camera_id
        self.min_confirm_frames = max(1, int(min_confirm_frames))
        self.max_missing_seconds = max_missing_seconds
        self.zones: Dict[str, BayZoneConfig] = {}
        self.anchors: Dict[str, AssetAnchor] = {}
        self._pending_candidates: Dict[str, Dict[str, Any]] = {}
        self.transit_counts: Dict[str, Dict[str, int]] = {}  # zone_id -> {in: N, out: N}
        self.next_asset_seq = 1

    def register_zone(self, config: BayZoneConfig):
        """Registers an inventory bay or transit corridor zone."""
        self.zones[config.zone_id] = config
        self.transit_counts.setdefault(config.zone_id, {"in": 0, "out": 0})
        logger.info(f"[AssetEngine] Registered zone '{config.name}' ({config.zone_id}) type={config.zone_type}")

    def reconfigure_zones(self, configs: Sequence[BayZoneConfig]) -> None:
        """Synchronize active zones from DB while preserving live anchors and counts for retained bays."""
        new_map = {cfg.zone_id: cfg for cfg in configs}
        removed = [zid for zid in self.zones if zid not in new_map]
        for zid in removed:
            self.zones.pop(zid, None)
            self.transit_counts.pop(zid, None)
        for aid in [a_id for a_id, anc in self.anchors.items() if anc.zone_id not in new_map]:
            self.anchors.pop(aid, None)
        for zid, cfg in new_map.items():
            self.zones[zid] = cfg
            self.transit_counts.setdefault(zid, {"in": 0, "out": 0})

    def target_classes_union(self) -> Set[str]:
        """All object classes watched across active zones on this camera."""
        out: Set[str] = set()
        for zone in self.zones.values():
            out.update(zone.target_classes)
        return out

    def _generate_asset_id(self, asset_class: str) -> str:
        aid = f"{asset_class.upper()}-{self.next_asset_seq:04d}"
        self.next_asset_seq += 1
        return aid

    def process_frame(
        self,
        asset_detections: List[Dict[str, Any]],  # List of {"class": str, "bbox": (x1, y1, x2, y2), "conf": float}
        human_detections: List[Tuple[float, float, float, float]],  # List of human bboxes (x1, y1, x2, y2)
        current_time: Optional[float] = None
    ) -> List[Dict[str, Any]]:
        """
        Processes frame detections against inventory bays and human occlusion.
        Returns a list of emitted events (e.g. entry, dwell alert, capacity warning).
        """
        now = current_time if current_time is not None else time.time()
        events = []

        # 1. Check Human Occlusion across existing anchors
        for anchor in self.anchors.values():
            anchor.is_occluded_by_human = False
            for h_box in human_detections:
                iou = compute_bbox_iou(anchor.bbox_norm, h_box)
                # If human overlaps stationary asset by > 12%, freeze asset state
                if iou >= 0.12:
                    anchor.is_occluded_by_human = True
                    anchor.last_seen_time = now  # Keep alive while occluded!
                    anchor.consecutive_missed_frames = 0
                    break

        # 2. Match Detected Assets to Existing Anchors via Spatial IoU
        unmatched_detections = list(asset_detections)
        matched_anchor_ids = set()

        for det in asset_detections:
            det_box = det["bbox"]
            det_class = det["class"]

            best_anchor_id = None
            best_iou = 0.40  # Minimum spatial lock threshold

            for aid, anchor in self.anchors.items():
                if aid in matched_anchor_ids:
                    continue
                if anchor.asset_class == det_class:
                    iou = compute_bbox_iou(det_box, anchor.bbox_norm)
                    if iou > best_iou:
                        best_iou = iou
                        best_anchor_id = aid

            if best_anchor_id:
                # Update existing anchor
                anchor = self.anchors[best_anchor_id]
                anchor.bbox_norm = det_box
                anchor.last_seen_time = now
                anchor.consecutive_missed_frames = 0
                matched_anchor_ids.add(best_anchor_id)
                if det in unmatched_detections:
                    unmatched_detections.remove(det)

        # Expire stale unconfirmed candidates older than 3.0s
        for ck in [k for k, c in self._pending_candidates.items() if (now - float(c["last_seen"])) > 3.0]:
            self._pending_candidates.pop(ck, None)

        # 3. Create New Anchors (after optional multi-frame confirmation gate)
        for det in unmatched_detections:
            det_box = det["bbox"]
            det_class = det["class"]

            # Compute bottom-center ground contact point & box center
            cx = (det_box[0] + det_box[2]) / 2.0
            cy = det_box[3]  # bottom
            center_pt = (cx, (det_box[1] + det_box[3]) / 2.0)

            # Check if asset resides inside any registered zone (box center or bottom-center floor contact)
            for zid, zone in self.zones.items():
                if det_class not in zone.target_classes:
                    continue
                if not (point_in_polygon_uv(center_pt, zone.polygon_uv) or point_in_polygon_uv((cx, cy), zone.polygon_uv)):
                    continue

                if self.min_confirm_frames > 1 and float(det.get("conf", 0.0)) < 0.65:
                    cand_key = None
                    best_c_iou = 0.35
                    for k, cand in self._pending_candidates.items():
                        if cand["zone_id"] == zid and cand["asset_class"] == det_class:
                            c_iou = compute_bbox_iou(det_box, cand["bbox"])
                            if c_iou > best_c_iou:
                                best_c_iou = c_iou
                                cand_key = k
                    if cand_key is None:
                        new_ck = f"{zid}:{det_class}:{len(self._pending_candidates)}:{now:.3f}"
                        self._pending_candidates[new_ck] = {
                            "zone_id": zid,
                            "asset_class": det_class,
                            "bbox": det_box,
                            "hits": 1,
                            "first_seen": now,
                            "last_seen": now,
                        }
                        break
                    cand = self._pending_candidates[cand_key]
                    cand["hits"] += 1
                    cand["bbox"] = det_box
                    cand["last_seen"] = now
                    if cand["hits"] < self.min_confirm_frames:
                        break
                    start_t = float(cand["first_seen"])
                    self._pending_candidates.pop(cand_key, None)
                else:
                    start_t = now

                new_id = self._generate_asset_id(det_class)
                new_anchor = AssetAnchor(
                    asset_id=new_id,
                    asset_class=det_class,
                    bbox_norm=det_box,
                    zone_id=zid,
                    start_time=start_t,
                )
                self.anchors[new_id] = new_anchor
                self.transit_counts[zid]["in"] += 1

                events.append({
                    "type": "ASSET_ENTER_ZONE",
                    "asset_id": new_id,
                    "asset_class": det_class,
                    "zone_id": zid,
                    "zone_name": zone.name,
                    "timestamp": datetime.now().isoformat(),
                    "timestamp_epoch": now,
                    "bbox": det_box,
                })
                logger.info(f"[AssetEngine] New asset {new_id} ({det_class}) entered '{zone.name}'")
                break

        # 4. Update Dwell Durations & Evaluate Alerts
        for aid, anchor in list(self.anchors.items()):
            # If not occluded by a human, check time-based exit hysteresis or missed frames
            if aid not in matched_anchor_ids:
                if not anchor.is_occluded_by_human:
                    anchor.consecutive_missed_frames += 1
                    expired = (
                        (now - anchor.last_seen_time) >= self.max_missing_seconds
                        if self.max_missing_seconds is not None
                        else anchor.consecutive_missed_frames > 15
                    )
                    if expired:
                        zid = anchor.zone_id
                        zname = self.zones[zid].name if zid in self.zones else zid
                        self.transit_counts[zid]["out"] += 1
                        events.append({
                            "type": "ASSET_EXIT_ZONE",
                            "asset_id": aid,
                            "asset_class": anchor.asset_class,
                            "zone_id": zid,
                            "zone_name": zname,
                            "total_dwell_seconds": round(anchor.dwell_seconds, 1),
                            "timestamp": datetime.now().isoformat()
                        })
                        del self.anchors[aid]
                        continue
                else:
                    # Occluded by human: preserve anchor completely!
                    pass

            # Increment dwell time
            anchor.dwell_seconds = now - anchor.first_seen_time
            zone = self.zones.get(anchor.zone_id)

            # Check maximum dwell violation alarm (e.g. > 300s in loading bay)
            if zone and zone.max_dwell_seconds:
                if anchor.dwell_seconds >= zone.max_dwell_seconds and not anchor.is_dwell_alert_triggered:
                    anchor.is_dwell_alert_triggered = True
                    events.append({
                        "type": "ASSET_DWELL_VIOLATION",
                        "severity": "ELEVATED",
                        "asset_id": aid,
                        "asset_class": anchor.asset_class,
                        "zone_id": zone.zone_id,
                        "zone_name": zone.name,
                        "dwell_seconds": round(anchor.dwell_seconds, 1),
                        "max_allowed_seconds": zone.max_dwell_seconds,
                        "timestamp": datetime.now().isoformat()
                    })
                    logger.warning(
                        f"[DWELL ALARM] Asset {aid} ({anchor.asset_class}) has dwelled in '{zone.name}' "
                        f"for {anchor.dwell_seconds:.1f}s (limit: {zone.max_dwell_seconds:.1f}s)"
                    )

        # 5. Check Zone Capacity Thresholds
        for zid, zone in self.zones.items():
            if zone.max_capacity:
                current_count = sum(1 for a in self.anchors.values() if a.zone_id == zid)
                if current_count > zone.max_capacity:
                    events.append({
                        "type": "BAY_CAPACITY_EXCEEDED",
                        "severity": "HIGH",
                        "zone_id": zid,
                        "zone_name": zone.name,
                        "current_occupancy": current_count,
                        "max_capacity": zone.max_capacity,
                        "timestamp": datetime.now().isoformat()
                    })

        return events

    def get_bay_occupancy_summary(self) -> Dict[str, Any]:
        """Returns live summary of inventory bay occupancy and asset counts."""
        summary = {}
        for zid, zone in self.zones.items():
            bay_anchors = [a for a in self.anchors.values() if a.zone_id == zid]
            class_breakdown = {}
            for a in bay_anchors:
                class_breakdown[a.asset_class] = class_breakdown.get(a.asset_class, 0) + 1

            summary[zid] = {
                "camera_id": self.camera_id,
                "zone_id": zid,
                "name": zone.name,
                "zone_type": zone.zone_type,
                "current_count": len(bay_anchors),
                "max_capacity": zone.max_capacity,
                "max_dwell_seconds": zone.max_dwell_seconds,
                "target_classes": sorted(zone.target_classes),
                "occupancy_pct": round((len(bay_anchors) / zone.max_capacity * 100.0), 1) if zone.max_capacity else None,
                "class_breakdown": class_breakdown,
                "dwell_alarms_count": sum(1 for a in bay_anchors if a.is_dwell_alert_triggered),
                "transit_flow": self.transit_counts.get(zid, {"in": 0, "out": 0}),
                "active_assets": [
                    {
                        "asset_id": a.asset_id,
                        "asset_class": a.asset_class,
                        "dwell_seconds": round(a.dwell_seconds, 1),
                        "is_occluded": a.is_occluded_by_human,
                        "is_alarm": a.is_dwell_alert_triggered,
                        "bbox_norm": list(a.bbox_norm),
                    }
                    for a in bay_anchors
                ]
            }
        return summary


def _zone_row_to_bay_config(row: Any) -> Optional[BayZoneConfig]:
    """Convert an active CameraAssetZone ORM row into a BayZoneConfig, or None if not a bay zone."""
    ztype = str(getattr(row, "zone_type", "EQUIPMENT") or "EQUIPMENT").upper()
    if ztype not in BAY_ZONE_TYPES:
        return None
    try:
        raw_poly = row.normalized_polygon
        poly_list = json.loads(raw_poly) if isinstance(raw_poly, str) else raw_poly
        polygon = [(float(p[0]), float(p[1])) for p in poly_list]
    except (TypeError, ValueError, IndexError):
        return None
    if len(polygon) < 3:
        return None

    params: Dict[str, Any] = {}
    if getattr(row, "policy_params", None):
        try:
            loaded = json.loads(row.policy_params) if isinstance(row.policy_params, str) else row.policy_params
            if isinstance(loaded, dict):
                params = loaded
        except Exception:
            params = {}

    raw_cap = params.get("max_capacity")
    raw_dwell = params.get("max_dwell_seconds")
    raw_classes = params.get("target_classes")
    target_classes = (
        [str(c).strip() for c in raw_classes if str(c).strip()]
        if isinstance(raw_classes, list) and raw_classes
        else list(DEFAULT_LIVE_ASSET_CLASSES)
    )
    return BayZoneConfig(
        zone_id=row.zone_id,
        name=row.name,
        zone_type=ztype,
        polygon_uv=polygon,
        max_capacity=int(raw_cap) if raw_cap is not None else 20,
        max_dwell_seconds=float(raw_dwell) if raw_dwell is not None else 300.0,
        target_classes=target_classes,
    )


class AssetFlowManager:
    """Thread-safe per-camera manager syncing Visual ROI Studio zones into live bay tracking."""

    def __init__(self, cache_ttl: float = 15.0) -> None:
        self._lock = threading.RLock()
        self._engines: Dict[str, AssetFlowIntelligenceEngine] = {}
        self._last_sync: Dict[str, float] = {}
        self._global_sync_at: float = 0.0
        self._cache_ttl = cache_ttl

    def _get_or_create_engine(self, camera_id: str) -> AssetFlowIntelligenceEngine:
        eng = self._engines.get(camera_id)
        if eng is None:
            # Require 2 confirming hits to ignore 1-frame object flickers, and keep 5s exit hysteresis
            eng = AssetFlowIntelligenceEngine(
                camera_id=camera_id,
                min_confirm_frames=2,
                max_missing_seconds=5.0,
            )
            self._engines[camera_id] = eng
        return eng

    def invalidate(self, camera_id: Optional[str] = None) -> None:
        with self._lock:
            if camera_id is None:
                self._last_sync.clear()
                self._global_sync_at = 0.0
            else:
                self._last_sync.pop(camera_id, None)
                self._global_sync_at = 0.0

    def sync_from_db(
        self,
        session_factory: Any,
        zone_model: Any,
        camera_id: Optional[str] = None,
        force: bool = False,
    ) -> None:
        """Load active ROI zones from DB into per-camera AssetFlowIntelligenceEngines."""
        if session_factory is None:
            return
        now = time.time()
        with self._lock:
            if not force:
                if camera_id is not None and (now - self._last_sync.get(camera_id, 0.0)) < self._cache_ttl:
                    return
                if camera_id is None and (now - self._global_sync_at) < self._cache_ttl:
                    return

        db = session_factory()
        try:
            q = db.query(zone_model).filter(zone_model.is_active == True)  # noqa: E712
            if camera_id is not None:
                q = q.filter(zone_model.camera_id == camera_id)
            rows = q.all()
        except Exception as exc:
            logger.debug("AssetFlowManager DB sync error: %s", exc)
            return
        finally:
            db.close()

        grouped: Dict[str, List[BayZoneConfig]] = {}
        for row in rows:
            cfg = _zone_row_to_bay_config(row)
            if cfg is not None:
                grouped.setdefault(row.camera_id, []).append(cfg)

        with self._lock:
            if camera_id is not None:
                configs = grouped.get(camera_id, [])
                if configs or camera_id in self._engines:
                    self._get_or_create_engine(camera_id).reconfigure_zones(configs)
                self._last_sync[camera_id] = now
            else:
                seen_cams = set(grouped.keys()) | set(self._engines.keys())
                for cid in seen_cams:
                    configs = grouped.get(cid, [])
                    if configs or cid in self._engines:
                        self._get_or_create_engine(cid).reconfigure_zones(configs)
                    self._last_sync[cid] = now
                self._global_sync_at = now

    def target_classes_for_camera(self, camera_id: str) -> Set[str]:
        with self._lock:
            eng = self._engines.get(camera_id)
            return eng.target_classes_union() if eng is not None else set()

    def process_camera_frame(
        self,
        camera_id: str,
        asset_detections: List[Dict[str, Any]],
        human_detections: List[Tuple[float, float, float, float]],
        now: Optional[float] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Run one camera's detections through its bay engine and return (events, active_anchors)."""
        with self._lock:
            eng = self._engines.get(camera_id)
            if eng is None or not eng.zones:
                return [], []
            events = eng.process_frame(asset_detections, human_detections, current_time=now)
            for ev in events:
                ev.setdefault("camera_id", camera_id)
            anchors = [
                {
                    "asset_id": a.asset_id,
                    "asset_class": a.asset_class,
                    "zone_id": a.zone_id,
                    "bbox_norm": list(a.bbox_norm),
                    "dwell_seconds": round(a.dwell_seconds, 1),
                    "is_occluded": a.is_occluded_by_human,
                    "is_alarm": a.is_dwell_alert_triggered,
                }
                for a in eng.anchors.values()
            ]
            return events, anchors

    def get_bay_occupancy_summary(self, camera_id: Optional[str] = None) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for cid, eng in self._engines.items():
                if camera_id and cid != camera_id:
                    continue
                if not eng.zones:
                    continue
                out.extend(eng.get_bay_occupancy_summary().values())
            return out

    def get_active_dwell_alarms(self, camera_id: Optional[str] = None) -> List[Dict[str, Any]]:
        alarms: List[Dict[str, Any]] = []
        for bay in self.get_bay_occupancy_summary(camera_id=camera_id):
            for asset in bay["active_assets"]:
                if asset["is_alarm"]:
                    alarms.append({
                        "camera_id": bay.get("camera_id"),
                        "zone_id": bay["zone_id"],
                        "zone_name": bay["name"],
                        "asset_id": asset["asset_id"],
                        "asset_class": asset["asset_class"],
                        "dwell_seconds": asset["dwell_seconds"],
                        "is_occluded_by_human": asset["is_occluded"],
                        "timestamp": datetime.now().isoformat(),
                    })
        return alarms


_asset_flow_manager = AssetFlowManager()


def get_asset_flow_manager() -> AssetFlowManager:
    return _asset_flow_manager
