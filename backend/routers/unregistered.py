
from fastapi import APIRouter, Depends, Query, HTTPException, Request, Response
from sqlalchemy.orm import Session
from sqlalchemy import func, text, or_
from datetime import timedelta
from typing import Optional, List, Dict, Any
import uuid
import json
import hashlib
import logging
import re
import threading
import numpy as np

from pydantic import BaseModel, Field
from database import get_db
from models import *
from schemas import *
from config import settings, ist_now
from auth import CurrentUser, log_audit, require_admin, require_operator

logger = logging.getLogger(__name__)


def _subject_model_tag(db: Session, subject: "UnregisteredSubject") -> str:
    """Fingerprint tag for a subject's representative embedding: the model of the detections it was built from."""
    row = (
        db.query(Detection.embedding_model_version, func.count(Detection.id))
        .filter(Detection.unregistered_subject_id == subject.id, Detection.embedding_model_version.isnot(None))
        .group_by(Detection.embedding_model_version)
        .order_by(func.count(Detection.id).desc())
        .first()
    )
    if row and row[0]:
        return row[0]
    from utils import current_embedding_model_version
    return current_embedding_model_version()


def _subject_response(
    subject: UnregisteredSubject,
    db: Session,
    preloaded_detections: Optional[List[Detection]] = None,
) -> UnregisteredSubjectResponse:
    detections = (
        preloaded_detections
        if preloaded_detections is not None
        else db.query(Detection).filter(
            Detection.unregistered_subject_id == subject.id,
            Detection.profile_id.is_(None),
        ).order_by(Detection.timestamp.asc()).all()
    )
    if not detections:
        first_seen = subject.created_at or ist_now()
        last_seen = subject.updated_at or first_seen
        cameras = []
        best_conf = 0.0
        event_ids = []
    else:
        first_seen = detections[0].timestamp
        last_seen = detections[-1].timestamp
        cameras = sorted({d.camera_id for d in detections if d.camera_id})
        best_conf = max(float(d.confidence or 0) for d in detections)
        event_ids = [d.event_id or d.id for d in detections]

    emb = subject.representative_embedding
    if emb is not None:
        try:
            emb_list = [float(x) for x in emb]
        except Exception:
            emb_list = []
    else:
        emb_list = []
    fingerprint = hashlib.sha256(json.dumps(emb_list).encode()).hexdigest()

    thumb = subject.thumbnail
    if not thumb and detections:
        for d in reversed(detections):
            if d.face_image:
                thumb = d.face_image
                break

    # Quality score resolution (Phase 9 R3)
    q_score = getattr(subject, 'quality_score', None)
    if q_score is None and detections:
        valid_qs = [d.quality_score for d in detections if getattr(d, 'quality_score', None) is not None]
        if valid_qs:
            q_score = round(float(np.mean(valid_qs)), 1)
        else:
            q_score = round(best_conf, 1)

    return UnregisteredSubjectResponse(
        id=subject.id,
        display_name=subject.display_name,
        capture_count=len(detections),
        first_seen=first_seen,
        last_seen=last_seen,
        cameras=cameras,
        best_confidence=best_conf,
        representative_fingerprint=fingerprint,
        vector_dimension=len(emb_list) if emb_list else 512,
        event_ids=event_ids[:100],
        status=subject.status,
        thumbnail=thumb,
        quality_score=q_score,
    )

def _subject_vector(value: Any) -> Optional[np.ndarray]:
    if value is None:
        return None
    try:
        vector = np.asarray(value, dtype=np.float32).reshape(-1)
        if vector.size != 512 or not np.isfinite(vector).all():
            return None
        norm = np.linalg.norm(vector)
        return vector / norm if norm else None
    except (TypeError, ValueError):
        return None


_UNKNOWN_NAME = re.compile(r"^Unknown Person (\d+)$")
# One clustering pass at a time in this process; Postgres additionally takes an advisory lock so that
# several workers (or the RTSP threads and an API request) cannot assign the same detection twice.
_cluster_lock = threading.Lock()
_CLUSTER_ADVISORY_LOCK_ID = 724_411_001
_cluster_rerun = threading.Event()
_cluster_running = threading.Lock()


def _next_unknown_number(db: Session) -> int:
    """Next free 'Unknown Person N' number, counting every subject ever created (merged/registered too).

    Numbering by the number of *active* subjects reused numbers after merges and produced duplicate names.
    """
    names = db.query(UnregisteredSubject.display_name).filter(
        UnregisteredSubject.display_name.like("Unknown Person %")
    ).all()
    numbers = [int(m.group(1)) for (name,) in names if name and (m := _UNKNOWN_NAME.match(name))]
    return max(numbers, default=0) + 1


def _dominant_models_by_subject(db: Session, subject_ids: List[str]) -> Dict[str, str]:
    """Return canonical model bucket for each subject ID in one batched SQL query."""
    if not subject_ids:
        return {}
    rows = (
        db.query(
            Detection.unregistered_subject_id,
            Detection.embedding_model_version,
            func.count(Detection.id),
        )
        .filter(
            Detection.unregistered_subject_id.in_(subject_ids),
            Detection.embedding_model_version.isnot(None),
        )
        .group_by(Detection.unregistered_subject_id, Detection.embedding_model_version)
        .all()
    )
    best: Dict[str, tuple[str, int]] = {}
    for sid, mv, cnt in rows:
        prev = best.get(sid)
        if prev is None or int(cnt) > prev[1]:
            best[sid] = (mv, int(cnt))
    return {sid: _canonical_model_bucket(mv) for sid, (mv, _) in best.items()}


