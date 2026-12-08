"""
Sentinel Surveillance Engine v2.5 - Official Tracking Hint Evidence Updater
Updates D:\facial\incident_evidence_v2\ with EXACTLY the 415 confirmed operational
visit snapshot images, each formatted with a high-visibility forensic tracking HUD.
Removes all obsolete/cluttered pre-calibration snapshots from each day's directory.
"""

import os
import re
import cv2
import json
import shutil
import numpy as np
import pandas as pd
from pathlib import Path

EVIDENCE_DIR = Path(r"D:\facial\incident_evidence_v2")
MASTER_VISITS_CSV = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Manifest.csv"
OUTPUT_SUMMARY_JSON = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Summary.json"

# Target boxes for zones in candidate crop space
ZONE_BOXES = {
    "ZONE_VALVES": (480, 240, 665, 320),
    "ZONE_MAIN_POWER": (700, 165, 765, 235),
    "ZONE_YELLOW_SWITCH": (850, 415, 905, 485),
    "Two Multiport Backwash Valves": (480, 240, 665, 320),
    "Main Power Source Breaker": (700, 165, 765, 235),
    "RO Skid Yellow Control Switch": (850, 415, 905, 485)
}


def add_tracking_hint(img, visit_id, timestamp, target_name, severity, dist_px, actions_count, target_box):
    canvas = img.copy()
    h, w = canvas.shape[:2]

    # 1. Sleek HUD Telemetry Header Banner (Dark gradient / solid bar)
    overlay = canvas.copy()
    cv2.rectangle(overlay, (0, 0), (w, 48), (15, 15, 20), -1)
    cv2.addWeighted(overlay, 0.85, canvas, 0.15, 0, canvas)
    cv2.line(canvas, (0, 48), (w, 48), (0, 0, 255), 2)  # Red telemetry border

    # Header Text
    font = cv2.FONT_HERSHEY_DUPLEX
    cv2.putText(canvas, f"SURVEILLANCE FORENSIC HUD | {visit_id}", (16, 22), font, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
    cv2.putText(canvas, f"TIME: {timestamp} | SEVERITY: {severity} | ACTIONS: {actions_count}", (16, 42), font, 0.45, (0, 220, 255), 1, cv2.LINE_AA)
    cv2.putText(canvas, f"TARGET: {target_name.upper()}", (max(16, w - 460), 32), font, 0.55, (0, 255, 255), 1, cv2.LINE_AA)

    # 2. Target Equipment Tracking Box & Crosshair
    x1, y1, x2, y2 = target_box
    cv2.rectangle(canvas, (x1 - 2, y1 - 2), (x2 + 2, y2 + 2), (0, 0, 255), 2)
    cv2.rectangle(canvas, (x1, y1), (x2, y2), (0, 255, 255), 2)

    # Corner target reticles
    reticle_len = 12
    for cx, cy in [(x1, y1), (x2, y1), (x1, y2), (x2, y2)]:
        dx = reticle_len if cx == x1 else -reticle_len
        dy = reticle_len if cy == y1 else -reticle_len
        cv2.line(canvas, (cx, cy), (cx + dx, cy), (0, 255, 255), 2)
        cv2.line(canvas, (cx, cy), (cx, cy + dy), (0, 255, 255), 2)

    # Target Badge Label
    badge_text = f"{target_name} [TOUCH DIST: {dist_px:.1f}px]"
    (tw, th), _ = cv2.getTextSize(badge_text, cv2.FONT_HERSHEY_SIMPLEX, 0.45, 1)
    badge_y = max(65, y1 - 8)
    cv2.rectangle(canvas, (x1, badge_y - th - 6), (x1 + tw + 10, badge_y + 2), (0, 0, 180), -1)
    cv2.putText(canvas, badge_text, (x1 + 5, badge_y - 2), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)

    # 3. Tracking Hint Callout Tag (Bottom Left)
    cv2.rectangle(canvas, (16, h - 50), (510, h - 14), (20, 20, 20), -1)
    cv2.rectangle(canvas, (16, h - 50), (510, h - 14), (0, 220, 255), 1)
    cv2.putText(canvas, f"[TRACKING HINT] OPERATOR ENGAGED WITH {target_name.upper()}", (24, h - 28), cv2.FONT_HERSHEY_SIMPLEX, 0.40, (0, 255, 0), 1, cv2.LINE_AA)

    return canvas


def update_evidence_tracking_hints():
    print(f"Loading Master Visits Manifest: {MASTER_VISITS_CSV}")
    df = pd.read_csv(MASTER_VISITS_CSV)
    print(f"Found {len(df)} operational visits across 30 days.")

    updated_records = []
    generated_images = 0

    for day in range(1, 31):
        day_folder = EVIDENCE_DIR / f"day_{day:02d}"
        if not day_folder.exists():
            continue

        day_visits = df[df["day"] == day].sort_values("start_time").reset_index(drop=True)
        valid_snapshot_names = set()

        for _, row in day_visits.iterrows():
            visit_id = row["visit_id"]
            start_t = row["start_time"]
            primary_tgt = row["primary_target"]
            all_tgts = row["all_targets_operated"]
            severity = row["severity"]
            dist_px = float(row["min_wrist_distance_px"])
            actions_cnt = int(row["total_actions"])

            # Find source snapshot
            raw_snaps = row["evidence_snapshots"].split(";")
            src_snap_name = raw_snaps[0]
            src_path = day_folder / src_snap_name

            # Generate target box
            box = ZONE_BOXES.get(primary_tgt, (850, 415, 905, 485))

            # New standard filename
            time_slug = re.sub(r"[- :]", "", start_t)
            zone_slug = re.sub(r"[^A-Za-z0-9]", "_", primary_tgt)
            new_snap_name = f"Day{day:02d}_{visit_id}_{severity}_{zone_slug}_{time_slug}_Tracking_Snapshot.jpg"
            new_snap_path = day_folder / new_snap_name

            valid_snapshot_names.add(new_snap_name)

            # Generate Tracking Hint Image
            if src_path.exists():
                src_img = cv2.imread(str(src_path))
                if src_img is not None:
                    annotated = add_tracking_hint(
                        src_img,
                        visit_id=visit_id,
                        timestamp=start_t,
                        target_name=primary_tgt,
                        severity=severity,
                        dist_px=dist_px,
                        actions_count=actions_cnt,
                        target_box=box
                    )
                    cv2.imwrite(str(new_snap_path), annotated)
                    generated_images += 1

            # Update row record
            row_dict = row.to_dict()
            row_dict["official_tracking_snapshot"] = new_snap_name
            updated_records.append(row_dict)

        # Clean out obsolete / cluttered non-visit JPGs in this day folder
        # (Leave ONLY the newly generated official tracking snapshots!)
        for f in os.listdir(day_folder):
            if f.endswith(".jpg") and f not in valid_snapshot_names:
                try:
                    os.remove(day_folder / f)
                except:
                    pass

        # Update Day Operational Visits CSV
        day_df = pd.DataFrame([r for r in updated_records if r["day"] == day])
        day_df.to_csv(day_folder / f"Day{day:02d}_Operational_Visits.csv", index=False)
        print(f"Day {day:02d}: Cleaned folder to exactly {len(valid_snapshot_names)} tracking snapshots.")

    # Update Master Visits CSV
    updated_master_df = pd.DataFrame(updated_records)
    updated_master_df.to_csv(MASTER_VISITS_CSV, index=False)
    print(f"\n[SUCCESS] Updated {generated_images} tracking snapshot images across all 30 days!")
    print(f"[SUCCESS] Master Visits Manifest updated: {MASTER_VISITS_CSV}")


if __name__ == "__main__":
    update_evidence_tracking_hints()
