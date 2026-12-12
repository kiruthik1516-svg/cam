"""
FastAPI router for Sentinel Vision OS Asset Flow & Inventory Dwell Intelligence.
Provides endpoints for live ROI-synced bay occupancy, dwell violation alarms, and telemetry persistence.
"""

import sys
import time
import uuid
from pathlib import Path
from typing import List, Optional, Dict, Any
from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

parent_root = str(Path(__file__).resolve().parent.parent.parent)
if parent_root not in sys.path:
    sys.path.insert(0, parent_root)

from database import SessionLocal, get_db
import models
from engine_v2.asset_flow_engine import BayZoneConfig, get_asset_flow_manager
from websocket import manager
from config import ist_now, to_ist_iso

router = APIRouter()


def persist_asset_events(camera_id: str, events: List[Dict[str, Any]], db: Session, frame: Any = None) -> None:
    """Persist asset enter/exit/dwell/capacity events to TelemetrySession, TelemetryAtom, Evidence, and Alert."""
    if not events:
        return
    now = ist_now()
    for ev in events:
        ev_type = str(ev.get("type") or "ASSET_EVENT")
        zone_id = str(ev.get("zone_id") or "")
        zone_name = str(ev.get("zone_name") or zone_id)
        asset_id = str(ev.get("asset_id") or f"BAY-{zone_id}")
        asset_class = str(ev.get("asset_class") or "asset")
        severity = str(ev.get("severity") or ("HIGH" if "CAPACITY" in ev_type else "ELEVATED" if "VIOLATION" in ev_type else "INFORMATIONAL"))
        dwell_sec = float(ev.get("dwell_seconds") or 0.0)

        session_id = f"ASSET-{zone_id}-{asset_id}-{uuid.uuid4().hex[:6]}"
        db.add(models.TelemetrySession(
            id=session_id,
            camera_id=camera_id,
            session_type="ASSET_INVENTORY_FLOW",
            day=1,
            start_time=now,
            end_time=now,
            duration_sec=dwell_sec,
            total_actions=1,
            primary_target=zone_name,
            all_targets_operated=f"{ev_type}:{asset_class}",
            is_compound=False,
            severity=severity,
            matched_operator_id=None,
            attribution_tier="UNVERIFIED",
            config_version_snapshot=1,
        ))
        db.add(models.TelemetryAtom(
            id=f"ATOM-{uuid.uuid4().hex[:8]}",
            session_id=session_id,
            zone_id=zone_id,
            timestamp=now,
            interaction_type=ev_type,
            active_hand=None,
            min_wrist_distance_px=0.0,
            normalization_branch="SPATIAL_ANCHOR",
            scale_norm=1.0,
            reach_threshold_used=0.0,
            track_id=asset_id,
        ))

        if ev_type in ("ASSET_DWELL_VIOLATION", "BAY_CAPACITY_EXCEEDED"):
            reason = (
                f"Live Asset Dwell Violation [{zone_name}]: {asset_id} ({asset_class}) {dwell_sec:.0f}s"
                if ev_type == "ASSET_DWELL_VIOLATION"
                else f"Live Bay Capacity Exceeded [{zone_name}]: {ev.get('current_occupancy')}/{ev.get('max_capacity')}"
            )
            if frame is not None:
                from engine_v2.live_telemetry import record_evidence_row
                record_evidence_row(
                    db, models, session_id=session_id, frame=frame, prefix=session_id,
                    zone_id=zone_id, now_dt=now, label=reason,
                )
            db.add(models.Alert(
                id=str(uuid.uuid4()),
                camera_id=camera_id,
                timestamp=now,
                created_at=now,
                severity="high" if ev_type == "BAY_CAPACITY_EXCEEDED" else "medium",
                reason=reason,
                acknowledged=False,
                source=models.DataSource.live,
            ))
    db.commit()


class AssetTelemetryEvent(BaseModel):
    camera_id: str = Field("lane", description="Camera covering the bay/lane")
    event_type: str = Field(..., description="ASSET_ENTER_ZONE | ASSET_EXIT_ZONE | ASSET_DWELL_VIOLATION | BAY_CAPACITY_EXCEEDED")
    asset_id: str
    asset_class: str
    zone_id: str
    zone_name: str
    dwell_seconds: Optional[float] = None
    severity: str = Field("INFORMATIONAL", description="CRITICAL | HIGH | ELEVATED | INFORMATIONAL")


class BayOccupancyResponse(BaseModel):
    camera_id: Optional[str] = None
    zone_id: str
    name: str
    zone_type: str
    current_count: int
    max_capacity: Optional[int]
    max_dwell_seconds: Optional[float] = None
    target_classes: List[str] = []
    occupancy_pct: Optional[float]
    class_breakdown: Dict[str, int]
    dwell_alarms_count: int
    transit_flow: Dict[str, int]
    active_assets: List[Dict[str, Any]]


@router.get("/assets/bays", response_model=List[BayOccupancyResponse])
def get_bay_occupancy(camera_id: Optional[str] = Query(None, description="Optional camera_id filter")):
    """Fetch real-time ROI-backed bay occupancy, capacities, and active tracked assets."""
    mgr = get_asset_flow_manager()
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=camera_id)
    return mgr.get_bay_occupancy_summary(camera_id=camera_id)


