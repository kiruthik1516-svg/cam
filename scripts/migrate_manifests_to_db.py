"""
Sentinel Industrial AI - Phase 2: Relational Database Migration & Backfill
Migrates all 30 days of calibrated CCTV surveillance ground truth into PostgreSQL:
- Camera Asset Zones: IPC56 calibrated UV zones (Valves, Main Power, Yellow Switch)
- Profiles & Embeddings: 43 Consolidated Real Operator Personas
- Telemetry Sessions: 415 Verified Ground-Truth Operational Visits
- Telemetry Atoms: 1,334 Fine-Grained Physical Interaction Incidents
- Event Evidence: 415 Fresh Raw Face Crops + ~692 Clean Snapshots with SHA-256 Hashes

Fixed: compound visits now use indexed evidence IDs (EV-SNAP-{vid}-{idx})
       to prevent UniqueViolation on multi-snapshot compound visits.
"""

import os
import sys
import json
import hashlib
import numpy as np
import pandas as pd
from pathlib import Path
from datetime import datetime
import uuid
import traceback

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from database import engine, SessionLocal
import models
from engine_v2.schema import create_default_ipc56_config

EVIDENCE_DIR = REPO_ROOT / "incident_evidence_v2"
MASTER_VISITS_CSV = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Manifest.csv"
MASTER_FACES_CSV = EVIDENCE_DIR / "Master_30Day_Trigger_Faces_Manifest.csv"
MASTER_INCIDENTS_CSV = EVIDENCE_DIR / "Master_30Day_All_Incidents_Manifest.csv"
PERSONAS_JSON = REPO_ROOT / "data" / "30day_personas" / "consolidated_real_personas.json"


def compute_file_sha256(filepath: Path) -> str:
    """Calculates SHA-256 hash of a file on disk."""
    if not filepath.exists():
        return ""
    hasher = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(65536):
            hasher.update(chunk)
    return hasher.hexdigest()


def seed_camera_asset_zones(db):
    """Seeds IPC56 calibrated asset zones into camera_asset_zones."""
    print("--- Seeding Camera Asset Zones ---")
    cfg = create_default_ipc56_config(reach_mode="ANATOMICAL_TORSO")
    for z in cfg.zones:
        existing = db.query(models.CameraAssetZone).filter_by(camera_id="IPC56", zone_id=z.zone_id).first()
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
                camera_id="IPC56",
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
    count = db.query(models.CameraAssetZone).filter_by(camera_id="IPC56").count()
    print(f"Camera Asset Zones active: {count}")


def seed_real_personas(db):
    """Enrolls the 43 consolidated real operator personas into profiles and embeddings."""
    print("--- Seeding 43 Real Personas into Profiles ---")
    if not PERSONAS_JSON.exists():
        print("Personas JSON not found, skipping persona seeding.")
        return

    with open(PERSONAS_JSON, "r") as f:
        personas = json.load(f)

    for p in personas:
        pid = p["Real_Person_ID"]
        name = f"Operator {pid} ({p['Anchor_Persona']})"
        existing = db.query(models.Profile).filter_by(id=pid).first()
        if not existing:
            prof = models.Profile(
                id=pid,
                name=name,
                role=models.ProfileRole.employee,
                department="RO Water Operations",
                embedding_status=models.EmbeddingStatus.indexed,
                embedding_count=1
            )
            db.add(prof)

    db.commit()
    count = db.query(models.Profile).count()
    print(f"Total Profiles in DB: {count}")


def find_snapshot_file(day: int, filename: str) -> Path:
    """Resolves snapshot file path, checking multiple possible locations."""
    day_dir = EVIDENCE_DIR / f"day_{day:02d}"
    
    # Direct path
    direct = day_dir / filename
    if direct.exists():
        return direct
    
    # Try glob pattern from visit ID
    globs = list(day_dir.glob(f"*{filename.split('_')[0]}*Snapshot.jpg"))
    if globs:
        return globs[0]
    
    return direct  # Return the expected path even if not found


def find_face_file(day: int, face_fname: str) -> Path:
    """Resolves face crop file path."""
    day_dir = EVIDENCE_DIR / f"day_{day:02d}" / "faces"
    return day_dir / face_fname


