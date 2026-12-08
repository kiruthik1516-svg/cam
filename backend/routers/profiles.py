import base64
import uuid
from typing import Optional, List

from fastapi import APIRouter, Depends, Form, File, UploadFile, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from database import get_db
from models import (
    Profile, Embedding, Detection, Alert, CameraTransition,
    ProfileRole as ProfileRoleEnum, EmbeddingStatus as EmbeddingStatusEnum
)
from schemas import ProfileResponse, ProfileUpdateRequest, ProfileMergeRequest
from config import ist_now
from auth import CurrentUser, require_operator, require_admin, log_audit

router = APIRouter(prefix="/api/profiles", tags=["Profiles"])

def _attach_active_model_status(db: Session, profiles: List[Profile]) -> List[ProfileResponse]:
    """Attach active-model embedding counts so the UI can flag profiles needing re-indexing."""
    if not profiles:
        return []
    from utils import current_embedding_model_version
    active_model = current_embedding_model_version()
    profile_ids = [p.id for p in profiles]
    counts = dict(
        db.query(Embedding.profile_id, func.count(Embedding.id))
        .filter(
            Embedding.profile_id.in_(profile_ids),
            Embedding.model_version == active_model,
        )
        .group_by(Embedding.profile_id)
        .all()
    )
    out: List[ProfileResponse] = []
    for p in profiles:
        item = ProfileResponse.model_validate(p)
        active_cnt = int(counts.get(p.id, 0) or 0)
        item.active_model_version = active_model
        item.active_model_embedding_count = active_cnt
        item.needs_reindexing = active_cnt == 0
        out.append(item)
    return out