def _refresh_unregistered_subjects(db: Session, threshold: Optional[float] = None) -> None:
    with _cluster_lock:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CLUSTER_ADVISORY_LOCK_ID})

        pending = db.query(Detection).filter(
            Detection.profile_id.is_(None),
            Detection.status == DetectionStatus.unknown,
            Detection.embedding_vector.is_not(None),
            Detection.unregistered_subject_id.is_(None),
        ).order_by(Detection.timestamp.asc()).all()
        if not pending:
            db.commit()  # release the advisory lock
            return

        subjects = db.query(UnregisteredSubject).filter(UnregisteredSubject.status == "active").all()
        subject_ids = [s.id for s in subjects]
        member_counts = dict(
            db.query(Detection.unregistered_subject_id, func.count(Detection.id))
            .filter(Detection.unregistered_subject_id.isnot(None))
            .group_by(Detection.unregistered_subject_id)
            .all()
        )
        model_by_subject = _dominant_models_by_subject(db, subject_ids)
        representatives = {s.id: _subject_vector(s.representative_embedding) for s in subjects}
        next_number = _next_unknown_number(db)

        for detection in pending:
            vector = _subject_vector(detection.embedding_vector)
            if vector is None:
                continue
            det_model = _canonical_model_bucket(detection.embedding_model_version)
            eff_threshold = (
                threshold
                if threshold is not None
                else settings.unregistered_threshold_for(detection.embedding_model_version)
            )

            best_subject = None
            best_similarity = -1.0
            for subject in subjects:
                subj_model = model_by_subject.get(subject.id, _LEGACY_MODEL_TAG)
                if not _models_compatible(det_model, subj_model):
                    continue
                representative = representatives.get(subject.id)
                if representative is None:
                    continue
                similarity = float(np.dot(vector, representative))
                if similarity > best_similarity:
                    best_subject, best_similarity = subject, similarity

            if best_subject is None or best_similarity < eff_threshold:
                subject = UnregisteredSubject(
                    id=str(uuid.uuid4()),
                    display_name=f"Unknown Person {next_number}",
                    representative_embedding=vector.tolist(),
                    similarity_threshold=eff_threshold,
                    thumbnail=detection.face_image,
                    status="active",
                    created_at=detection.timestamp,
                    updated_at=detection.timestamp,
                )
                next_number += 1
                db.add(subject)
                subjects.append(subject)
                representatives[subject.id] = vector
                member_counts[subject.id] = 0
                model_by_subject[subject.id] = det_model
                best_subject = subject
            else:
                # Keep the representative as the running mean of its members, so one poor first crop
                # does not define the cluster forever.
                n = int(member_counts.get(best_subject.id, 0) or 0)
                current = representatives[best_subject.id]
                updated = current * max(n, 1) + vector
                norm = float(np.linalg.norm(updated))
                if norm > 0:
                    updated = updated / norm
                    representatives[best_subject.id] = updated
                    best_subject.representative_embedding = updated.tolist()
                if not best_subject.thumbnail and detection.face_image:
                    best_subject.thumbnail = detection.face_image
                if detection.timestamp and (best_subject.updated_at is None or detection.timestamp > best_subject.updated_at):
                    best_subject.updated_at = detection.timestamp
                db.add(best_subject)

            member_counts[best_subject.id] = int(member_counts.get(best_subject.id, 0) or 0) + 1
            detection.unregistered_subject_id = best_subject.id
            db.add(detection)
        db.commit()


def schedule_unregistered_clustering() -> None:
    """Cluster pending unknown detections in a background thread (coalesces bursts into one rerun)."""
    _cluster_rerun.set()
    if not _cluster_running.acquire(blocking=False):
        return  # a pass is running; it will pick up the rerun flag

    def _worker():
        try:
            from database import SessionLocal
            while _cluster_rerun.is_set():
                _cluster_rerun.clear()
                try:
                    with SessionLocal() as db:
                        _refresh_unregistered_subjects(db)
                except Exception as exc:
                    logger.warning("Unknown-person clustering failed: %s", exc)
        finally:
            _cluster_running.release()

    threading.Thread(target=_worker, name="unregistered-clustering", daemon=True).start()
router = APIRouter(tags=['Unregistered Subjects'])


# ---------------------------------------------------------------------------
# Smart suggestions (model-isolated, vectorized)
# ---------------------------------------------------------------------------

_LEGACY_MODEL_TAG = "__legacy__"


def _canonical_model_bucket(model_version: Optional[str]) -> str:
    """Normalize an embedding model version tag; empty/None becomes legacy bucket."""
    val = (model_version or "").strip()
    return val if val else _LEGACY_MODEL_TAG


def _models_compatible(a: str, b: str) -> bool:
    """Only compare embeddings from the same model space (allowing legacy None <-> w600k_mbf_v1)."""
    if a == b:
        return True
    return {a, b} == {_LEGACY_MODEL_TAG, "w600k_mbf_v1"}


def _mode_data_source(mode: Optional[str]) -> Optional[DataSource]:
    m = (mode or "").strip().lower()
    if m == "live":
        return DataSource.live
    if m == "archive":
        return DataSource.archive
    return None


class BatchMergeSuggestionsRequest(BaseModel):
    min_similarity: Optional[float] = Field(None, ge=0.48, le=0.99)
    mode: Optional[str] = None
    max_merges: int = Field(100, ge=1, le=500)


class BatchAssignSuggestionsRequest(BaseModel):
    min_confidence: str = Field("high", pattern="^(high|medium)$")
    min_similarity: Optional[float] = Field(None, ge=0.40, le=0.99)
    mode: Optional[str] = None
    active_model_only: bool = False
    max_assigns: int = Field(100, ge=1, le=500)


class BulkMergeUnregisteredRequest(BaseModel):
    target_id: str
    source_ids: List[str]


class BulkDeleteUnregisteredRequest(BaseModel):
    subject_ids: Optional[List[str]] = None
    purge_noise: bool = False
    purge_legacy: bool = False
    max_sightings: int = Field(1, ge=1, le=10)
    max_quality: Optional[float] = Field(55.0, ge=0.0, le=100.0)
    older_than_days: Optional[int] = Field(None, ge=0, le=3650)
    mode: Optional[str] = None
    dry_run: bool = False


def _sync_live_recognizer_best_effort() -> None:
    """Refresh in-memory live Recognizer immediately when profile embeddings are added."""
    try:
        from state import ai_models
        rec = ai_models.get("recognizer")
        if rec is not None and hasattr(rec, "_fetch_gallery_from_api"):
            rec._fetch_gallery_from_api("")
    except Exception:
        pass


def _should_enroll_assigned_embedding(
    db: Session,
    profile: "Profile",
    emb_vec: Any,
    model_version: Optional[str],
    quality_scores: Optional[List[Optional[float]]] = None,
    min_quality: float = 45.0,
) -> tuple[bool, str]:
    """Guard profile galleries against poisoned, low-quality, or cross-profile-ambiguous vectors."""
    vec = _subject_vector(emb_vec)
    if vec is None:
        return False, "invalid_vector"

    valid_qs = [float(q) for q in (quality_scores or []) if q is not None]
    if valid_qs and max(valid_qs) < min_quality:
        return False, f"low_quality({max(valid_qs):.1f}<{min_quality:.1f})"

    cand_bucket = _canonical_model_bucket(model_version)
    rows = (
        db.query(Embedding.profile_id, Embedding.vector, Embedding.model_version)
        .filter(Embedding.vector.isnot(None))
        .all()
    )
    own_vecs: list[np.ndarray] = []
    other_vecs: list[np.ndarray] = []
    for pid, raw_v, mv in rows:
        if not _models_compatible(cand_bucket, _canonical_model_bucket(mv)):
            continue
        ev = _subject_vector(raw_v)
        if ev is None:
            continue
        if str(pid) == str(profile.id):
            own_vecs.append(ev)
        else:
            other_vecs.append(ev)

    other_max = max((float(np.dot(ov, vec)) for ov in other_vecs), default=-1.0)
    _, _, high_assign_sim = _model_thresholds_for_bucket(cand_bucket)

    if own_vecs:
        own_mat = np.stack(own_vecs, axis=0)
        own_sims = own_mat @ vec
        own_max = float(own_sims.max())
        centroid = own_mat.mean(axis=0)
        cnorm = float(np.linalg.norm(centroid))
        centroid_sim = float(np.dot(centroid / cnorm, vec)) if cnorm > 0.0 else own_max

        if centroid_sim < 0.45 and own_max < high_assign_sim:
            return False, f"inconsistent(centroid={centroid_sim:.3f},own_max={own_max:.3f})"
        if other_max >= 0.0 and other_max >= (own_max - 0.06):
            return False, f"ambiguous(own_max={own_max:.3f},other_max={other_max:.3f})"
    elif other_max >= 0.50:
        return False, f"cross_profile_conflict(other_max={other_max:.3f})"

    return True, "ok"