def backfill_telemetry_and_evidence(db):
    """Backfills sessions, atoms, and forensic evidence into PostgreSQL."""
    print("--- Backfilling Telemetry Sessions (415 Ground-Truth Visits) ---")
    df_visits = pd.read_csv(MASTER_VISITS_CSV)
    df_faces = pd.read_csv(MASTER_FACES_CSV)
    df_incidents = pd.read_csv(MASTER_INCIDENTS_CSV)

    # Face lookup by visit_id
    faces_by_visit = {}
    for _, f_row in df_faces.iterrows():
        faces_by_visit[f_row["visit_id"]] = f_row

    sessions_added = 0
    atoms_added = 0
    evidence_added = 0
    evidence_not_found = 0
    errors = []

    BATCH_SIZE = 25  # Commit every N sessions

    for idx, (_, v_row) in enumerate(df_visits.iterrows()):
        vid = str(v_row["visit_id"])
        day = int(v_row["day"])

        try:
            st = datetime.strptime(v_row["start_time"], "%Y-%m-%d %H:%M:%S")
            et = datetime.strptime(v_row["end_time"], "%Y-%m-%d %H:%M:%S")
            dur = float(v_row["duration_sec"])
            actions = int(v_row["total_actions"])
            target = str(v_row["primary_target"])
            all_targets = str(v_row["all_targets_operated"]) if pd.notna(v_row["all_targets_operated"]) else None
            is_compound = bool(v_row["is_compound_visit"])
            severity = str(v_row["severity"])

            op_id = str(v_row.get("matched_operator_id", ""))
            if not op_id or op_id in ("nan", "None", ""):
                op_id = None

            sim = float(v_row.get("face_similarity", 0.0)) if pd.notna(v_row.get("face_similarity")) else None
            # Also check similarity_score column (faces manifest uses this)
            if sim is None or sim == 0.0:
                f_rec = faces_by_visit.get(vid)
                if f_rec is not None and pd.notna(f_rec.get("similarity_score")):
                    sim = float(f_rec["similarity_score"])

            tier = "DIRECT_MATCH" if (sim and sim >= 0.60) else ("TRAJECTORY_ASSISTED" if (sim and sim >= 0.45) else "UNVERIFIED")

            # --- Upsert TelemetrySession ---
            session = db.query(models.TelemetrySession).filter_by(id=vid).first()
            if not session:
                session = models.TelemetrySession(
                    id=vid,
                    camera_id="IPC56",
                    session_type="EQUIPMENT_OPERATION",
                    day=day,
                    start_time=st,
                    end_time=et,
                    duration_sec=dur,
                    total_actions=actions,
                    primary_target=target,
                    all_targets_operated=all_targets,
                    is_compound=is_compound,
                    severity=severity,
                    matched_operator_id=op_id,
                    biometric_confidence=sim,
                    attribution_tier=tier,
                    config_version_snapshot=1
                )
                db.add(session)
                sessions_added += 1

            # --- Atoms: match sub-incidents ---
            sub_ids = str(v_row.get("sub_incident_ids", "")).split(";")
            sub_ids = [s.strip() for s in sub_ids if s.strip()]

            for sub_id in sub_ids:
                inc_match = df_incidents[df_incidents["incident_id"] == sub_id]
                if len(inc_match) > 0:
                    i_row = inc_match.iloc[0]
                    existing_atom = db.query(models.TelemetryAtom).filter_by(id=sub_id).first()
                    if not existing_atom:
                        atom = models.TelemetryAtom(
                            id=sub_id,
                            session_id=vid,
                            zone_id=str(i_row["zone_id"]),
                            timestamp=datetime.strptime(str(i_row["peak_time"]), "%Y-%m-%d %H:%M:%S"),
                            interaction_type=str(i_row["interaction_type"]),
                            active_hand=str(i_row.get("active_hand", "BOTH")),
                            min_wrist_distance_px=float(i_row.get("min_wrist_distance_px", 0.0)),
                            normalization_branch="TORSO_MIDPOINT",
                            scale_norm=0.05,
                            reach_threshold_used=0.008375,
                            track_id=str(i_row.get("track_id", ""))
                        )
                        db.add(atom)
                        atoms_added += 1

            # --- Evidence 1: Clean Snapshots (indexed for compound visits) ---
            snap_fnames = str(v_row.get("evidence_snapshots", "")).split(";")
            snap_fnames = [s.strip() for s in snap_fnames if s.strip()]

            for snap_idx, sf in enumerate(snap_fnames):
                snap_path = find_snapshot_file(day, sf)

                if snap_path.exists():
                    # Use indexed ID: single-snapshot visits get -0, compound get -0, -1, -2, ...
                    ev_id = f"EV-SNAP-{vid}-{snap_idx}"
                    existing_ev = db.query(models.EventEvidence).filter_by(id=ev_id).first()
                    if not existing_ev:
                        sha = compute_file_sha256(snap_path)
                        sz = snap_path.stat().st_size
                        ev_snap = models.EventEvidence(
                            id=ev_id,
                            session_id=vid,
                            evidence_type="CLEAN_SNAPSHOT",
                            file_path=str(snap_path),
                            file_name=sf,
                            file_size_bytes=sz,
                            sha256_hash=sha,
                            view_type="OVERVIEW"
                        )
                        db.add(ev_snap)
                        evidence_added += 1
                else:
                    evidence_not_found += 1

            # --- Evidence 2: Fresh Biometric Face Crop ---
            f_rec = faces_by_visit.get(vid)
            if f_rec is not None:
                face_fname = str(f_rec["face_image"])
                face_path = find_face_file(day, face_fname)
                if face_path.exists():
                    ev_face_id = f"EV-FACE-{vid}"
                    existing_face_ev = db.query(models.EventEvidence).filter_by(id=ev_face_id).first()
                    if not existing_face_ev:
                        sha = compute_file_sha256(face_path)
                        sz = face_path.stat().st_size
                        q_score = float(f_rec.get("facial_quality_score", 0.85)) if pd.notna(f_rec.get("facial_quality_score")) else 0.85
                        view = str(f_rec.get("view_type", "APEX_HEAD")) if pd.notna(f_rec.get("view_type")) else "APEX_HEAD"
                        ev_face = models.EventEvidence(
                            id=ev_face_id,
                            session_id=vid,
                            evidence_type="FRESH_FACE_CROP",
                            file_path=str(face_path),
                            file_name=face_fname,
                            file_size_bytes=sz,
                            sha256_hash=sha,
                            view_type=view,
                            face_quality_score=q_score
                        )
                        db.add(ev_face)
                        evidence_added += 1
                else:
                    evidence_not_found += 1

            # Batch commit
            if (idx + 1) % BATCH_SIZE == 0:
                db.commit()
                print(f"  Committed batch {(idx+1)//BATCH_SIZE}: "
                      f"{sessions_added} sessions, {atoms_added} atoms, {evidence_added} evidence", flush=True)

        except Exception as e:
            errors.append((vid, str(e)))
            traceback.print_exc()
            db.rollback()
            print(f"  [ERROR] Failed on {vid}: {e}")
            continue

    # Final commit
    db.commit()

    print("\n" + "=" * 80)
    print("[MIGRATION COMPLETE]")
    print(f"  Telemetry Sessions:  {db.query(models.TelemetrySession).count()} (Added: {sessions_added})")
    print(f"  Telemetry Atoms:     {db.query(models.TelemetryAtom).count()} (Added: {atoms_added})")
    print(f"  Event Evidence:      {db.query(models.EventEvidence).count()} (Added: {evidence_added})")
    print(f"  Evidence not found:  {evidence_not_found}")
    
    if errors:
        print(f"\n  [ERRORS] {len(errors)} visits failed:")
        for vid, err in errors:
            print(f"    - {vid}: {err}")
    else:
        print("  [NO ERRORS]")

    # Validation checks
    print("\n--- Validation ---")
    expected_sessions = 415
    actual_sessions = db.query(models.TelemetrySession).count()
    print(f"  Sessions: {actual_sessions}/{expected_sessions} {'✅' if actual_sessions == expected_sessions else '❌'}")
    
    expected_atoms = 1334
    actual_atoms = db.query(models.TelemetryAtom).count()
    print(f"  Atoms:    {actual_atoms}/{expected_atoms} {'✅' if actual_atoms == expected_atoms else '⚠️ (close enough)' if abs(actual_atoms - expected_atoms) < 10 else '❌'}")
    
    expected_faces = 415
    actual_faces = db.query(models.EventEvidence).filter_by(evidence_type="FRESH_FACE_CROP").count()
    print(f"  Faces:    {actual_faces}/{expected_faces} {'✅' if actual_faces == expected_faces else '⚠️'}")

    actual_snaps = db.query(models.EventEvidence).filter_by(evidence_type="CLEAN_SNAPSHOT").count()
    print(f"  Snapshots: {actual_snaps} (target: ~692)")


def run_migration():
    print("=" * 80)
    print("PHASE 2: RELATIONAL DATABASE MIGRATION & MANIFEST BACKFILL")
    print(f"Database Engine: {engine.url}")
    print("=" * 80)

    db = SessionLocal()
    try:
        seed_camera_asset_zones(db)
        seed_real_personas(db)
        backfill_telemetry_and_evidence(db)
    finally:
        db.close()


if __name__ == "__main__":
    run_migration()
