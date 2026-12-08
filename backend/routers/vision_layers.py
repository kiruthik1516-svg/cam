"""
FastAPI Router for Sentinel Vision OS Multi-Model Pipeline & Policy Engine.
Allows dynamic configuration of AI detection layers and zone-based compliance rules.
"""

from typing import Any, Dict, List, Optional
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field

from engine_v2.vision_registry import get_vision_registry, is_safe_model_path
from engine_v2.vision_rules import get_vision_rule_engine

router = APIRouter(prefix="/api/vision-layers", tags=["Vision Layers & AI Detectors"])

# Target types wired into both live RTSP workers and archive ingestion.
PIPELINE_CONNECTED_TARGETS = {"person_crop", "full_frame", "polygon_zone"}
PIPELINE_CONNECTED_LAYERS = {
    "ppe_safety",
    "fire_smoke",
    "industrial_vehicles",
    "mobile_distraction",
    "pest_perimeter",
}


class DetectorUpdateRequest(BaseModel):
    enabled: Optional[bool] = None
    enabled_live: Optional[bool] = None
    enabled_archive: Optional[bool] = None
    confidence_threshold: Optional[float] = Field(None, ge=0.1, le=1.0)
    frame_stride: Optional[int] = Field(None, ge=1, le=10)
    labels: Optional[List[str]] = None


class DetectorRegisterRequest(BaseModel):
    id: str = Field(..., min_length=2, max_length=50)
    name: str = Field(..., min_length=2, max_length=100)
    description: str = Field("", max_length=250)
    category: str = Field("custom", description="safety | hazard | logistics | compliance | perimeter | custom")
    target: str = Field("person_crop", description="person_crop | full_frame | polygon_zone")
    model_path: str = Field(..., description="Path to YOLO (.pt), ONNX (.onnx), or OpenVINO model")
    labels: List[str] = Field(..., min_length=1)
    confidence_threshold: float = Field(0.45, ge=0.1, le=1.0)
    frame_stride: int = Field(1, ge=1, le=10)
    enabled: bool = True
    enabled_live: bool = True
    enabled_archive: bool = True


class VisionRuleUpsertRequest(BaseModel):
    id: str
    name: str
    description: str = ""
    camera_ids: List[str] = ["all"]
    zone_ids: List[str] = ["all"]
    rule_type: str = Field("REQUIRED_OBJECTS", description="REQUIRED_OBJECTS | PROHIBITED_OBJECTS | HAZARD_PRESENCE")
    target_detector: Optional[str] = None
    required_labels: List[str] = []
    prohibited_labels: List[str] = []
    hazard_labels: List[str] = []
    severity: str = "high"
    cooldown_sec: float = 10.0
    enabled: bool = True


# ==================== Detectors / Layers API ====================

@router.get("", response_model=List[Dict[str, Any]])
def list_vision_detectors():
    """List all registered AI vision detection layers with their status and parameters."""
    from engine_v2.vision_registry import resolve_model_path
    reg = get_vision_registry()
    out = []
    for d in reg.detectors.values():
        item = d.to_dict()
        path = resolve_model_path(d.model_path)
        if d.id == "ppe_safety":
            # The PPE layer is served by PPEDetector (RF-DETR Apache-2.0).
            from engine_v2.ppe_detector import get_ppe_detector
            det = get_ppe_detector()
            item["model_available"] = det.model_loaded
            item["model_file"] = det.model_path.name if det.model_path else None
        else:
            item["model_available"] = path is not None
            item["model_file"] = path.name if path else None
        # Every layer targeting full_frame, person_crop, or polygon_zone runs in live and archive pipelines.
        item["pipeline_connected"] = (
            d.id in PIPELINE_CONNECTED_LAYERS or d.target in PIPELINE_CONNECTED_TARGETS
        )
        out.append(item)
    return out