def _assign_subject_records(db: Session, subject: "UnregisteredSubject", profile: "Profile") -> None:
    """Attach `subject`'s representative embedding to `profile` (if clean/consistent) and convert its detections."""
    dets_to_update = db.query(Detection).filter(Detection.unregistered_subject_id == subject.id).all()
    emb_vec = subject.representative_embedding
    if emb_vec is not None and len(emb_vec) > 0:
        if hasattr(emb_vec, "tolist"):
            emb_vec = emb_vec.tolist()
        model_tag = _subject_model_tag(db, subject)
        q_scores = [getattr(subject, "quality_score", None)] + [getattr(d, "quality_score", None) for d in dets_to_update]
        allow_emb, reason = _should_enroll_assigned_embedding(
            db, profile, emb_vec, model_tag, quality_scores=q_scores,
        )
        if allow_emb:
            db.add(Embedding(
                id=str(uuid.uuid4()),
                profile_id=profile.id,
                vector=emb_vec,
                model_version=model_tag,
            ))
            profile.embedding_count = (profile.embedding_count or 0) + 1
            profile.embedding_status = EmbeddingStatus.indexed
        else:
            logger.info(
                "Skipped enrolling representative embedding from %s into profile %s: %s",
                subject.id, profile.name, reason,
            )
    db.flush()

    for d in dets_to_update:
        d.profile_id = profile.id
        d.status = DetectionStatus.recognized
        d.unregistered_subject_id = None
        if d.embedding_vector is not None and emb_vec is not None and len(emb_vec) > 0:
            try:
                d_v = np.array(d.embedding_vector, dtype=np.float32)
                d_v /= (np.linalg.norm(d_v) + 1e-8)
                p_v = np.array(emb_vec, dtype=np.float32)
                p_v /= (np.linalg.norm(p_v) + 1e-8)
                sim = float(np.dot(d_v, p_v))
                d.confidence = max(float(d.confidence or 0.0), round(sim * 100.0, 1), 85.0)
            except Exception:
                d.confidence = max(float(d.confidence or 0.0), 85.0)
        else:
            d.confidence = max(float(d.confidence or 0.0), 85.0)
        db.add(d)

    subject.status = "assigned"
    db.add(subject)
    db.add(profile)


def _model_thresholds_for_bucket(bucket: str) -> tuple[float, float, float]:
    """Return (min_suggest_sim, high_merge_sim, high_assign_sim) calibrated per model space."""
    low = bucket.lower()
    if "omz_reid_0095" in low:
        return 0.48, 0.60, 0.56
    if "sface" in low:
        return 0.54, 0.68, 0.65
    return 0.65, 0.80, 0.78


def _normalized_rank(sim: float, floor: float, high: float) -> float:
    """Normalize cosine similarity across different model scales for fair ranking."""
    span = max(0.05, high - floor)
    return 0.50 + 0.50 * ((sim - floor) / span)


def _merge_subject_records(
    db: Session,
    target: "UnregisteredSubject",
    source: "UnregisteredSubject",
    recompute_centroid: bool = True,
) -> None:
    """Move detections from `source` to `target`, preserve metadata, and mark `source` merged."""
    db.query(Detection).filter(Detection.unregistered_subject_id == source.id).update(
        {"unregistered_subject_id": target.id},
        synchronize_session=False,
    )
    if not target.thumbnail and source.thumbnail:
        target.thumbnail = source.thumbnail
    if source.updated_at and (target.updated_at is None or source.updated_at > target.updated_at):
        target.updated_at = source.updated_at
    source.status = "merged"
    db.add(source)
    db.add(target)
    if recompute_centroid:
        db.flush()
        _recompute_subject_centroid(target, db, commit=False)


def _delete_subject_ids(db: Session, subject_ids: List[str]) -> int:
    """Delete active unregistered subjects and cleanly unlink/delete dependent rows."""
    if not subject_ids:
        return 0
    detection_rows = db.query(Detection.id, Detection.event_id).filter(
        Detection.unregistered_subject_id.in_(subject_ids)
    ).all()
    detection_ids = [r[0] for r in detection_rows]
    event_ids = [r[1] for r in detection_rows if r[1]]

    if detection_ids:
        db.query(Alert).filter(Alert.detection_id.in_(detection_ids)).update(
            {"detection_id": None}, synchronize_session=False
        )
    if event_ids:
        db.query(EventProvenance).filter(EventProvenance.event_id.in_(event_ids)).delete(
            synchronize_session=False
        )
        db.query(SequenceAcknowledgment).filter(
            SequenceAcknowledgment.last_synced_event_id.in_(event_ids)
        ).update({"last_synced_event_id": None}, synchronize_session=False)

    db.query(Detection).filter(Detection.unregistered_subject_id.in_(subject_ids)).delete(
        synchronize_session=False
    )
    deleted = (
        db.query(UnregisteredSubject)
        .filter(UnregisteredSubject.id.in_(subject_ids), UnregisteredSubject.status == "active")
        .delete(synchronize_session=False)
    )
    return int(deleted)


def _load_suggestion_context(
    db: Session,
    mode: Optional[str] = None,
    max_subjects: int = 2000,
) -> dict[str, Any]:
    """Load active unregistered subjects, batched counts/model tags, and unit vectors."""
    source_enum = _mode_data_source(mode)

    query = db.query(UnregisteredSubject).filter(UnregisteredSubject.status == "active")
    if source_enum is not None:
        subq = (
            db.query(Detection.unregistered_subject_id)
            .filter(
                Detection.unregistered_subject_id.isnot(None),
                Detection.profile_id.is_(None),
                Detection.source == source_enum,
            )
            .distinct()
        )
        query = query.filter(UnregisteredSubject.id.in_(subq))

    subjects = (
        query.order_by(UnregisteredSubject.updated_at.desc())
        .limit(max_subjects)
        .all()
    )
    if not subjects:
        return {"subjects": [], "vectors": [], "counts": [], "models": [], "mat": None}

    subject_ids = [s.id for s in subjects]

    # Single batched query for detection counts per subject
    count_rows = (
        db.query(Detection.unregistered_subject_id, func.count(Detection.id))
        .filter(
            Detection.unregistered_subject_id.in_(subject_ids),
            Detection.profile_id.is_(None),
        )
        .group_by(Detection.unregistered_subject_id)
        .all()
    )
    det_counts: dict[str, int] = {sid: int(cnt) for sid, cnt in count_rows}
    model_by_sub = _dominant_models_by_subject(db, subject_ids)

    valid_subjects, vectors, counts, models = [], [], [], []
    for s in subjects:
        v = _subject_vector(s.representative_embedding)
        if v is None:
            continue
        valid_subjects.append(s)
        vectors.append(v)
        counts.append(det_counts.get(s.id, 0))
        models.append(model_by_sub.get(s.id, _LEGACY_MODEL_TAG))

    mat = np.stack(vectors, axis=0) if vectors else None
    return {
        "subjects": valid_subjects,
        "vectors": vectors,
        "counts": counts,
        "models": models,
        "mat": mat,
    }