@router.get("/assets/alarms")
def get_active_dwell_alarms(camera_id: Optional[str] = Query(None, description="Optional camera_id filter")):
    """Returns list of currently active dwell violation alarms across monitored bays."""
    mgr = get_asset_flow_manager()
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=camera_id)
    alarms = mgr.get_active_dwell_alarms(camera_id=camera_id)
    now_iso = to_ist_iso(ist_now())
    for a in alarms:
        a["timestamp"] = now_iso
    return alarms


@router.post("/assets/telemetry", status_code=status.HTTP_201_CREATED)
def record_asset_telemetry(event: AssetTelemetryEvent, db: Session = Depends(get_db)):  # sync: worker thread
    """Ingests external asset movement, dwell, or capacity events into the PostgreSQL/SQLite ledger."""
    now = ist_now()
    session_id = f"ASSET-{event.zone_id}-{event.asset_id}-{now.strftime('%Y%m%d%H%M%S')}"

    db.add(models.TelemetrySession(
        id=session_id,
        camera_id=event.camera_id,
        session_type="ASSET_INVENTORY_FLOW",
        day=1,
        start_time=now,
        end_time=now,
        duration_sec=event.dwell_seconds or 0.0,
        total_actions=1,
        primary_target=event.zone_name,
        all_targets_operated=f"{event.event_type}:{event.asset_class}",
        is_compound=False,
        severity=event.severity,
        matched_operator_id=None,
        attribution_tier="UNVERIFIED",
        config_version_snapshot=1,
    ))
    atom_id = f"ATOM-{uuid.uuid4().hex[:8]}"
    db.add(models.TelemetryAtom(
        id=atom_id,
        session_id=session_id,
        zone_id=event.zone_id,
        timestamp=now,
        interaction_type=event.event_type,
        active_hand=None,
        min_wrist_distance_px=0.0,
        normalization_branch="SPATIAL_ANCHOR",
        scale_norm=1.0,
        reach_threshold_used=0.0,
        track_id=event.asset_id,
    ))
    db.commit()

    manager.broadcast_sync("alerts", {
        "type": "ASSET_UPDATE",
        "event_type": event.event_type,
        "asset_id": event.asset_id,
        "zone": event.zone_name,
        "dwell_seconds": event.dwell_seconds,
        "time": now.strftime("%H:%M:%S"),
    })

    return {"status": "success", "session_id": session_id, "atom_id": atom_id}


@router.post("/assets/simulate-action")
def simulate_asset_action(
    action: str = Query("add_drum", description="add_drum | dwell_alarm | human_occlude"),
    camera_id: Optional[str] = Query(None, description="Optional target camera_id"),
):
    """Simulates asset events on an active ROI bay (or creates a sandbox bay if none exist)."""
    mgr = get_asset_flow_manager()
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=camera_id)

    with mgr._lock:
        target_eng = None
        if camera_id and camera_id in mgr._engines and mgr._engines[camera_id].zones:
            target_eng = mgr._engines[camera_id]
        else:
            for eng in mgr._engines.values():
                if eng.zones:
                    target_eng = eng
                    break
        if target_eng is None:
            cam = camera_id or "sandbox"
            target_eng = mgr._get_or_create_engine(cam)
            target_eng.register_zone(BayZoneConfig(
                zone_id="SANDBOX_BAY",
                name="Sandbox Test Bay",
                zone_type="INVENTORY_BAY",
                polygon_uv=[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)],
                max_capacity=15,
                max_dwell_seconds=300.0,
            ))

        now = time.time()
        first_zone = next(iter(target_eng.zones.values()))
        xs = [p[0] for p in first_zone.polygon_uv]
        ys = [p[1] for p in first_zone.polygon_uv]
        cx = sum(xs) / max(1, len(xs))
        cy = sum(ys) / max(1, len(ys))

        if action == "add_drum":
            target_eng.process_frame([
                {"class": "chemical_drum", "bbox": (max(0.0, cx - 0.05), max(0.0, cy - 0.08), min(1.0, cx + 0.05), min(1.0, cy + 0.08)), "conf": 0.9}
            ], human_detections=[], current_time=now)
            return {"status": "success", "action": f"Added simulated asset into '{first_zone.name}'"}

        if action == "dwell_alarm":
            if target_eng.anchors:
                first_aid = next(iter(target_eng.anchors))
                target_eng.anchors[first_aid].first_seen_time = now - 650.0
                target_eng.anchors[first_aid].dwell_seconds = 650.0
                target_eng.anchors[first_aid].is_dwell_alert_triggered = True
                return {"status": "success", "action": f"Triggered dwell alarm for {first_aid}"}
            return {"status": "error", "message": "No active assets to trigger"}

        if action == "human_occlude":
            if target_eng.anchors:
                first_aid = next(iter(target_eng.anchors))
                anchor = target_eng.anchors[first_aid]
                anchor.is_occluded_by_human = not anchor.is_occluded_by_human
                return {"status": "success", "asset_id": first_aid, "is_occluded": anchor.is_occluded_by_human}
            return {"status": "error", "message": "No active assets to occlude"}

    return {"status": "error", "message": f"Unknown action: {action}"}
