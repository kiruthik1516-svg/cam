"""Remove live detections that were stored twice (RTSP direct write + det_logger/API write).

Until 2026-11-18 the backend's RTSP worker inserted every live detection directly into the database AND
sent it through det_logger -> POST /api/detections. The pair looks like:
    direct row: source='live', event_id IS NULL
    API row:    source='live', event_id NOT NULL, same camera, same confidence, a few seconds later

This script matches each direct row to its API twin and, with --apply, moves the direct row's
unknown-person assignment and alerts onto the twin before deleting the direct row.

Default is a DRY RUN: it only prints what it would do.

    python scripts/cleanup_duplicate_live_detections.py            # dry run
    python scripts/cleanup_duplicate_live_detections.py --apply    # make the changes (one transaction)

Requires DATABASE_URL in the environment (or the repo .env, loaded by backend/config.py).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from sqlalchemy import text  # noqa: E402

import database  # noqa: E402

MATCH_SQL = """
WITH direct AS (
    SELECT id, camera_id, timestamp, round(confidence::numeric, 3) AS conf, unregistered_subject_id
    FROM detections
    WHERE source = 'live' AND event_id IS NULL
),
pairs AS (
    SELECT DISTINCT ON (d.id)
           d.id AS direct_id, a.id AS api_id,
           d.unregistered_subject_id AS direct_subject, a.unregistered_subject_id AS api_subject
    FROM direct d
    JOIN detections a
      ON a.source = 'live'
     AND a.event_id IS NOT NULL
     AND a.camera_id = d.camera_id
     AND round(a.confidence::numeric, 3) = d.conf
     AND a.timestamp BETWEEN d.timestamp - interval '15 seconds' AND d.timestamp + interval '15 seconds'
    ORDER BY d.id, abs(extract(epoch FROM a.timestamp - d.timestamp))
)
SELECT direct_id, api_id, direct_subject, api_subject FROM pairs
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="actually modify the database")
    args = parser.parse_args()

    engine = database.engine
    if engine.dialect.name != "postgresql":
        print(f"Refusing to run against {engine.dialect.name}; this script targets the PostgreSQL database.")
        return 2

    with engine.begin() as conn:
        pairs = conn.execute(text(MATCH_SQL)).mappings().all()
        total_direct = conn.execute(
            text("SELECT count(*) FROM detections WHERE source = 'live' AND event_id IS NULL")
        ).scalar()
        unmatched = total_direct - len(pairs)
        alerts = 0
        if pairs:
            alerts = conn.execute(
                text("SELECT count(*) FROM alerts WHERE detection_id = ANY(:ids)"),
                {"ids": [p["direct_id"] for p in pairs]},
            ).scalar()

        print(f"Direct-write live detections (event_id IS NULL): {total_direct}")
        print(f"  with an API twin (duplicates to remove):       {len(pairs)}")
        print(f"  without a twin (kept untouched):               {unmatched}")
        print(f"Alerts pointing at duplicates (moved to twin):   {alerts}")
        moves = sum(1 for p in pairs if p["direct_subject"] and not p["api_subject"])
        print(f"Unknown-person assignments moved to twin:        {moves}")

        if not args.apply:
            print("\nDRY RUN - nothing changed. Re-run with --apply to remove the duplicates.")
            return 0

        for p in pairs:
            if p["direct_subject"] and not p["api_subject"]:
                conn.execute(
                    text("UPDATE detections SET unregistered_subject_id = :s WHERE id = :a"),
                    {"s": p["direct_subject"], "a": p["api_id"]},
                )
            conn.execute(
                text("UPDATE alerts SET detection_id = :a WHERE detection_id = :d"),
                {"a": p["api_id"], "d": p["direct_id"]},
            )
        deleted = conn.execute(
            text("DELETE FROM detections WHERE id = ANY(:ids)"),
            {"ids": [p["direct_id"] for p in pairs]},
        ).rowcount
        print(f"\nDeleted {deleted} duplicate detections (committed).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