def _find_merge_pairs(
    ctx: dict[str, Any],
    min_similarity: Optional[float] = None,
    limit: Optional[int] = None,
    max_per_keep: Optional[int] = 2,
    use_high_threshold: bool = False,
) -> tuple[list[dict[str, Any]], int, int]:
    """Compute disjoint high-similarity unregistered subject merge candidates.

    Uses model-calibrated thresholds when `min_similarity` is None and caps
    returned rows per primary cluster (`max_per_keep`) so one large clique never
    monopolizes all suggestion slots.
    """
    subjects = ctx["subjects"]
    counts = ctx["counts"]
    models = ctx["models"]
    mat = ctx["mat"]
    n = len(subjects)
    if n < 2 or mat is None:
        return [], 0, 0

    sim_matrix = mat @ mat.T
    tri_i, tri_j = np.triu_indices(n, k=1)
    tri_sims = sim_matrix[tri_i, tri_j]

    # Pre-filter with lowest possible floor so vectorized scan stays tiny
    scan_floor = min_similarity if min_similarity is not None else 0.48
    candidate_indices = np.flatnonzero(tri_sims >= scan_floor)
    if candidate_indices.size == 0:
        return [], 0, 0

    scored_hits: list[tuple[float, float, int, int, float]] = []
    for hit in candidate_indices:
        i = int(tri_i[hit])
        j = int(tri_j[hit])
        if not _models_compatible(models[i], models[j]):
            continue
        m_floor, m_high, _ = _model_thresholds_for_bucket(
            models[j] if models[i] == _LEGACY_MODEL_TAG else models[i]
        )
        req_floor = min_similarity if min_similarity is not None else (m_high if use_high_threshold else m_floor)
        sim = float(tri_sims[hit])
        if sim < req_floor:
            continue
        rank = _normalized_rank(sim, m_floor, m_high)
        scored_hits.append((rank, sim, i, j, m_high))

    if not scored_hits:
        return [], 0, 0

    scored_hits.sort(key=lambda t: (t[0], t[1]), reverse=True)

    results: list[dict[str, Any]] = []
    used_as_drop: set[str] = set()
    keep_counts: dict[str, int] = {}
    total_compatible = 0
    high_conf_count = 0

    for _rank, sim, i, j, m_high in scored_hits:
        a_subj, b_subj = subjects[i], subjects[j]
        a_cnt, b_cnt = counts[i], counts[j]
        if a_cnt > b_cnt or (a_cnt == b_cnt and (a_subj.created_at or ist_now()) <= (b_subj.created_at or ist_now())):
            keep_s, keep_cnt, drop_s, drop_cnt = a_subj, a_cnt, b_subj, b_cnt
        else:
            keep_s, keep_cnt, drop_s, drop_cnt = b_subj, b_cnt, a_subj, a_cnt

        if drop_s.id in used_as_drop or keep_s.id in used_as_drop:
            continue
        used_as_drop.add(drop_s.id)
        total_compatible += 1
        is_high = sim >= m_high
        if is_high:
            high_conf_count += 1

        if max_per_keep is not None and keep_counts.get(keep_s.id, 0) >= max_per_keep:
            continue

        if limit is None or len(results) < limit:
            keep_counts[keep_s.id] = keep_counts.get(keep_s.id, 0) + 1
            mv = models[j] if models[i] == _LEGACY_MODEL_TAG else models[i]
            results.append({
                "id": f"merge:{keep_s.id}:{drop_s.id}",
                "keep": {
                    "id": keep_s.id,
                    "display_name": keep_s.display_name,
                    "capture_count": keep_cnt,
                    "thumbnail": keep_s.thumbnail,
                },
                "drop": {
                    "id": drop_s.id,
                    "display_name": drop_s.display_name,
                    "capture_count": drop_cnt,
                    "thumbnail": drop_s.thumbnail,
                },
                "similarity": round(sim, 4),
                "action": "merge" if is_high else "review",
                "model_version": None if mv == _LEGACY_MODEL_TAG else mv,
            })

    return results, total_compatible, high_conf_count


def _find_assign_matches(
    db: Session,
    ctx: dict[str, Any],
    min_similarity: Optional[float],
    limit: int,
) -> tuple[list[dict[str, Any]], int, int]:
    """Match active unregistered subjects against enrolled profile vectors within compatible models."""
    subjects = ctx["subjects"]
    counts = ctx["counts"]
    models = ctx["models"]
    mat = ctx["mat"]
    if not subjects or mat is None:
        return [], 0, 0

    emb_rows = (
        db.query(Embedding, Profile)
        .join(Profile, Embedding.profile_id == Profile.id)
        .filter(Embedding.vector.isnot(None))
        .all()
    )
    e_vecs, e_profiles, e_models = [], [], []
    for emb, prof in emb_rows:
        v = _subject_vector(emb.vector)
        if v is None:
            continue
        e_vecs.append(v)
        e_profiles.append(prof)
        e_models.append(_canonical_model_bucket(emb.model_version))

    if not e_vecs:
        return [], 0, 0

    emat = np.stack(e_vecs, axis=0)  # (M, 512)
    sim_matrix = mat @ emat.T         # (N, M)

    matches: list[tuple[float, dict[str, Any]]] = []
    high_conf_count = 0

    for u_idx, subj in enumerate(subjects):
        u_model = models[u_idx]
        m_floor, _, m_high_assign = _model_thresholds_for_bucket(u_model)
        req_floor = min_similarity if min_similarity is not None else m_floor
        row_sims = sim_matrix[u_idx]

        best_by_prof: dict[str, tuple[float, Profile]] = {}
        for e_idx in np.flatnonzero(row_sims >= req_floor):
            if not _models_compatible(u_model, e_models[int(e_idx)]):
                continue
            sim = float(row_sims[int(e_idx)])
            prof = e_profiles[int(e_idx)]
            cur = best_by_prof.get(prof.id)
            if cur is None or sim > cur[0]:
                best_by_prof[prof.id] = (sim, prof)

        ranked_profs = sorted(best_by_prof.values(), key=lambda x: x[0], reverse=True)
        best_sim, best_prof = ranked_profs[0] if ranked_profs else (-1.0, None)
        second_sim = ranked_profs[1][0] if len(ranked_profs) > 1 else -1.0
        margin_ok = second_sim < 0 or (best_sim - second_sim) >= 0.05

        if best_prof is not None and margin_ok:
            is_high = best_sim >= m_high_assign
            if is_high:
                high_conf_count += 1
            rank = _normalized_rank(best_sim, m_floor, m_high_assign)
            matches.append((rank, {
                "id": f"assign:{subj.id}:{best_prof.id}",
                "subject": {
                    "id": subj.id,
                    "display_name": subj.display_name,
                    "capture_count": counts[u_idx],
                    "thumbnail": subj.thumbnail,
                },
                "profile": {
                    "id": best_prof.id,
                    "name": best_prof.name,
                    "role": best_prof.role.value if hasattr(best_prof.role, "value") else str(best_prof.role),
                    "department": best_prof.department,
                },
                "similarity": round(best_sim, 4),
                "action": "assign",
                "confidence": "high" if is_high else "medium",
                "model_version": None if u_model == _LEGACY_MODEL_TAG else u_model,
            }))

    matches.sort(key=lambda item: (item[0], item[1]["similarity"]), reverse=True)
    ordered = [item[1] for item in matches]
    return ordered[:limit], len(ordered), high_conf_count


