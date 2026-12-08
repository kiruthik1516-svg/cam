"""
FastAPI router for Sentinel Vision OS Dynamic Zone Management.
Handles CRUD for camera asset zones and pushes Redis invalidation events to edge nodes.
"""

import json
import uuid
import sys
from pathlib import Path
from typing import List, Optional, Tuple, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

# Ensure parent directory (d:\facial) is in sys.path
parent_root = str(Path(__file__).resolve().parent.parent.parent)
if parent_root not in sys.path:
    sys.path.insert(0, parent_root)

from database import get_db
import models
from services.config_cache import invalidation_bus
from engine_v2.schema import create_default_ipc56_config
from engine_v2.asset_flow_engine import get_asset_flow_manager

router = APIRouter()


def _invalidate_zone_caches(camera_id: str) -> None:
    """Immediately invalidate AssetFlowManager, LiveSpatialTelemetryCoordinator, and RtspStreamManager ROI zone caches."""
    try:
        get_asset_flow_manager().invalidate(camera_id)
    except Exception:
        pass
    try:
        from engine_v2.live_telemetry import get_live_telemetry_coordinator
        get_live_telemetry_coordinator().invalidate(camera_id)
    except Exception:
        pass
    try:
        from engine_v2.pest_hazard_engine import get_hazard_engine_manager
        get_hazard_engine_manager().invalidate(camera_id)
    except Exception:
        pass
    try:
        import rtsp_stream_manager as rsm
        if getattr(rsm, "_ZONE_INDEX", None) is not None:
            rsm._ZONE_INDEX.invalidate(camera_id)
    except Exception:
        pass


class ZoneCreateOrUpdateRequest(BaseModel):
    zone_id: str = Field(..., description="Unique zone identifier within camera (e.g. ZONE_VALVES)")
    name: str = Field(..., description="Human-readable display name")
    zone_type: str = Field("EQUIPMENT", description="EQUIPMENT | ATTENDANCE_GATE | INVENTORY_SHELF | HAZARD_PERIMETER")
    severity: str = Field("CRITICAL", description="CRITICAL | HIGH | ELEVATED | INFORMATIONAL")
    normalized_polygon: List[Tuple[float, float]] = Field(..., description="Polygon vertices in UV normalized [0.0, 1.0] coordinates")
    reach_mode: str = Field("ANATOMICAL_TORSO", description="ANATOMICAL_TORSO | LEGACY_STATIC_NORM")
    reach_factor: float = Field(0.05, ge=0.001, le=0.5)
    min_reach_norm: float = Field(0.008, ge=0.0001, le=0.1)
    max_capacity: Optional[int] = Field(None, ge=1, le=500)
    max_dwell_seconds: Optional[float] = Field(None, ge=5.0, le=86400.0)
    target_classes: Optional[List[str]] = None
    min_bottom_y_norm: Optional[float] = None
    stance_cx_bounds_norm: Optional[Tuple[float, float]] = None
    stance_deck_max_x1_norm: Optional[float] = None
    stance_deck_max_cx_norm: Optional[float] = None
    elevation_gate: Optional[Tuple[float, float]] = None
    wrist_window_norm: Optional[Tuple[float, float, float, float]] = None
    is_active: bool = True


class ZoneResponse(BaseModel):
    id: str
    camera_id: str
    zone_id: str
    name: str
    zone_type: str
    severity: str
    normalized_polygon: List[Tuple[float, float]]
    reach_mode: str
    reach_factor: float
    min_reach_norm: float
    policy_params: Optional[Dict[str, Any]] = None
    config_version: int
    is_active: bool

    class Config:
        from_attributes = True


@router.get("/zones/{camera_id}", response_model=List[ZoneResponse])
def get_camera_zones(camera_id: str, active_only: bool = True, db: Session = Depends(get_db)):
    """Fetch all defined zones for a specific camera stream."""
    query = db.query(models.CameraAssetZone).filter_by(camera_id=camera_id)
    if active_only:
        query = query.filter_by(is_active=True)
    zones = query.all()

    result = []
    for z in zones:
        poly = json.loads(z.normalized_polygon)
        params = json.loads(z.policy_params) if z.policy_params else {}
        result.append(ZoneResponse(
            id=z.id,
            camera_id=z.camera_id,
            zone_id=z.zone_id,
            name=z.name,
            zone_type=z.zone_type,
            severity=z.severity,
            normalized_polygon=poly,
            reach_mode=z.reach_mode,
            reach_factor=z.reach_factor,
            min_reach_norm=z.min_reach_norm,
            policy_params=params,
            config_version=z.config_version,
            is_active=z.is_active
        ))
    return result


