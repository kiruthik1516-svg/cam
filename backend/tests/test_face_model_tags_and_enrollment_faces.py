"""Face fingerprints carry the model that made them; enrolment face crops are stored encrypted (or not at all)."""

import io
import json
import sys
import uuid
from pathlib import Path

import cv2
import numpy as np
import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

import state
from auth import create_access_token
from database import SessionLocal
from main import app
from models import Embedding, EnrollmentFace, Profile
from facial_recognition.version_bundle import EmbeddingVersionValidator, embedding_model_version_for

client = TestClient(app)


def _auth():
    return {"Authorization": f"Bearer {create_access_token({'sub': 'admin'})}"}


def _edge():
    import os
    return {"X-API-Key": os.environ["EDGE_API_KEY"]}


class _FakeDetector:
    """Stands in for InsightFaceDetector: one face in the middle of the photo."""

    def __init__(self, tag="w600k_r50_v1"):
        self.embedding_model_version = tag
        self.detection_model_version = "scrfd_10g_bnkps_v1"
        rng = np.random.default_rng(1)
        self.vec = rng.normal(size=512).astype(np.float32)

    def detect(self, img):
        h, w = img.shape[:2]
        return [{"bbox": [w * 0.35, h * 0.3, w * 0.65, h * 0.7], "det_score": 0.99,
                 "kps": np.array([[w * .45, h * .45], [w * .55, h * .45], [w * .5, h * .52], [w * .46, h * .6], [w * .54, h * .6]])}]

    def extract_embedding(self, img, face):
        return self.vec


def _photo_bytes(w=640, h=480):
    img = np.random.default_rng(7).integers(60, 180, (h, w, 3), dtype=np.uint8)   # textured, so it counts as sharp
    cv2.circle(img, (w // 2, h // 2), min(w, h) // 6, (40, 160, 220), -1)
    ok, buf = cv2.imencode(".jpg", img)
    return buf.tobytes()


@pytest.fixture
def fake_detector():
    orig = state.ai_models.get("detector")
    det = _FakeDetector()
    state.ai_models["detector"] = det
    yield det
    state.ai_models["detector"] = orig


def _enroll(name):
    return client.post("/api/profiles", headers=_auth(), data={"name": name, "role": "visitor"},
                       files=[("photos", ("a.jpg", io.BytesIO(_photo_bytes()), "image/jpeg")),
                              ("photos", ("b.jpg", io.BytesIO(_photo_bytes(800, 600)), "image/jpeg"))])


# ---------------------------------------------------------------- model tags

def test_pack_names_map_to_their_recognition_model():
    assert embedding_model_version_for("buffalo_s") == "w600k_mbf_v1"
    assert embedding_model_version_for("buffalo_l") == "w600k_r50_v1"
    assert embedding_model_version_for("w600k_mbf_v1") == "w600k_mbf_v1"
    # buffalo_s and buffalo_l fingerprints must never be compared
    assert not EmbeddingVersionValidator.are_compatible("buffalo_s", "buffalo_l", 512, 512)
    assert EmbeddingVersionValidator.are_compatible("buffalo_l", "w600k_r50_v1", 512, 512)


def test_enrolment_tags_fingerprints_with_the_loaded_model(fake_detector, monkeypatch):
    monkeypatch.setenv("FACE_CROP_KEY", "")
    name = f"Tag-{uuid.uuid4().hex[:6]}"
    r = _enroll(name)
    assert r.status_code in (200, 201), r.text
    db = SessionLocal()
    try:
        p = db.query(Profile).filter(Profile.name == name).one()
        tags = {e.model_version for e in db.query(Embedding).filter(Embedding.profile_id == p.id)}
        assert tags == {"w600k_r50_v1"}          # not the old hard-coded "w600k_mbf_v1"
    finally:
        db.close()


def test_gallery_only_returns_fingerprints_compatible_with_the_caller():
    db = SessionLocal()
    pid = str(uuid.uuid4())
    try:
        db.add(Profile(id=pid, name=f"Gal-{pid[:6]}", embedding_count=3))
        vec = np.ones(512, np.float32).tolist()
        # (the test database enforces NOT NULL on the tag, so an unknown tag stands in for legacy untagged rows)
        for tag in ("w600k_mbf_v1", "w600k_r50_v1", "legacy_unknown"):
            db.add(Embedding(id=str(uuid.uuid4()), profile_id=pid, vector=vec, model_version=tag))
        db.commit()
        mine = lambda resp: sum(1 for x in resp.json()["profile_ids"] if x == pid)
        r_s = client.get("/api/internal/gallery", params={"model": "w600k_mbf_v1"}, headers=_edge())
        r_l = client.get("/api/internal/gallery", params={"model": "buffalo_l"}, headers=_edge())
        assert r_s.status_code == 200 and mine(r_s) == 1 and r_s.json()["embedding_model_version"] == "w600k_mbf_v1"
        assert mine(r_l) == 1                     # only the r50 one; unknown models are never assumed compatible
    finally:
        db.query(Embedding).filter(Embedding.profile_id == pid).delete()
        db.query(Profile).filter(Profile.id == pid).delete()
        db.commit()
        db.close()


# ---------------------------------------------------------------- enrolment face crops

def test_crops_are_stored_encrypted_and_follow_the_profile(fake_detector, monkeypatch):
    key = Fernet.generate_key().decode()
    monkeypatch.setenv("FACE_CROP_KEY", key)
    name = f"Crop-{uuid.uuid4().hex[:6]}"
    assert _enroll(name).status_code in (200, 201)
    db = SessionLocal()
    try:
        p = db.query(Profile).filter(Profile.name == name).one()
        pid = p.id
        rows = db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == pid).all()
        assert len(rows) == 2
        emb_ids = {e.id for e in db.query(Embedding).filter(Embedding.profile_id == pid)}
        for row in rows:
            assert not row.image_encrypted.startswith(b"\xff\xd8")            # not a plain JPEG
            jpeg = Fernet(key.encode()).decrypt(row.image_encrypted)
            img = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
            assert img is not None and max(img.shape[:2]) <= 256              # a face crop, not the photo
            assert len(json.loads(row.landmarks)) == 5
            assert row.embedding_id in emb_ids and row.detection_model_version == "scrfd_10g_bnkps_v1"
        from enrollment_faces import load_enrollment_faces
        assert len(load_enrollment_faces(db, pid)) == 2
        # a different key cannot read them (skipped, never mis-decrypted)
        monkeypatch.setenv("FACE_CROP_KEY", Fernet.generate_key().decode())
        assert load_enrollment_faces(db, pid) == []
        monkeypatch.setenv("FACE_CROP_KEY", key)
        # removing one fingerprint removes the crop it was made from
        one_emb = rows[0].embedding_id
        assert client.delete(f"/api/profiles/{pid}/embeddings/{one_emb}", headers=_auth()).status_code == 200
        db.expire_all()
        assert db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == pid).count() == 1
        # deleting the profile removes the rest
        assert client.delete(f"/api/profiles/{pid}", headers=_auth()).status_code == 200
        db.expire_all()
        assert db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == pid).count() == 0
    finally:
        db.close()


