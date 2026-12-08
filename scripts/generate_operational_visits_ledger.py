"""
Sentinel Surveillance Engine v2.5 - Operational Visits Consolidation
Generates the calibrated operational visit ledger for all 30 days.
Eliminates hovering false alarms (wrist distance <= 10 px), merges sequential
actions within a visit window (240s), unifies compound multi-asset actions,
and strictly protects all momentary micro-toggles (NO temporal dwell filtering).
"""

import os
import json
import pandas as pd
from pathlib import Path
from datetime import datetime

EVIDENCE_DIR = Path(r"D:\facial\incident_evidence_v2")
MASTER_MANIFEST = EVIDENCE_DIR / "Master_30Day_All_Incidents_Manifest.csv"
OUTPUT_VISITS_MANIFEST = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Manifest.csv"
OUTPUT_VISITS_SUMMARY = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Summary.json"

PHYSICAL_CONTACT_MAX_DIST_PX = 10.0  # Wrist must be within 10px of target (physical contact)
OPERATIONAL_VISIT_GAP_SEC = 240.0    # 4 minutes between actions to count as same visit


def generate_operational_visits():
    print(f"Loading master incident manifest from {MASTER_MANIFEST}...")
    df = pd.read_csv(MASTER_MANIFEST)
    df["dt"] = pd.to_datetime(df["start_time"])

    # Strict physical touch gate (no hovering hands) - NO temporal dwell filter
    df_touch = df[df["min_wrist_distance_px"] <= PHYSICAL_CONTACT_MAX_DIST_PX].sort_values(["day", "dt"]).reset_index(drop=True)
    print(f"Total raw incidents: {len(df)} -> Filtered to physical touches: {len(df_touch)}")

    all_visits = []
    daily_summaries = []

    for day in range(1, 31):
        day_df = df_touch[df_touch["day"] == day].sort_values("dt").reset_index(drop=True)
        day_visits = []
        cur_visit = []
        visit_idx = 1

        for _, row in day_df.iterrows():
            if not cur_visit:
                cur_visit.append(row)
            else:
                diff = (row["dt"] - cur_visit[-1]["dt"]).total_seconds()
                if diff <= OPERATIONAL_VISIT_GAP_SEC:
                    cur_visit.append(row)
                else:
                    # Finalize current visit
                    visit_rec = build_visit_record(cur_visit, day, visit_idx)
                    day_visits.append(visit_rec)
                    all_visits.append(visit_rec)
                    visit_idx += 1
                    cur_visit = [row]

        if cur_visit:
            visit_rec = build_visit_record(cur_visit, day, visit_idx)
            day_visits.append(visit_rec)
            all_visits.append(visit_rec)

        # Save daily visits manifest
        day_folder = EVIDENCE_DIR / f"day_{day:02d}"
        if day_folder.exists():
            day_csv_path = day_folder / f"Day{day:02d}_Operational_Visits.csv"
            day_v_df = pd.DataFrame(day_visits)
            day_v_df.to_csv(day_csv_path, index=False)

        # Calculate daily breakdown
        total_v = len(day_visits)
        compound_v = sum(1 for v in day_visits if v["is_compound_visit"])
        valves_v = sum(1 for v in day_visits if "Valves" in v["all_targets_operated"])
        power_v = sum(1 for v in day_visits if "Power" in v["all_targets_operated"])
        switch_v = sum(1 for v in day_visits if "Switch" in v["all_targets_operated"])

        daily_summaries.append({
            "day": day,
            "total_visits": total_v,
            "compound_visits": compound_v,
            "single_target_visits": total_v - compound_v,
            "valves_involved": valves_v,
            "main_power_involved": power_v,
            "yellow_switch_involved": switch_v
        })
        print(f"Day {day:02d}: {total_v:2d} operational visits ({compound_v} compound)")

    # Save Master Visits Manifest
    master_v_df = pd.DataFrame(all_visits)
    master_v_df.to_csv(OUTPUT_VISITS_MANIFEST, index=False)
    print(f"\n[OK] Master Visits Manifest saved to: {OUTPUT_VISITS_MANIFEST} ({len(master_v_df)} visits)")

    # Save Master Visits Forensic Summary
    summary_data = {
        "project": "Sentinel RO Plant Physical Surveillance Audit",
        "camera": "IPC56",
        "engine": "Engine v2.5 (Calibrated Physical Ground-Truth - Operational Visits)",
        "configuration": {
            "physical_contact_max_dist_px": PHYSICAL_CONTACT_MAX_DIST_PX,
            "operational_visit_gap_sec": OPERATIONAL_VISIT_GAP_SEC,
            "temporal_dwell_enforced": False,
            "momentary_micro_toggles_preserved": True
        },
        "total_days_audited": 30,
        "total_operational_visits": len(all_visits),
        "average_visits_per_day": round(len(all_visits) / 30.0, 2),
        "total_physical_actions_audited": len(df_touch),
        "daily_breakdown": daily_summaries
    }

    with open(OUTPUT_VISITS_SUMMARY, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)
    print(f"[OK] Master Visits Summary saved to: {OUTPUT_VISITS_SUMMARY}")


def build_visit_record(visit_actions, day: int, visit_idx: int) -> dict:
    t_start = visit_actions[0]["start_time"]
    t_end = visit_actions[-1]["end_time"]
    dt_start = visit_actions[0]["dt"]
    dt_end = visit_actions[-1]["dt"]

    dur_sec = max(1.0, (dt_end - dt_start).total_seconds())
    sub_ids = [x["incident_id"] for x in visit_actions]
    clips = [x["clip_filename"] for x in visit_actions]
    snaps = [x["snapshot_filename"] for x in visit_actions]

    zones = sorted(list(set(x["zone_name"] for x in visit_actions)))
    is_compound = len(zones) > 1

    # Determine primary target zone by action count
    zone_counts = {}
    for x in visit_actions:
        z = x["zone_name"]
        zone_counts[z] = zone_counts.get(z, 0) + 1
    primary_zone = max(zone_counts.keys(), key=lambda k: zone_counts[k])

    # Hand interactions
    hands = sorted(list(set(x["active_hand"] for x in visit_actions)))

    return {
        "visit_id": f"VISIT-D{day:02d}-{visit_idx:03d}",
        "day": day,
        "start_time": t_start,
        "end_time": t_end,
        "duration_sec": dur_sec,
        "total_actions": len(visit_actions),
        "primary_target": primary_zone,
        "all_targets_operated": " + ".join(zones),
        "is_compound_visit": is_compound,
        "active_hands": " / ".join(hands),
        "min_wrist_distance_px": min(x["min_wrist_distance_px"] for x in visit_actions),
        "severity": "CRITICAL",
        "sub_incident_ids": ";".join(sub_ids),
        "evidence_clips": ";".join(clips),
        "evidence_snapshots": ";".join(snaps)
    }


if __name__ == "__main__":
    generate_operational_visits()
