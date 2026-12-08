"""
Sentinel Phase 2 - Backfill orphaned incidents as telemetry atoms.
613 incidents exist in All_Incidents_Manifest but aren't referenced in any visit's sub_incident_ids.
This script matches them to parent sessions by time-overlap and inserts them as atoms.
"""
import sys
from pathlib import Path
from datetime import datetime
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from database import SessionLocal
import models

EVIDENCE_DIR = REPO_ROOT / "incident_evidence_v2"
MASTER_VISITS_CSV = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Manifest.csv"
MASTER_INCIDENTS_CSV = EVIDENCE_DIR / "Master_30Day_All_Incidents_Manifest.csv"


def backfill_orphaned_atoms():
    df_visits = pd.read_csv(MASTER_VISITS_CSV)
    df_incidents = pd.read_csv(MASTER_INCIDENTS_CSV)

    # Collect all referenced sub_incident_ids
    referenced = set()
    for _, v in df_visits.iterrows():
        subs = str(v.get("sub_incident_ids", "")).split(";")
        referenced.update(s.strip() for s in subs if s.strip() and s.strip() != "nan")

    orphaned = df_incidents[~df_incidents["incident_id"].isin(referenced)].copy()
    print(f"Orphaned incidents to backfill: {len(orphaned)}")

    # Build visit time windows by day
    visits_by_day = {}
    for _, v in df_visits.iterrows():
        day = int(v["day"])
        vid = str(v["visit_id"])
        st = datetime.strptime(v["start_time"], "%Y-%m-%d %H:%M:%S")
        et = datetime.strptime(v["end_time"], "%Y-%m-%d %H:%M:%S")
        visits_by_day.setdefault(day, []).append((vid, st, et))

    db = SessionLocal()
    added = 0
    unmatched = 0
    BATCH = 50

    try:
        for _, i_row in orphaned.iterrows():
            inc_id = str(i_row["incident_id"])
            day = int(i_row["day"])
            peak = datetime.strptime(str(i_row["peak_time"]), "%Y-%m-%d %H:%M:%S")

            # Check if already exists
            if db.query(models.TelemetryAtom).filter_by(id=inc_id).first():
                continue

            # Find parent session: incident peak_time falls within [start_time, end_time]
            # If no exact overlap, find closest session on same day within +/- 60s
            parent_vid = None
            day_visits = visits_by_day.get(day, [])
            
            # Exact overlap
            for vid, st, et in day_visits:
                if st <= peak <= et:
                    parent_vid = vid
                    break
            
            # If no exact match, find closest within ±120s
            if parent_vid is None:
                best_dist = 999999
                for vid, st, et in day_visits:
                    dist = min(abs((peak - st).total_seconds()), abs((peak - et).total_seconds()))
                    if dist < best_dist:
                        best_dist = dist
                        parent_vid = vid
                if best_dist > 120:
                    parent_vid = None  # Too far, skip

            if parent_vid is None:
                unmatched += 1
                continue

            atom = models.TelemetryAtom(
                id=inc_id,
                session_id=parent_vid,
                zone_id=str(i_row["zone_id"]),
                timestamp=peak,
                interaction_type=str(i_row["interaction_type"]),
                active_hand=str(i_row.get("active_hand", "BOTH")),
                min_wrist_distance_px=float(i_row.get("min_wrist_distance_px", 0.0)),
                normalization_branch="TORSO_MIDPOINT",
                scale_norm=0.05,
                reach_threshold_used=0.008375,
                track_id=str(i_row.get("track_id", ""))
            )
            db.add(atom)
            added += 1

            if added % BATCH == 0:
                db.commit()
                print(f"  Committed {added} orphaned atoms...", flush=True)

        db.commit()
        total = db.query(models.TelemetryAtom).count()
        print(f"\n[ORPHAN BACKFILL COMPLETE]")
        print(f"  Added: {added}")
        print(f"  Unmatched (no parent session): {unmatched}")
        print(f"  Total atoms in DB: {total}")
    finally:
        db.close()


if __name__ == "__main__":
    backfill_orphaned_atoms()