@router.get("", response_model=list[ProfileResponse])
def get_profiles(
    mode: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """Get all profiles, optionally partitioned by live vs archive phase."""
    filter_mode = (mode or source or "").lower()
    query = db.query(Profile)
    if filter_mode == "live":
        query = query.filter(
            ~Profile.id.like("REAL-%"),
            (Profile.department.is_(None) | (Profile.department != "RO Water Operations")),
            ~Profile.name.like("Operator REAL-%")
        )
    elif filter_mode == "archive":
        query = query.filter(
            (Profile.id.like("REAL-%")) |
            (Profile.department == "RO Water Operations") |
            (Profile.name.like("Operator REAL-%"))
        )
    profiles = query.all()
    return _attach_active_model_status(db, profiles)


@router.get("/{profile_id}", response_model=ProfileResponse)
def get_profile(profile_id: str, db: Session = Depends(get_db)):
    """Get a specific profile."""
    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    return ProfileResponse.model_validate(profile)


@router.post("", response_model=ProfileResponse)
async def create_profile(
    name: str = Form(...),
    role: Optional[str] = Form("visitor"),
    department: Optional[str] = Form(None),
    age: Optional[int] = Form(None),
    gender: Optional[str] = Form("unknown"),
    notes: Optional[str] = Form(None),
    photos: List[UploadFile] = File(None),
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Enroll a new profile and extract face embeddings (Operator or Admin)."""
    if not name or not name.strip():
        raise HTTPException(status_code=422, detail="Profile name cannot be empty")

    embeddings_to_add = []
    if photos:
        # Enrolling from photos needs the face model in this backend process. Fail clearly instead of
        # creating a profile that silently ends up with no embeddings.
        from state import ai_models
        if ai_models.get("detector") is None:
            raise HTTPException(
                status_code=503,
                detail="The face model is not loaded on this backend, so photos cannot be enrolled. "
                       "Set ENABLE_FORENSIC_SEARCH=true and restart the backend.",
            )

        from utils import validate_image_upload, extract_face
        validated_photos = []
        for photo in photos:
            validated_photos.append(await validate_image_upload(photo))

        for photo_bytes in validated_photos:
            found = await extract_face(photo_bytes)
            if found is not None:
                embeddings_to_add.append(found)          # (embedding, image, face)

    try:
        profile_role = ProfileRoleEnum(role) if role else ProfileRoleEnum.visitor
    except ValueError:
        raise HTTPException(status_code=422, detail="Invalid profile role")

    new_id = str(uuid.uuid4())
    profile = Profile(
        id=new_id,
        name=name.strip(),
        role=profile_role,
        department=department.strip() if department else None,
        embedding_status=EmbeddingStatusEnum.indexed if embeddings_to_add else EmbeddingStatusEnum.missing,
        embedding_count=len(embeddings_to_add),
        enrolled_at=ist_now()
    )
    db.add(profile)

    from utils import current_embedding_model_version
    from enrollment_faces import store_enrollment_face
    from state import ai_models
    model_tag = current_embedding_model_version()
    det_tag = getattr(ai_models.get("detector"), "detection_model_version", None)
    db.flush()                                            # the profile row must exist before its crops
    for emb, img, face in embeddings_to_add:
        emb_id = str(uuid.uuid4())
        db_emb = Embedding(
            id=emb_id,
            profile_id=new_id,
            vector=emb.tolist(),
            model_version=model_tag,
        )
        db.add(db_emb)
        # Encrypted face crop, so a future face-model change can re-compute this fingerprint
        store_enrollment_face(db, new_id, img, face, embedding_id=emb_id, source="upload",
                              detection_model_version=det_tag)

    db.commit()
    db.refresh(profile)

    log_audit(
        db=db,
        action="profile.create",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="profile",
        resource_id=new_id,
        details=f"Enrolled profile '{profile.name}' with role '{profile.role.value}'",
    )

    return ProfileResponse.model_validate(profile)


@router.put("/{profile_id}", response_model=ProfileResponse)
def update_profile(
    profile_id: str,
    req: ProfileUpdateRequest,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Update editable profile metadata without changing stored embeddings (Operator or Admin)."""
    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    if req.name is not None:
        if not req.name.strip():
            raise HTTPException(status_code=422, detail="Profile name cannot be empty")
        profile.name = req.name.strip()
    if req.role is not None:
        try:
            profile.role = ProfileRoleEnum(req.role)
        except ValueError:
            raise HTTPException(status_code=422, detail="Invalid profile role")
    if req.department is not None:
        profile.department = req.department.strip() or None
    db.commit()
    db.refresh(profile)

    log_audit(
        db=db,
        action="profile.update",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="profile",
        resource_id=profile_id,
        details=f"Updated profile '{profile.name}'",
    )

    return ProfileResponse.model_validate(profile)


@router.delete("/{profile_id}")
def delete_profile(
    profile_id: str,
    erase_biometrics: bool = Query(False, description="Also remove the face images and vectors stored in this person's past detections"),
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_admin),
):
    """Delete a profile and its vectors. Historical detections are kept (unlinked), unless erase_biometrics=true (Admin only)."""
    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    profile_name = profile.name
    if erase_biometrics:
        db.query(Detection).filter(Detection.profile_id == profile_id).update(
            {"face_image": None, "embedding_vector": None}, synchronize_session=False
        )
    db.query(Detection).filter(Detection.profile_id == profile_id).update({"profile_id": None})
    db.query(Alert).filter(Alert.profile_id == profile_id).update({"profile_id": None})
    db.query(CameraTransition).filter(CameraTransition.profile_id == profile_id).delete(synchronize_session=False)
    db.query(Embedding).filter(Embedding.profile_id == profile_id).delete(synchronize_session=False)
    from enrollment_faces import delete_enrollment_faces
    delete_enrollment_faces(db, profile_id)
    db.delete(profile)
    db.commit()

    log_audit(
        db=db,
        action="profile.delete",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="profile",
        resource_id=profile_id,
        details=f"Deleted profile '{profile_name}' (erase_biometrics={erase_biometrics})",
    )

    return {"deleted": True, "profile_id": profile_id}


@router.delete("/{profile_id}/embeddings/{embedding_id}")
def delete_profile_embedding(
    profile_id: str,
    embedding_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_admin),
):
    """Delete one stored vector and keep the profile count/status consistent (Admin only)."""
    embedding = db.query(Embedding).filter(
        Embedding.id == embedding_id,
        Embedding.profile_id == profile_id,
    ).first()
    if not embedding:
        raise HTTPException(status_code=404, detail="Embedding not found")
    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    db.delete(embedding)
    # and the enrolment crop it was made from (removing an enrolment photo removes both)
    from models import EnrollmentFace
    db.query(EnrollmentFace).filter(EnrollmentFace.profile_id == profile_id,
                                    EnrollmentFace.embedding_id == embedding_id).delete(synchronize_session=False)
    if profile:
        profile.embedding_count = max(0, profile.embedding_count - 1)
        if profile.embedding_count == 0:
            profile.embedding_status = EmbeddingStatusEnum.missing
    db.commit()

    log_audit(
        db=db,
        action="embedding.delete",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="embedding",
        resource_id=embedding_id,
        details=f"Deleted vector embedding from profile '{profile_id}'",
    )

    return {"deleted": True, "embedding_id": embedding_id, "profile_id": profile_id}