@router.get("/status/ppe")
def ppe_status():
    """What the PPE detector is actually running with (model, items, colour fallbacks)."""
    from engine_v2.ppe_detector import get_ppe_detector
    det = get_ppe_detector()
    return {
        "model_loaded": det.model_loaded,
        "model_file": det.model_path.name if det.model_path else None,
        "backend": "rfdetr" if getattr(det, "rfdetr", None) is not None else ("onnx" if det.model_loaded else None),
        "helmet_rule": det.rfdetr.helmet_rule if getattr(det, "rfdetr", None) is not None else None,
        "model_items": sorted(det.model_items),
        "model_negative_items": sorted(det.model_negative_items),
        "confidence_threshold": det.conf_threshold,
        "helmet_color_heuristic": det.helmet_color_heuristic,
        "vest_color_heuristic": det.vest_color_heuristic,
    }


@router.get("/status/runtime")
def vision_runtime_status():
    """Live inference runtime, GPU/OpenVINO/CUDA capability, and installed model weights status."""
    from engine_v2.inference_runtime import (
        env_use_gpu,
        has_cuda_provider,
        openvino_available_devices,
    )
    from engine_v2.vision_registry import resolve_model_path

    cuda_ok = has_cuda_provider()
    ov_devs = openvino_available_devices()
    use_gpu = env_use_gpu()
    if use_gpu and cuda_ok:
        backend = "CUDAExecutionProvider"
    elif use_gpu and any(d.startswith("GPU") for d in ov_devs):
        backend = "OpenVINO GPU (fp32)"
    else:
        backend = "CPUExecutionProvider"

    reg = get_vision_registry()
    installed = []
    missing = []
    for d in reg.detectors.values():
        p = resolve_model_path(d.model_path)
        (installed if p is not None else missing).append({"id": d.id, "model_path": d.model_path})
    return {
        "gpu_enabled": use_gpu,
        "cuda_available": cuda_ok,
        "openvino_devices": ov_devs,
        "active_execution_backend": backend,
        "models_installed": installed,
        "models_missing": missing,
    }


@router.put("/{detector_id}")
def update_vision_detector(detector_id: str, req: DetectorUpdateRequest):
    """Enable, disable, or adjust confidence thresholds of a vision detection layer."""
    reg = get_vision_registry()
    updates = req.model_dump(exclude_unset=True)
    ok, msg = reg.update_detector(detector_id, updates)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {"status": "success", "message": msg, "detector": reg.detectors[detector_id].to_dict()}


@router.post("", status_code=status.HTTP_201_CREATED)
def register_vision_detector(req: DetectorRegisterRequest):
    """Register a new AI vision detector model into the pipeline."""
    if not is_safe_model_path(req.model_path):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="model_path must be a relative file name in the models/ folder (.pt, .onnx or .engine)",
        )
    reg = get_vision_registry()
    ok, msg = reg.register_detector(req.model_dump())
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)
    return {"status": "success", "message": msg, "detector": reg.detectors[req.id].to_dict()}


@router.delete("/{detector_id}")
def delete_vision_detector(detector_id: str):
    """Remove a custom user-defined vision detector."""
    reg = get_vision_registry()
    ok, msg = reg.delete_detector(detector_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)
    return {"status": "success", "message": msg}


# ==================== Rules & Policies API ====================

@router.get("/rules/all", response_model=List[Dict[str, Any]])
def list_vision_rules():
    """List all active vision policy and safety rules."""
    engine = get_vision_rule_engine()
    return [r.to_dict() for r in engine.rules.values()]


@router.post("/rules")
def upsert_vision_rule(req: VisionRuleUpsertRequest):
    """Create or update a zone-based vision policy rule."""
    engine = get_vision_rule_engine()
    ok, msg = engine.upsert_rule(req.model_dump())
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)
    return {"status": "success", "message": msg, "rule": engine.rules[req.id].to_dict()}


@router.delete("/rules/{rule_id}")
def delete_vision_rule(rule_id: str):
    """Delete a vision policy rule."""
    engine = get_vision_rule_engine()
    ok, msg = engine.delete_rule(rule_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=msg)
    return {"status": "success", "message": msg}
