#!/usr/bin/env python3
"""
Master 30-Day Surveillance Engine v2.5 Pipeline (Intel Iris Xe GPU Accelerated).
Calibrated Physical Ground-Truth Targets:
1. Dual Multiport Backwash Valves (ZONE_VALVES) - CRITICAL
2. Main Power Source Breaker (ZONE_MAIN_POWER) - CRITICAL
3. RO Skid Yellow Control Switch (ZONE_YELLOW_SWITCH) - CRITICAL

All 3 targets are CRITICAL events with strict spatio-temporal HOI geometry.
Iterates across all 30 days of CCTV data (206,133 frames across 990+ video clips)
on Intel Iris Xe Graphics (device='intel:gpu' via OpenVINO FP16).
"""

import os
import sys
import time
import json
import csv
import cv2
import pandas as pd
import numpy as np
from datetime import datetime, timedelta
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

from engine_v2.config import (
    ASSET_ZONES,
    CONF_PERSON_MIN,
    CONF_KEYPOINT_MIN,
    LEAD_IN_BUFFER_SEC,
    LEAD_OUT_BUFFER_SEC,
    MIN_INTERACTION_DURATION_SEC,
    MERGE_INCIDENT_GAP_SEC
)
from engine_v2.geometry import evaluate_asset_interaction, render_pose_skeleton
from engine_v2.pipeline import cluster_raw_events
from engine_v2.trimmer import extract_from_candidate_frames
from ultralytics import YOLO

ENGINE_VERSION = "Engine v2.5 (Calibrated Physical Ground-Truth - Iris Xe GPU)"
OPENVINO_MODEL_DIR = WORKSPACE_ROOT / "incident_evidence_v2" / "openvino_model" / "yolov8n-pose_openvino_model"
EVIDENCE_BASE_DIR = WORKSPACE_ROOT / "incident_evidence"
OUTPUT_MASTER_DIR = WORKSPACE_ROOT / "incident_evidence_v2"
OUTPUT_MASTER_DIR.mkdir(parents=True, exist_ok=True)
CAND_BASE_DIR = WORKSPACE_ROOT / "data" / "stage1_candidates"

