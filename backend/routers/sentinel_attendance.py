"""
FastAPI router for Sentinel Vision OS Workforce Attendance & Shift Management.
Manages daily sign-ins, on-site headcount, shift durations, and track-inherited exits.
"""

import sys
import uuid
import csv
import io
from pathlib import Path
from typing import List, Optional, Dict, Any
from datetime import datetime, date, time as dt_time
from fastapi import APIRouter, Depends, HTTPException, status, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import desc

parent_root = str(Path(__file__).resolve().parent.parent.parent)
if parent_root not in sys.path:
    sys.path.insert(0, parent_root)

from database import get_db
import models
from websocket import manager
from config import IST, ist_now

router = APIRouter()


class ClockEventRequest(BaseModel):
    camera_id: str = Field(..., description="Camera ID covering the gate/tripwire (e.g. reception)")
    action: str = Field(..., description="CLOCK_IN | CLOCK_OUT")
    subject_id: str = Field(..., description="Profile ID or Unknown Person ID")
    attribution_tier: str = Field("DIRECT_MATCH", description="DIRECT_MATCH | TRACK_INHERITED | UNVERIFIED")
    biometric_confidence: Optional[float] = None
    gate_name: str = Field("Main Turnstile Gate", description="Name of gate/corridor")
    timestamp: Optional[datetime] = None


class AttendanceRosterItem(BaseModel):
    session_id: str
    subject_id: str
    operator_name: str
    department: str
    camera_id: str
    clock_in_time: str
    clock_out_time: Optional[str] = None
    duration_minutes: float
    status: str  # ON_SITE | COMPLETED_SHIFT
    attribution_tier: str
    biometric_confidence: Optional[float] = None

    class Config:
        from_attributes = True


class AttendanceSummaryResponse(BaseModel):
    date_str: str
    currently_on_site: int
    total_clocked_in_today: int
    total_completed_shifts_today: int
    roster: List[AttendanceRosterItem]


@router.get("/attendance/today", response_model=AttendanceSummaryResponse)
def get_today_attendance_summary(db: Session = Depends(get_db)):
    """Fetch live attendance summary, currently on-site headcount, and today's roster."""
    today = date.today()
    start_of_day = datetime.combine(today, dt_time.min)
    end_of_day = datetime.combine(today, dt_time.max)

    # Query attendance sessions for today
    sessions = db.query(models.TelemetrySession).filter(
        models.TelemetrySession.session_type == "WORKFORCE_ATTENDANCE",
        models.TelemetrySession.start_time >= start_of_day,
        models.TelemetrySession.start_time <= end_of_day
    ).order_by(desc(models.TelemetrySession.start_time)).all()

    # Pre-fetch profiles for name/dept lookup
    profile_ids = [s.matched_operator_id for s in sessions if s.matched_operator_id]
    profiles = {p.id: p for p in db.query(models.Profile).filter(models.Profile.id.in_(profile_ids)).all()} if profile_ids else {}

    roster = []
    on_site_count = 0
    completed_count = 0

    for s in sessions:
        prof = profiles.get(s.matched_operator_id)
        name = prof.name if prof else (s.matched_operator_id or "Unregistered Person")
        dept = prof.department if prof else "Plant General"

        # Check if completed or currently on site
        is_on_site = (s.duration_sec == 0.0 or s.start_time == s.end_time)
        if is_on_site:
            on_site_count += 1
            item_status = "ON_SITE"
        else:
            completed_count += 1
            item_status = "COMPLETED_SHIFT"

        duration_min = round(s.duration_sec / 60.0, 1)

        roster.append(AttendanceRosterItem(
            session_id=s.id,
            subject_id=s.matched_operator_id or "UNKNOWN",
            operator_name=name,
            department=dept,
            camera_id=s.camera_id,
            clock_in_time=s.start_time.strftime("%H:%M:%S"),
            clock_out_time=s.end_time.strftime("%H:%M:%S") if not is_on_site else None,
            duration_minutes=duration_min,
            status=item_status,
            attribution_tier=s.attribution_tier,
            biometric_confidence=s.biometric_confidence
        ))

    return AttendanceSummaryResponse(
        date_str=today.isoformat(),
        currently_on_site=on_site_count,
        total_clocked_in_today=len(sessions),
        total_completed_shifts_today=completed_count,
        roster=roster
    )