@router.get("/api/unregistered-subjects/suggestions")
def get_subject_suggestions(
    mode: Optional[str] = Query(None),
    limit: int = Query(30, ge=1, le=100),
    min_similarity: Optional[float] = Query(None, ge=0.40, le=0.99),
    active_model_only: bool = Query(False),
    db: Session = Depends(get_db),
):
    """
    Surface actionable suggestions for unregistered face clusters:
      - `assign_suggestions`: unknown subjects closely matching an enrolled Profile
      - `merge_suggestions`: pairs of unknown subjects that appear to be the same person
    Uses model-calibrated thresholds and caps per-cluster flooding when `min_similarity` is omitted.
    """
    from utils import current_embedding_model_version
    active_model = _canonical_model_bucket(current_embedding_model_version())

    ctx_all = _load_suggestion_context(db, mode=mode)
    legacy_subjects_count = sum(1 for m in ctx_all["models"] if m != active_model)
    active_model_subjects_count = len(ctx_all["subjects"]) - legacy_subjects_count

    if active_model_only:
        keep_idx = [idx for idx, m in enumerate(ctx_all["models"]) if m == active_model]
        ctx = {
            "subjects": [ctx_all["subjects"][i] for i in keep_idx],
            "vectors": [ctx_all["vectors"][i] for i in keep_idx],
            "counts": [ctx_all["counts"][i] for i in keep_idx],
            "models": [ctx_all["models"][i] for i in keep_idx],
            "mat": ctx_all["mat"][keep_idx] if (ctx_all["mat"] is not None and keep_idx) else None,
        }
    else:
        ctx = ctx_all

    merge_suggestions, total_merge, high_merge = _find_merge_pairs(
        ctx, min_similarity=min_similarity, limit=limit, max_per_keep=2,
    )
    assign_suggestions, total_assign, high_assign = _find_assign_matches(
        db, ctx, min_similarity=min_similarity, limit=limit,
    )
    single_sighting_count = sum(1 for c in ctx["counts"] if c <= 1)

    return {
        "assign_suggestions": assign_suggestions,
        "merge_suggestions": merge_suggestions,
        "summary": {
            "active_subjects_scanned": len(ctx["subjects"]),
            "active_model_version": current_embedding_model_version(),
            "active_model_subjects_count": active_model_subjects_count,
            "legacy_subjects_count": legacy_subjects_count,
            "single_sighting_count": single_sighting_count,
            "total_assign_candidates": total_assign,
            "total_merge_candidates": total_merge,
            "high_confidence_assign_count": high_assign,
            "high_confidence_merge_count": high_merge,
        },
    }


