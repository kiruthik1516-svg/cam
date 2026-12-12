
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from datetime import datetime, timedelta
from typing import List
import uuid
import json

import hashlib
import logging

from database import get_db
from models import *
from schemas import *
from config import settings, IST, ist_now
from dependencies import verify_edge_node, verify_camera_access
from state import continuity_tracker
from websocket import manager
from facial_recognition.version_bundle import ModelConfigVersionBundle
from liveness import verify_server_liveness_and_image, compute_server_face_quality, spoof_is_corroborated
from utils import (
    resolve_detection_identity,
    parse_gender,
    alert_meta_for_detection,
    build_face_log_payload,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=['Detections'])



@router.post("/api/detections", response_model=DetectionResponse)
def create_detection(
    req: DetectionCreateRequest,
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_edge_node)
):
    """
    Endpoint for edge node to push detection logs.

    Idempotency: If event_id is provided, uses it as an idempotency key.
    Retransmitting the same detection with the same event_id returns existing record.

    A plain (sync) function on purpose: FastAPI runs it in a worker thread. Saving one detection takes
    about 20 database round trips; as an async function those ran on the event loop and stalled every
    camera stream, page and WebSocket until the save finished.
    """
    verify_camera_access(api_key, req.camera_id)

    # Ensure timestamp is explicitly strictly IST naive wall-clock time for TIMESTAMP WITHOUT TIME ZONE
    if req.timestamp.tzinfo is None:
        req_timestamp_ist = req.timestamp.replace(tzinfo=IST)
    else:
        req_timestamp_ist = req.timestamp.astimezone(IST)
    naive_ist_timestamp = req_timestamp_ist.replace(tzinfo=None)
    
    sync_info = None
    is_duplicate = False
    is_out_of_order = False
    is_gap_detected = False
    ack_to_update = None

    if req.device_id and req.sequence_number is not None:
        ack = db.query(SequenceAcknowledgment).filter(
            SequenceAcknowledgment.device_id == req.device_id,
            SequenceAcknowledgment.camera_id == req.camera_id
        ).first()
        
        if not ack:
            ack = SequenceAcknowledgment(
                id=str(uuid.uuid4()),
                device_id=req.device_id,
                camera_id=req.camera_id,
                last_acknowledged_sequence=0
            )
            db.add(ack)
            db.flush()
            
        dup_check = db.query(Detection).filter(
            Detection.device_id == req.device_id,
            Detection.camera_id == req.camera_id,
            Detection.sequence_number == req.sequence_number
        ).first()
        
        if dup_check:
            is_duplicate = True
        elif req.sequence_number <= ack.last_acknowledged_sequence:
            is_out_of_order = True
        elif req.sequence_number > ack.last_acknowledged_sequence + 1:
            is_gap_detected = True
            
        if not is_duplicate and req.sequence_number > ack.last_acknowledged_sequence:
            ack.last_acknowledged_sequence = req.sequence_number
            ack_to_update = ack
            
        sync_info = SequenceSyncInfo(
            device_id=req.device_id,
            camera_id=req.camera_id,
            last_acknowledged_sequence=ack.last_acknowledged_sequence,
            is_duplicate=is_duplicate,
            is_out_of_order=is_out_of_order,
            is_gap_detected=is_gap_detected
        )

    # Clock skew detection between edge node and server (R4)
    server_now = datetime.now(IST)
    clock_skew_seconds = round(abs((server_now - req_timestamp_ist).total_seconds()), 3)
    clock_source = req.clock_source or "edge_pc"
    if clock_skew_seconds > 120.0:
        logger.warning(
            f"[CLOCK SKEW WARNING] Camera {req.camera_id} reported timestamp {req_timestamp_ist.isoformat()} "
            f"skewed from server time {server_now.isoformat()} by {clock_skew_seconds:.1f}s "
            f"(drift exceeds 120s threshold; clock_source={clock_source})"
        )

    # Removed python-level memory check to prevent race condition.
    # Duplicates are now handled atomically at the database level via IntegrityError.

    camera = db.query(Camera).filter(Camera.id == req.camera_id).first()
    if not camera:
        camera = Camera(
            id=req.camera_id,
            name=req.camera_name or req.camera_id,
            zone=req.zone,
            status=CameraStatus.online
        )
        db.add(camera)
        db.commit()
        db.refresh(camera)
    else:
        updated_cam = False
        if req.camera_name and (camera.name == camera.id or not camera.name):
            camera.name = req.camera_name
            updated_cam = True
        if req.zone and not camera.zone:
            camera.zone = req.zone
            updated_cam = True
        if updated_cam:
            db.commit()
            db.refresh(camera)
        
    profile_id = None
    profile = None
    profile, profile_id, status = resolve_detection_identity(db, req.identity)

    if profile_id:
        previous = db.query(Detection).filter(
            Detection.profile_id == profile_id,
            Detection.timestamp < req_timestamp_ist,
        ).order_by(Detection.timestamp.desc()).first()
        if previous and previous.camera_id and previous.camera_id != req.camera_id:
            previous_timestamp = previous.timestamp
            if previous_timestamp.tzinfo is None and req_timestamp_ist.tzinfo is not None:
                previous_timestamp = previous_timestamp.replace(tzinfo=req_timestamp_ist.tzinfo)
            elif previous_timestamp.tzinfo is not None and req_timestamp_ist.tzinfo is None:
                previous_timestamp = previous_timestamp.replace(tzinfo=None)
            travel_seconds = (req_timestamp_ist - previous_timestamp).total_seconds()
            
            sim = float(req.confidence)
            if previous.embedding_vector is not None and req.embedding:
                try:
                    import numpy as np
                    v_prev = np.array(previous.embedding_vector, dtype=np.float32).flatten()
                    v_curr = np.array(req.embedding, dtype=np.float32).flatten()
                    norm_prev = np.linalg.norm(v_prev)
                    norm_curr = np.linalg.norm(v_curr)
                    if norm_prev >= 1e-6 and norm_curr >= 1e-6:
                        sim = float(np.dot(v_prev, v_curr) / (norm_prev * norm_curr))
                except Exception:
                    sim = float(req.confidence)

            # Cross-Camera continuity evaluation with topology and temporal constraints
            classification, reasoning = continuity_tracker.evaluate_transition(
                from_camera_id=previous.camera_id,
                to_camera_id=req.camera_id,
                elapsed_seconds=max(0.001, travel_seconds),
                embedding_similarity=sim,
            )
            
            db.add(CameraTransition(
                id=str(uuid.uuid4()),
                profile_id=profile_id,
                from_camera_id=previous.camera_id,
                to_camera_id=req.camera_id,
                detected_at=req_timestamp_ist,
                travel_seconds=travel_seconds,
                confidence=req.confidence,
                transition_type=classification.value,
                similarity=sim,
                temporal_score=reasoning.temporal_score,
                reasoning_metadata=json.dumps(reasoning.to_dict()),
            ))

    if profile is not None:
        profile.last_seen = req_timestamp_ist

    # Phase 9 R11: Multi-domain Server-Side Anti-Spoofing & Liveness Verification
    face_img_data = req.thumbnail or req.face_image
    edge_liveness = float(getattr(req, 'liveness_score', 0.0) or 0.0)
    final_liveness, is_spoof, spoof_reason, bgr_decoded = verify_server_liveness_and_image(
        face_img_data, edge_liveness
    )

    # A lone weak heuristic (e.g. low saturation or glare in a bright room) is recorded in liveness_score but does not
    # flag the detection or raise an alert; only corroborated evidence does (see liveness.spoof_is_corroborated).
    spoof_corroborated = spoof_is_corroborated(spoof_reason, is_spoof)

    # Status update: if a presentation attack is corroborated, flag detection
    if spoof_corroborated:
        status = DetectionStatus.flagged

    # Quality score resolution (Phase 9 R3): use provided, compute from image, or fallback to confidence
    resolved_quality = getattr(req, 'quality_score', None)
    if resolved_quality is None:
        if bgr_decoded is not None:
            resolved_quality = compute_server_face_quality(bgr_decoded, req.confidence)
        else:
            resolved_quality = round(float(req.confidence or 50.0), 1)

    detection = Detection(
        id=str(uuid.uuid4()),
        event_id=req.event_id,  # Required Idempotency key
        embedding_vector=req.embedding,
        device_id=req.device_id,
        sequence_number=req.sequence_number,
        camera_id=req.camera_id,
        profile_id=profile_id,
        timestamp=naive_ist_timestamp,
        status=status,
        confidence=req.confidence,
        bbox=f"[{int(req.bbox[0])}, {int(req.bbox[1])}, {int(req.bbox[2])}, {int(req.bbox[3])}]",
        face_image=face_img_data,
        liveness_score=final_liveness,
        quality_score=resolved_quality,
        age=req.age,
        gender=parse_gender(req.gender),
        wearing_mask=bool(getattr(req, 'wearing_mask', False)),
        wearing_glasses=bool(getattr(req, 'wearing_glasses', False)),
        # PPE: keep None ("not evaluated") as None; bool(None) would record "missing" / "violation".
        wearing_helmet=req.wearing_helmet,
        wearing_vest=req.wearing_vest,
        ppe_compliant=req.ppe_compliant,
        safety_equipment=json.dumps(req.safety_equipment) if req.safety_equipment else None,
        priority=req.priority.value if hasattr(req.priority, 'value') else req.priority,
        config_version=req.camera_config_version or req.config_version or 1,
        detection_model_version=req.detection_model_version or "scrfd_500m_bnkps_v1",
        embedding_model_version=req.embedding_model_version or "w600k_mbf_v1",
        gallery_version=req.gallery_version or 1,
        threshold_version=req.threshold_version or 1,
        camera_config_version=req.camera_config_version or req.config_version or 1,
        algorithm_version=req.algorithm_version or "temporal_fusion_v2",
        version_bundle_hash=req.version_bundle_hash or ModelConfigVersionBundle(
            detection_model_version=req.detection_model_version or "scrfd_500m_bnkps_v1",
            embedding_model_version=req.embedding_model_version or "w600k_mbf_v1",
            gallery_version=req.gallery_version or 1,
            threshold_version=req.threshold_version or 1,
            camera_config_version=req.camera_config_version or req.config_version or 1,
            algorithm_version=req.algorithm_version or "temporal_fusion_v2",
        ).bundle_hash,
    )
    
    from sqlalchemy.exc import IntegrityError
    try:
        db.add(detection)
        db.flush()
        if ack_to_update is not None:
            ack_to_update.last_synced_event_id = req.event_id
        db.commit()
        db.refresh(detection)
        inserted = True

        # Store Provenance Lineage Record
        if req.provenance:
            prov_dict = req.provenance if isinstance(req.provenance, dict) else (
                req.provenance.model_dump() if hasattr(req.provenance, 'model_dump') else req.provenance.dict()
            )
        else:
            prov_dict = {}

        frame_ref = prov_dict.get("frame_reference", f"frm_{req.camera_id}_{int(req_timestamp_ist.timestamp()*1000)}")
        track_id = prov_dict.get("track_id")
        obs_refs = json.dumps(prov_dict.get("observation_references", [f"obs_{frame_ref}_01"]))
        cand_matches = json.dumps(prov_dict.get("candidate_matches", [{"identity": req.identity or "Unknown", "score": req.confidence, "rank": 1}]))
        emb_fp = prov_dict.get("embedding_fingerprint", hashlib.sha256(f"emb_{req.event_id}".encode()).hexdigest())
        dec_tier = prov_dict.get("decision_tier", "LOCAL_HIGH_CONFIDENCE")
        chain_hash = prov_dict.get("provenance_chain_hash", hashlib.sha256(f"chain_{req.event_id}".encode()).hexdigest())

        prov_record = EventProvenance(
            id=str(uuid.uuid4()),
            event_id=req.event_id,
            camera_id=req.camera_id,
            frame_reference=frame_ref,
            track_id=track_id,
            observation_references=obs_refs,
            detection_model_version=req.detection_model_version or "scrfd_500m_bnkps_v1",
            embedding_model_version=req.embedding_model_version or "w600k_mbf_v1",
            embedding_fingerprint=emb_fp,
            candidate_matches=cand_matches,
            decision_tier=dec_tier,
            selected_identity=req.identity or "Unknown",
            confidence=req.confidence,
            decision_timestamp=naive_ist_timestamp,
            sync_event_id=prov_dict.get("sync_event_id", f"sync_{req.event_id}"),
            provenance_chain_hash=chain_hash,
            clock_source=clock_source,
            clock_skew_seconds=clock_skew_seconds,
        )
        db.add(prov_record)
        db.commit()
    except IntegrityError:
        db.rollback()
        # The event_id already exists. This handles concurrent duplicate submissions safely.
        existing = db.query(Detection).filter(Detection.event_id == req.event_id).first()
        if existing:
            logger.info(f"Detection {req.event_id} already exists (idempotent retry)")
            resp = DetectionResponse.model_validate(existing)
            resp.sync_info = sync_info
            resp.inserted = False
            return resp
        raise
    except Exception as e:
        logger.exception(f"Error saving detection {req.event_id}: {e}")
        raise

    # 1. Standard role-based alert evaluation (skip if a corroborated presentation attack is detected)
    if not spoof_corroborated:
        should_alert, severity, reason = alert_meta_for_detection(status, profile, req.identity)
        if should_alert and severity and reason:
            alert = Alert(
                id=str(uuid.uuid4()),
                detection_id=detection.id,
                camera_id=req.camera_id,
                profile_id=profile_id,
                timestamp=req_timestamp_ist,
                severity=severity,
                reason=reason,
                acknowledged=False,
            )
            db.add(alert)
            db.commit()

    # 2. Anti-Spoofing / Presentation Attack Alert & Audit Guard (Phase 9 R11)
    if spoof_corroborated:
        # One critical alert per camera per minute; every flagged detection and audit row is still kept.
        recent_spoof_alert = db.query(Alert.id).filter(
            Alert.camera_id == req.camera_id,
            Alert.reason.ilike("Suspected Presentation Attack%"),
            Alert.timestamp >= ist_now() - timedelta(seconds=60),
        ).first()
        if recent_spoof_alert is None:
            spoof_alert = Alert(
                id=str(uuid.uuid4()),
                detection_id=detection.id,
                camera_id=req.camera_id,
                profile_id=profile_id,
                timestamp=req_timestamp_ist,
                severity="critical",
                reason=f"Suspected Presentation Attack on camera '{req.camera_id}': {spoof_reason} (Liveness: {final_liveness:.2f})",
                acknowledged=False,
            )
            db.add(spoof_alert)

        # Record Security Audit Log warning for SOC / Forensic Review
        audit_entry = AuditLog(
            id=str(uuid.uuid4()),
            timestamp=req_timestamp_ist,
            user_id=None,
            username=f"edge_node:{req.device_id or req.camera_id}",
            role="system",
            action="security.spoof_suspected",
            resource_type="detection",
            resource_id=detection.id,
            client_ip=None,
            details=json.dumps({
                "event_id": req.event_id,
                "camera_id": req.camera_id,
                "edge_liveness": edge_liveness,
                "server_liveness": final_liveness,
                "reason": spoof_reason,
                "status": "flagged",
            }),
        )
        db.add(audit_entry)
        db.commit()
    elif not is_spoof and 0.0 < (detection.liveness_score or 0.0) < settings.liveness_alert_threshold:
        live_val = detection.liveness_score or 0.0
        spoof_alert = Alert(
            id=str(uuid.uuid4()),
            detection_id=detection.id,
            camera_id=req.camera_id,
            profile_id=profile_id,
            timestamp=naive_ist_timestamp,
            severity="critical",
            reason=f"Suspected Presentation Attack / Fake Clone on camera '{req.camera_id}' (Liveness: {live_val:.2f} < {settings.liveness_alert_threshold:.2f})",
            acknowledged=False,
        )
        db.add(spoof_alert)
        db.commit()

    # 3. Stream Freshness & Anti-Replay Alert Guard (skip idempotent outbox retries; debounce per camera)
    time_diff_seconds = (datetime.now(IST) - req_timestamp_ist).total_seconds()
    is_historical_sync = bool(req.device_id and req.sequence_number is not None and (is_out_of_order or is_duplicate))
    if inserted and time_diff_seconds > settings.max_stream_latency_seconds and not is_historical_sync:
        cooldown_cutoff = ist_now() - timedelta(seconds=300)
        recent_skew = db.query(Alert.id).filter(
            Alert.camera_id == req.camera_id,
            Alert.reason.ilike("Stream Timestamp Skew%"),
            Alert.timestamp >= cooldown_cutoff,
        ).first()
        if recent_skew is None:
            replay_alert = Alert(
                id=str(uuid.uuid4()),
                detection_id=detection.id,
                camera_id=req.camera_id,
                profile_id=profile_id,
                timestamp=ist_now(),
                severity="warning",
                reason=f"Stream Timestamp Skew / Suspected Replay on camera '{req.camera_id}': timestamp is {int(time_diff_seconds)}s in the past",
                acknowledged=False,
            )
            db.add(replay_alert)
            db.commit()

    # PPE violation alert (only when a PPE rule applied and an item was positively missing; with cooldown)
    if inserted and detection.ppe_compliant is False:
        from ppe_alerts import build_ppe_violation_alert
        ppe_alert = build_ppe_violation_alert(detection, req.camera_id, detection.source)
        if ppe_alert is not None:
            db.add(ppe_alert)
            db.commit()

    # Live unknown faces are grouped into "Unknown Person N" clusters straight away (in a background
    # thread). This used to happen only on the RTSP worker's separate direct DB write, which stored
    # every live detection twice.
    if (
        inserted
        and detection.profile_id is None
        and detection.embedding_vector is not None
        and detection.status == DetectionStatus.unknown
    ):
        from routers.unregistered import schedule_unregistered_clustering
        schedule_unregistered_clustering()

    face_log = build_face_log_payload(detection, camera, profile)

    # Broadcast face log directly (frontend expects detection fields at message.data).
    # broadcast_sync hands the send to the event loop; this function runs in a worker thread.
    manager.broadcast_sync("alerts", face_log)
    manager.broadcast_sync("kpis", {"refresh": True})

    resp = DetectionResponse.model_validate(detection)
    resp.sync_info = sync_info
    resp.inserted = inserted
    return resp





