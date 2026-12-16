"""FastAPI application entry point."""
import logging
import time
import uuid
import os
import sys
from contextlib import asynccontextmanager
from datetime import datetime
import json
from typing import Optional, Dict, Any

# Add backend directory and parent directory to sys.path
backend_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(backend_dir)
for p in [backend_dir, parent_dir]:
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    from config import IST
    from utils import validate_image_upload
except ModuleNotFoundError:
    from backend.config import IST
    from backend.utils import validate_image_upload

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Depends, Query, Request, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response
from sqlalchemy.orm import Session

try:
    import jwt
except ImportError:
    from jose import jwt  # type: ignore[no-redef]
from auth import SECRET_KEY, ALGORITHM, get_current_user, create_stream_ticket, is_token_revoked

import cv2
import numpy as np

import sys
import os
import asyncio
try:
    import sentry_sdk
    from sentry_sdk.integrations.fastapi import FastApiIntegration
    if os.environ.get("SENTRY_DSN"):
        sentry_sdk.init(
            dsn=os.environ.get("SENTRY_DSN"),
            enable_tracing=True,
            # 100% sampling traced every MJPEG frame request; keep it configurable and low by default.
            traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0.05")),
            profiles_sample_rate=float(os.environ.get("SENTRY_PROFILES_SAMPLE_RATE", "0.0")),
            send_default_pii=False,
        )
except ImportError:
    sentry_sdk = None
import yaml
from pathlib import Path

# Add backend directory and parent directory to sys.path
backend_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(backend_dir)
for p in [backend_dir, parent_dir]:
    if p not in sys.path:
        sys.path.insert(0, p)
try:
    from facial_recognition.detector import CommercialFaceDetector
    from facial_recognition.recognizer import Recognizer
    from facial_recognition.logger import DetectionLogger
    from facial_recognition.pending import PendingSaver
except Exception as e:
    CommercialFaceDetector = None
    Recognizer = None
    DetectionLogger = None
    PendingSaver = None
    logging.getLogger(__name__).warning(f"Could not import facial_recognition modules: {e}")

# ---------- streaming imports ----------
from starlette.responses import StreamingResponse

from config import settings
from database import Base, engine, ensure_detection_event_id_column, ensure_vector_extension, get_db
from models import (
    Camera, Profile, Embedding, CameraTopologyEdge
)
from schemas import (
    CameraEdgeCreateRequest, CameraEdgeResponse, CameraTopologyResponse,
    CrossCameraEvaluationRequest, CrossCameraEvaluationResponse,
    VectorSearchRequest, VectorSearchResponse, VectorSearchMatch,
)
from websocket import manager

from facial_recognition.version_bundle import EmbeddingVersionValidator



