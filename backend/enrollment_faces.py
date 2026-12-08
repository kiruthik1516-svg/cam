"""
Encrypted storage of enrolment face crops.

Why: a face fingerprint (embedding) only works with the model that made it. Without the enrolment photos,
every change of face model means re-photographing every enrolled person, at every customer. Keeping one face
crop per enrolment photo lets an upgrade re-compute fingerprints automatically.

What is stored, per enrolment photo with a detected face:
  - a square crop around the face (1.6 x the face box, at most 256 px a side; not the whole photo),
  - the 5 face landmarks in crop pixels (so any future model can align the face its own way),
  - which detector found it and which fingerprint was made from it.
The crop is encrypted with Fernet (AES-128-CBC + HMAC-SHA256) under FACE_CROP_KEY before it reaches the
database. Without a key nothing is stored (never plaintext). Crops are deleted with the profile, with
"remove all vectors", and follow the profile on merge.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from typing import List, Optional, Tuple

import cv2
import numpy as np

from config import settings

logger = logging.getLogger(__name__)

CROP_SCALE = 1.6
CROP_MAX_SIDE = 256
_warned_no_key = False


def _fernet():
    key = settings.face_crop_key
    if not key:
        return None, None
    from cryptography.fernet import Fernet
    try:
        return Fernet(key.encode()), hashlib.sha256(key.encode()).hexdigest()[:12]
    except Exception as exc:  # malformed key: refuse to store rather than store unencrypted
        logger.error("FACE_CROP_KEY is not a valid Fernet key (%s); enrolment face crops are not stored", exc)
        return None, None


def storage_enabled() -> bool:
    return settings.store_enrollment_faces and _fernet()[0] is not None


def make_enrollment_crop(img: np.ndarray, face: dict) -> Optional[Tuple[bytes, int, int, Optional[list]]]:
    """(JPEG bytes, width, height, landmarks in crop pixels) for one detected face, or None."""
    bbox = face.get("bbox")
    if bbox is None or len(bbox) < 4:
        return None
    x1, y1, x2, y2 = [float(v) for v in bbox[:4]]
    h, w = img.shape[:2]
    half = max(x2 - x1, y2 - y1) * CROP_SCALE / 2
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    l, t = int(max(0, cx - half)), int(max(0, cy - half))
    r, b = int(min(w, cx + half)), int(min(h, cy + half))
    if r - l < 8 or b - t < 8:
        return None
    crop = img[t:b, l:r]
    scale = min(1.0, CROP_MAX_SIDE / max(crop.shape[:2]))
    if scale < 1.0:
        crop = cv2.resize(crop, (max(1, int(round(crop.shape[1] * scale))), max(1, int(round(crop.shape[0] * scale)))),
                          interpolation=cv2.INTER_AREA)
    landmarks = None
    kps = face.get("kps")
    if kps is not None:
        k = np.asarray(kps, dtype=np.float32).reshape(-1, 2)
        landmarks = [[round(float((x - l) * scale), 2), round(float((y - t) * scale), 2)] for x, y in k]
    ok, buf = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 92])
    if not ok:
        return None
    return buf.tobytes(), crop.shape[1], crop.shape[0], landmarks


def store_enrollment_face(db, profile_id: str, img: np.ndarray, face: dict, *, embedding_id: Optional[str] = None,
                          source: str = "upload", detection_model_version: Optional[str] = None) -> bool:
    """Encrypt and add one enrolment crop to the session (caller commits). False when not stored."""
    global _warned_no_key
    if not settings.store_enrollment_faces:
        return False
    fernet, key_id = _fernet()
    if fernet is None:
        if not _warned_no_key:
            logger.warning("FACE_CROP_KEY is not set: enrolment face crops are not stored, so a future face-model "
                           "change will need every person re-enrolled")
            _warned_no_key = True
        return False
    made = make_enrollment_crop(img, face)
    if made is None:
        return False
    jpeg, cw, ch, landmarks = made
    from models import EnrollmentFace
    db.add(EnrollmentFace(
        id=str(uuid.uuid4()), profile_id=profile_id, embedding_id=embedding_id, source=source,
        image_encrypted=fernet.encrypt(jpeg), key_id=key_id, width=cw, height=ch,
        landmarks=json.dumps(landmarks) if landmarks is not None else None,
        detection_model_version=detection_model_version,
    ))
    return True


def load_enrollment_faces(db, profile_id: str) -> List[Tuple[np.ndarray, Optional[list]]]:
    """Decrypted crops (BGR image, landmarks) of a profile, e.g. to re-compute fingerprints with a new model.
    Crops encrypted under another key are skipped (logged)."""
    from models import EnrollmentFace
    fernet, key_id = _fernet()
    if fernet is None:
        return []
    out = []
    for row in db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == profile_id).all():
        if row.key_id != key_id:
            logger.warning("enrolment crop %s was encrypted under another key (%s); skipped", row.id, row.key_id)
            continue
        data = np.frombuffer(fernet.decrypt(row.image_encrypted), np.uint8)
        img = cv2.imdecode(data, cv2.IMREAD_COLOR)
        if img is not None:
            out.append((img, json.loads(row.landmarks) if row.landmarks else None))
    return out


def delete_enrollment_faces(db, profile_id: str) -> int:
    from models import EnrollmentFace
    return db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == profile_id).delete(synchronize_session=False)


def reassign_enrollment_faces(db, from_profile_id: str, to_profile_id: str) -> int:
    from models import EnrollmentFace
    return db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == from_profile_id).update(
        {"profile_id": to_profile_id}, synchronize_session=False)


def count_enrollment_faces(db, profile_id: str) -> int:
    from models import EnrollmentFace
    return db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == profile_id).count()
