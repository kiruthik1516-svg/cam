"""Tests for smart unregistered vector suggestions and batch merge endpoints."""
import os
import sys
import uuid

import numpy as np
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../..")))

from auth import create_access_token
from config import ist_now
from database import SessionLocal
from main import app
from models import (
    DataSource,
    Detection,
    DetectionStatus,
    Embedding,
    EmbeddingStatus,
    Profile,
    ProfileRole,
    UnregisteredSubject,
)


def _unit_vec(seed: int, noise: float = 0.0) -> list[float]:
    rng = np.random.default_rng(seed)
    base = rng.standard_normal(512).astype(np.float32)
    if noise > 0:
        base = base + rng.standard_normal(512).astype(np.float32) * noise
    base /= np.linalg.norm(base)
    return base.tolist()


def _headers(role: str = "admin") -> dict[str, str]:
    tok = create_access_token({"sub": f"test-{role}", "role": role})
    return {"Authorization": f"Bearer {tok}"}


def test_suggestions_and_batch_merge_respect_model_isolation():
    db = SessionLocal()
    created_ids: dict[str, list[str]] = {"det": [], "sub": [], "emb": [], "prof": []}
    try:
        v1 = _unit_vec(101)
        v1_near = _unit_vec(101, noise=0.02)  # cosine ~0.99 with v1
        v2 = _unit_vec(202)
        v3 = _unit_vec(101)  # identical numeric vector, DIFFERENT model tag!

        # Enrolled profile using omz_reid_0095_v1
        prof = Profile(
            id=str(uuid.uuid4()),
            name="Test Worker Suggestion",
            role=ProfileRole.employee,
            department="Lab",
            embedding_status=EmbeddingStatus.indexed,
            embedding_count=1,
        )
        db.add(prof)
        db.flush()
        created_ids["prof"].append(prof.id)

        emb = Embedding(
            id=str(uuid.uuid4()),
            profile_id=prof.id,
            vector=v1,
            model_version="omz_reid_0095_v1",
        )
        db.add(emb)
        created_ids["emb"].append(emb.id)

        # Two unregistered subjects in omz_reid_0095_v1 (high similarity to each other & prof)
        sub_a = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="SugTest A",
            representative_embedding=v1,
            status="active",
        )
        sub_b = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="SugTest B",
            representative_embedding=v1_near,
            status="active",
        )
        # Third subject in w600k_mbf_v1 (must NOT cross-match omz_reid_0095_v1!)
        sub_other_model = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="SugTest OtherModel",
            representative_embedding=v3,
            status="active",
        )
        # Fourth unrelated subject in omz_reid_0095_v1
        sub_unrel = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="SugTest Unrelated",
            representative_embedding=v2,
            status="active",
        )
        db.add_all([sub_a, sub_b, sub_other_model, sub_unrel])
        db.flush()
        created_ids["sub"].extend([sub_a.id, sub_b.id, sub_other_model.id, sub_unrel.id])

        # Add detections so each subject gets sightings count + model tag + live source
        for idx, (sub, mv, cnt) in enumerate([
            (sub_a, "omz_reid_0095_v1", 3),
            (sub_b, "omz_reid_0095_v1", 1),
            (sub_other_model, "w600k_mbf_v1", 2),
            (sub_unrel, "omz_reid_0095_v1", 1),
        ]):
            for k in range(cnt):
                d = Detection(
                    id=str(uuid.uuid4()),
                    camera_id="cam-test",
                    timestamp=ist_now(),
                    status=DetectionStatus.unknown,
                    confidence=0.85,
                    unregistered_subject_id=sub.id,
                    embedding_vector=sub.representative_embedding,
                    embedding_model_version=mv,
                    source=DataSource.live,
                )
                db.add(d)
                created_ids["det"].append(d.id)

        db.commit()

        client = TestClient(app)
        resp = client.get(
            "/api/unregistered-subjects/suggestions?mode=live&min_similarity=0.75",
            headers=_headers("viewer"),
        )
        assert resp.status_code == 200
        payload = resp.json()

        # Verify assign_suggestions matched sub_a & sub_b to prof, but NOT sub_other_model
        assign_sub_ids = {a["subject"]["id"]: a for a in payload["assign_suggestions"]}
        assert sub_a.id in assign_sub_ids
        assert assign_sub_ids[sub_a.id]["profile"]["id"] == prof.id
        assert assign_sub_ids[sub_a.id]["similarity"] >= 0.99
        assert sub_other_model.id not in assign_sub_ids

        # Verify merge_suggestions paired sub_a (keep, 3 sightings) <- sub_b (drop, 1 sighting)
        our_merges = [
            m for m in payload["merge_suggestions"]
            if {m["keep"]["id"], m["drop"]["id"]} == {sub_a.id, sub_b.id}
        ]
        assert len(our_merges) == 1
        assert our_merges[0]["keep"]["id"] == sub_a.id
        assert our_merges[0]["drop"]["id"] == sub_b.id
        assert our_merges[0]["action"] == "merge"

        # sub_other_model must never pair with sub_a across different models
        cross_model = [
            m for m in payload["merge_suggestions"]
            if sub_other_model.id in {m["keep"]["id"], m["drop"]["id"]}
            and sub_a.id in {m["keep"]["id"], m["drop"]["id"]}
        ]
        assert cross_model == []

        # Viewer must be rejected from batch-merge
        v_resp = client.post(
            "/api/unregistered-subjects/suggestions/batch-merge",
            json={"min_similarity": 0.90, "mode": "live"},
            headers=_headers("viewer"),
        )
        assert v_resp.status_code == 403

        # Operator can execute batch-merge
        m_resp = client.post(
            "/api/unregistered-subjects/suggestions/batch-merge",
            json={"min_similarity": 0.90, "mode": "live"},
            headers=_headers("operator"),
        )
        assert m_resp.status_code == 200
        m_data = m_resp.json()
        assert m_data["merged_count"] >= 1

        db.expire_all()
        sub_b_refreshed = db.query(UnregisteredSubject).filter(UnregisteredSubject.id == sub_b.id).first()
        assert sub_b_refreshed.status == "merged"
        sub_a_dets = db.query(Detection).filter(Detection.unregistered_subject_id == sub_a.id).count()
        assert sub_a_dets == 4  # 3 original + 1 moved from sub_b
    finally:
        # Clean up test rows
        db.rollback()
        if created_ids["det"]:
            db.query(Detection).filter(Detection.id.in_(created_ids["det"])).delete(synchronize_session=False)
        if created_ids["emb"]:
            db.query(Embedding).filter(Embedding.id.in_(created_ids["emb"])).delete(synchronize_session=False)
        if created_ids["sub"]:
            db.query(UnregisteredSubject).filter(UnregisteredSubject.id.in_(created_ids["sub"])).delete(synchronize_session=False)
        if created_ids["prof"]:
            db.query(Profile).filter(Profile.id.in_(created_ids["prof"])).delete(synchronize_session=False)
        db.commit()
        db.close()