@router.post("/zones/{camera_id}", response_model=ZoneResponse, status_code=status.HTTP_201_CREATED)
async def create_or_upsert_zone(
    camera_id: str,
    payload: ZoneCreateOrUpdateRequest,
    db: Session = Depends(get_db)
):
    """Create or upsert a dynamic asset zone, bumping config_version and triggering hot-reload."""
    # Find existing zone or create new
    zone = db.query(models.CameraAssetZone).filter_by(camera_id=camera_id, zone_id=payload.zone_id).first()

    # Determine next config version
    max_ver = db.query(models.CameraAssetZone.config_version).filter_by(camera_id=camera_id).order_by(
        models.CameraAssetZone.config_version.desc()
    ).first()
    next_ver = (max_ver[0] + 1) if max_ver else 1

    policy_params = {
        "max_capacity": payload.max_capacity,
        "max_dwell_seconds": payload.max_dwell_seconds,
        "target_classes": payload.target_classes,
        "min_bottom_y_norm": payload.min_bottom_y_norm,
        "stance_cx_bounds_norm": payload.stance_cx_bounds_norm,
        "stance_deck_max_x1_norm": payload.stance_deck_max_x1_norm,
        "stance_deck_max_cx_norm": payload.stance_deck_max_cx_norm,
        "elevation_gate": payload.elevation_gate,
        "wrist_window_norm": payload.wrist_window_norm,
    }

    if zone:
        zone.name = payload.name
        zone.zone_type = payload.zone_type
        zone.severity = payload.severity
        zone.normalized_polygon = json.dumps(payload.normalized_polygon)
        zone.reach_mode = payload.reach_mode
        zone.reach_factor = payload.reach_factor
        zone.min_reach_norm = payload.min_reach_norm
        zone.policy_params = json.dumps(policy_params)
        zone.config_version = next_ver
        zone.is_active = payload.is_active
    else:
        zone = models.CameraAssetZone(
            id=str(uuid.uuid4()),
            camera_id=camera_id,
            zone_id=payload.zone_id,
            name=payload.name,
            zone_type=payload.zone_type,
            severity=payload.severity,
            normalized_polygon=json.dumps(payload.normalized_polygon),
            reach_mode=payload.reach_mode,
            reach_factor=payload.reach_factor,
            min_reach_norm=payload.min_reach_norm,
            policy_params=json.dumps(policy_params),
            config_version=next_ver,
            is_active=payload.is_active
        )
        db.add(zone)

    db.commit()
    db.refresh(zone)
    _invalidate_zone_caches(camera_id)

    # Invalidate edge cache via Redis
    await invalidation_bus.publish_invalidation(
        camera_id=camera_id,
        config_version=next_ver,
        details={"action": "upsert_zone", "zone_id": payload.zone_id}
    )

    return ZoneResponse(
        id=zone.id,
        camera_id=zone.camera_id,
        zone_id=zone.zone_id,
        name=zone.name,
        zone_type=zone.zone_type,
        severity=zone.severity,
        normalized_polygon=json.loads(zone.normalized_polygon),
        reach_mode=zone.reach_mode,
        reach_factor=zone.reach_factor,
        min_reach_norm=zone.min_reach_norm,
        policy_params=policy_params,
        config_version=zone.config_version,
        is_active=zone.is_active
    )


@router.delete("/zones/{camera_id}/{zone_id}")
async def delete_or_deactivate_zone(camera_id: str, zone_id: str, db: Session = Depends(get_db)):
    """Deactivates a zone and publishes invalidation to edge nodes."""
    zone = db.query(models.CameraAssetZone).filter_by(camera_id=camera_id, zone_id=zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Zone not found")

    zone.is_active = False
    max_ver = db.query(models.CameraAssetZone.config_version).filter_by(camera_id=camera_id).order_by(
        models.CameraAssetZone.config_version.desc()
    ).first()
    next_ver = (max_ver[0] + 1) if max_ver else 1
    zone.config_version = next_ver
    db.commit()
    _invalidate_zone_caches(camera_id)

    await invalidation_bus.publish_invalidation(
        camera_id=camera_id,
        config_version=next_ver,
        details={"action": "deactivate_zone", "zone_id": zone_id}
    )

    return {"status": "success", "zone_id": zone_id, "config_version": next_ver}


@router.post("/zones/{camera_id}/reset-calibrated")
async def reset_calibrated_zones(camera_id: str, db: Session = Depends(get_db)):
    """Resets camera zones to factory calibrated values (specifically for IPC56 RO Plant)."""
    if camera_id != "IPC56":
        raise HTTPException(status_code=400, detail="Only IPC56 has factory calibrated presets")

    cfg = create_default_ipc56_config(reach_mode="ANATOMICAL_TORSO")
    for z in cfg.zones:
        existing = db.query(models.CameraAssetZone).filter_by(camera_id=camera_id, zone_id=z.zone_id).first()
        policy_dict = {
            "min_bottom_y_norm": z.min_bottom_y_norm,
            "stance_cx_bounds_norm": z.stance_cx_bounds_norm,
            "stance_deck_max_x1_norm": z.stance_deck_max_x1_norm,
            "stance_deck_max_cx_norm": z.stance_deck_max_cx_norm,
            "elevation_gate": z.elevation_gate,
            "wrist_window_norm": z.wrist_window_norm
        }
        if existing:
            existing.name = z.name
            existing.severity = z.severity
            existing.normalized_polygon = json.dumps(z.normalized_polygon)
            existing.reach_mode = z.reach_mode
            existing.reach_factor = z.reach_factor
            existing.min_reach_norm = z.min_reach_norm
            existing.policy_params = json.dumps(policy_dict)
            existing.config_version = cfg.config_version
            existing.is_active = True
        else:
            new_zone = models.CameraAssetZone(
                id=str(uuid.uuid4()),
                camera_id=camera_id,
                zone_id=z.zone_id,
                name=z.name,
                zone_type="EQUIPMENT",
                severity=z.severity,
                normalized_polygon=json.dumps(z.normalized_polygon),
                reach_mode=z.reach_mode,
                reach_factor=z.reach_factor,
                min_reach_norm=z.min_reach_norm,
                policy_params=json.dumps(policy_dict),
                config_version=cfg.config_version,
                is_active=True
            )
            db.add(new_zone)
    db.commit()
    _invalidate_zone_caches(camera_id)

    await invalidation_bus.publish_invalidation(
        camera_id=camera_id,
        config_version=cfg.config_version,
        details={"action": "reset_factory_calibrated"}
    )
    return {"status": "success", "camera_id": camera_id, "config_version": cfg.config_version, "zones_restored": len(cfg.zones)}
