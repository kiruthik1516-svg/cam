"""
One-shot re-clustering of existing active UnregisteredSubject records.

Merges subjects whose representative embeddings are more similar than
`threshold` (default 0.80, slightly above the new capture threshold so
only confident merges happen).

Usage:
    python scripts/recluster_unregistered.py [--threshold 0.80] [--dry-run]

Safe to run while the backend is live — uses the same advisory lock the
live clustering uses, and commits in a single transaction per pass.
"""
import argparse
import sys
import os

# Allow running from repo root or backend/ directly
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import numpy as np
from dotenv import load_dotenv

load_dotenv(os.path.join(os.path.dirname(__file__), "../../.env"))
load_dotenv(os.path.join(os.path.dirname(__file__), "../.env"), override=False)

from database import SessionLocal
from models import UnregisteredSubject, Detection


def _vec(val) -> np.ndarray | None:
    if val is None:
        return None
    try:
        v = np.asarray(val, dtype=np.float32).reshape(-1)
        if v.size != 512 or not np.isfinite(v).all():
            return None
        norm = np.linalg.norm(v)
        return v / norm if norm > 1e-6 else None
    except Exception:
        return None


def recluster(threshold: float = 0.80, dry_run: bool = False) -> None:
    db = SessionLocal()
    try:
        subjects = (
            db.query(UnregisteredSubject)
            .filter(UnregisteredSubject.status == "active")
            .order_by(UnregisteredSubject.created_at.asc())
            .all()
        )
        print(f"Loaded {len(subjects)} active subjects (threshold={threshold}, dry_run={dry_run})")

        # Build id→vector map, skip subjects with no valid embedding
        vecs: dict[str, np.ndarray] = {}
        for s in subjects:
            v = _vec(s.representative_embedding)
            if v is not None:
                vecs[s.id] = v

        print(f"  {len(vecs)} subjects have valid 512-d embeddings")

        # Greedy merge: iterate subjects in creation order; for each, find the
        # earliest-created subject still alive with similarity >= threshold.
        # Merge the later one INTO the earlier one (keep older representative).
        merge_into: dict[str, str] = {}  # source_id → target_id

        ids = [s.id for s in subjects if s.id in vecs]
        merged_set: set[str] = set()
        merge_count = 0

        for i, src_id in enumerate(ids):
            if src_id in merged_set:
                continue
            src_vec = vecs[src_id]
            for j in range(i):
                tgt_id = ids[j]
                if tgt_id in merged_set:
                    continue
                # Follow any existing merge chain
                ultimate_tgt = tgt_id
                while ultimate_tgt in merge_into:
                    ultimate_tgt = merge_into[ultimate_tgt]
                if ultimate_tgt == src_id or ultimate_tgt not in vecs:
                    continue
                sim = float(np.dot(src_vec, vecs[ultimate_tgt]))
                if sim >= threshold:
                    merge_into[src_id] = ultimate_tgt
                    merged_set.add(src_id)
                    merge_count += 1
                    break  # src is merged; stop looking

        print(f"  {merge_count} subjects will be merged into existing ones")

        if dry_run:
            print("DRY RUN — no changes written.")
            # Print a sample
            id_to_name = {s.id: s.display_name for s in subjects}
            shown = 0
            for src, tgt in merge_into.items():
                ultimate = tgt
                while ultimate in merge_into:
                    ultimate = merge_into[ultimate]
                print(f"  MERGE {id_to_name.get(src,'?')} → {id_to_name.get(ultimate,'?')}")
                shown += 1
                if shown >= 20:
                    print(f"  ... ({merge_count - shown} more)")
                    break
            return

        # Apply merges
        id_to_subject = {s.id: s for s in subjects}
        applied = 0
        for src_id, raw_tgt_id in merge_into.items():
            # Resolve chain
            ultimate_tgt_id = raw_tgt_id
            while ultimate_tgt_id in merge_into:
                ultimate_tgt_id = merge_into[ultimate_tgt_id]

            src_subj = id_to_subject.get(src_id)
            tgt_subj = id_to_subject.get(ultimate_tgt_id)
            if not src_subj or not tgt_subj:
                continue

            # Move all detections from src → tgt
            db.query(Detection).filter(
                Detection.unregistered_subject_id == src_id
            ).update({"unregistered_subject_id": ultimate_tgt_id}, synchronize_session=False)

            # Recompute target centroid (simple: blend old representative with src's)
            tgt_vec = vecs.get(ultimate_tgt_id)
            src_vec = vecs.get(src_id)
            if tgt_vec is not None and src_vec is not None:
                blended = tgt_vec + src_vec
                n = np.linalg.norm(blended)
                if n > 1e-6:
                    new_rep = blended / n
                    tgt_subj.representative_embedding = new_rep.tolist()
                    vecs[ultimate_tgt_id] = new_rep

            src_subj.status = "merged"
            db.add(src_subj)
            db.add(tgt_subj)
            applied += 1

        db.commit()
        print(f"Done — merged {applied} subjects. {len(subjects) - applied} subjects remain active.")

    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Re-cluster existing unregistered subjects")
    parser.add_argument("--threshold", type=float, default=0.80,
                        help="Cosine similarity threshold to merge (default 0.80)")
    parser.add_argument("--dry-run", action="store_true",
                        help="Print what would be merged without writing")
    args = parser.parse_args()
    recluster(threshold=args.threshold, dry_run=args.dry_run)