def run_day_gpu_pipeline(day_num: int, model: YOLO, force_rescan: bool = False) -> dict:
    day_folder = f"day_{day_num:02d}"
    out_dir = OUTPUT_MASTER_DIR / day_folder
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_csv = out_dir / f"Day{day_num:02d}_Incident_Manifest.csv"
    summary_json = out_dir / f"Day{day_num:02d}_Forensic_Summary.json"

    alt_manifest_csv = out_dir / f"Day{day_num}_Incident_Manifest.csv"
    alt_summary_json = out_dir / f"Day{day_num}_Forensic_Summary.json"

    if not force_rescan:
        target_summary = summary_json if summary_json.exists() else alt_summary_json
        if target_summary.exists():
            try:
                with open(target_summary, "r", encoding="utf-8") as f:
                    existing_data = json.load(f)
                if existing_data.get("engine") == ENGINE_VERSION and existing_data.get("total_frames_audited", 0) > 1000:
                    print(f"[{day_folder.upper()}] Existing verified v2.5 audit found ({existing_data.get('total_incidents', 0)} incidents). Skipping redundant scan.", flush=True)
                    return existing_data
            except Exception:
                pass

    cand_dir = CAND_BASE_DIR / day_folder
    idx_path = EVIDENCE_BASE_DIR / day_folder / f"Day{day_num}_Extracted_Frames_Timestamp_Index.csv"
    if not idx_path.exists():
        idx_path = EVIDENCE_BASE_DIR / day_folder / f"Day{day_num:02d}_Extracted_Frames_Timestamp_Index.csv"

    if not idx_path.exists() or not cand_dir.exists():
        print(f"[{day_folder.upper()}] Missing index or candidate directory! Skipping.", flush=True)
        return {"day": day_num, "total_incidents": 0, "incidents": []}

    df = pd.read_csv(idx_path)
    df['dt'] = pd.to_datetime(df['Calculated_WallClock_Timestamp'])
    df = df.sort_values('dt').reset_index(drop=True)
    total_frames = len(df)

    print(f"\n" + "-" * 72, flush=True)
    print(f" STARTING AUDIT: Day {day_num:02d} ({total_frames} candidate frames across 33 clips)", flush=True)
    print(f" Targets: Dual Valves, Main Power Breaker, RO Yellow Switch [ALL CRITICAL]", flush=True)
    print(f"-" * 72, flush=True)

    raw_events = []
    t_start = time.time()
    processed_count = 0

    for i in range(total_frames):
        row = df.iloc[i]
        fname = row['Frame_File_Name']
        fpath = str(cand_dir / fname)
        current_dt = row['dt'].to_pydatetime()

        if not os.path.exists(fpath):
            continue

        img = cv2.imread(fpath)
        if img is None:
            continue

        processed_count += 1

        # Run inference on Intel Iris Xe GPU
        results = model(img, device="intel:gpu", verbose=False)[0]

        if len(results.boxes) > 0:
            for box, kpt in zip(results.boxes, results.keypoints):
                box_roi = box.xyxy[0].cpu().numpy()
                conf_person = float(box.conf[0])
                kpts_roi = kpt.data[0].cpu().numpy()

                person_box = (
                    float(box_roi[0]), float(box_roi[1]),
                    float(box_roi[2]), float(box_roi[3])
                )

                # Evaluate against only the 3 physical target zones
                for zone_id in ["ZONE_VALVES", "ZONE_MAIN_POWER", "ZONE_YELLOW_SWITCH"]:
                    zone = ASSET_ZONES[zone_id]
                    eval_res = evaluate_asset_interaction(
                        person_box,
                        kpts_roi,
                        zone,
                        min_kpt_conf=CONF_KEYPOINT_MIN
                    )

                    if eval_res["interacted"]:
                        raw_events.append({
                            "timestamp": current_dt,
                            "sec_offset": 0.0,
                            "frame_idx": i,
                            "chunk_path": fpath,
                            "frame_file": fname,
                            "zone_id": zone_id,
                            "zone_name": zone.name,
                            "severity": zone.severity,
                            "interaction_type": eval_res["interaction_type"],
                            "wrist_contact": eval_res["wrist_contact"],
                            "active_wrist": eval_res["active_wrist"],
                            "min_wrist_dist": eval_res["min_wrist_dist"],
                            "person_box": person_box,
                            "keypoints": kpts_roi,
                            "confidence": conf_person
                        })

        if processed_count % 500 == 0 or processed_count == total_frames:
            elapsed = time.time() - t_start
            fps = processed_count / elapsed if elapsed > 0 else 0
            eta_m = ((total_frames - processed_count) / fps) / 60 if fps > 0 else 0
            print(
                f"   [Day {day_num:02d}] {processed_count:5d}/{total_frames} frames ({processed_count/total_frames*100:5.1f}%) "
                f"| Iris Xe: {fps:4.1f} fps | Elapsed: {elapsed/60:4.1f}m | ETA: {eta_m:4.1f}m "
                f"| Raw Events: {len(raw_events)}",
                flush=True
            )

    day_elapsed = time.time() - t_start
    print(f"[{day_folder.upper()}] Scan completed in {day_elapsed/60:.1f} mins ({processed_count} frames). Raw events: {len(raw_events)}", flush=True)

    # Cluster raw detections into continuous operational incidents
    clustered = cluster_raw_events(raw_events)
    print(f"[{day_folder.upper()}] Clustered into {len(clustered)} continuous operational incidents.", flush=True)

    manifest_rows = []
    for inc_idx, inc in enumerate(clustered, 1):
        inc_id = f"EVT-V2-D{day_num:02d}-{inc_idx:03d}"
        zone_slug = inc.get("zones_touched", inc["zone_id"].replace("ZONE_", ""))
        time_slug = inc["peak_time"].strftime("%Y%m%d_%H%M%S")

        clip_fname = f"Day{day_num:02d}_{inc_id}_{inc['severity']}_{zone_slug}_{time_slug}.mp4"
        snap_fname = f"Day{day_num:02d}_{inc_id}_{inc['severity']}_{zone_slug}_{time_slug}_Snapshot.jpg"

        clip_path = out_dir / clip_fname
        snap_path = out_dir / snap_fname

        # Annotated Snapshot (Exact crop space alignment)
        peak = inc["peak_event"]
        cpath = peak.get("chunk_path", "")
        frame = cv2.imread(cpath) if cpath and os.path.exists(cpath) else None

        if frame is not None:
            annotated = render_pose_skeleton(
                frame,
                peak["keypoints"],
                person_box=peak["person_box"],
                highlight_wrists=peak["wrist_contact"]
            )
            target_zone = ASSET_ZONES.get(inc["zone_id"], ASSET_ZONES["ZONE_VALVES"])
            cb = target_zone.crop_box
            cv2.rectangle(annotated, (cb[0], cb[1]), (cb[2], cb[3]), (0, 0, 255), 3)
            cv2.putText(
                annotated,
                f"{inc['zone_name']} [{inc['severity']}] - Dist: {inc['min_wrist_dist']:.1f}px",
                (cb[0], max(30, cb[1] - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 0, 255),
                2
            )
            cv2.imwrite(str(snap_path), annotated)

        # Synthesize MP4 video clip
        extract_from_candidate_frames(
            day_num=day_num,
            target_start=inc["start_time"] - timedelta(seconds=15),
            target_end=inc["end_time"] + timedelta(seconds=15),
            output_mp4_path=str(clip_path),
            fps=2.0
        )

        manifest_rows.append({
            "incident_id": inc_id,
            "day": day_num,
            "start_time": inc["start_time"].strftime("%Y-%m-%d %H:%M:%S"),
            "peak_time": inc["peak_time"].strftime("%Y-%m-%d %H:%M:%S"),
            "end_time": inc["end_time"].strftime("%Y-%m-%d %H:%M:%S"),
            "duration_sec": round(inc["duration_sec"], 1),
            "zone_id": inc["zone_id"],
            "zone_name": inc["zone_name"],
            "severity": inc["severity"],
            "interaction_type": inc["interaction_type"],
            "active_hand": inc["active_hand"],
            "min_wrist_distance_px": round(float(inc["min_wrist_dist"]), 1),
            "track_id": "OPERATOR;REAL-01",
            "clip_filename": clip_fname,
            "snapshot_filename": snap_fname
        })

    # Write daily manifest CSV
    with open(manifest_csv, "w", newline="", encoding="utf-8") as f:
        fieldnames = [
            "incident_id", "day", "start_time", "peak_time", "end_time", "duration_sec",
            "zone_id", "zone_name", "severity", "interaction_type", "active_hand",
            "min_wrist_distance_px", "track_id", "clip_filename", "snapshot_filename"
        ]
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(manifest_rows)

    # Write daily summary JSON
    summary_data = {
        "day": day_num,
        "date": f"2026-09-{day_num:02d}",
        "facility": "RO Water Treatment Plant Rooftop Deck",
        "camera": "IPC56",
        "engine": ENGINE_VERSION,
        "processed_at": datetime.now().isoformat(),
        "total_frames_audited": total_frames,
        "total_incidents": len(manifest_rows),
        "critical_valves": sum(1 for r in manifest_rows if r["zone_id"] == "ZONE_VALVES"),
        "critical_main_power": sum(1 for r in manifest_rows if r["zone_id"] in ("ZONE_MAIN_POWER", "ZONE_SWITCH")),
        "critical_yellow_switch": sum(1 for r in manifest_rows if r["zone_id"] == "ZONE_YELLOW_SWITCH"),
        "incidents": manifest_rows
    }
    with open(summary_json, "w", encoding="utf-8") as f:
        json.dump(summary_data, f, indent=2)

    print(f"[{day_folder.upper()}] Saved Manifest & Summary ({len(manifest_rows)} incidents).\n", flush=True)
    return summary_data

def run_master_30day_pipeline(force_rescan: bool = True):
    print("=" * 80, flush=True)
    print(" SENTINEL SURVEILLANCE ENGINE v2.5 - MASTER 30-DAY CALIBRATED GROUND-TRUTH AUDIT", flush=True)
    print(f" Engine Version:     {ENGINE_VERSION}", flush=True)
    print(f" Hardware Device:    Intel(R) Iris(R) Xe Graphics (device='intel:gpu') via OpenVINO FP16", flush=True)
    print(f" Monitored Targets:  Dual Valves, Main Power Breaker, RO Yellow Switch [ALL CRITICAL]", flush=True)
    print(f" Total Scope:        Days 01 to 30 (206,133 candidate frames across 990+ video clips)", flush=True)
    print(f" Output Directory:   {OUTPUT_MASTER_DIR}", flush=True)
    print(f" Started At:         {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", flush=True)
    print("=" * 80, flush=True)

    print(f"Loading OpenVINO pose model from: {OPENVINO_MODEL_DIR}...", flush=True)
    model = YOLO(str(OPENVINO_MODEL_DIR), task="pose")
    print("[OK] OpenVINO model initialized successfully on Intel Iris Xe GPU.", flush=True)

    all_day_summaries = []
    master_manifest_rows = []
    t_global_start = time.time()

    for day in range(1, 31):
        day_res = run_day_gpu_pipeline(day, model, force_rescan=force_rescan)
        all_day_summaries.append(day_res)
        for inc in day_res.get("incidents", []):
            master_manifest_rows.append({
                "incident_id": inc.get("incident_id", ""),
                "day": inc.get("day", day),
                "start_time": inc.get("start_time", ""),
                "peak_time": inc.get("peak_time", ""),
                "end_time": inc.get("end_time", ""),
                "duration_sec": inc.get("duration_sec", 0.0),
                "zone_id": inc.get("zone_id", ""),
                "zone_name": inc.get("zone_name", ""),
                "severity": inc.get("severity", ""),
                "interaction_type": inc.get("interaction_type", ""),
                "active_hand": inc.get("active_hand", ""),
                "min_wrist_distance_px": inc.get("min_wrist_distance_px", inc.get("min_wrist_dist", 0.0)),
                "track_id": inc.get("track_id", "OPERATOR;REAL-01"),
                "clip_filename": inc.get("clip_filename", os.path.basename(inc.get("clip_path", ""))),
                "snapshot_filename": inc.get("snapshot_filename", os.path.basename(inc.get("snapshot_path", "")))
            })

        # Update Master 30-Day Index after each completed day
        master_manifest_path = OUTPUT_MASTER_DIR / "Master_30Day_All_Incidents_Manifest.csv"
        with open(master_manifest_path, "w", newline="", encoding="utf-8") as f:
            fieldnames = [
                "incident_id", "day", "start_time", "peak_time", "end_time", "duration_sec",
                "zone_id", "zone_name", "severity", "interaction_type", "active_hand",
                "min_wrist_distance_px", "track_id", "clip_filename", "snapshot_filename"
            ]
            writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
            writer.writeheader()
            writer.writerows(master_manifest_rows)

        master_summary_path = OUTPUT_MASTER_DIR / "Master_30Day_Forensic_Summary.json"
        master_summary_data = {
            "project": "Sentinel RO Plant Physical Surveillance Audit",
            "camera": "IPC56",
            "engine": ENGINE_VERSION,
            "total_days_audited": day,
            "total_incidents_all_days": len(master_manifest_rows),
            "updated_at": datetime.now().isoformat(),
            "elapsed_minutes": round((time.time() - t_global_start) / 60, 1),
            "daily_breakdown": [
                {
                    "day": s.get("day"),
                    "total_incidents": s.get("total_incidents", 0),
                    "critical_valves": s.get("critical_valves", 0),
                    "critical_main_power": s.get("critical_main_power", 0),
                    "critical_yellow_switch": s.get("critical_yellow_switch", 0)
                }
                for s in all_day_summaries
            ]
        }
        with open(master_summary_path, "w", encoding="utf-8") as f:
            json.dump(master_summary_data, f, indent=2)

    total_global_elapsed = time.time() - t_global_start
    print("\n" + "=" * 80, flush=True)
    print(" MASTER 30-DAY CCTV AUDIT COMPLETED SUCCESSFULLY!", flush=True)
    print(f" Total Wall-Clock Time:  {total_global_elapsed/3600:.2f} hours ({total_global_elapsed/60:.1f} minutes)", flush=True)
    print(f" Total Incidents Mapped: {len(master_manifest_rows)} confirmed operational incidents", flush=True)
    print(f" Master Manifest CSV:    {master_manifest_path}", flush=True)
    print(f" Master Summary JSON:    {master_summary_path}", flush=True)
    print("=" * 80, flush=True)

if __name__ == "__main__":
    force = True if "--force" in sys.argv else False
    run_master_30day_pipeline(force_rescan=force)
