"""
Sentinel Industrial AI - Phase 0: Golden Parity Replay Harness
Freezes, verifies, and protects the 415 confirmed operational ground-truth visits
across all 30 days of CCTV surveillance auditing.

Commands:
  python scripts/verify_golden_parity.py --mode init
    Freezes current 415 verified visits into data/golden_parity_baseline_hash.json

  python scripts/verify_golden_parity.py --mode verify
    Runs zero-regression parity assertion against the frozen baseline.
    Returns exit code 0 on parity, exit code 1 on regression.
"""

import os
import sys
import json
import hashlib
import argparse
from pathlib import Path
from typing import Dict, Any, List
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = REPO_ROOT / "incident_evidence_v2"
MASTER_VISITS_CSV = EVIDENCE_DIR / "Master_30Day_Operational_Visits_Manifest.csv"
MASTER_FACES_CSV = EVIDENCE_DIR / "Master_30Day_Trigger_Faces_Manifest.csv"
BASELINE_HASH_PATH = REPO_ROOT / "data" / "golden_parity_baseline_hash.json"

EXPECTED_DAILY_COUNTS = {
    1: 8, 2: 13, 3: 11, 4: 9, 5: 9, 6: 4, 7: 15, 8: 16, 9: 15, 10: 18,
    11: 17, 12: 16, 13: 9, 14: 5, 15: 25, 16: 17, 17: 13, 18: 22, 19: 13, 20: 5,
    21: 15, 22: 15, 23: 17, 24: 26, 25: 20, 26: 11, 27: 11, 28: 11, 29: 14, 30: 15
}
TOTAL_EXPECTED_VISITS = 415


def compute_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_manifest_fingerprints(df_visits: pd.DataFrame, df_faces: pd.DataFrame) -> Dict[str, Any]:
    """Generates deterministic cryptographic fingerprints for visits and biometric faces."""
    # Ensure consistent sorting
    df_visits = df_visits.sort_values(["day", "start_time", "visit_id"]).reset_index(drop=True)
    df_faces = df_faces.sort_values(["day", "start_time", "visit_id"]).reset_index(drop=True)

    visit_records = []
    for _, row in df_visits.iterrows():
        visit_records.append({
            "visit_id": str(row["visit_id"]),
            "day": int(row["day"]),
            "start_time": str(row["start_time"]),
            "end_time": str(row["end_time"]),
            "primary_target": str(row["primary_target"]),
            "severity": str(row["severity"]),
            "is_compound": bool(row.get("is_compound_visit", False)),
            "operator_id": str(row.get("matched_operator_id", ""))
        })

    face_records = []
    for _, row in df_faces.iterrows():
        face_records.append({
            "visit_id": str(row["visit_id"]),
            "day": int(row["day"]),
            "face_image": str(row["face_image"]),
            "view_type": str(row["view_type"]),
            "matched_operator_id": str(row["matched_operator_id"]),
            "is_fresh_raw": bool(row.get("is_fresh_raw_image", True))
        })

    canonical_visits_str = json.dumps(visit_records, sort_keys=True)
    canonical_faces_str = json.dumps(face_records, sort_keys=True)

    visits_hash = compute_sha256(canonical_visits_str)
    faces_hash = compute_sha256(canonical_faces_str)
    combined_hash = compute_sha256(visits_hash + faces_hash)

    daily_counts = df_visits["day"].value_counts().to_dict()
    daily_counts = {int(k): int(v) for k, v in sorted(daily_counts.items())}

    return {
        "combined_hash": combined_hash,
        "visits_hash": visits_hash,
        "faces_hash": faces_hash,
        "total_visits": len(df_visits),
        "total_face_crops": len(df_faces),
        "daily_counts": daily_counts,
        "visits": visit_records,
        "faces": face_records
    }


