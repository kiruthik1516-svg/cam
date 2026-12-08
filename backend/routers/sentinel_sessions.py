"""
FastAPI router for Sentinel Vision OS Telemetry Sessions & Forensic Evidence.
Provides rich querying of Tier-1 sessions, Tier-2 atoms, and Tier-3 forensic evidence.
"""

import os
from typing import List, Optional
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload
from sqlalchemy import func

from database import get_db
import models

router = APIRouter()


class TelemetryAtomResponse(BaseModel):
    id: str
    session_id: str
    zone_id: str
    timestamp: datetime
    interaction_type: str
    active_hand: Optional[str] = None
    min_wrist_distance_px: float
    normalization_branch: str
    scale_norm: float
    reach_threshold_used: float
    track_id: Optional[str] = None

    class Config:
        from_attributes = True


class EventEvidenceResponse(BaseModel):
    id: str
    session_id: str
    evidence_type: str
    file_path: str
    file_name: str
    file_size_bytes: int
    sha256_hash: Optional[str] = None
    view_type: Optional[str] = None
    face_quality_score: Optional[float] = None
    created_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class TelemetrySessionResponse(BaseModel):
    id: str
    camera_id: str
    session_type: str
    day: int
    start_time: datetime
    end_time: datetime
    duration_sec: float
    total_actions: int
    primary_target: str
    all_targets_operated: Optional[str] = None
    is_compound: bool
    severity: str
    matched_operator_id: Optional[str] = None
    biometric_confidence: Optional[float] = None
    attribution_tier: str
    config_version_snapshot: int
    created_at: Optional[datetime] = None

    # Nested relations
    atoms: List[TelemetryAtomResponse] = []
    evidence: List[EventEvidenceResponse] = []

    class Config:
        from_attributes = True


@router.get("/sessions", response_model=List[TelemetrySessionResponse])
def list_telemetry_sessions(
    day: Optional[int] = Query(None, description="Filter by surveillance day (1-30)"),
    session_type: Optional[str] = Query(None, description="EQUIPMENT_OPERATION, etc."),
    attribution_tier: Optional[str] = Query(None, description="DIRECT_MATCH, TRAJECTORY_ASSISTED, UNVERIFIED"),
    is_compound: Optional[bool] = Query(None, description="Filter compound multi-touch visits"),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db)
):
    """List operational visits with optional filtering and pagination."""
    q = db.query(models.TelemetrySession).options(
        selectinload(models.TelemetrySession.atoms),
        selectinload(models.TelemetrySession.evidence)
    )
    if day is not None:
        q = q.filter(models.TelemetrySession.day == day)
    if session_type:
        q = q.filter(models.TelemetrySession.session_type == session_type)
    if attribution_tier:
        q = q.filter(models.TelemetrySession.attribution_tier == attribution_tier)
    if is_compound is not None:
        q = q.filter(models.TelemetrySession.is_compound == is_compound)

    sessions = q.order_by(models.TelemetrySession.start_time.desc()).offset(offset).limit(limit).all()
    return sessions


@router.get("/sessions/{session_id}", response_model=TelemetrySessionResponse)
def get_session_details(session_id: str, db: Session = Depends(get_db)):
    """Fetch complete session details including 1:N atoms and 1:N evidence records."""
    session = db.query(models.TelemetrySession).options(
        selectinload(models.TelemetrySession.atoms),
        selectinload(models.TelemetrySession.evidence)
    ).filter_by(id=session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    return session


@router.get("/evidence/{evidence_id}/file")
def get_evidence_file(evidence_id: str, db: Session = Depends(get_db)):
    """Streams immutable forensic evidence file from disk."""
    ev = db.query(models.EventEvidence).filter_by(id=evidence_id).first()
    if not ev:
        raise HTTPException(status_code=404, detail="Evidence record not found")

    file_path = ev.file_path
    if not os.path.exists(file_path):
        # Resolve Docker or cross-platform paths
        normalized = file_path.replace("\\", "/")
        if "incident_evidence_v2" in normalized:
            rel = normalized.split("incident_evidence_v2", 1)[1].lstrip("/")
            candidates = [
                os.path.join("/app/incident_evidence_v2", rel),
                os.path.join("incident_evidence_v2", rel),
                os.path.join(os.getcwd(), "incident_evidence_v2", rel),
                os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "incident_evidence_v2", rel)
            ]
            for cand in candidates:
                if os.path.exists(cand):
                    file_path = cand
                    break

    if not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail=f"Evidence file missing on disk: {ev.file_name}")

    media_type = "image/jpeg" if ev.file_name.lower().endswith(".jpg") or ev.file_name.lower().endswith(".jpeg") else (
        "image/webp" if ev.file_name.lower().endswith(".webp") else "application/octet-stream"
    )
    return FileResponse(file_path, media_type=media_type, filename=ev.file_name)


@router.get("/stats")
def get_sentinel_platform_stats(db: Session = Depends(get_db)):
    """Returns aggregated high-level KPIs across all 30 days of surveillance data."""
    total_sessions = db.query(func.count(models.TelemetrySession.id)).scalar() or 0
    total_atoms = db.query(func.count(models.TelemetryAtom.id)).scalar() or 0
    total_evidence = db.query(func.count(models.EventEvidence.id)).scalar() or 0
    compound_sessions = db.query(func.count(models.TelemetrySession.id)).filter_by(is_compound=True).scalar() or 0

    tier_counts = {}
    for tier, count in db.query(models.TelemetrySession.attribution_tier, func.count()).group_by(models.TelemetrySession.attribution_tier).all():
        tier_counts[tier] = count

    zone_counts = {}
    for zid, count in db.query(models.TelemetryAtom.zone_id, func.count()).group_by(models.TelemetryAtom.zone_id).all():
        zone_counts[zid] = count

    return {
        "total_sessions": total_sessions,
        "total_atoms": total_atoms,
        "total_evidence": total_evidence,
        "compound_sessions": compound_sessions,
        "attribution_breakdown": tier_counts,
        "zone_interaction_breakdown": zone_counts,
        "total_profiles": db.query(func.count(models.Profile.id)).scalar() or 0,
        "active_cameras": db.query(func.count(models.Camera.id)).scalar() or 0
    }
