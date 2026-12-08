"""
FastAPI router for Sentinel Vision OS Module D:
Environmental, Small Pest & Perimeter Hazard Shield.
Provides endpoints for high-res zone monitoring, temporal confirmation gates,
and forensic evidence retrieval.
"""

import os
import sys
import time
import uuid
from pathlib import Path
from typing import List, Dict, Any
import cv2
import numpy as np
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

parent_root = str(Path(__file__).resolve().parent.parent.parent)
if parent_root not in sys.path:
    sys.path.insert(0, parent_root)

from database import SessionLocal, get_db
import models
from engine_v2.pest_hazard_engine import (
    HAZARD_DIR,
    get_hazard_engine_manager,
)
from websocket import manager
from config import ist_now

router = APIRouter()


def persist_hazard_alarm(db: Session, camera_id: str, alarm: Dict[str, Any]) -> None:
    """Persist a confirmed environmental/pest hazard alarm to TelemetrySession, EventEvidence, and Alert."""
    try:
        now_dt = ist_now()
        species = str(alarm.get("species") or "hazard")
        zone_id = str(alarm.get("zone_id") or "")
        zone_name = str(alarm.get("zone_name") or zone_id)
        session_id = f"HAZ-{zone_id}-{species.upper()}-{now_dt.strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:4]}"
        db.add(models.TelemetrySession(
            id=session_id,
            camera_id=camera_id,
            session_type="ENVIRONMENTAL_HAZARD",
            day=1,
            start_time=now_dt,
            end_time=now_dt,
            duration_sec=0.8,
            total_actions=1,
            primary_target=zone_name,
            all_targets_operated=f"{species}:{alarm.get('zone_type', 'HAZARD_PERIMETER')}",
            is_compound=False,
            severity=str(alarm.get("severity") or "CRITICAL"),
            matched_operator_id=None,
            attribution_tier="UNVERIFIED",
            config_version_snapshot=1,
        ))
        db.add(models.EventEvidence(
            id=f"EVID-{uuid.uuid4().hex[:8]}",
            session_id=session_id,
            evidence_type="HAZARD_NATIVE_CROP",
            file_path=str(alarm["file_path"]),
            file_name=str(alarm.get("native_crop_file") or os.path.basename(str(alarm["file_path"]))),
            file_size_bytes=int(alarm.get("file_size_bytes") or 0),
            sha256_hash=alarm.get("sha256_hash"),
            created_at=now_dt,
        ))
        db.add(models.Alert(
            id=str(uuid.uuid4()),
            camera_id=camera_id,
            timestamp=now_dt,
            created_at=now_dt,
            severity="critical" if str(alarm.get("severity", "")).upper() == "CRITICAL" else "high",
            reason=f"Hazard Shield [{zone_name}]: Confirmed {species} ({float(alarm.get('confidence', 0.0)) * 100:.0f}%)",
            acknowledged=False,
            source=models.DataSource.live,
        ))
        db.commit()
    except Exception:
        db.rollback()


class SimulationRequest(BaseModel):
    zone_id: str = Field("TRENCH_EAST", description="Zone ID to trigger hazard in")
    species: str = Field("rodent", description="Target species: rodent | snake | stray_animal | bird")
    confidence: float = Field(0.95, ge=0.5, le=1.0)
    consecutive_count: int = Field(2, ge=1, le=5, description="Number of consecutive frames to simulate")
    force_after_hours: bool = Field(True, description="Force schedule bypass for testing")


class HazardSummaryResponse(BaseModel):
    camera_id: str
    kpis: Dict[str, Any]
    monitored_zones: List[Dict[str, Any]]
    recent_incidents: List[Dict[str, Any]]


@router.get("/hazards/summary", response_model=HazardSummaryResponse)
def get_hazard_summary(camera_id: str = Query("lab")):
    """Returns high-level sanitary & perimeter hazard KPIs, monitored zones, and recent incidents."""
    mgr = get_hazard_engine_manager()
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=camera_id)
    eng = mgr.get_engine(camera_id)
    raw_summary = eng.get_hazard_summary()
    recent = raw_summary["recent_incidents"]

    # Compute operational KPIs
    active_alarms = [inc for inc in recent if inc.get("severity") == "CRITICAL"]
    kpis = {
        "active_alerts_count": len(active_alarms),
        "monitored_zones_count": len(raw_summary["monitored_zones"]),
        "sanitary_compliance_pct": 100.0 if not recent else max(85.0, 100.0 - len(recent) * 2.5),
        "sightings_30d_count": len(recent),
        "active_schedule_count": sum(1 for z in raw_summary["monitored_zones"] if z["schedule"] != "24/7 Continuous"),
        "last_incident_species": recent[-1]["species"] if recent else "None",
        "last_incident_time": recent[-1]["timestamp"] if recent else None
    }

    return HazardSummaryResponse(
        camera_id=raw_summary["camera_id"],
        kpis=kpis,
        monitored_zones=raw_summary["monitored_zones"],
        recent_incidents=recent
    )