def verify_disk_assets() -> Dict[str, Any]:
    """Verifies that all 415 snapshots and 415 fresh face crops exist on disk with non-zero size."""
    missing_snaps = []
    missing_faces = []
    corrupt_files = []

    for day in range(1, 31):
        day_dir = EVIDENCE_DIR / f"day_{day:02d}"
        faces_dir = day_dir / "faces"
        expected = EXPECTED_DAILY_COUNTS[day]

        snaps = list(day_dir.glob("*_Snapshot.jpg"))
        faces = list(faces_dir.glob("*_Face.jpg"))

        if len(snaps) != expected:
            missing_snaps.append(f"Day {day:02d}: found {len(snaps)}/{expected} snapshots")
        if len(faces) != expected:
            missing_faces.append(f"Day {day:02d}: found {len(faces)}/{expected} faces")

        for s in snaps:
            if s.stat().st_size == 0:
                corrupt_files.append(str(s))
        for f in faces:
            if f.stat().st_size == 0:
                corrupt_files.append(str(f))

    return {
        "missing_snaps": missing_snaps,
        "missing_faces": missing_faces,
        "corrupt_files": corrupt_files,
        "valid": len(missing_snaps) == 0 and len(missing_faces) == 0 and len(corrupt_files) == 0
    }


def init_baseline():
    print("=" * 80)
    print("PHASE 0: FREEZING GOLDEN PARITY BASELINE (415 VISITS)")
    print("=" * 80)

    if not MASTER_VISITS_CSV.exists() or not MASTER_FACES_CSV.exists():
        print(f"[FATAL] Master manifests not found: {MASTER_VISITS_CSV}")
        sys.exit(1)

    df_v = pd.read_csv(MASTER_VISITS_CSV)
    df_f = pd.read_csv(MASTER_FACES_CSV)

    if len(df_v) != TOTAL_EXPECTED_VISITS or len(df_f) != TOTAL_EXPECTED_VISITS:
        print(f"[FATAL] Manifest rows count mismatch: visits={len(df_v)}, faces={len(df_f)}, expected={TOTAL_EXPECTED_VISITS}")
        sys.exit(1)

    print(f"Checking disk assets across all 30 days...")
    asset_check = verify_disk_assets()
    if not asset_check["valid"]:
        print(f"[FATAL] Missing or corrupt disk assets: {asset_check}")
        sys.exit(1)
    print("[OK] All 415 snapshots and 415 fresh face crops verified on disk.")

    fingerprints = compute_manifest_fingerprints(df_v, df_f)
    print(f"[OK] Daily counts verified across all 30 days:")
    for d, c in fingerprints["daily_counts"].items():
        assert c == EXPECTED_DAILY_COUNTS[d], f"Day {d} count {c} != {EXPECTED_DAILY_COUNTS[d]}"
    print(f"     All 30 days match expected distribution perfectly.")

    print(f"\nCryptographic Hashes:")
    print(f"  Visits Hash:   {fingerprints['visits_hash']}")
    print(f"  Faces Hash:    {fingerprints['faces_hash']}")
    print(f"  Combined Hash: {fingerprints['combined_hash']}")

    baseline_data = {
        "version": "1.0.0",
        "description": "Sentinel Golden Parity Baseline - 415 Confirmed Ground-Truth Operational Visits",
        "created_at": pd.Timestamp.now().isoformat(),
        "total_expected_visits": TOTAL_EXPECTED_VISITS,
        "combined_hash": fingerprints["combined_hash"],
        "visits_hash": fingerprints["visits_hash"],
        "faces_hash": fingerprints["faces_hash"],
        "expected_daily_counts": EXPECTED_DAILY_COUNTS,
        "visits": fingerprints["visits"],
        "faces": fingerprints["faces"]
    }

    BASELINE_HASH_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(BASELINE_HASH_PATH, "w", encoding="utf-8") as f:
        json.dump(baseline_data, f, indent=2)

    print(f"\n[SUCCESS] Golden parity baseline frozen to: {BASELINE_HASH_PATH}")
    print("=" * 80)