def test_model_aware_clustering_filters_and_bulk_cleanup():
    from config import settings
    from routers.unregistered import _refresh_unregistered_subjects

    assert settings.unregistered_threshold_for("omz_reid_0095_v1") == 0.52
    assert settings.unregistered_threshold_for("w600k_mbf_v1") == 0.75

    db = SessionLocal()
    created_det_ids: list[str] = []
    created_sub_ids: list[str] = []
    created_prof_ids: list[str] = []
    try:
        # Build two omz_reid_0095_v1 vectors ~0.58 cosine similarity (should cluster together at 0.52!)
        base = np.array(_unit_vec(77), dtype=np.float32)
        ortho = np.array(_unit_vec(88), dtype=np.float32)
        ortho = ortho - np.dot(ortho, base) * base
        ortho /= np.linalg.norm(ortho)
        mixed_58 = 0.58 * base + np.sqrt(1.0 - 0.58 ** 2) * ortho
        mixed_58 /= np.linalg.norm(mixed_58)

        d1 = Detection(
            id=str(uuid.uuid4()),
            camera_id="staff-room-test",
            timestamp=ist_now(),
            status=DetectionStatus.unknown,
            confidence=0.80,
            quality_score=72.0,
            embedding_vector=base.tolist(),
            embedding_model_version="omz_reid_0095_v1",
            source=DataSource.live,
        )
        d2 = Detection(
            id=str(uuid.uuid4()),
            camera_id="staff-room-test",
            timestamp=ist_now(),
            status=DetectionStatus.unknown,
            confidence=0.82,
            quality_score=74.0,
            embedding_vector=mixed_58.tolist(),
            embedding_model_version="omz_reid_0095_v1",
            source=DataSource.live,
        )
        # Noisy single-shot low-quality detection in another camera
        noisy = np.array(_unit_vec(99), dtype=np.float32)
        d_noise = Detection(
            id=str(uuid.uuid4()),
            camera_id="lane-test",
            timestamp=ist_now(),
            status=DetectionStatus.unknown,
            confidence=0.66,
            quality_score=40.0,
            embedding_vector=noisy.tolist(),
            embedding_model_version="omz_reid_0095_v1",
            source=DataSource.live,
        )
        db.add_all([d1, d2, d_noise])
        created_det_ids.extend([d1.id, d2.id, d_noise.id])
        db.commit()

        _refresh_unregistered_subjects(db)
        db.refresh(d1)
        db.refresh(d2)
        db.refresh(d_noise)

        assert d1.unregistered_subject_id is not None
        assert d1.unregistered_subject_id == d2.unregistered_subject_id
        assert d_noise.unregistered_subject_id != d1.unregistered_subject_id
        created_sub_ids.extend([d1.unregistered_subject_id, d_noise.unregistered_subject_id])

        # Legacy profile without active-model embeddings should report needs_reindexing=True
        legacy_prof = Profile(
            id=str(uuid.uuid4()),
            name="Legacy Only User",
            role=ProfileRole.employee,
            department="Ops",
            embedding_status=EmbeddingStatus.indexed,
            embedding_count=1,
        )
        db.add(legacy_prof)
        db.flush()
        created_prof_ids.append(legacy_prof.id)
        db.add(Embedding(
            id=str(uuid.uuid4()),
            profile_id=legacy_prof.id,
            vector=_unit_vec(55),
            model_version="w600k_mbf_v1",
        ))
        db.commit()

        client = TestClient(app)
        p_resp = client.get("/api/profiles", headers=_headers("viewer"))
        assert p_resp.status_code == 200
        legacy_row = next(p for p in p_resp.json() if p["id"] == legacy_prof.id)
        assert legacy_row["needs_reindexing"] is True
        assert legacy_row["active_model_embedding_count"] == 0

        # Filter by min_sightings=2 & camera should return only the 2-sighting cluster
        u_resp = client.get(
            "/api/unregistered-subjects?mode=live&camera=staff-room-test&min_sightings=2&min_quality=60",
            headers=_headers("viewer"),
        )
        assert u_resp.status_code == 200
        assert int(u_resp.headers["X-Total-Count"]) == 1
        assert u_resp.json()[0]["id"] == d1.unregistered_subject_id

        # Bulk delete with purge_noise=True dry_run & apply (Admin only)
        dry_resp = client.post(
            "/api/unregistered-subjects/bulk-delete",
            json={"purge_noise": True, "max_sightings": 1, "max_quality": 45.0, "mode": "live", "dry_run": True},
            headers=_headers("admin"),
        )
        assert dry_resp.status_code == 200
        assert dry_resp.json()["matched_count"] >= 1

        # Operator must be rejected (403) from bulk-delete
        op_del = client.post(
            "/api/unregistered-subjects/bulk-delete",
            json={"subject_ids": [d_noise.unregistered_subject_id]},
            headers=_headers("operator"),
        )
        assert op_del.status_code == 403

        real_del = client.post(
            "/api/unregistered-subjects/bulk-delete",
            json={"subject_ids": [d_noise.unregistered_subject_id]},
            headers=_headers("admin"),
        )
        assert real_del.status_code == 200
        assert real_del.json()["deleted_count"] == 1

        # Add a legacy w600k_mbf_v1 cluster + test active_model_only filtering & purge_legacy
        legacy_sub = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="Legacy Test Cluster",
            representative_embedding=_unit_vec(66),
            status="active",
        )
        db.add(legacy_sub)
        db.flush()
        created_sub_ids.append(legacy_sub.id)
        d_leg = Detection(
            id=str(uuid.uuid4()),
            camera_id="staff-room-test",
            timestamp=ist_now(),
            status=DetectionStatus.unknown,
            confidence=0.80,
            quality_score=70.0,
            unregistered_subject_id=legacy_sub.id,
            embedding_vector=legacy_sub.representative_embedding,
            embedding_model_version="w600k_mbf_v1",
            source=DataSource.live,
        )
        db.add(d_leg)
        created_det_ids.append(d_leg.id)
        db.commit()

        active_only_resp = client.get(
            "/api/unregistered-subjects?mode=live&active_model_only=true",
            headers=_headers("viewer"),
        )
        assert active_only_resp.status_code == 200
        returned_ids = {item["id"] for item in active_only_resp.json()}
        assert d1.unregistered_subject_id in returned_ids
        assert legacy_sub.id not in returned_ids

        leg_dry = client.post(
            "/api/unregistered-subjects/bulk-delete",
            json={"purge_legacy": True, "mode": "live", "dry_run": True},
            headers=_headers("admin"),
        )
        assert leg_dry.status_code == 200
        assert leg_dry.json()["matched_count"] >= 1

        leg_del = client.post(
            "/api/unregistered-subjects/bulk-delete",
            json={"purge_legacy": True, "mode": "live", "dry_run": False},
            headers=_headers("admin"),
        )
        assert leg_del.status_code == 200
        assert leg_del.json()["deleted_count"] >= 1

        # Test batch-assign against an active-model enrolled profile matching base vector
        active_prof = Profile(
            id=str(uuid.uuid4()),
            name="Active Omz Staff",
            role=ProfileRole.employee,
            department="Lab",
            embedding_status=EmbeddingStatus.indexed,
            embedding_count=1,
        )
        db.add(active_prof)
        db.flush()
        created_prof_ids.append(active_prof.id)
        db.add(Embedding(
            id=str(uuid.uuid4()),
            profile_id=active_prof.id,
            vector=base.tolist(),
            model_version="omz_reid_0095_v1",
        ))
        db.commit()

        assigned_sub_id = d1.unregistered_subject_id
        ba_resp = client.post(
            "/api/unregistered-subjects/suggestions/batch-assign",
            json={"min_confidence": "high", "mode": "live", "active_model_only": True},
            headers=_headers("operator"),
        )
        assert ba_resp.status_code == 200
        assert ba_resp.json()["assigned_count"] >= 1
        db.expire_all()
        reassigned_sub = db.query(UnregisteredSubject).filter(
            UnregisteredSubject.id == assigned_sub_id
        ).first()
        assert reassigned_sub is not None
        assert reassigned_sub.status == "assigned"
        db.refresh(d1)
        assert d1.profile_id == active_prof.id
        assert d1.unregistered_subject_id is None

        # Poisoned/ambiguous cluster assignment must NOT pollute target profile's Embedding table
        other_vec = np.array(_unit_vec(303), dtype=np.float32)
        other_prof = Profile(
            id=str(uuid.uuid4()),
            name="Other Clean Staff",
            role=ProfileRole.employee,
            department="Lab",
            embedding_status=EmbeddingStatus.indexed,
            embedding_count=1,
        )
        db.add(other_prof)
        db.flush()
        created_prof_ids.append(other_prof.id)
        db.add(Embedding(
            id=str(uuid.uuid4()),
            profile_id=other_prof.id,
            vector=other_vec.tolist(),
            model_version="omz_reid_0095_v1",
        ))
        poison_sub = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="Poison Cluster",
            representative_embedding=other_vec.tolist(),
            quality_score=65.0,
            status="active",
        )
        lowq_sub = UnregisteredSubject(
            id=str(uuid.uuid4()),
            display_name="Low Quality Cluster",
            representative_embedding=base.tolist(),
            quality_score=28.0,
            status="active",
        )
        db.add_all([poison_sub, lowq_sub])
        db.flush()
        created_sub_ids.extend([poison_sub.id, lowq_sub.id])
        db.commit()

        before_cnt = db.query(Embedding).filter(Embedding.profile_id == active_prof.id).count()
        for bad_sub in (poison_sub, lowq_sub):
            r_bad = client.post(
                f"/api/unregistered-subjects/{bad_sub.id}/assign",
                json={"profile_id": active_prof.id},
                headers=_headers("operator"),
            )
            assert r_bad.status_code == 200
        after_cnt = db.query(Embedding).filter(Embedding.profile_id == active_prof.id).count()
        assert after_cnt == before_cnt
    finally:
        db.rollback()
        if created_det_ids:
            db.query(Detection).filter(Detection.id.in_(created_det_ids)).delete(synchronize_session=False)
        if created_sub_ids:
            db.query(UnregisteredSubject).filter(UnregisteredSubject.id.in_(created_sub_ids)).delete(synchronize_session=False)
        if created_prof_ids:
            db.query(Embedding).filter(Embedding.profile_id.in_(created_prof_ids)).delete(synchronize_session=False)
            db.query(Profile).filter(Profile.id.in_(created_prof_ids)).delete(synchronize_session=False)
        db.commit()
        db.close()
