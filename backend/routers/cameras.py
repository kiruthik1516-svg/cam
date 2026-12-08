import uuid
import json
import logging
from typing import Optional, List

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from database import get_db
from state import streaming_camera_ids
from utils import live_camera_ids, archive_camera_ids
from models import Camera, CameraConfig, CameraStatus as CameraStatusEnum
from schemas import (
    CameraResponse, CameraCreateRequest, CameraUpdateRequest, CameraConfigResponse, CameraConfigUpdateRequest,
    CameraConfigRollbackRequest, CameraConfigHistoryResponse, CameraStreamTestRequest, CameraStreamTestResponse
)
from config import ist_now

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Cameras"])

def _effective_camera_status(camera: Camera, streaming: set) -> str:
    if camera.status == CameraStatusEnum.offline:
        return "offline"
    if camera.id in streaming or (camera.status == CameraStatusEnum.online and (camera.rtsp_url or camera.id == "webcam")):
        return "online"
    return "offline"


@router.get("/api/cameras", response_model=list[CameraResponse])
def get_cameras(
    source: Optional[str] = Query(None, description="'live' for cameras streaming now or with live data, 'archive' for imported footage"),
    batch_id: Optional[str] = Query(None, description="With source=archive, limit to one import batch"),
    db: Session = Depends(get_db),
):
    """Get cameras with health status. Without ``source`` every camera row is returned."""
    cameras = db.query(Camera).all()
    streaming = streaming_camera_ids()
    if source == "live":
        live_ids = live_camera_ids(db)
        result = []
        for camera in cameras:
            if camera.id not in live_ids:
                continue
            item = CameraResponse.model_validate(camera)
            item.status = _effective_camera_status(camera, streaming)
            result.append(item)
        return result
    if source == "archive":
        archive_ids = archive_camera_ids(db, batch_id)
        return [CameraResponse.model_validate(c) for c in cameras if c.id in archive_ids]

    result = []
    for camera in cameras:
        item = CameraResponse.model_validate(camera)
        item.status = _effective_camera_status(camera, streaming)
        result.append(item)
    return result


@router.post("/api/cameras", response_model=CameraResponse, status_code=201)
def create_camera(
    payload: CameraCreateRequest,
    db: Session = Depends(get_db),
):
    """Register a new camera device and initialize its default active configuration."""
    cam_id = payload.id.strip()
    existing = db.query(Camera).filter(Camera.id == cam_id).first()
    if existing:
        raise HTTPException(
            status_code=409,
            detail=f"Camera with ID '{cam_id}' already exists."
        )

    now = ist_now()
    new_cam = Camera(
        id=cam_id,
        name=payload.name.strip(),
        zone=payload.zone.strip() if payload.zone else "General",
        ip_address=payload.ip_address.strip() if payload.ip_address else None,
        rtsp_url=payload.rtsp_url.strip() if payload.rtsp_url else None,
        status=CameraStatusEnum.online,
        created_at=now,
        updated_at=now,
    )
    db.add(new_cam)

    default_config = CameraConfig(
        id=str(uuid.uuid4()),
        camera_id=new_cam.id,
        version=1,
        is_active=True,
        detection_threshold=0.50,
        recognition_threshold=0.35,
        quality_thresholds=json.dumps({"min_face_size": 32, "max_pitch": 30, "max_yaw": 30}),
        sampling_rate=1,
        temporal_window=3.0,
        notes="Initial configuration profile on device onboarding",
        created_at=now,
    )
    db.add(default_config)
    db.commit()
    db.refresh(new_cam)

    # Sync node with topology graph if loaded
    from state import topology_graph
    if topology_graph is not None:
        try:
            topology_graph.add_node(
                camera_id=new_cam.id,
                name=new_cam.name or new_cam.id,
                zone=new_cam.zone or "",
            )
        except Exception:
            pass

    if new_cam.rtsp_url or new_cam.id == "webcam":
        try:
            from rtsp_stream_manager import rtsp_stream_manager
            rtsp_stream_manager.register_camera(
                new_cam.id,
                new_cam.rtsp_url or "webcam:0",
                camera_name=new_cam.name or new_cam.id,
                zone=new_cam.zone or "",
            )
        except Exception:
            pass

    logger.info(f"Registered new camera device {new_cam.id} ({new_cam.name})")
    item = CameraResponse.model_validate(new_cam)
    item.status = "online"
    return item