from state import (
    ai_models, camera_pipelines, get_frame_slot, topology_graph, continuity_tracker
)

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def _load_recognition_config() -> dict:
    """Load facial_recognition/config.yaml relative to the repo root."""
    root = Path(__file__).resolve().parent.parent
    cfg_path = root / "facial_recognition" / "config.yaml"
    if not cfg_path.exists():
        return {}
    with cfg_path.open("r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _start_camera_pipelines(detector, recognizer, det_logger) -> dict:
    """Instantiate and start one CameraPipeline per configured camera source."""
    try:
        from facial_recognition.main import CameraPipeline, build_camera_sources
        from facial_recognition.pending import PendingSaver as _PS
    except ImportError as exc:
        logger.warning("Cannot start camera pipelines: %s", exc)
        return {}

    cfg = _load_recognition_config()
    cam_w = int(cfg.get("camera_width", 640))
    cam_h = int(cfg.get("camera_height", 480))
    det_w = int(cfg.get("inference_frame_width", 320))
    det_h = int(cfg.get("inference_frame_height", 320))
    reconnect = int(cfg.get("reconnect_interval_seconds", 10))

    root = Path(__file__).resolve().parent.parent / "facial_recognition"
    pending_saver = _PS(root / "pending")

    pipelines = {}
    for camera_id, source in build_camera_sources(cfg):
        try:
            pipeline = CameraPipeline(
                camera_id=camera_id,
                source=source,
                detector=detector,
                recognizer=recognizer,
                logger=det_logger,
                frame_size=(det_w, det_h),
                pending_saver=pending_saver,
                capture_width=cam_w,
                capture_height=cam_h,
                reconnect_interval=reconnect,
                model_name=os.environ.get("FACE_MODEL_PACK", "auto"),
            )
            pipeline.start()
            pipelines[camera_id] = pipeline
            logger.info("Started CameraPipeline: %s (source=%s)", camera_id, source)
        except Exception as exc:
            logger.error("Failed to start pipeline %s: %s", camera_id, exc)
    return pipelines
from utils import (
    is_valid_camera_id,
    register_live_camera,
    compute_gallery_version,
)

def _sync_topology_from_database(db: Session):
    """Synchronize nodes and edges between database and CameraTopologyGraph (solves R5)."""
    if topology_graph is None:
        return

    # 1. Synchronize registered cameras as topology nodes with names and zones
    cameras = db.query(Camera).all()
    for cam in cameras:
        topology_graph.add_node(
            camera_id=cam.id,
            name=cam.name or cam.id,
            zone=cam.zone or "",
        )

    # 2. Synchronize persisted transition edges from the database
    persisted_edges = db.query(CameraTopologyEdge).all()
    if persisted_edges:
        for pe in persisted_edges:
            topology_graph.add_edge(
                from_camera_id=pe.from_camera_id,
                to_camera_id=pe.to_camera_id,
                min_travel_seconds=pe.min_travel_seconds,
                max_travel_seconds=pe.max_travel_seconds,
                typical_travel_seconds=pe.typical_travel_seconds,
                distance_meters=pe.distance_meters,
                transition_probability=pe.transition_probability,
                bidirectional=pe.bidirectional,
            )
        logger.debug("Synchronized %d topology edges from database", len(persisted_edges))
    else:
        # Bootstrap from config.yaml camera_routes if available and DB has no edges yet
        try:
            cfg = _load_recognition_config()
            routes = cfg.get("camera_routes", {})
            max_travel = float(cfg.get("max_camera_travel_seconds", 120.0))
            bootstrapped_count = 0
            for from_cam, targets in routes.items():
                if not isinstance(targets, list):
                    continue
                for to_cam in targets:
                    if not to_cam or from_cam == to_cam:
                        continue
                    # Ensure cameras exist in DB so foreign key constraints succeed
                    for cid in (from_cam, to_cam):
                        if not db.query(Camera).filter(Camera.id == cid).first():
                            clean_name = cid.replace("-", " ").replace("_", " ").title()
                            db.add(Camera(id=cid, name=clean_name, zone="General Facility"))
                    db.flush()

                    new_edge = CameraTopologyEdge(
                        id=str(uuid.uuid4()),
                        from_camera_id=from_cam,
                        to_camera_id=to_cam,
                        min_travel_seconds=2.0,
                        max_travel_seconds=max_travel,
                        typical_travel_seconds=min(15.0, max_travel / 2),
                        distance_meters=10.0,
                        transition_probability=1.0,
                        bidirectional=False,
                    )
                    db.add(new_edge)
                    topology_graph.add_edge(
                        from_camera_id=from_cam,
                        to_camera_id=to_cam,
                        min_travel_seconds=2.0,
                        max_travel_seconds=max_travel,
                        typical_travel_seconds=min(15.0, max_travel / 2),
                        distance_meters=10.0,
                        transition_probability=1.0,
                        bidirectional=False,
                    )
                    bootstrapped_count += 1
            if bootstrapped_count > 0:
                db.commit()
                logger.info("Bootstrapped %d topology edges from config.yaml into database", bootstrapped_count)
        except Exception as exc:
            db.rollback()
            logger.debug("Could not bootstrap initial routes from config: %s", exc)


def _resolve_ledger_db_path() -> str:
    """Resolve a truly writable SQLite outbox path, falling back when NTFS/POSIX ACLs block ./data."""
    explicit = os.environ.get("LEDGER_DB_PATH")
    if explicit:
        os.makedirs(os.path.dirname(os.path.abspath(explicit)), exist_ok=True)
        return explicit

    import sqlite3

    repo_data = Path(__file__).resolve().parent.parent / "data"
    backend_data = Path(__file__).resolve().parent / "data"
    for candidate_dir in (repo_data, backend_data):
        db_file = candidate_dir / "edge_ledger.db"
        try:
            candidate_dir.mkdir(parents=True, exist_ok=True)
            existed = db_file.exists()
            conn = sqlite3.connect(str(db_file), timeout=2.0)
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.rollback()
            finally:
                conn.close()
            if not existed and db_file.exists() and db_file.stat().st_size == 0:
                db_file.unlink(missing_ok=True)
            return str(db_file)
        except (OSError, sqlite3.Error):
            continue

    backend_data.mkdir(parents=True, exist_ok=True)
    return str(backend_data / "edge_ledger.db")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """FastAPI lifespan context manager."""
    # Startup
    ensure_vector_extension()
    Base.metadata.create_all(bind=engine)
    try:
        ensure_detection_event_id_column()
    except Exception as e:
        logger.warning(f"Could not verify schema upgrade columns: {e}")
    logger.info("Database initialized")

    try:
        from database import SessionLocal
        with SessionLocal() as db_session:
            _sync_topology_from_database(db_session)
    except Exception as e:
        logger.warning(f"Could not synchronize camera topology on startup: {e}")
    
    should_load_ai = (
        CommercialFaceDetector is not None
        and (settings.enable_forensic_search or settings.enable_edge_pipelines)
    )

    if should_load_ai:
        logger.info("Loading AI Models via facial_recognition module...")
        try:
            try:
                from engine_v2.inference_runtime import env_use_gpu
                use_gpu = env_use_gpu()
            except Exception:
                use_gpu = os.environ.get("USE_GPU", "false").lower() in ("true", "1", "yes")
            face_pack = os.environ.get("FACE_MODEL_PACK", "auto")
            detector = CommercialFaceDetector(use_gpu=use_gpu, det_size=(640, 640), fast_detector=False, model_name=face_pack)
            ai_models['detector'] = detector
            logger.info(
                "AI Models Loaded (GPU: %s, pack: %s, det: %s, emb: %s)",
                use_gpu, getattr(detector, "model_name", face_pack),
                getattr(detector, "detection_model_version", None),
                getattr(detector, "embedding_model_version", None),
            )
            try:
                from facial_recognition.version_bundle import ModelConfigVersionBundle
                import state
                state.active_version_bundle = ModelConfigVersionBundle(
                    detection_model_version=getattr(detector, "detection_model_version", "omz_face_0204_v1"),
                    embedding_model_version=getattr(detector, "embedding_model_version", "omz_reid_0095_v1"),
                )
            except Exception:
                pass

            # Pre-load recognizer for remote /detect, live RTSP, and forensic features
            if Recognizer is not None and "recognizer" not in ai_models:
                try:
                    cfg = _load_recognition_config()
                    root = Path(__file__).resolve().parent.parent / "facial_recognition"
                    gallery_path = str(root / cfg.get("gallery_path", "known_faces/gallery.npz"))

                    def _sync_gallery_from_db(model_ver: Optional[str] = None) -> Dict[str, Any]:
                        from database import SessionLocal
                        db_sess = SessionLocal()
                        try:
                            return _build_gallery_payload(db_sess, model=model_ver)
                        finally:
                            db_sess.close()

                    ai_models["recognizer"] = Recognizer(
                        gallery_path=gallery_path,
                        # Calibrated for commercial omz_reid_0095_v1 embeddings (fallback if config missing)
                        threshold=float(cfg.get("similarity_threshold", 0.48)),
                        embedding_model_version=getattr(detector, "embedding_model_version", None),
                        sync_fn=_sync_gallery_from_db,
                    )
                except Exception as ex:
                    logger.debug("Could not pre-load recognizer: %s", ex)

            # Pre-load detection logger for live RTSP event ingestion
            if DetectionLogger is not None and "det_logger" not in ai_models:
                try:
                    cfg = _load_recognition_config()
                    root = Path(__file__).resolve().parent.parent / "facial_recognition"
                    log_path = str(root / cfg.get("log_file", "detections.csv"))
                    database_url = os.environ.get("DATABASE_URL", cfg.get("database_url"))
                    # Keep the outbox ledger on a mounted volume (./data) when writable; fall back to backend/data on ACL-restricted hosts.
                    ledger_path = _resolve_ledger_db_path()
                    ai_models["det_logger"] = DetectionLogger(
                        log_path=log_path, db_url=database_url, ledger_db_path=ledger_path,
                        model_tags={
                            "embedding_model_version": getattr(detector, "embedding_model_version", None),
                            "detection_model_version": getattr(detector, "detection_model_version", None),
                        },
                    )
                except Exception as ex:
                    logger.debug("Could not pre-load detection logger: %s", ex)

            # Embedded camera pipelines are opt-in; the normal local workflow
            # runs the edge process separately from the API.
            if settings.enable_edge_pipelines and "recognizer" in ai_models and "det_logger" in ai_models:
                try:
                    started = _start_camera_pipelines(detector, ai_models["recognizer"], ai_models["det_logger"])
                    camera_pipelines.update(started)
                    logger.info("Camera pipelines started: %s", list(camera_pipelines.keys()))
                except Exception as exc:
                    logger.warning("Camera pipelines could not start: %s", exc)
        except Exception as e:
            logger.warning(f"Failed to load AI models: {e}")
    else:
        logger.warning(
            "AI logic is disabled (module missing, running on Render without "
            "ENABLE_FORENSIC_SEARCH=true, or model load skipped)."
        )
        
    from websocket import manager
    await manager.startup()

    retention_task = None
    if settings.detection_image_retention_days > 0:
        try:
            from retention import retention_background_worker
            retention_task = asyncio.create_task(retention_background_worker())
        except Exception as exc:
            logger.warning("Could not launch retention background worker: %s", exc)

    # Camera feed monitor: refreshes heartbeats and raises one "feed lost" alert per outage.
    camera_health_task = None
    try:
        from camera_health import camera_health_background_worker
        from database import SessionLocal as _HealthSessionLocal
        from state import streaming_camera_ids

        async def _notify_camera_health() -> None:
            await manager.broadcast("alerts", {"refresh": True})
            await manager.broadcast("kpis", {"refresh": True})

        camera_health_task = asyncio.create_task(
            camera_health_background_worker(_HealthSessionLocal, streaming_camera_ids, _notify_camera_health)
        )
    except Exception as exc:
        logger.warning("Could not launch camera health monitor: %s", exc)

    # Launch live background RTSP capture workers for all registered camera streams
    try:
        from rtsp_stream_manager import rtsp_stream_manager
        from database import SessionLocal
        rtsp_stream_manager.set_ai_models(
            detector=ai_models.get("detector"),
            recognizer=ai_models.get("recognizer"),
            det_logger=ai_models.get("det_logger"),
            db_session_factory=SessionLocal,
        )
        rtsp_stream_manager.start_all_from_db(SessionLocal)
    except Exception as exc:
        logger.error(f"Failed to initialize RTSP stream manager: {exc}")
        
    yield
    # Shutdown
    logger.info("Shutting down")
    try:
        from rtsp_stream_manager import rtsp_stream_manager
        rtsp_stream_manager.stop_all()
    except Exception:
        pass
    if retention_task:
        retention_task.cancel()
        try:
            await retention_task
        except asyncio.CancelledError:
            pass
    if camera_health_task:
        camera_health_task.cancel()
        try:
            await camera_health_task
        except asyncio.CancelledError:
            pass

    await manager.shutdown()
    for pipeline in camera_pipelines.values():
        try:
            pipeline.stop()
        except Exception:
            logger.exception("Failed to stop pipeline")
    camera_pipelines.clear()
    det_logger_obj = ai_models.get("det_logger")
    if det_logger_obj:
        try:
            det_logger_obj.close()
        except Exception:
            logger.exception("Failed to close det_logger")
    ai_models.clear()



# Interactive API docs list every route; keep them off in production.
_is_production = os.environ.get("ENVIRONMENT", "development").lower() in ("production", "prod")
# API_DOCS_DISABLED hides only the docs (ENVIRONMENT=production also makes the login cookie HTTPS-only, which breaks
# plain-HTTP LAN access to the dashboard).
_docs_off = _is_production or os.environ.get("API_DOCS_DISABLED", "").strip().lower() in ("1", "true", "yes", "on")

app = FastAPI(
    title=settings.api_title,
    version=settings.api_version,
    lifespan=lifespan,
    docs_url=None if _docs_off else "/docs",
    redoc_url=None if _docs_off else "/redoc",
    openapi_url=None if _docs_off else "/openapi.json",
)

from auth import router as auth_router
app.include_router(auth_router)

from routers.system import router as system_router
app.include_router(system_router)

from routers.forensic import router as forensic_router
app.include_router(forensic_router)

from routers.unregistered import router as unregistered_router
app.include_router(unregistered_router)

from routers.logs import router as logs_router
app.include_router(logs_router)

from routers.detections import router as detections_router
app.include_router(detections_router)

from routers.analytics import router as analytics_router
app.include_router(analytics_router)

from routers.cameras import router as cameras_router
app.include_router(cameras_router)

from routers.profiles import router as profiles_router
app.include_router(profiles_router)

from routers.video_audit import router as video_audit_router
app.include_router(video_audit_router)

from routers.users import router as users_router
app.include_router(users_router)

from routers.audit import router as audit_router
app.include_router(audit_router)

from routers.edge_keys import router as edge_keys_router
app.include_router(edge_keys_router)

from routers.hoi_evidence import router as hoi_evidence_router
app.include_router(hoi_evidence_router)

from routers.pipeline_jobs import router as pipeline_jobs_router
app.include_router(pipeline_jobs_router)

from routers.reports import router as reports_router
app.include_router(reports_router)

from routers.sentinel_zones import router as sentinel_zones_router
app.include_router(sentinel_zones_router, prefix="/api/sentinel", tags=["Sentinel Zones"])

from routers.sentinel_sessions import router as sentinel_sessions_router
app.include_router(sentinel_sessions_router, prefix="/api/sentinel", tags=["Sentinel Sessions"])

from routers.sentinel_attendance import router as sentinel_attendance_router
app.include_router(sentinel_attendance_router, prefix="/api/sentinel", tags=["Sentinel Attendance"])

from routers.sentinel_assets import router as sentinel_assets_router
app.include_router(sentinel_assets_router, prefix="/api/sentinel", tags=["Sentinel Assets"])

from routers.sentinel_hazards import router as sentinel_hazards_router
app.include_router(sentinel_hazards_router, prefix="/api/sentinel", tags=["Sentinel Hazards"])

from routers.vision_layers import router as vision_layers_router
app.include_router(vision_layers_router)

class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        ct = response.headers.get("content-type", "")
        if not ct.startswith("multipart/x-mixed-replace"):
            response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        return response

from middleware import JWTMiddleware

app.add_middleware(JWTMiddleware)
app.add_middleware(SecurityHeadersMiddleware)

# CORS middleware with optional wildcard subdomains (e.g. https://*.vercel.app). A "*" matches exactly one
# DNS label, so "https://*.vercel.app" does not match "https://a.b.vercel.app". Origins come from CORS_ORIGINS;
# the defaults allow localhost only.
_exact_origins = []
_regex_patterns = []

for _origin in settings.cors_origins:
    if "*" in _origin:
        import re
        _pattern = "^" + re.escape(_origin).replace(r"\*", "[A-Za-z0-9-]+") + "$"
        _regex_patterns.append(_pattern)
    else:
        _exact_origins.append(_origin)

_combined_origin_regex = "|".join(_regex_patterns) if _regex_patterns else None

app.add_middleware(
    CORSMiddleware,
    allow_origins=_exact_origins,
    allow_origin_regex=_combined_origin_regex,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


from dependencies import verify_edge_node, edge_key_matches


@app.post("/detect")
async def detect_frame(
    file: UploadFile = File(...),
    api_key: str = Depends(verify_edge_node),
):
    """
    Remote face detection endpoint for pc_frame_sender.py and RemoteInsightFaceDetector.
    Accepts multipart/form-data frame and runs GPU/CPU detection + embedding extraction.
    """
    contents = await validate_image_upload(file)

    detector = ai_models.get("detector")
    if detector is None:
        raise HTTPException(status_code=503, detail="AI detector not loaded on this backend instance")

    nparr = np.frombuffer(contents, np.uint8)
    img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
    if img is None:
        raise HTTPException(status_code=400, detail="Failed to decode image frame")

    results = detector.detect(img)
    recognizer = ai_models.get("recognizer")

    detections = []
    for face in results:
        emb = detector.extract_embedding(img, face)
        identity = "Unknown"
        conf = float(face.get("det_score", 1.0))
        status = "unknown"

        if emb is not None and recognizer is not None:
            match_name, match_score = recognizer.recognize(emb)
            if match_name and match_score >= recognizer.threshold:
                identity = match_name
                conf = float(match_score)
                status = "recognized"

        det_data = {
            "bbox": [int(v) for v in face.get("bbox", [0, 0, 0, 0])],
            "confidence": conf,
            "identity": identity,
            "status": status,
            "gender": face.get("gender"),
            "age": face.get("age"),
        }
        if emb is not None:
            det_data["embedding"] = emb.tolist()
        detections.append(det_data)

    return {"detections": detections, "count": len(detections)}


@app.post("/api/internal/notify_update")
async def notify_update(api_key: str = Depends(verify_edge_node)):
    """Endpoint for detection pipeline to notify about new detections."""
    import asyncio
    asyncio.create_task(manager.broadcast("kpis", {"refresh": True}))
    asyncio.create_task(manager.broadcast("alerts", {"refresh": True}))
    return {"status": "ok"}


def _build_gallery_payload(db: Session, model: Optional[str] = None) -> Dict[str, Any]:
    """Assemble version-compatible gallery embeddings directly from DB for both API and in-process sync."""
    from utils import current_embedding_model_version
    model = model or current_embedding_model_version()
    profiles = db.query(Profile).filter(Profile.embedding_count > 0).all()
    labels = []
    embeddings = []
    profile_ids = []
    embedding_ids = []
    skipped = 0
    for profile in profiles:
        for emb in profile.embeddings:
            vec = np.asarray(emb.vector, dtype=np.float32).reshape(-1)
            if not emb.model_version or not EmbeddingVersionValidator.are_compatible(model, emb.model_version, 512, len(vec)):
                skipped += 1
                continue
            embedding_ids.append(str(emb.id))
            labels.append(profile.name)
            embeddings.append(vec.tolist())
            profile_ids.append(profile.id)

    gallery_version = compute_gallery_version(embedding_ids)

    return {
        "version": gallery_version,
        "labels": labels,
        "embeddings": embeddings,
        "profile_ids": profile_ids,
        "embedding_model_version": model,
        "skipped_incompatible": skipped,
        "synced_at": datetime.now(IST).isoformat(),
    }


@app.get("/api/internal/gallery")
def get_gallery(
    model: Optional[str] = Query(None, description="Fingerprint model of the caller (default: this backend's model)"),
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_edge_node)
):
    """Get active gallery embeddings with versioning for edge nodes.

    Only fingerprints made by a model compatible with the caller's are returned: comparing fingerprints from
    different models gives meaningless scores (previously every stored fingerprint was returned)."""
    return _build_gallery_payload(db, model=model)


@app.post("/api/internal/vector-search", response_model=VectorSearchResponse)
def cloud_vector_search(
    req: VectorSearchRequest,
    db: Session = Depends(get_db),
    api_key: str = Depends(verify_edge_node)
):
    """
    Hierarchical cloud vector search against enrolled gallery profiles.
    Strictly validates AI embedding model compatibility before vector comparison
    to prevent silent false matches from comparing vectors in different metric spaces.
    """
    t0 = time.perf_counter()
    query_vec = np.array(req.embedding, dtype=np.float32).flatten()
    q_norm = np.linalg.norm(query_vec)

    # Validate model compatibility against known models
    query_model = req.embedding_model_version or "w600k_mbf_v1"
    if query_model not in EmbeddingVersionValidator.KNOWN_MODEL_DIMENSIONS and not EmbeddingVersionValidator.COMPATIBILITY_GROUPS.get(query_model):
        raise HTTPException(
            status_code=400,
            detail=f"Unrecognized or unsupported embedding model version '{query_model}'.",
        )

    matches = []
    if q_norm >= 1e-6:
        bind = db.get_bind()
        is_pgvector = (
            bind is not None
            and getattr(bind, "dialect", None) is not None
            and bind.dialect.name == "postgresql"
            and hasattr(Embedding.vector, "cosine_distance")
        )

        if is_pgvector:
            # High-performance pgvector index query (solves R9: avoids pulling all vectors into Python)
            norm_query_vec = (query_vec / q_norm).tolist()
            max_distance = float(1.0 - req.threshold)

            query_group = EmbeddingVersionValidator.COMPATIBILITY_GROUPS.get(query_model)
            compatible_models = [query_model]
            if query_group:
                compatible_models = [
                    m for m, g in EmbeddingVersionValidator.COMPATIBILITY_GROUPS.items()
                    if g == query_group and EmbeddingVersionValidator.KNOWN_MODEL_DIMENSIONS.get(m, 512) == len(query_vec)
                ]

            distance_expr = Embedding.vector.cosine_distance(norm_query_vec)
            results = (
                db.query(
                    Profile.id,
                    Profile.name,
                    Embedding.model_version,
                    distance_expr.label("distance"),
                )
                .join(Embedding, Profile.id == Embedding.profile_id)
                .filter(
                    Profile.embedding_count > 0,
                    # Untagged fingerprints are never assumed compatible: their model is unknown.
                    Embedding.model_version.in_(compatible_models),
                    distance_expr <= max_distance,
                )
                .order_by(distance_expr.asc())
                .limit(req.top_k)
                .all()
            )

            for p_id, p_name, emb_model, dist in results:
                sim = round(float(1.0 - dist), 4)
                matches.append(
                    VectorSearchMatch(
                        identity=p_name,
                        score=sim,
                        profile_id=p_id,
                        model_version=emb_model or query_model,
                    )
                )
        else:
            # Resilient in-memory vector comparison for SQLite / non-pgvector test environments
            profiles = db.query(Profile).filter(Profile.embedding_count > 0).all()
            candidates = []
            for p in profiles:
                for emb in p.embeddings:
                    if emb.vector is not None:
                        raw_v = emb.vector
                        if isinstance(raw_v, str):
                            try:
                                raw_v = json.loads(raw_v)
                            except Exception:
                                continue
                        target_vec = np.asarray(raw_v, dtype=np.float32).flatten()
                        emb_model = getattr(emb, 'model_version', None)
                        if not emb_model:
                            continue  # untagged: model unknown, never assumed compatible

                        # Strictly check compatibility
                        if not EmbeddingVersionValidator.are_compatible(query_model, emb_model, len(query_vec), len(target_vec)):
                            continue  # Skip incompatible embeddings during migration

                        t_norm = np.linalg.norm(target_vec)
                        if t_norm >= 1e-6:
                            sim = float(np.dot(query_vec, target_vec) / (q_norm * t_norm))
                            if sim >= req.threshold:
                                candidates.append((p.name, sim, p.id, emb_model))

            # Sort by similarity descending
            candidates.sort(key=lambda x: x[1], reverse=True)
            top_candidates = candidates[:req.top_k]
            for name, score, p_id, emb_model in top_candidates:
                matches.append(VectorSearchMatch(
                    identity=name,
                    score=score,
                    profile_id=p_id,
                    model_version=emb_model,
                ))

    latency_ms = (time.perf_counter() - t0) * 1000.0
    return VectorSearchResponse(
        matches=matches,
        search_latency_ms=latency_ms,
        queried_model_version=query_model,
    )
# ==================== Camera Topology & Cross-Camera Continuity Endpoints ====================

@app.get("/api/topology", response_model=CameraTopologyResponse)
def get_camera_topology(db: Session = Depends(get_db)):
    """Get active camera topology graph with allowed transition edges (synchronized with database)."""
    _sync_topology_from_database(db)
    return topology_graph.to_dict()


@app.post("/api/topology/edges", response_model=CameraEdgeResponse)
def add_topology_edge(
    edge_req: CameraEdgeCreateRequest,
    db: Session = Depends(get_db)
):
    """Add or update an allowed physical transition edge between two cameras, persisted in database (solves R5)."""
    # Ensure from and to cameras exist in database
    for cid in (edge_req.from_camera_id, edge_req.to_camera_id):
        if not db.query(Camera).filter(Camera.id == cid).first():
            clean_name = cid.replace("-", " ").replace("_", " ").title()
            db.add(Camera(id=cid, name=clean_name, zone="General Facility"))
    db.flush()

    # Upsert edge in database
    edge_row = db.query(CameraTopologyEdge).filter(
        CameraTopologyEdge.from_camera_id == edge_req.from_camera_id,
        CameraTopologyEdge.to_camera_id == edge_req.to_camera_id
    ).first()
    if not edge_row:
        edge_row = CameraTopologyEdge(
            id=str(uuid.uuid4()),
            from_camera_id=edge_req.from_camera_id,
            to_camera_id=edge_req.to_camera_id,
        )
        db.add(edge_row)
    edge_row.min_travel_seconds = edge_req.min_travel_seconds
    edge_row.max_travel_seconds = edge_req.max_travel_seconds
    edge_row.typical_travel_seconds = edge_req.typical_travel_seconds
    edge_row.distance_meters = edge_req.distance_meters
    edge_row.transition_probability = edge_req.transition_probability
    edge_row.bidirectional = edge_req.bidirectional

    if edge_req.bidirectional:
        rev_row = db.query(CameraTopologyEdge).filter(
            CameraTopologyEdge.from_camera_id == edge_req.to_camera_id,
            CameraTopologyEdge.to_camera_id == edge_req.from_camera_id
        ).first()
        if not rev_row:
            rev_row = CameraTopologyEdge(
                id=str(uuid.uuid4()),
                from_camera_id=edge_req.to_camera_id,
                to_camera_id=edge_req.from_camera_id,
            )
            db.add(rev_row)
        rev_row.min_travel_seconds = edge_req.min_travel_seconds
        rev_row.max_travel_seconds = edge_req.max_travel_seconds
        rev_row.typical_travel_seconds = edge_req.typical_travel_seconds
        rev_row.distance_meters = edge_req.distance_meters
        rev_row.transition_probability = edge_req.transition_probability
        rev_row.bidirectional = True

    db.commit()

    edge = topology_graph.add_edge(
        from_camera_id=edge_req.from_camera_id,
        to_camera_id=edge_req.to_camera_id,
        min_travel_seconds=edge_req.min_travel_seconds,
        max_travel_seconds=edge_req.max_travel_seconds,
        typical_travel_seconds=edge_req.typical_travel_seconds,
        distance_meters=edge_req.distance_meters,
        transition_probability=edge_req.transition_probability,
        bidirectional=edge_req.bidirectional,
    )
    return {
        "from_camera_id": edge.from_camera_id,
        "to_camera_id": edge.to_camera_id,
        "min_travel_seconds": edge.min_travel_seconds,
        "max_travel_seconds": edge.max_travel_seconds,
        "typical_travel_seconds": edge.typical_travel_seconds,
        "distance_meters": edge.distance_meters,
        "transition_probability": edge.transition_probability,
        "bidirectional": edge.bidirectional,
    }


@app.delete("/api/topology/edges")
def delete_topology_edge(
    from_camera_id: str = Query(..., description="Origin camera id"),
    to_camera_id: str = Query(..., description="Destination camera id"),
    bidirectional: bool = Query(False, description="Also remove reverse edge"),
    db: Session = Depends(get_db)
):
    """Delete an allowed transition edge between cameras from both database and memory."""
    db.query(CameraTopologyEdge).filter(
        CameraTopologyEdge.from_camera_id == from_camera_id,
        CameraTopologyEdge.to_camera_id == to_camera_id
    ).delete()
    if bidirectional:
        db.query(CameraTopologyEdge).filter(
            CameraTopologyEdge.from_camera_id == to_camera_id,
            CameraTopologyEdge.to_camera_id == from_camera_id
        ).delete()
    db.commit()

    if topology_graph is not None:
        topology_graph.remove_edge(from_camera_id, to_camera_id)
        if bidirectional:
            topology_graph.remove_edge(to_camera_id, from_camera_id)

    return {"status": "deleted", "from_camera_id": from_camera_id, "to_camera_id": to_camera_id}


@app.post("/api/tracking/cross-camera-evaluate", response_model=CrossCameraEvaluationResponse)
def evaluate_cross_camera_transition(
    req: CrossCameraEvaluationRequest,
    db: Session = Depends(get_db)
):
    """
    Evaluate cross-camera identity continuity using topology and temporal constraints.
    Returns reasoning metadata and classification (CONFIRMED, PROBABLE, UNCERTAIN).
    """
    classification, reasoning = continuity_tracker.evaluate_transition(
        from_camera_id=req.from_camera_id,
        to_camera_id=req.to_camera_id,
        elapsed_seconds=req.elapsed_seconds,
        embedding_similarity=req.embedding_similarity,
    )
    return reasoning.to_dict()
# ==================== Edge Node Health & Adaptive Controller Endpoints ====================

node_health_store: Dict[str, Dict[str, Any]] = {}

# ==================== Video Streaming Endpoints ====================

def _make_camera_placeholder(
    text: str = "Connecting to camera feed...",
    sub_text: str = "SENTINEL RTSP ENGINE | CHECK DVR / CAMERA POWER OR SETTINGS",
) -> bytes:
    """Generate a high-contrast 16:9 CCTV viewfinder frame with clear status HUD."""
    w, h = 640, 360
    img = np.full((h, w, 3), (34, 26, 22), dtype=np.uint8)  # legible dark slate BGR

    # Subtle outer frame border
    cv2.rectangle(img, (12, 12), (w - 13, h - 13), (62, 50, 44), 1)

    # Viewfinder corner brackets (CCTV aesthetic)
    col = (120, 102, 88)
    L = 24
    # Top-Left
    cv2.line(img, (24, 24), (24 + L, 24), col, 2)
    cv2.line(img, (24, 24), (24, 24 + L), col, 2)
    # Top-Right
    cv2.line(img, (w - 24, 24), (w - 24 - L, 24), col, 2)
    cv2.line(img, (w - 24, 24), (w - 24, 24 + L), col, 2)
    # Bottom-Left
    cv2.line(img, (24, h - 24), (24 + L, h - 24), col, 2)
    cv2.line(img, (24, h - 24), (24, h - 24 - L), col, 2)
    # Bottom-Right
    cv2.line(img, (w - 24, h - 24), (w - 24 - L, h - 24), col, 2)
    cv2.line(img, (w - 24, h - 24), (w - 24, h - 24 - L), col, 2)

    # Subtle target reticle in center
    cv2.drawMarker(img, (w // 2, h // 2), (72, 58, 50), cv2.MARKER_CROSS, 28, 1)

    font = cv2.FONT_HERSHEY_SIMPLEX
    # Corner status pill so status stays visible even if a centered dialog is open
    cv2.rectangle(img, (40, 34), (218, 56), (48, 36, 32), -1)
    cv2.rectangle(img, (40, 34), (218, 56), (95, 115, 145), 1)
    cv2.putText(img, "NO VIDEO SIGNAL", (50, 49), font, 0.42, (165, 195, 245), 1, cv2.LINE_AA)

    # Main camera text
    scale = 0.56
    thickness = 1
    (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)
    cx = max(16, (w - tw) // 2)
    cy = (h // 2) - 8
    cv2.putText(img, text, (cx, cy), font, scale, (235, 240, 245), thickness, cv2.LINE_AA)

    # Secondary status HUD line
    (stw, sth), _ = cv2.getTextSize(sub_text, font, 0.36, 1)
    scx = max(16, (w - stw) // 2)
    cv2.putText(img, sub_text, (scx, cy + 28), font, 0.36, (145, 200, 165), 1, cv2.LINE_AA)

    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else b""

FRAME_STALE_SECONDS = float(os.environ.get("FRAME_STALE_SECONDS", "10"))
SNAPSHOT_RTSP_TIMEOUT_SECONDS = float(os.environ.get("SNAPSHOT_RTSP_TIMEOUT_SECONDS", "8"))

# Set once at import: mutating os.environ per request raced with the RTSP capture threads.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")


def _frame_is_stale(slot) -> bool:
    last = getattr(slot, "last_frame_at", None) or 0.0
    return last > 0 and (time.time() - last) > FRAME_STALE_SECONDS


def _grab_rtsp_snapshot(rtsp_url: str) -> Optional[bytes]:
    """Open an RTSP URL, read one frame and return it as JPEG (blocking; run it in a worker thread)."""
    cap = cv2.VideoCapture(rtsp_url)
    try:
        ret, frame = cap.read()
    finally:
        cap.release()
    if not ret or frame is None:
        return None
    ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return buf.tobytes() if ok else None


async def _mjpeg_frame_generator(camera_id: str):
    """
    Async generator that yields MJPEG boundary chunks for a given camera.

    Priority:
      1. Frame store — JPEG bytes pushed by the remote edge node via
         /ws/video/push/{camera_id} or POST /api/internal/cameras/{camera_id}/frame.
      2. Local CameraPipeline — when running locally with pipeline in-process.
      3. Informative placeholder — keeps the <img> alive with clear status text.
    """
    BOUNDARY = b"--frame"
    BLANK = _make_camera_placeholder(f"Camera [{camera_id}]: Offline / Waiting")
    STALE = _make_camera_placeholder(f"Camera [{camera_id}]: Signal lost")
    last_seq = -1

    while True:
        # --- 1. Remote push via frame store (Render / cloud / RTSP worker) ---
        slot = get_frame_slot(camera_id)
        slot.last_view_at = time.time()  # someone is watching: the worker encodes at full rate
        if slot.jpeg and _frame_is_stale(slot):
            # The producer stopped: say so instead of replaying the last frame as if it were live.
            yield (
                BOUNDARY
                + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                + str(len(STALE)).encode()
                + b"\r\n\r\n"
                + STALE
                + b"\r\n"
            )
            await asyncio.sleep(1.0)
            continue
        if slot.jpeg:
            cur_seq = slot.frame_seq
            if cur_seq != last_seq or last_seq == -1:
                jpeg_bytes = slot.jpeg
                last_seq = cur_seq
                yield (
                    BOUNDARY
                    + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
                    + str(len(jpeg_bytes)).encode()
                    + b"\r\n\r\n"
                    + jpeg_bytes
                    + b"\r\n"
                )
                await asyncio.sleep(0.005)
            else:
                await asyncio.sleep(0.025)
            continue

        # --- 2. Local in-process pipeline (dev / local mode) ---
        pipeline = camera_pipelines.get(camera_id)
        frame = pipeline.get_frame() if pipeline is not None else None
        if frame is not None:
            ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
            jpeg_bytes = buf.tobytes() if ok else BLANK
        else:
            # --- 3. Placeholder ---
            jpeg_bytes = BLANK
            await asyncio.sleep(0.5)  # slow down when idle

        yield (
            BOUNDARY
            + b"\r\nContent-Type: image/jpeg\r\nContent-Length: "
            + str(len(jpeg_bytes)).encode()
            + b"\r\n\r\n"
            + jpeg_bytes
            + b"\r\n"
        )
        if frame is not None:
            await asyncio.sleep(1.0 / 25)  # ~25 fps cap


@app.post(
    "/api/cameras/{camera_id}/stream-ticket",
    summary="Generate single-use stream ticket for live or snapshot view",
)
async def generate_stream_ticket(
    camera_id: str,
    user: str = Depends(get_current_user),
    lifetime_seconds: float = Query(30.0, ge=5.0, le=300.0),
):
    """Generate a short-lived single-use ticket for stream viewing (solves S1/S5)."""
    ticket = create_stream_ticket(camera_id=camera_id, user=user, lifetime_seconds=lifetime_seconds)
    return {
        "ticket": ticket,
        "camera_id": camera_id,
        "expires_in": lifetime_seconds,
    }


@app.get(
    "/api/cameras/{camera_id}/stream",
    summary="MJPEG live stream for an annotated camera feed",
    responses={200: {"content": {"multipart/x-mixed-replace; boundary=frame": {}}}},
)
async def stream_camera(camera_id: str):
    """
    Returns a continuous MJPEG stream for the requested camera.

    Works for any camera_id registered in the running pipeline (e.g. 'webcam',
    'rtsp-1').  When the backend is running on Render or the pipeline has not
    started, a black placeholder frame is streamed instead.
    """
    return StreamingResponse(
        _mjpeg_frame_generator(camera_id),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            # Prevent browsers / proxies from buffering the stream
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/cameras/{camera_id}/stream/snapshot")
async def stream_snapshot(camera_id: str):
    """Return a single JPEG snapshot of the latest annotated frame."""
    # Prefer frame store (cloud/Render), fall back to local pipeline
    slot = get_frame_slot(camera_id)
    slot.last_view_at = time.time()  # snapshot polling counts as watching (full-rate frames for a few seconds)
    if slot.jpeg and not _frame_is_stale(slot):
        return StreamingResponse(
            iter([slot.jpeg]),
            media_type="image/jpeg",
            headers={"Cache-Control": "no-cache"},
        )
    pipeline = camera_pipelines.get(camera_id)
    frame = pipeline.get_frame() if pipeline is not None else None
    if frame is not None:
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        if ok:
            return StreamingResponse(
                iter([buf.tobytes()]),
                media_type="image/jpeg",
                headers={"Cache-Control": "no-cache"},
            )

    # 3. Direct RTSP snapshot fallback for registered live cameras (skip if offline or worker already grabbing)
    camera_offline = False
    try:
        from database import SessionLocal
        from models import Camera, CameraStatus
        from rtsp_stream_manager import rtsp_stream_manager

        def _lookup_camera_stream() -> tuple[Optional[str], bool]:
            with SessionLocal() as db_s:
                cam_row = db_s.query(Camera).filter(Camera.id == camera_id).first()
                if not cam_row:
                    return None, False
                return cam_row.rtsp_url, cam_row.status == CameraStatus.offline

        rtsp_url, camera_offline = await run_in_threadpool(_lookup_camera_stream)
        worker_running = rtsp_stream_manager.has_worker(camera_id)

        if not camera_offline and not worker_running and rtsp_url and rtsp_url.lower().startswith("rtsp://"):
            # Opening RTSP can block for tens of seconds; never do it on the event loop.
            jpeg = await asyncio.wait_for(
                run_in_threadpool(_grab_rtsp_snapshot, rtsp_url),
                timeout=SNAPSHOT_RTSP_TIMEOUT_SECONDS,
            )
            if jpeg:
                return StreamingResponse(
                    iter([jpeg]),
                    media_type="image/jpeg",
                    headers={"Cache-Control": "no-cache"},
                )
    except Exception as exc:
        logger.debug(f"Direct RTSP snapshot fallback error for {camera_id}: {exc}")

    label = (
        f"Camera [{camera_id}]: Turned OFF"
        if camera_offline
        else f"Camera [{camera_id}]: Offline / Waiting"
    )
    jpeg_bytes = _make_camera_placeholder(label)
    return StreamingResponse(
        iter([jpeg_bytes]),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-cache"},
    )


# ==================== Edge Video Push ====================

@app.get("/api/internal/cameras/{camera_id}/status")
async def get_edge_camera_status(
    camera_id: str,
    api_key: str = Depends(verify_edge_node),
):
    """Let edge capture nodes check whether a camera is ON or turned OFF."""
    if not is_valid_camera_id(camera_id):
        raise HTTPException(status_code=400, detail="Invalid camera id")
    from database import SessionLocal
    from models import Camera, CameraStatus

    def _is_enabled() -> bool:
        with SessionLocal() as db_s:
            cam = db_s.query(Camera).filter(Camera.id == camera_id).first()
            return cam is not None and cam.status != CameraStatus.offline

    enabled = await run_in_threadpool(_is_enabled)
    return {"camera_id": camera_id, "enabled": enabled}


@app.post("/api/internal/cameras/{camera_id}/frame", status_code=204)
async def push_camera_frame(
    camera_id: str,
    request: Request,
    raw: bool = Query(False, description="When true, decode raw JPEG and run backend RtspCameraWorker AI+HUD pipeline"),
    api_key: str = Depends(verify_edge_node),
):
    """Accept the latest JPEG from an edge camera over HTTP(S)."""
    jpeg = await request.body()
    if not jpeg or len(jpeg) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Invalid frame size")
    if not is_valid_camera_id(camera_id):
        raise HTTPException(status_code=400, detail="Invalid camera id")

    slot = get_frame_slot(camera_id)
    if not slot.registered:
        # First frame from this camera: make sure it exists in the cameras table.
        slot.registered = await run_in_threadpool(register_live_camera, camera_id)

    if raw:
        frame = await run_in_threadpool(cv2.imdecode, np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise HTTPException(status_code=400, detail="Invalid JPEG image")
        from rtsp_stream_manager import rtsp_stream_manager
        active = await run_in_threadpool(rtsp_stream_manager.push_external_frame, camera_id, frame)
        return Response(
            status_code=204,
            headers={"X-Camera-Enabled": "true" if active else "false"},
        )

    slot.jpeg = jpeg
    slot.last_frame_at = time.time()
    slot.frame_seq += 1
    slot.event.set()
    return Response(status_code=204)


# Legacy WebSocket receiver kept for local deployments.

@app.websocket("/ws/video/push/{camera_id}")
async def video_push(camera_id: str, websocket: WebSocket):
    """
    WebSocket endpoint for the local edge node to push annotated JPEG frames
    to the cloud backend.

    Protocol (binary messages):
      - Edge sends raw JPEG bytes each frame.
      - Server stores the latest bytes in the frame store so MJPEG consumers
        can serve them immediately.

    Authentication:
      - The edge node must include the API key as a query parameter:
        wss://your-backend/ws/video/push/webcam?api_key=<EDGE_API_KEY>
    """
    api_key = websocket.query_params.get("api_key", "")
    if not edge_key_matches(api_key):
        await websocket.close(code=4003, reason="Invalid API key")
        return

    if not is_valid_camera_id(camera_id):
        await websocket.close(code=4400, reason="Invalid camera id")
        return

    await websocket.accept()
    slot = get_frame_slot(camera_id)
    logger.info("Edge node connected for camera '%s'", camera_id)
    try:
        while True:
            data = await websocket.receive_bytes()
            if not data:
                continue
            slot.jpeg = data
            slot.last_frame_at = time.time()
            slot.frame_seq += 1
            slot.event.set()   # wake any waiting MJPEG consumers
            if not slot.registered:
                slot.registered = await run_in_threadpool(register_live_camera, camera_id)
    except WebSocketDisconnect:
        logger.info("Edge node disconnected for camera '%s'", camera_id)
    except Exception as exc:
        logger.warning("video_push error for '%s': %s", camera_id, exc)


# ==================== WebSocket Endpoints ====================

async def authenticate_ws(websocket: WebSocket) -> bool:
    """Validate query token (JWT), cookie, header, or API key before accepting WebSocket connection."""
    token = (
        websocket.query_params.get("token")
        or websocket.cookies.get("sentinel_token")
    )
    if not token:
        auth_header = websocket.headers.get("authorization") or websocket.headers.get("sec-websocket-protocol")
        if auth_header and "bearer " in auth_header.lower():
            token = auth_header.split(" ")[-1].strip()

    if token:
        if is_token_revoked(token):
            return False
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            if payload.get("sub"):
                return True
        except Exception:
            pass

    # No address-based or DEBUG bypass: behind Docker's port publishing every client (LAN included)
    # arrives from the bridge gateway address, so "local" connections cannot be told apart.
    return edge_key_matches(websocket.query_params.get("api_key"))


@app.websocket("/ws/alerts")
async def websocket_alerts(websocket: WebSocket):
    """WebSocket endpoint for real-time alerts."""
    if not await authenticate_ws(websocket):
        await websocket.close(code=4001, reason="Unauthorized: invalid or missing token")
        return
    await manager.connect("alerts", websocket)
    try:
        while True:
            data = await websocket.receive_text()
            logger.info(f"Alert channel message: {data}")
    except WebSocketDisconnect:
        await manager.disconnect("alerts", websocket)


@app.websocket("/ws/cameras")
async def websocket_cameras(websocket: WebSocket):
    """WebSocket endpoint for camera health updates."""
    if not await authenticate_ws(websocket):
        await websocket.close(code=4001, reason="Unauthorized: invalid or missing token")
        return
    await manager.connect("cameras", websocket)
    try:
        while True:
            data = await websocket.receive_text()
            logger.info(f"Camera channel message: {data}")
    except WebSocketDisconnect:
        await manager.disconnect("cameras", websocket)


@app.websocket("/ws/kpis")
async def websocket_kpis(websocket: WebSocket):
    """WebSocket endpoint for real-time KPIs."""
    if not await authenticate_ws(websocket):
        await websocket.close(code=4001, reason="Unauthorized: invalid or missing token")
        return
    await manager.connect("kpis", websocket)
    try:
        while True:
            data = await websocket.receive_text()
            logger.info(f"KPI channel message: {data}")
    except WebSocketDisconnect:
        await manager.disconnect("kpis", websocket)


LIVE_OVERLAY_INTERVAL_SECONDS = 0.25


@app.websocket("/ws/live/{camera_id}")
async def websocket_live_video(websocket: WebSocket, camera_id: str):
    """Live camera video for the dashboard, via the stream relay.

    ?v=src (default) is the camera's own stream, untouched; ?v=web and ?v=hd are H.264 copies for browsers that
    cannot decode the camera's codec (see stream_relay.VARIANTS).

    Binary messages are fMP4 fragments for Media Source Extensions; text messages are the relay's control
    messages ({"type": "mse", ...}) plus {"type": "overlay", ...} with the current AI boxes, which the browser
    draws over the video. Closes with 4404 when no relay is configured, so the dashboard falls back to MJPEG.
    """
    import stream_relay

    if not await authenticate_ws(websocket):
        await websocket.close(code=4001, reason="Unauthorized: invalid or missing token")
        return
    variant = websocket.query_params.get("v", "src")
    if (
        not stream_relay.enabled()
        or not stream_relay.valid_name(camera_id)
        or variant not in stream_relay.VARIANTS
    ):
        await websocket.close(code=4404, reason="Live relay not available for this camera")
        return

    import websockets
    from rtsp_stream_manager import rtsp_stream_manager

    await websocket.accept()
    try:
        async with websockets.connect(
            stream_relay.ws_url(camera_id, variant), max_size=None, open_timeout=10, ping_interval=20,
        ) as upstream:

            async def browser_to_relay() -> None:
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        return
                    if message.get("text") is not None:
                        await upstream.send(message["text"])

            async def relay_to_browser() -> None:
                async for data in upstream:
                    if isinstance(data, bytes):
                        await websocket.send_bytes(data)
                    else:
                        await websocket.send_text(data)

            async def overlays() -> None:
                last = None
                while True:
                    snap = rtsp_stream_manager.overlay_snapshot(camera_id)
                    if snap is not None:
                        # One message per new result (or visible change). "age" tells the browser which moment of
                        # the video the boxes belong to; it is added here so that it does not count as a change.
                        frame_at = snap.pop("frameAt", None)
                        key = (json.dumps(snap, separators=(",", ":")), frame_at if snap["faces"] or snap["tracks"] else None)
                        if key != last:
                            last = key
                            if frame_at:
                                snap["age"] = round(max(0.0, time.time() - frame_at), 2)
                            await websocket.send_text(json.dumps(snap, separators=(",", ":")))
                    await asyncio.sleep(LIVE_OVERLAY_INTERVAL_SECONDS)

            tasks = [asyncio.create_task(t()) for t in (browser_to_relay, relay_to_browser, overlays)]
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for t in pending:
                t.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for t in done:
                exc = t.exception()
                if exc is not None and not isinstance(exc, (WebSocketDisconnect, websockets.ConnectionClosed)):
                    logger.debug("Live video for %s ended: %s", camera_id, exc)
    except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as exc:
        logger.warning("Live relay connection failed for %s: %s", camera_id, exc)
    finally:
        try:
            await websocket.close()
        except Exception:
            pass