@router.post("/api/unregistered-subjects/suggestions/batch-assign")
def batch_assign_suggestions(
    req: BatchAssignSuggestionsRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Assign suggested unregistered clusters directly to their matched enrolled profiles (Operator or Admin)."""
    from utils import current_embedding_model_version
    active_model = _canonical_model_bucket(current_embedding_model_version())

    ctx = _load_suggestion_context(db, mode=req.mode)
    if req.active_model_only:
        keep_idx = [idx for idx, m in enumerate(ctx["models"]) if m == active_model]
        ctx = {
            "subjects": [ctx["subjects"][i] for i in keep_idx],
            "vectors": [ctx["vectors"][i] for i in keep_idx],
            "counts": [ctx["counts"][i] for i in keep_idx],
            "models": [ctx["models"][i] for i in keep_idx],
            "mat": ctx["mat"][keep_idx] if (ctx["mat"] is not None and keep_idx) else None,
        }

    matches, _, _ = _find_assign_matches(db, ctx, min_similarity=req.min_similarity, limit=req.max_assigns)
    if req.min_confidence == "high":
        matches = [m for m in matches if m["confidence"] == "high"]

    subject_by_id = {s.id: s for s in ctx["subjects"]}
    profile_ids = list({m["profile"]["id"] for m in matches})
    profile_by_id = {p.id: p for p in db.query(Profile).filter(Profile.id.in_(profile_ids)).all()} if profile_ids else {}

    assigned_items: list[dict[str, Any]] = []
    with _cluster_lock:
        for item in matches:
            subj = subject_by_id.get(item["subject"]["id"])
            prof = profile_by_id.get(item["profile"]["id"])
            if not subj or not prof or subj.status != "active":
                continue
            _assign_subject_records(db, subj, prof)
            assigned_items.append({
                "subject_id": subj.id,
                "subject_name": subj.display_name,
                "profile_id": prof.id,
                "profile_name": prof.name,
                "similarity": item["similarity"],
            })
        db.commit()

    if assigned_items:
        _sync_live_recognizer_best_effort()

    log_audit(
        db,
        action="unregistered.batch_assign",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        client_ip=request.client.host if request.client else None,
        details=f"Batch assigned {len(assigned_items)} unregistered cluster(s) (confidence>={req.min_confidence})",
    )
    return {"assigned_count": len(assigned_items), "items": assigned_items}


@router.post("/api/unregistered-subjects/suggestions/batch-merge")
def batch_merge_suggestions(
    req: BatchMergeSuggestionsRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Consolidate high-confidence duplicate unregistered subjects in one pass (Operator or Admin)."""
    ctx = _load_suggestion_context(db, mode=req.mode)
    pairs, _, _ = _find_merge_pairs(
        ctx,
        min_similarity=req.min_similarity,
        limit=req.max_merges,
        max_per_keep=None,
        use_high_threshold=(req.min_similarity is None),
    )

    subject_by_id = {s.id: s for s in ctx["subjects"]}
    merged_pairs: list[dict[str, Any]] = []

    with _cluster_lock:
        bind = db.get_bind()
        if bind is not None and bind.dialect.name == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": _CLUSTER_ADVISORY_LOCK_ID})

        for item in pairs:
            keep_s = subject_by_id.get(item["keep"]["id"])
            drop_s = subject_by_id.get(item["drop"]["id"])
            if not keep_s or not drop_s or keep_s.status != "active" or drop_s.status != "active":
                continue
            _merge_subject_records(db, keep_s, drop_s, recompute_centroid=True)
            merged_pairs.append({
                "keep_id": keep_s.id,
                "keep_name": keep_s.display_name,
                "drop_id": drop_s.id,
                "drop_name": drop_s.display_name,
                "similarity": item["similarity"],
            })

        db.commit()

    log_audit(
        db,
        action="unregistered.batch_merge",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        client_ip=request.client.host if request.client else None,
        details=f"Batch merged {len(merged_pairs)} unregistered pairs (min_similarity={req.min_similarity or 'model-calibrated'})",
    )

    return {"merged_count": len(merged_pairs), "pairs": merged_pairs}


@router.get("/api/unregistered-subjects", response_model=List[UnregisteredSubjectResponse])
def get_unregistered_subjects(
    response: Response,
    mode: Optional[str] = Query(None),
    threshold: Optional[float] = Query(None, ge=0.4, le=0.99),
    camera: Optional[str] = Query(None),
    min_sightings: int = Query(1, ge=1),
    min_quality: Optional[float] = Query(None, ge=0.0, le=100.0),
    search: Optional[str] = Query(None),
    active_model_only: bool = Query(False),
    sort_by: str = Query("newest", pattern="^(newest|sightings|quality)$"),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    # Only run expensive refresh if there are actually pending unknown detections with embeddings
    has_pending = db.query(Detection.id).filter(
        Detection.profile_id.is_(None),
        Detection.status == DetectionStatus.unknown,
        Detection.embedding_vector.is_not(None),
        Detection.unregistered_subject_id.is_(None),
    ).first()
    if has_pending:
        # Always cluster with the configured threshold: a GET must not let any caller re-cluster
        # (and permanently persist) the data with a threshold of its choosing.
        _refresh_unregistered_subjects(db)

    from utils import current_embedding_model_version
    active_model = current_embedding_model_version()

    det_filter = [
        Detection.unregistered_subject_id.isnot(None),
        Detection.profile_id.is_(None),
        UnregisteredSubject.status == "active",
    ]
    source_enum = _mode_data_source(mode)
    if source_enum is not None:
        det_filter.append(Detection.source == source_enum)
    if active_model_only:
        det_filter.append(Detection.embedding_model_version == active_model)
    if camera:
        det_filter.append(Detection.camera_id == camera.strip())
    if search:
        q = f"%{search.strip()}%"
        det_filter.append(
            or_(
                UnregisteredSubject.display_name.ilike(q),
                Detection.camera_id.ilike(q),
            )
        )

    # Aggregate per-subject stats in SQL so sorting/filtering/total count work across ALL rows, not just 100
    avg_quality_expr = func.coalesce(UnregisteredSubject.quality_score, func.avg(Detection.quality_score), 0.0)
    agg_query = (
        db.query(
            Detection.unregistered_subject_id.label("sub_id"),
            func.count(Detection.id).label("cnt"),
            func.max(Detection.timestamp).label("last_ts"),
            avg_quality_expr.label("q_score"),
        )
        .join(UnregisteredSubject, Detection.unregistered_subject_id == UnregisteredSubject.id)
        .filter(*det_filter)
        .group_by(Detection.unregistered_subject_id, UnregisteredSubject.quality_score)
    )

    having_clauses = []
    if min_sightings > 1:
        having_clauses.append(func.count(Detection.id) >= min_sightings)
    if min_quality is not None and min_quality > 0:
        having_clauses.append(avg_quality_expr >= min_quality)
    if having_clauses:
        agg_query = agg_query.having(*having_clauses)

    total_count = agg_query.count()

    if sort_by == "sightings":
        agg_query = agg_query.order_by(func.count(Detection.id).desc(), func.max(Detection.timestamp).desc())
    elif sort_by == "quality":
        agg_query = agg_query.order_by(avg_quality_expr.desc(), func.max(Detection.timestamp).desc())
    else:
        agg_query = agg_query.order_by(func.max(Detection.timestamp).desc())

    page_rows = agg_query.offset(offset).limit(limit).all()
    ordered_ids = [r[0] for r in page_rows]

    response.headers["X-Total-Count"] = str(total_count)
    # Expose available cameras for this mode cleanly
    cam_filter = [
        Detection.unregistered_subject_id.isnot(None),
        Detection.profile_id.is_(None),
        Detection.camera_id.isnot(None),
        UnregisteredSubject.status == "active",
    ]
    if source_enum is not None:
        cam_filter.append(Detection.source == source_enum)
    cams = sorted({
        r[0] for r in db.query(Detection.camera_id)
        .join(UnregisteredSubject, Detection.unregistered_subject_id == UnregisteredSubject.id)
        .filter(*cam_filter)
        .distinct()
        .all()
        if r[0]
    })
    response.headers["X-Available-Cameras"] = ",".join(cams)
    response.headers["Access-Control-Expose-Headers"] = "X-Total-Count, X-Available-Cameras"

    if not ordered_ids:
        return []

    subjects_by_id = {
        s.id: s
        for s in db.query(UnregisteredSubject).filter(
            UnregisteredSubject.id.in_(ordered_ids),
            UnregisteredSubject.status == "active",
        ).all()
    }
    # Batch-load all detections for this page in one query (eliminates N+1 queries)
    det_rows = (
        db.query(Detection)
        .filter(
            Detection.unregistered_subject_id.in_(ordered_ids),
            Detection.profile_id.is_(None),
        )
        .order_by(Detection.timestamp.asc())
        .all()
    )
    dets_by_sub: dict[str, list[Detection]] = {sid: [] for sid in ordered_ids}
    for d in det_rows:
        if d.unregistered_subject_id in dets_by_sub:
            dets_by_sub[d.unregistered_subject_id].append(d)

    return [
        _subject_response(subjects_by_id[sid], db, preloaded_detections=dets_by_sub.get(sid, []))
        for sid in ordered_ids
        if sid in subjects_by_id
    ]





@router.patch("/api/unregistered-subjects/{subject_id}")
@router.post("/api/unregistered-subjects/{subject_id}/rename")
def rename_unregistered_subject(subject_id: str, req: UnregisteredSubjectRenameRequest, db: Session = Depends(get_db)):
    new_name = req.resolved_name
    if not new_name:
        raise HTTPException(status_code=422, detail="Name cannot be empty")

    # 1. Try finding active unregistered subject by id or display_name
    subject = db.query(UnregisteredSubject).filter(
        (UnregisteredSubject.id == subject_id) | (UnregisteredSubject.display_name == subject_id),
        UnregisteredSubject.status == "active"
    ).first()

    if subject:
        subject.display_name = new_name
        db.commit()
        return _subject_response(subject, db)

    # 2. Try finding profile by id or name
    profile = db.query(Profile).filter(
        (Profile.id == subject_id) | (func.lower(Profile.name) == func.lower(subject_id))
    ).first()
    if profile:
        profile.name = new_name
        db.commit()
        db.refresh(profile)
        return ProfileResponse.model_validate(profile)

    raise HTTPException(status_code=404, detail="Subject or profile not found")





@router.post("/api/unregistered-subjects/{subject_id}/register", response_model=ProfileResponse)
def register_unregistered_subject(subject_id: str, req: UnregisteredSubjectRegisterRequest, db: Session = Depends(get_db)):
    subject = db.query(UnregisteredSubject).filter(
        (UnregisteredSubject.id == subject_id) | (UnregisteredSubject.display_name == subject_id),
        UnregisteredSubject.status == "active"
    ).first()
    if not subject:
        raise HTTPException(status_code=404, detail="Unregistered subject not found")
    try:
        role = ProfileRole(req.role.lower()) if req.role else ProfileRole.visitor
    except (ValueError, AttributeError):
        role = ProfileRole.visitor
    profile = Profile(
        id=str(uuid.uuid4()),
        name=req.name.strip(),
        role=role,
        department=req.department,
        embedding_status=EmbeddingStatus.indexed,
        embedding_count=1,
        enrolled_at=ist_now()
    )
    if not profile.name:
        raise HTTPException(status_code=422, detail="Profile name cannot be empty")
    db.add(profile)
    emb_vec = subject.representative_embedding
    if emb_vec is not None:
        if hasattr(emb_vec, "tolist"):
            emb_vec = emb_vec.tolist()
        db.add(Embedding(id=str(uuid.uuid4()), profile_id=profile.id, vector=emb_vec,
                         model_version=_subject_model_tag(db, subject)))
    # Flush so profile exists in PostgreSQL before updating detections with profile_id FK
    db.flush()

    db.query(Detection).filter(Detection.unregistered_subject_id == subject.id).update({
        "profile_id": profile.id,
        "status": DetectionStatus.recognized,
        "unregistered_subject_id": None
    }, synchronize_session=False)
    subject.status = "registered"
    db.commit()
    db.refresh(profile)
    _sync_live_recognizer_best_effort()
    return ProfileResponse.model_validate(profile)





@router.post("/api/unregistered-subjects/{subject_id}/assign", response_model=ProfileResponse)
def assign_unregistered_subject(subject_id: str, req: UnregisteredSubjectAssignRequest, db: Session = Depends(get_db)):
    target_profile_id = req.resolved_profile_id
    profile = db.query(Profile).filter(
        (Profile.id == target_profile_id) | (func.lower(Profile.name) == func.lower(target_profile_id))
    ).first()
    if not profile:
        raise HTTPException(status_code=404, detail=f"Target profile '{target_profile_id}' not found")

    subject = db.query(UnregisteredSubject).filter(
        (UnregisteredSubject.id == subject_id) | (UnregisteredSubject.display_name == subject_id),
        UnregisteredSubject.status == "active"
    ).first()

    if subject:
        _assign_subject_records(db, subject, profile)
        db.commit()
        db.refresh(profile)
        _sync_live_recognizer_best_effort()
        return ProfileResponse.model_validate(profile)

    # If subject_id is another profile id or name, reassign detections
    old_profile = db.query(Profile).filter(
        (Profile.id == subject_id) | (func.lower(Profile.name) == func.lower(subject_id))
    ).first()
    if old_profile:
        db.query(Detection).filter(Detection.profile_id == old_profile.id).update({
            "profile_id": profile.id,
            "status": DetectionStatus.recognized
        }, synchronize_session=False)
        db.commit()
        db.refresh(profile)
        return ProfileResponse.model_validate(profile)

    # Check for explicit detection_ids from request or match by clean_id
    raw_dets = []
    if req.resolved_detection_ids:
        raw_dets = db.query(Detection).filter(Detection.id.in_(req.resolved_detection_ids)).all()

    if not raw_dets:
        clean_id = subject_id.replace("Person-", "").replace("raw:", "").strip()
        raw_dets = db.query(Detection).filter(
            (Detection.id == clean_id) | (Detection.id.startswith(clean_id)) | (Detection.event_id == subject_id)
        ).all()

    if raw_dets:
        for d in raw_dets:
            d.profile_id = profile.id
            d.status = DetectionStatus.recognized
            d.unregistered_subject_id = None
            if d.embedding_vector is not None and len(d.embedding_vector) > 0:
                emb_vec = d.embedding_vector
                if hasattr(emb_vec, "tolist"):
                    emb_vec = emb_vec.tolist()
                from utils import current_embedding_model_version
                m_tag = d.embedding_model_version or current_embedding_model_version()
                allow_emb, reason = _should_enroll_assigned_embedding(
                    db, profile, emb_vec, m_tag,
                    quality_scores=[getattr(d, "quality_score", None)],
                )
                if allow_emb:
                    db.add(Embedding(id=str(uuid.uuid4()), profile_id=profile.id, vector=emb_vec,
                                     model_version=m_tag))
                    profile.embedding_count = (profile.embedding_count or 0) + 1
                    profile.embedding_status = EmbeddingStatus.indexed
                else:
                    logger.info(
                        "Skipped enrolling detection embedding %s into profile %s: %s",
                        d.id, profile.name, reason,
                    )
            d.confidence = max(float(d.confidence or 0.0), 85.0)
            db.add(d)
        db.commit()
        db.refresh(profile)
        return ProfileResponse.model_validate(profile)

    raise HTTPException(status_code=404, detail="Unregistered subject, source profile, or detection not found")






def _recompute_subject_centroid(subject: UnregisteredSubject, db: Session, commit: bool = True):
    """Recompute representative embedding as normalized centroid of all assigned detections."""
    import numpy as np
    import json
    dets = db.query(Detection.embedding_vector).filter(
        Detection.unregistered_subject_id == subject.id,
        Detection.embedding_vector != None
    ).all()
    if not dets:
        return
    vectors = []
    for (d_vec,) in dets:
        if d_vec is None:
            continue
        if isinstance(d_vec, str):
            d_vec = json.loads(d_vec)
        arr = np.asarray(d_vec, dtype=np.float32).flatten()
        norm = np.linalg.norm(arr)
        if norm >= 1e-6:
            vectors.append(arr / norm)
    if vectors:
        centroid = np.mean(vectors, axis=0)
        c_norm = np.linalg.norm(centroid)
        if c_norm >= 1e-6:
            subject.representative_embedding = (centroid / c_norm).tolist()
            db.add(subject)
            if commit:
                db.commit()


@router.post("/api/unregistered-subjects/{subject_id}/merge", response_model=UnregisteredSubjectResponse)
def merge_unregistered_subject(subject_id: str, req: UnregisteredSubjectMergeRequest, db: Session = Depends(get_db)):
    target = db.query(UnregisteredSubject).filter(
        (UnregisteredSubject.id == subject_id) | (UnregisteredSubject.display_name == subject_id),
        UnregisteredSubject.status == "active"
    ).first()
    source_id = req.resolved_source_id
    source = db.query(UnregisteredSubject).filter(
        (UnregisteredSubject.id == source_id) | (UnregisteredSubject.display_name == source_id),
        UnregisteredSubject.status == "active"
    ).first()
    if not target or not source or target.id == source.id:
        raise HTTPException(status_code=404, detail="Unregistered subject not found")
    _merge_subject_records(db, target, source, recompute_centroid=True)
    db.commit()
    return _subject_response(target, db)





@router.post("/api/unregistered-subjects/transfer-sightings")
def transfer_sightings(req: TransferSightingsRequest, db: Session = Depends(get_db)):
    if not req.detection_ids:
        raise HTTPException(status_code=422, detail="detection_ids cannot be empty")
    target_ref = req.resolved_target_id
    if not target_ref:
        raise HTTPException(status_code=422, detail="target_subject_id cannot be empty")

    # Check if target is a Profile
    profile = db.query(Profile).filter(
        (Profile.id == target_ref) | (func.lower(Profile.name) == func.lower(target_ref))
    ).first()

    if profile:
        count = db.query(Detection).filter(Detection.id.in_(req.detection_ids)).update({
            "profile_id": profile.id,
            "unregistered_subject_id": None,
            "status": DetectionStatus.recognized
        }, synchronize_session=False)
        db.commit()
        return {"status": "success", "transferred_count": count, "target_type": "profile", "target_name": profile.name}

    # Otherwise check if target is an UnregisteredSubject
    subject = db.query(UnregisteredSubject).filter(
        (UnregisteredSubject.id == target_ref) | (UnregisteredSubject.display_name == target_ref),
        UnregisteredSubject.status == "active"
    ).first()

    if subject:
        count = db.query(Detection).filter(Detection.id.in_(req.detection_ids)).update({
            "unregistered_subject_id": subject.id,
            "profile_id": None,
            "status": DetectionStatus.unknown
        }, synchronize_session=False)
        db.commit()
        return {"status": "success", "transferred_count": count, "target_type": "unregistered", "target_name": subject.display_name}

    raise HTTPException(status_code=404, detail=f"Target '{target_ref}' not found as a profile or person")





@router.delete("/api/unregistered-subjects/{subject_id}/events/{event_id}")
def delete_unregistered_event(subject_id: str, event_id: str, db: Session = Depends(get_db)):
    detection = db.query(Detection).filter(
        Detection.unregistered_subject_id == subject_id,
        (Detection.event_id == event_id) | (Detection.id == event_id),
    ).first()
    if not detection:
        raise HTTPException(status_code=404, detail="Unregistered event not found")
    
    if detection.event_id:
        db.query(EventProvenance).filter(EventProvenance.event_id == detection.event_id).delete(synchronize_session=False)
        db.query(SequenceAcknowledgment).filter(SequenceAcknowledgment.last_synced_event_id == detection.event_id).update({"last_synced_event_id": None}, synchronize_session=False)

    db.query(Alert).filter(Alert.detection_id == detection.id).update({"detection_id": None})
    db.delete(detection)
    db.commit()
    return {"deleted": True, "event_id": event_id}





@router.post("/api/unregistered-subjects/bulk-merge")
def bulk_merge_unregistered_subjects(
    req: BulkMergeUnregisteredRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Merge multiple selected unregistered subjects into one target cluster (Operator or Admin)."""
    target = db.query(UnregisteredSubject).filter(
        UnregisteredSubject.id == req.target_id,
        UnregisteredSubject.status == "active",
    ).first()
    if not target:
        raise HTTPException(status_code=404, detail="Target unregistered subject not found")

    source_ids = [sid for sid in req.source_ids if sid and sid != target.id]
    if not source_ids:
        raise HTTPException(status_code=422, detail="At least one source subject is required")

    sources = db.query(UnregisteredSubject).filter(
        UnregisteredSubject.id.in_(source_ids),
        UnregisteredSubject.status == "active",
    ).all()
    merged = 0
    with _cluster_lock:
        for src in sources:
            _merge_subject_records(db, target, src, recompute_centroid=False)
            merged += 1
        if merged > 0:
            db.flush()
            _recompute_subject_centroid(target, db, commit=False)
        db.commit()

    log_audit(
        db,
        action="unregistered.bulk_merge",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        client_ip=request.client.host if request.client else None,
        resource_id=target.id,
        details=f"Merged {merged} subject(s) into {target.display_name}",
    )
    return _subject_response(target, db)


@router.post("/api/unregistered-subjects/bulk-delete")
def bulk_delete_unregistered_subjects(
    req: BulkDeleteUnregisteredRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_admin),
):
    """Delete selected subjects or purge single-sighting low-quality noise (Admin only)."""
    target_ids: List[str] = []
    if req.purge_legacy:
        from utils import current_embedding_model_version
        active_model = current_embedding_model_version()
        det_filter = [
            Detection.unregistered_subject_id.isnot(None),
            Detection.profile_id.is_(None),
            UnregisteredSubject.status == "active",
        ]
        source_enum = _mode_data_source(req.mode)
        if source_enum is not None:
            det_filter.append(Detection.source == source_enum)
        candidate_ids = [
            r[0]
            for r in db.query(Detection.unregistered_subject_id)
            .join(UnregisteredSubject, Detection.unregistered_subject_id == UnregisteredSubject.id)
            .filter(*det_filter)
            .distinct()
            .all()
        ]
        dom_models = _dominant_models_by_subject(db, candidate_ids)
        target_ids = [sid for sid in candidate_ids if dom_models.get(sid, _LEGACY_MODEL_TAG) != active_model]
    elif req.purge_noise:
        det_filter = [
            Detection.unregistered_subject_id.isnot(None),
            Detection.profile_id.is_(None),
            UnregisteredSubject.status == "active",
        ]
        source_enum = _mode_data_source(req.mode)
        if source_enum is not None:
            det_filter.append(Detection.source == source_enum)
        if req.older_than_days is not None and req.older_than_days > 0:
            cutoff = ist_now() - timedelta(days=req.older_than_days)
            det_filter.append(UnregisteredSubject.updated_at <= cutoff)

        avg_q = func.coalesce(UnregisteredSubject.quality_score, func.avg(Detection.quality_score), 0.0)
        having = [func.count(Detection.id) <= req.max_sightings]
        if req.max_quality is not None:
            having.append(avg_q <= req.max_quality)

        rows = (
            db.query(Detection.unregistered_subject_id)
            .join(UnregisteredSubject, Detection.unregistered_subject_id == UnregisteredSubject.id)
            .filter(*det_filter)
            .group_by(Detection.unregistered_subject_id, UnregisteredSubject.quality_score)
            .having(*having)
            .all()
        )
        target_ids = [r[0] for r in rows]
    elif req.subject_ids:
        target_ids = list({sid for sid in req.subject_ids if sid})

    if req.dry_run:
        return {"dry_run": True, "matched_count": len(target_ids), "deleted_count": 0}

    deleted_count = _delete_subject_ids(db, target_ids)
    db.commit()

    log_audit(
        db,
        action="unregistered.bulk_delete",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        client_ip=request.client.host if request.client else None,
        details=f"Deleted {deleted_count} unregistered subject(s) (purge_noise={req.purge_noise}, purge_legacy={req.purge_legacy})",
    )
    return {"dry_run": False, "matched_count": len(target_ids), "deleted_count": deleted_count}


@router.delete("/api/unregistered-subjects/{subject_id}")
def delete_unregistered_subject(subject_id: str, db: Session = Depends(get_db)):
    subject = db.query(UnregisteredSubject).filter(UnregisteredSubject.id == subject_id, UnregisteredSubject.status == "active").first()
    if not subject:
        raise HTTPException(status_code=404, detail="Unregistered subject not found")

    _delete_subject_ids(db, [subject_id])
    db.commit()
    return {"deleted": True, "subject_id": subject_id}