@router.post("/api/detections/batch", response_model=List[DetectionResponse])
def create_detections_batch(
    reqs: DetectionBatchRequest,
    db: Session = Depends(get_db),
    edge_id: str = Depends(verify_edge_node)
):
    """
    Ingest a batch of detections efficiently (in a worker thread, like create_detection).
    """
    responses = []
    for req in reqs.detections:
        try:
            resp = create_detection(req, db, edge_id)
            responses.append(resp)
        except Exception as e:
            logger.error(f"Failed to process event in batch {req.event_id}: {e}")
            # If one fails, we can just skip it or handle it. 
            # In a real batch we might return partial success or 207 Multi-Status.
            # But here we'll just ignore failed ones from the response to let edge retry them?
            # Actually edge retries everything not returned? Edge expects 200 OK.
            pass
            
    return responses





@router.post("/api/detections/reconcile", response_model=SyncReconciliationResponse)
def reconcile_sync(
    req: SyncReconciliationRequest,
    db: Session = Depends(get_db),
    edge_id: str = Depends(verify_edge_node)
):
    """
    Reconcile edge sync state with the cloud.
    Finds exact missing sequence ranges.
    """
    reconciled_cameras = []
    
    for cam_meta in req.cameras:
        # Check if backend has SequenceAcknowledgment
        ack = db.query(SequenceAcknowledgment).filter(
            SequenceAcknowledgment.device_id == req.device_id,
            SequenceAcknowledgment.camera_id == cam_meta.camera_id
        ).first()
        
        last_ack = ack.last_acknowledged_sequence if ack else 0
        
        # Determine the start of the window we need to check
        # We start from the earliest known 'completed' state, or 1
        edge_completed = cam_meta.last_completed_sequence or 0
        start_search = min(last_ack, edge_completed)
        if start_search == 0:
            start_search = 1
            
        end_search = cam_meta.highest_local_sequence
        
        if end_search < start_search:
            reconciled_cameras.append(CameraSyncRanges(camera_id=cam_meta.camera_id, missing_ranges=[]))
            continue
            
        # Get present sequences in the range
        present_seqs = db.query(Detection.sequence_number).filter(
            Detection.device_id == req.device_id,
            Detection.camera_id == cam_meta.camera_id,
            Detection.sequence_number >= start_search,
            Detection.sequence_number <= end_search
        ).order_by(Detection.sequence_number.asc()).all()
        
        present_set = {seq[0] for seq in present_seqs if seq[0] is not None}
        
        # Find missing ranges
        missing_ranges = []
        current_range_start = None
        
        for seq in range(start_search, end_search + 1):
            if seq not in present_set:
                if current_range_start is None:
                    current_range_start = seq
            else:
                if current_range_start is not None:
                    missing_ranges.append((current_range_start, seq - 1))
                    current_range_start = None
                    
        if current_range_start is not None:
            missing_ranges.append((current_range_start, end_search))
            
        reconciled_cameras.append(CameraSyncRanges(
            camera_id=cam_meta.camera_id,
            missing_ranges=missing_ranges
        ))
        
    return SyncReconciliationResponse(reconciled_cameras=reconciled_cameras)