def _resolve_profile_id(db: Session, subject_id: Optional[str]) -> Optional[str]:
    """Resolve an identity label or ID to a valid Profile.id (or None to avoid FK violation)."""
    if not subject_id:
        return None
    clean = str(subject_id).strip()
    if not clean or clean.upper().startswith("UNKNOWN"):
        return None
    prof = db.query(models.Profile).filter(models.Profile.id == clean).first()
    if prof is not None:
        return prof.id
    prof = db.query(models.Profile).filter(models.Profile.name.ilike(clean)).first()
    return prof.id if prof is not None else None


def persist_attendance_clock_event(
    db: Session,
    *,
    camera_id: str,
    action: str,
    subject_id: str,
    gate_name: str,
    attribution_tier: str = "DIRECT_MATCH",
    biometric_confidence: Optional[float] = None,
    timestamp: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Persist CLOCK_IN / CLOCK_OUT attendance session and atom cleanly (shared by REST & live RTSP)."""
    now = timestamp or ist_now()
    today = now.date()
    start_of_day = datetime.combine(today, dt_time.min)
    matched_id = _resolve_profile_id(db, subject_id)
    subj_key = matched_id or str(subject_id or "UNKNOWN")

    if action == "CLOCK_IN":
        session_id = f"ATT-{today.strftime('%Y%m%d')}-{subj_key[:24]}-{now.strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
        session = models.TelemetrySession(
            id=session_id,
            camera_id=camera_id,
            session_type="WORKFORCE_ATTENDANCE",
            day=1,
            start_time=now,
            end_time=now,
            duration_sec=0.0,
            total_actions=1,
            primary_target=gate_name,
            all_targets_operated=f"ENTRY:{gate_name}",
            is_compound=False,
            severity="INFORMATIONAL",
            matched_operator_id=matched_id,
            biometric_confidence=biometric_confidence,
            attribution_tier=attribution_tier,
            config_version_snapshot=1,
        )
        db.add(session)
        db.add(models.TelemetryAtom(
            id=f"ATOM-{uuid.uuid4().hex[:8]}",
            session_id=session_id,
            zone_id=gate_name,
            timestamp=now,
            interaction_type="CLOCK_IN",
            active_hand="BODY",
            min_wrist_distance_px=0.0,
            normalization_branch="TRIPWIRE_GROUND",
            scale_norm=1.0,
            reach_threshold_used=0.0,
        ))
        db.commit()
        return {
            "status": "success",
            "action": "CLOCK_IN",
            "session_id": session_id,
            "subject_id": subj_key,
            "ws_payload": {
                "type": "ATTENDANCE_UPDATE",
                "action": "CLOCK_IN",
                "subject_id": subject_id,
                "gate": gate_name,
                "time": now.strftime("%H:%M:%S"),
            },
        }

    open_session = None
    q_open = db.query(models.TelemetrySession).filter(
        models.TelemetrySession.session_type == "WORKFORCE_ATTENDANCE",
        models.TelemetrySession.start_time >= start_of_day,
        models.TelemetrySession.duration_sec == 0.0,
    )
    if matched_id is not None:
        open_session = q_open.filter(models.TelemetrySession.matched_operator_id == matched_id).order_by(
            desc(models.TelemetrySession.start_time)
        ).first()
    elif subj_key:
        open_session = q_open.filter(
            models.TelemetrySession.id.like(f"ATT-%-{subj_key[:24]}-%")
        ).order_by(desc(models.TelemetrySession.start_time)).first()

    if open_session is not None:
        open_session.end_time = now
        dur_sec = max(1.0, (now - open_session.start_time).total_seconds())
        open_session.duration_sec = dur_sec
        open_session.total_actions += 1
        open_session.all_targets_operated = f"{open_session.all_targets_operated or ''};EXIT:{gate_name}".lstrip(";")
        db.add(models.TelemetryAtom(
            id=f"ATOM-{uuid.uuid4().hex[:8]}",
            session_id=open_session.id,
            zone_id=gate_name,
            timestamp=now,
            interaction_type="CLOCK_OUT",
            active_hand="BODY",
            min_wrist_distance_px=0.0,
            normalization_branch="TRIPWIRE_GROUND",
            scale_norm=1.0,
            reach_threshold_used=0.0,
        ))
        db.commit()
        return {
            "status": "success",
            "action": "CLOCK_OUT",
            "session_id": open_session.id,
            "duration_seconds": dur_sec,
            "ws_payload": {
                "type": "ATTENDANCE_UPDATE",
                "action": "CLOCK_OUT",
                "subject_id": subject_id,
                "duration_min": round(dur_sec / 60.0, 1),
                "gate": gate_name,
                "time": now.strftime("%H:%M:%S"),
            },
        }

    session_id = f"ATT-EXIT-{today.strftime('%Y%m%d')}-{subj_key[:24]}-{now.strftime('%H%M%S')}-{uuid.uuid4().hex[:4]}"
    db.add(models.TelemetrySession(
        id=session_id,
        camera_id=camera_id,
        session_type="WORKFORCE_ATTENDANCE",
        day=1,
        start_time=now,
        end_time=now,
        duration_sec=0.0,
        total_actions=1,
        primary_target=gate_name,
        all_targets_operated=f"EXIT_ONLY:{gate_name}",
        is_compound=False,
        severity="INFORMATIONAL",
        matched_operator_id=matched_id,
        biometric_confidence=biometric_confidence,
        attribution_tier=attribution_tier,
        config_version_snapshot=1,
    ))
    db.commit()
    return {"status": "success", "action": "CLOCK_OUT_STANDALONE", "session_id": session_id, "ws_payload": None}


@router.post("/attendance/clock", status_code=status.HTTP_201_CREATED)
async def record_clock_event(event: ClockEventRequest, db: Session = Depends(get_db)):
    """
    Records a CLOCK_IN or CLOCK_OUT event from an edge gate/tripwire node.
    Updates or closes the active attendance session and broadcasts via WebSocket.
    """
    if event.action not in ("CLOCK_IN", "CLOCK_OUT"):
        raise HTTPException(status_code=400, detail="Unsupported attendance action; expected CLOCK_IN or CLOCK_OUT.")
    res = persist_attendance_clock_event(
        db,
        camera_id=event.camera_id,
        action=event.action,
        subject_id=event.subject_id,
        gate_name=event.gate_name,
        attribution_tier=event.attribution_tier,
        biometric_confidence=event.biometric_confidence,
        timestamp=event.timestamp,
    )
    ws_payload = res.pop("ws_payload", None)
    if ws_payload is not None:
        await manager.broadcast("alerts", ws_payload)
    return res


@router.get("/attendance/export")
def export_attendance_csv(db: Session = Depends(get_db)):
    """Exports all attendance sessions as a CSV spreadsheet."""
    sessions = db.query(models.TelemetrySession).filter_by(
        session_type="WORKFORCE_ATTENDANCE"
    ).order_by(desc(models.TelemetrySession.start_time)).all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "Session ID", "Operator ID", "Gate", "Clock-In Time", "Clock-Out Time",
        "Duration (Minutes)", "Attribution Tier", "Biometric Confidence"
    ])

    for s in sessions:
        writer.writerow([
            s.id,
            s.matched_operator_id or "UNKNOWN",
            s.primary_target,
            s.start_time.strftime("%Y-%m-%d %H:%M:%S"),
            s.end_time.strftime("%Y-%m-%d %H:%M:%S") if s.duration_sec > 0 else "ON_SITE",
            round(s.duration_sec / 60.0, 1),
            s.attribution_tier,
            f"{(s.biometric_confidence or 0.0) * 100:.1f}%" if s.biometric_confidence else "N/A"
        ])

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=sentinel_attendance_{datetime.now(IST).date().isoformat()}.csv"}
    )