@router.get("/hazards/zones")
def get_hazard_zones(camera_id: str = Query("lab")):
    """Fetch all configured hazard and perimeter protection zones."""
    mgr = get_hazard_engine_manager()
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=camera_id)
    eng = mgr.get_engine(camera_id)
    return [
        {
            "zone_id": z.zone_id,
            "name": z.name,
            "zone_type": z.zone_type,
            "polygon_uv": z.polygon_uv,
            "target_species": list(z.target_species),
            "severity": z.severity,
            "schedule": z.schedule_active_hours or "24/7 Continuous",
            "use_native_crop": z.use_native_crop
        }
        for z in eng.zones.values()
    ]


@router.get("/hazards/evidence/{filename}")
def get_hazard_evidence_file(filename: str):
    """Securely streams native-resolution forensic cropped evidence images."""
    safe_filename = os.path.basename(filename)
    file_path = HAZARD_DIR / safe_filename

    if not file_path.exists():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Evidence file '{safe_filename}' not found on storage buffer."
        )

    return FileResponse(
        path=str(file_path),
        media_type="image/jpeg",
        filename=safe_filename
    )


@router.post("/hazards/simulate", status_code=status.HTTP_201_CREATED)
async def simulate_hazard_detection(
    req: SimulationRequest,
    camera_id: str = Query("lab"),
    db: Session = Depends(get_db)
):
    """
    Simulates high-res pest detection or perimeter intrusion.
    Executes through NativeZoneCropper and TemporalConfirmationGate.
    Persists confirmed alarms to DB telemetry ledger and broadcasts via WebSockets.
    """
    mgr = get_hazard_engine_manager()
    mgr.sync_from_db(SessionLocal, models.CameraAssetZone, camera_id=camera_id)
    eng = mgr.get_engine(camera_id)
    if req.zone_id not in eng.zones:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Zone '{req.zone_id}' not found. Configured zones: {list(eng.zones.keys())}"
        )

    # 1. Source or create 3K frame
    sample_native_frame_path = Path(parent_root) / "incident_evidence_v2" / "RO_Plant_Surveillance_ROI_Mesh_Native3K_Corrected.jpg"
    if sample_native_frame_path.exists():
        native_frame = cv2.imread(str(sample_native_frame_path))
    else:
        # Generate synthetic 3K industrial canvas (2880x1620)
        native_frame = np.zeros((1620, 2880, 3), dtype=np.uint8)
        native_frame[:, :] = (35, 38, 42)
        cv2.putText(native_frame, "SYNTHETIC 3K SURVEILLANCE BUFFER", (100, 200), cv2.FONT_HERSHEY_SIMPLEX, 3, (80, 90, 100), 5)

    now_ts = time.time()
    confirmed_alarms = []

    # 2. Feed consecutive frames to satisfy TemporalConfirmationGate
    for i in range(req.consecutive_count):
        t_frame = now_ts + (i * 0.4)
        alarms = eng.process_native_frame(
            native_frame=native_frame,
            simulated_detections=[{"species": req.species, "conf": req.confidence}],
            current_time=t_frame
        )
        if alarms:
            confirmed_alarms.extend(alarms)

    if not confirmed_alarms:
        return {
            "status": "filtered",
            "message": "Detection rejected by TemporalConfirmationGate (insufficient consecutive sightings or inactive schedule)."
        }

    latest_alarm = confirmed_alarms[-1]

    # 3. Persist to Relational DB Telemetry Ledger
    persist_hazard_alarm(db, eng.camera_id, latest_alarm)

    # 4. Broadcast live notification to connected WebSocket clients
    await manager.broadcast("alerts", {
        "type": "HAZARD_CONFIRMED",
        "species": req.species,
        "zone_name": latest_alarm["zone_name"],
        "severity": latest_alarm["severity"],
        "confidence": req.confidence,
        "time": ist_now().strftime("%H:%M:%S"),
        "evidence_url": f"/api/sentinel/hazards/evidence/{latest_alarm['native_crop_file']}"
    })

    return {
        "status": "success",
        "message": f"Confirmed {req.species.upper()} hazard detected in {latest_alarm['zone_name']}",
        "alarm": latest_alarm
    }