def test_no_key_means_no_crops_stored(fake_detector, monkeypatch):
    monkeypatch.setenv("FACE_CROP_KEY", "")
    name = f"NoKey-{uuid.uuid4().hex[:6]}"
    assert _enroll(name).status_code in (200, 201)
    db = SessionLocal()
    try:
        p = db.query(Profile).filter(Profile.name == name).one()
        assert db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == p.id).count() == 0
        assert p.embedding_count == 2                 # enrolment itself still works
    finally:
        db.close()


def test_merge_moves_crops_to_the_kept_profile(fake_detector, monkeypatch):
    monkeypatch.setenv("FACE_CROP_KEY", Fernet.generate_key().decode())
    a, b = f"MA-{uuid.uuid4().hex[:6]}", f"MB-{uuid.uuid4().hex[:6]}"
    assert _enroll(a).status_code in (200, 201) and _enroll(b).status_code in (200, 201)
    db = SessionLocal()
    try:
        a_id = db.query(Profile).filter(Profile.name == a).one().id
        b_id = db.query(Profile).filter(Profile.name == b).one().id
        r = client.post("/api/profiles/merge", headers=_auth(),
                        json={"profileAId": a_id, "profileBId": b_id, "keepProfileId": a_id})
        assert r.status_code == 200, r.text
        db.expire_all()
        assert db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == a_id).count() == 4
        assert db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == b_id).count() == 0
    finally:
        db.close()


# ---------------------------------------------------------------- photo quality

def test_enrolment_refuses_small_and_blurred_photos(fake_detector):
    name = f"Poor-{uuid.uuid4().hex[:6]}"
    flat = cv2.imencode(".jpg", np.full((480, 640, 3), 120, np.uint8))[1].tobytes()
    r = client.post("/api/profiles", headers=_auth(), data={"name": name, "role": "visitor"},
                    files=[("photos", ("good.jpg", io.BytesIO(_photo_bytes()), "image/jpeg")),
                           ("photos", ("tiny.jpg", io.BytesIO(_photo_bytes(150, 120)), "image/jpeg")),
                           ("photos", ("soft.jpg", io.BytesIO(flat), "image/jpeg"))])
    assert r.status_code == 422, r.text
    assert "tiny.jpg: the face is too small" in r.json()["detail"]
    assert "soft.jpg: the face is too blurry" in r.json()["detail"]
    assert "good.jpg" not in r.json()["detail"]
    db = SessionLocal()
    try:
        assert db.query(Profile).filter(Profile.name == name).count() == 0      # nothing half-enrolled
    finally:
        db.close()