def verify_baseline():
    print("=" * 80)
    print("PHASE 0: VERIFYING ZERO-REGRESSION GOLDEN PARITY GATE")
    print("=" * 80)

    if not BASELINE_HASH_PATH.exists():
        print(f"[FATAL] Baseline file does not exist: {BASELINE_HASH_PATH}")
        print("Run 'python scripts/verify_golden_parity.py --mode init' first.")
        sys.exit(1)

    with open(BASELINE_HASH_PATH, "r", encoding="utf-8") as f:
        baseline = json.load(f)

    df_v = pd.read_csv(MASTER_VISITS_CSV)
    df_f = pd.read_csv(MASTER_FACES_CSV)

    fingerprints = compute_manifest_fingerprints(df_v, df_f)

    # 1. Total Count Assertion
    passed = True
    if fingerprints["total_visits"] != baseline["total_expected_visits"]:
        print(f"[FAIL] Total visits mismatch: {fingerprints['total_visits']} vs expected {baseline['total_expected_visits']}")
        passed = False
    else:
        print(f"[PASS] Total visits: {fingerprints['total_visits']} / {baseline['total_expected_visits']}")

    if fingerprints["total_face_crops"] != baseline["total_expected_visits"]:
        print(f"[FAIL] Total face crops mismatch: {fingerprints['total_face_crops']} vs expected {baseline['total_expected_visits']}")
        passed = False
    else:
        print(f"[PASS] Total face crops: {fingerprints['total_face_crops']} / {baseline['total_expected_visits']}")

    # 2. Daily Counts Assertion
    for d, exp_c in baseline["expected_daily_counts"].items():
        act_c = fingerprints["daily_counts"].get(int(d), 0)
        if act_c != exp_c:
            print(f"[FAIL] Day {d:02d} count mismatch: actual={act_c}, expected={exp_c}")
            passed = False
    if passed:
        print(f"[PASS] Daily visit distribution across all 30 days matches 100%.")

    # 3. Hash Verification
    if fingerprints["combined_hash"] != baseline["combined_hash"]:
        print(f"[WARN] Combined hash divergence detected!")
        print(f"  Current:  {fingerprints['combined_hash']}")
        print(f"  Baseline: {baseline['combined_hash']}")
        # Compare individual visits
        b_visits = {v["visit_id"]: v for v in baseline["visits"]}
        c_visits = {v["visit_id"]: v for v in fingerprints["visits"]}

        diff_count = 0
        for vid, bv in b_visits.items():
            if vid not in c_visits:
                print(f"  [MISSING VISIT] {vid}")
                diff_count += 1
            else:
                cv = c_visits[vid]
                if bv != cv:
                    print(f"  [DIVERGENCE] {vid}: baseline={bv} vs current={cv}")
                    diff_count += 1
        if diff_count > 0:
            passed = False
    else:
        print(f"[PASS] Cryptographic SHA-256 fingerprint exact match (Zero Regression).")

    # 4. Disk Assets Check
    asset_check = verify_disk_assets()
    if not asset_check["valid"]:
        print(f"[FAIL] Disk assets validation failed: {asset_check}")
        passed = False
    else:
        print(f"[PASS] All 415 snapshots and 415 fresh face crops verified on disk.")

    print("-" * 80)
    if passed:
        print("[GATE 0 PASSED] Golden Parity Verified. System is safe for Phase 1 refactoring.")
        print("=" * 80)
        sys.exit(0)
    else:
        print("[GATE 0 FAILED] Regression detected against baseline!")
        print("=" * 80)
        sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Sentinel Phase 0 Golden Parity Harness")
    parser.add_argument("--mode", choices=["init", "verify"], default="verify", help="Mode: init or verify")
    args = parser.parse_args()

    if args.mode == "init":
        init_baseline()
    else:
        verify_baseline()