@router.delete("/{profile_id}/embeddings")
def delete_profile_embeddings(
    profile_id: str,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_admin),
):
    """Remove all vectors for a profile without deleting the profile (Admin only)."""
    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")
    profile_name = profile.name
    deleted_count = db.query(Embedding).filter(Embedding.profile_id == profile_id).delete(synchronize_session=False)
    from enrollment_faces import delete_enrollment_faces
    delete_enrollment_faces(db, profile_id)               # removing the biometrics removes their source crops too
    profile.embedding_count = 0
    profile.embedding_status = EmbeddingStatusEnum.missing
    db.commit()

    log_audit(
        db=db,
        action="embedding.delete_all",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="profile",
        resource_id=profile_id,
        details=f"Deleted {deleted_count} embeddings from profile '{profile_name}'",
    )

    return {"deleted": True, "profile_id": profile_id, "deleted_count": deleted_count}


@router.post("/merge")
def merge_profiles(
    req: ProfileMergeRequest,
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Merge two profiles (Operator or Admin)."""
    keep_id = req.keepProfile or req.keepProfileId or req.profileAId
    delete_id = req.profileBId if keep_id == req.profileAId else req.profileAId
    
    if not keep_id or not delete_id:
        raise HTTPException(status_code=400, detail="Two profiles are required to merge")
    if keep_id == delete_id:
        raise HTTPException(status_code=400, detail="Choose two different profiles to merge")
    if keep_id not in (req.profileAId, req.profileBId):
        raise HTTPException(status_code=400, detail="The profile to keep must be one of the two being merged")

    keep_profile = db.query(Profile).filter(Profile.id == keep_id).first()
    delete_profile = db.query(Profile).filter(Profile.id == delete_id).first()
    
    if not keep_profile or not delete_profile:
        raise HTTPException(status_code=404, detail="Profile not found")
        
    # Re-assign foreign keys
    db.query(Detection).filter(Detection.profile_id == delete_id).update({"profile_id": keep_id})
    db.query(Embedding).filter(Embedding.profile_id == delete_id).update({"profile_id": keep_id})
    from enrollment_faces import reassign_enrollment_faces
    reassign_enrollment_faces(db, delete_id, keep_id)
    db.query(Alert).filter(Alert.profile_id == delete_id).update({"profile_id": keep_id})
    db.query(CameraTransition).filter(CameraTransition.profile_id == delete_id).update({"profile_id": keep_id})
    db.flush()

    # Recount from the vectors actually attached (adding the two stored counts can drift)
    keep_profile.embedding_count = db.query(Embedding).filter(Embedding.profile_id == keep_id).count()
    keep_profile.embedding_status = (
        EmbeddingStatusEnum.indexed if keep_profile.embedding_count > 0 else EmbeddingStatusEnum.missing
    )
    
    db.delete(delete_profile)
    db.commit()

    log_audit(
        db=db,
        action="profile.merge",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="profile",
        resource_id=keep_id,
        details=f"Merged profile '{delete_id}' into profile '{keep_id}'",
    )
    
    return {
        "merged": True,
        "keptProfileId": keep_id,
        "deletedProfileId": delete_id
    }


def _sync_live_recognizer(db: Session) -> None:
    """Refresh in-memory live Recognizer immediately when embeddings change (best-effort)."""
    try:
        from state import ai_models
        rec = ai_models.get("recognizer")
        if rec is not None and hasattr(rec, "_fetch_gallery_from_api"):
            rec._fetch_gallery_from_api("")
    except Exception:
        pass


@router.post("/{profile_id}/embeddings", response_model=ProfileResponse)
async def add_profile_embeddings(
    profile_id: str,
    photos: List[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Upload additional photo(s) onto an existing profile to index under the active face model."""
    profile = db.query(Profile).filter(Profile.id == profile_id).first()
    if not profile:
        raise HTTPException(status_code=404, detail="Profile not found")

    from state import ai_models
    if ai_models.get("detector") is None:
        raise HTTPException(
            status_code=503,
            detail="The face model is not loaded on this backend, so photos cannot be indexed.",
        )

    from utils import validate_image_upload, extract_face, current_embedding_model_version
    from enrollment_faces import store_enrollment_face

    validated = [await validate_image_upload(photo) for photo in photos]
    extracted = []
    for photo_bytes in validated:
        found = await extract_face(photo_bytes)
        if found is not None:
            extracted.append(found)

    if not extracted:
        raise HTTPException(status_code=422, detail="No clear face detected in uploaded photo(s)")

    model_tag = current_embedding_model_version()
    det_tag = getattr(ai_models.get("detector"), "detection_model_version", None)
    for emb, img, face in extracted:
        emb_id = str(uuid.uuid4())
        db.add(Embedding(
            id=emb_id,
            profile_id=profile.id,
            vector=emb.tolist(),
            model_version=model_tag,
        ))
        store_enrollment_face(
            db, profile.id, img, face, embedding_id=emb_id,
            source="upload", detection_model_version=det_tag,
        )

    db.flush()
    profile.embedding_count = db.query(Embedding).filter(Embedding.profile_id == profile.id).count()
    profile.embedding_status = EmbeddingStatusEnum.indexed
    db.commit()
    db.refresh(profile)
    _sync_live_recognizer(db)

    log_audit(
        db=db,
        action="embedding.add",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        resource_type="profile",
        resource_id=profile.id,
        details=f"Added {len(extracted)} {model_tag} embedding(s) to '{profile.name}'",
    )

    return _attach_active_model_status(db, [profile])[0]


@router.post("/reindex-from-detections")
async def reindex_profiles_from_detections(
    db: Session = Depends(get_db),
    current_user: CurrentUser = Depends(require_operator),
):
    """Auto-index profiles missing active-model embeddings from their best stored detection face crops."""
    from state import ai_models
    detector = ai_models.get("detector")
    if detector is None:
        raise HTTPException(
            status_code=503,
            detail="The face model is not loaded on this backend, so crops cannot be re-indexed.",
        )

    from utils import extract_face, current_embedding_model_version
    active_model = current_embedding_model_version()

    all_profiles = db.query(Profile).filter(~Profile.id.like("REAL-%")).all()
    has_active = {
        pid for (pid,) in db.query(Embedding.profile_id).filter(
            Embedding.model_version == active_model
        ).distinct().all()
    }
    missing_profiles = [p for p in all_profiles if p.id not in has_active]

    reindexed: list[dict] = []
    skipped: list[str] = []

    for prof in missing_profiles:
        dets = (
            db.query(Detection)
            .filter(Detection.profile_id == prof.id, Detection.face_image.isnot(None))
            .order_by(Detection.quality_score.desc().nullslast(), Detection.confidence.desc())
            .limit(5)
            .all()
        )
        added = 0
        for det in dets:
            raw_img = (det.face_image or "").strip()
            if not raw_img:
                continue
            if "," in raw_img and raw_img.startswith("data:"):
                raw_img = raw_img.split(",", 1)[1]
            try:
                img_bytes = base64.b64decode(raw_img)
            except Exception:
                continue
            found = await extract_face(img_bytes)
            if found is None:
                continue
            emb, _, _ = found
            db.add(Embedding(
                id=str(uuid.uuid4()),
                profile_id=prof.id,
                vector=emb.tolist(),
                model_version=active_model,
            ))
            added += 1
            if added >= 3:
                break

        if added > 0:
            db.flush()
            prof.embedding_count = db.query(Embedding).filter(Embedding.profile_id == prof.id).count()
            prof.embedding_status = EmbeddingStatusEnum.indexed
            db.add(prof)
            reindexed.append({"profile_id": prof.id, "name": prof.name, "added": added})
        else:
            skipped.append(prof.name)

    db.commit()
    if reindexed:
        _sync_live_recognizer(db)

    log_audit(
        db=db,
        action="profile.reindex_active_model",
        username=current_user.username,
        role=current_user.role,
        user_id=current_user.id,
        details=f"Auto-reindexed {len(reindexed)} profile(s) to {active_model}",
    )

    return {
        "active_model_version": active_model,
        "reindexed_count": len(reindexed),
        "reindexed": reindexed,
        "still_missing_photos": skipped,
    }