@router.post("/api/cameras/test-stream", response_model=CameraStreamTestResponse)
def test_camera_stream(payload: CameraStreamTestRequest):
    """Test RTSP or local webcam stream connectivity and measure latency and resolution."""
    import socket
    import time
    import os
    from urllib.parse import urlparse
    from rtsp_stream_manager import parse_capture_source

    rtsp_url = payload.rtsp_url.strip()
    parsed_src = parse_capture_source(rtsp_url)
    if parsed_src is None:
        return CameraStreamTestResponse(
            success=False,
            message="Invalid stream source. Use rtsp://... or local webcam (webcam:0)"
        )

    if parsed_src[0] == "webcam":
        import cv2
        t0 = time.time()
        cap = cv2.VideoCapture(parsed_src[1], cv2.CAP_DSHOW) if os.name == "nt" else cv2.VideoCapture(parsed_src[1])
        if not cap.isOpened():
            cap.release()
            cap = cv2.VideoCapture(parsed_src[1])
        ret, frame = cap.read() if cap.isOpened() else (False, None)
        t1 = time.time()
        cap.release()
        if ret and frame is not None:
            h, w = frame.shape[:2]
            latency_ms = max(1, int((t1 - t0) * 1000))
            return CameraStreamTestResponse(
                success=True,
                resolution=f"{w}x{h}",
                latency_ms=latency_ms,
                message=f"Local Webcam #{parsed_src[1]} OK: {w}x{h} active capture (~{latency_ms}ms)",
            )
        return CameraStreamTestResponse(
            success=False,
            message=f"Local Webcam #{parsed_src[1]} could not be opened or is in use by another app.",
        )

    # 1. Quick TCP socket probe
    host = "127.0.0.1"
    port = 554
    try:
        parsed = urlparse(rtsp_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 554

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(min(payload.timeout_seconds or 3.0, 2.0))
        res = sock.connect_ex((host, port))
        sock.close()
        if res != 0:
            return CameraStreamTestResponse(
                success=False,
                message=f"TCP port {port} on {host} is unreachable. Check camera power, IP, and subnet routing."
            )
    except Exception as exc:
        return CameraStreamTestResponse(
            success=False,
            message=f"Network error probing {host}:{port}: {exc}"
        )

    # 2. RTSP frame capture probe
    try:
        import cv2
        os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
        t0 = time.time()
        cap = cv2.VideoCapture(rtsp_url)
        if not cap.isOpened():
            return CameraStreamTestResponse(
                success=False,
                message=f"RTSP stream handshake rejected by {host}:{port}. Check RTSP credentials or channel path."
            )

        ret, frame = cap.read()
        t1 = time.time()
        cap.release()

        if ret and frame is not None:
            h, w = frame.shape[:2]
            latency_ms = max(1, int((t1 - t0) * 1000))
            return CameraStreamTestResponse(
                success=True,
                resolution=f"{w}x{h}",
                latency_ms=latency_ms,
                message=f"RTSP Handshake OK: {w}x{h} active stream, latency ~{latency_ms}ms"
            )
        else:
            return CameraStreamTestResponse(
                success=False,
                message="RTSP connected but failed to decode video frame."
            )
    except Exception as exc:
        return CameraStreamTestResponse(
            success=False,
            message=f"Capture probe error: {exc}"
        )


@router.get("/api/cameras/{camera_id}", response_model=CameraResponse)
def get_camera(camera_id: str, db: Session = Depends(get_db)):
    """Get single camera details."""
    camera = db.query(Camera).filter(Camera.id == camera_id).first()
    if not camera:
        raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")
    item = CameraResponse.model_validate(camera)
    item.status = _effective_camera_status(camera, streaming_camera_ids())
    return item


@router.put("/api/cameras/{camera_id}", response_model=CameraResponse)
def update_camera(
    camera_id: str,
    payload: CameraUpdateRequest,
    db: Session = Depends(get_db),
):
    """Update camera metadata including display name and physical zone (solves R7)."""
    camera = db.query(Camera).filter(Camera.id == camera_id).first()
    if not camera:
        raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")

    if payload.name is not None:
        camera.name = payload.name.strip()
    if payload.zone is not None:
        camera.zone = payload.zone.strip()
    if payload.ip_address is not None:
        camera.ip_address = payload.ip_address.strip()
    if payload.rtsp_url is not None:
        camera.rtsp_url = payload.rtsp_url.strip() or None
    if payload.status is not None:
        camera.status = CameraStatusEnum(payload.status.value)
        if camera.status == CameraStatusEnum.online and camera.id == "webcam" and not camera.rtsp_url:
            camera.rtsp_url = "webcam:0"

    camera.updated_at = ist_now()
    db.commit()
    db.refresh(camera)

    try:
        from rtsp_stream_manager import rtsp_stream_manager
        if camera.status == CameraStatusEnum.offline:
            rtsp_stream_manager.unregister_camera(camera.id)
        elif camera.rtsp_url or camera.id == "webcam":
            rtsp_stream_manager.register_camera(
                camera.id,
                camera.rtsp_url or "webcam:0",
                camera_name=camera.name or camera.id,
                zone=camera.zone or "",
            )
    except Exception:
        pass

    # Sync node with topology graph if loaded
    from state import topology_graph
    if topology_graph is not None:
        topology_graph.add_node(
            camera_id=camera.id,
            name=camera.name or camera.id,
            zone=camera.zone or "",
        )

    item = CameraResponse.model_validate(camera)
    item.status = _effective_camera_status(camera, streaming_camera_ids())
    return item


@router.delete("/api/cameras/{camera_id}")
def delete_camera(camera_id: str, db: Session = Depends(get_db)):
    """Delete a camera row and clean up associated state frame slots (solves R6)."""
    camera = db.query(Camera).filter(Camera.id == camera_id).first()
    if not camera:
        raise HTTPException(status_code=404, detail=f"Camera {camera_id} not found")

    from state import _frame_store
    if camera_id in _frame_store:
        _frame_store.pop(camera_id, None)

    try:
        from rtsp_stream_manager import rtsp_stream_manager
        rtsp_stream_manager.unregister_camera(camera_id)
    except Exception:
        pass

    from state import topology_graph
    if topology_graph is not None:
        try:
            topology_graph.remove_node(camera_id)
        except Exception:
            pass

    from models import CameraConfig, CameraTransition, CameraTopologyEdge
    db.query(CameraConfig).filter(CameraConfig.camera_id == camera_id).delete(synchronize_session=False)
    db.query(CameraTransition).filter(
        (CameraTransition.from_camera_id == camera_id) | (CameraTransition.to_camera_id == camera_id)
    ).delete(synchronize_session=False)
    db.query(CameraTopologyEdge).filter(
        (CameraTopologyEdge.from_camera_id == camera_id) | (CameraTopologyEdge.to_camera_id == camera_id)
    ).delete(synchronize_session=False)

    db.delete(camera)
    db.commit()
    return {"status": "success", "message": f"Camera {camera_id} deleted"}



@router.get("/api/cameras/{camera_id}/config", response_model=CameraConfigResponse)
def get_camera_config(camera_id: str, db: Session = Depends(get_db)):
    """Get active recognition configuration for a specific camera."""
    # Ensure camera exists
    camera = db.query(Camera).filter(Camera.id == camera_id).first()
    if not camera:
        camera = Camera(id=camera_id, name=camera_id, status=CameraStatusEnum.online)
        db.add(camera)
        db.commit()

    config = db.query(CameraConfig).filter(
        CameraConfig.camera_id == camera_id,
        CameraConfig.is_active == True
    ).order_by(CameraConfig.version.desc()).first()

    if not config:
        # Create default initial config (version 1) aligned with calibrated live RTSP defaults
        config = CameraConfig(
            id=str(uuid.uuid4()),
            camera_id=camera_id,
            version=1,
            is_active=True,
            detection_threshold=0.55,
            recognition_threshold=0.46,
            quality_thresholds=json.dumps({"min_quality": 42.0}),
            sampling_rate=1,
            temporal_window=3.0,
            notes="Initial default configuration",
            created_at=ist_now()
        )
        db.add(config)
        db.commit()
        db.refresh(config)

    return CameraConfigResponse.model_validate(config)


@router.post("/api/cameras/{camera_id}/config", response_model=CameraConfigResponse)
@router.put("/api/cameras/{camera_id}/config", response_model=CameraConfigResponse)
def update_camera_config(
    camera_id: str,
    req: CameraConfigUpdateRequest,
    db: Session = Depends(get_db)
):
    """
    Create a new version of recognition configuration for a camera.
    Deactivates older versions and activates the new version.
    """
    camera = db.query(Camera).filter(Camera.id == camera_id).first()
    if not camera:
        camera = Camera(id=camera_id, name=camera_id, status=CameraStatusEnum.online)
        db.add(camera)
        db.commit()

    # Get latest version number
    latest = db.query(CameraConfig).filter(CameraConfig.camera_id == camera_id).order_by(CameraConfig.version.desc()).first()
    next_version = (latest.version + 1) if latest else 1

    # Deactivate current active configs
    db.query(CameraConfig).filter(CameraConfig.camera_id == camera_id, CameraConfig.is_active == True).update({"is_active": False})

    # Serialize quality_thresholds
    q_str = json.dumps(req.quality_thresholds) if req.quality_thresholds is not None else (latest.quality_thresholds if latest else None)

    new_config = CameraConfig(
        id=str(uuid.uuid4()),
        camera_id=camera_id,
        version=next_version,
        is_active=True,
        detection_threshold=req.detection_threshold if req.detection_threshold is not None else (latest.detection_threshold if latest else 0.50),
        recognition_threshold=req.recognition_threshold if req.recognition_threshold is not None else (latest.recognition_threshold if latest else 0.35),
        quality_thresholds=q_str,
        sampling_rate=req.sampling_rate if req.sampling_rate is not None else (latest.sampling_rate if latest else 1),
        temporal_window=req.temporal_window if req.temporal_window is not None else (latest.temporal_window if latest else 3.0),
        notes=req.notes or f"Updated to version {next_version}",
        created_at=ist_now()
    )
    db.add(new_config)
    db.commit()
    db.refresh(new_config)

    try:
        from rtsp_stream_manager import rtsp_stream_manager
        qt_dict = json.loads(new_config.quality_thresholds) if new_config.quality_thresholds else None
        rtsp_stream_manager.apply_camera_config(
            camera_id,
            detection_threshold=new_config.detection_threshold,
            recognition_threshold=new_config.recognition_threshold,
            quality_thresholds=qt_dict,
            temporal_window=new_config.temporal_window,
        )
    except Exception:
        pass

    logger.info(f"Camera {camera_id} configuration updated to version {next_version}")
    return CameraConfigResponse.model_validate(new_config)


@router.post("/api/cameras/{camera_id}/config/rollback/{version}", response_model=CameraConfigResponse)
def rollback_camera_config_path(
    camera_id: str,
    version: int,
    notes: Optional[str] = None,
    db: Session = Depends(get_db)
):
    return _execute_rollback(camera_id, version, notes, db)


@router.post("/api/cameras/{camera_id}/config/rollback", response_model=CameraConfigResponse)
def rollback_camera_config_body(
    camera_id: str,
    payload: CameraConfigRollbackRequest,
    db: Session = Depends(get_db)
):
    return _execute_rollback(camera_id, payload.target_version, payload.notes, db)


def _execute_rollback(camera_id: str, version: int, notes: Optional[str], db: Session):
    """
    Rollback camera configuration to a target historical version.
    Creates a new active version copying parameters from target version.
    """
    target = db.query(CameraConfig).filter(
        CameraConfig.camera_id == camera_id,
        CameraConfig.version == version
    ).first()

    if not target:
        raise HTTPException(status_code=404, detail=f"Configuration version {version} not found for camera {camera_id}")

    latest = db.query(CameraConfig).filter(CameraConfig.camera_id == camera_id).order_by(CameraConfig.version.desc()).first()
    next_version = (latest.version + 1) if latest else 1

    # Deactivate current active
    db.query(CameraConfig).filter(CameraConfig.camera_id == camera_id, CameraConfig.is_active == True).update({"is_active": False})

    rollback_config = CameraConfig(
        id=str(uuid.uuid4()),
        camera_id=camera_id,
        version=next_version,
        is_active=True,
        detection_threshold=target.detection_threshold,
        recognition_threshold=target.recognition_threshold,
        quality_thresholds=target.quality_thresholds,
        sampling_rate=target.sampling_rate,
        temporal_window=target.temporal_window,
        notes=notes or f"Rollback to version {version}",
        created_at=ist_now()
    )
    db.add(rollback_config)
    db.commit()
    db.refresh(rollback_config)

    try:
        from rtsp_stream_manager import rtsp_stream_manager
        qt_dict = json.loads(rollback_config.quality_thresholds) if rollback_config.quality_thresholds else None
        rtsp_stream_manager.apply_camera_config(
            camera_id,
            detection_threshold=rollback_config.detection_threshold,
            recognition_threshold=rollback_config.recognition_threshold,
            quality_thresholds=qt_dict,
            temporal_window=rollback_config.temporal_window,
        )
    except Exception:
        pass

    logger.info(f"Camera {camera_id} rolled back to parameters of v{version} as new v{next_version}")
    return CameraConfigResponse.model_validate(rollback_config)


@router.get("/api/cameras/{camera_id}/config/history", response_model=CameraConfigHistoryResponse)
def get_camera_config_history(camera_id: str, db: Session = Depends(get_db)):
    """Get full configuration audit history for a camera."""
    configs = db.query(CameraConfig).filter(
        CameraConfig.camera_id == camera_id
    ).order_by(CameraConfig.version.desc()).all()

    active = next((c.version for c in configs if c.is_active), 1)

    return CameraConfigHistoryResponse(
        camera_id=camera_id,
        active_version=active,
        history=[CameraConfigResponse.model_validate(c) for c in configs]
    )


from dependencies import verify_edge_node
@router.get("/api/internal/camera_configs", response_model=List[CameraConfigResponse])
def get_all_active_camera_configs(
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_edge_node)
):
    """Bulk sync endpoint for edge nodes to fetch active configurations for all cameras."""
    configs = db.query(CameraConfig).filter(CameraConfig.is_active == True).all()
    return [CameraConfigResponse.model_validate(c) for c in configs]
