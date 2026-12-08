"""Verification tests for the commercial Apache-2.0 / MIT AI stack (zero InsightFace / Ultralytics runtime)."""

import json
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from engine_v2 import inference_runtime, pose_onnx, vision_registry, yolo_onnx
from engine_v2.detector import PoseInteractionDetector
from facial_recognition import detector as face_det
from facial_recognition.version_bundle import (
    EmbeddingVersionValidator,
    embedding_model_version_for,
)

MODELS_DIR = Path(__file__).resolve().parent.parent.parent / "models"


def _sample_portrait_or_person_image() -> np.ndarray:
    cands = sorted((MODELS_DIR.parent / "dataset").rglob("*.jpg"))
    for p in cands[:5]:
        img = cv2.imread(str(p))
        if img is not None:
            return img
    # Fallback synthetic upright human-like figure if dataset folder is not mounted
    canvas = np.full((480, 320, 3), 210, dtype=np.uint8)
    cv2.circle(canvas, (160, 95), 40, (165, 180, 210), -1)
    cv2.rectangle(canvas, (105, 140), (215, 360), (40, 120, 220), -1)
    return canvas


def _sample_face_image() -> np.ndarray:
    kf = MODELS_DIR.parent / "facial_recognition" / "known_faces"
    if kf.exists():
        for p in sorted(kf.rglob("*")):
            if p.suffix.lower() in (".jpg", ".jpeg", ".png"):
                img = cv2.imread(str(p))
                if img is not None and min(img.shape[:2]) >= 40:
                    return cv2.resize(img, (220, 240))
    return _sample_portrait_or_person_image()


def test_commercial_face_tags_and_512d_zero_pad():
    assert embedding_model_version_for("omz_apache") == "omz_reid_0095_v1"
    assert embedding_model_version_for("yunet_reid") == "omz_reid_0095_v1"
    assert embedding_model_version_for("onnx_apache") == "sface_2021dec_v1"

    assert EmbeddingVersionValidator.are_compatible("omz_apache", "yunet_reid", 512, 512)
    assert not EmbeddingVersionValidator.are_compatible("omz_reid_0095_v1", "sface_2021dec_v1", 512, 512)
    assert not EmbeddingVersionValidator.are_compatible("omz_reid_0095_v1", "w600k_mbf_v1", 512, 512)

    u = np.array([3.0, 4.0] + [0.0] * 126, dtype=np.float32)
    v = np.array([0.0, 5.0] + [0.0] * 126, dtype=np.float32)
    up = face_det._pad_and_normalize_512(u)
    vp = face_det._pad_and_normalize_512(v)
    assert up is not None and vp is not None
    assert up.shape == (512,) and np.isclose(np.linalg.norm(up), 1.0, atol=1e-5)
    assert np.all(up[128:] == 0.0)
    assert np.isclose(float(np.dot(up, vp)), 0.8, atol=1e-5)


def test_noncommercial_pack_auto_upgrades_without_opt_in(monkeypatch):
    monkeypatch.delenv("ALLOW_NONCOMMERCIAL_INSIGHTFACE", raising=False)
    det = face_det.CommercialFaceDetector(model_name="buffalo_s", use_gpu=False)
    assert det.model_name in ("omz_apache", "onnx_apache")
    assert det.embedding_model_version in ("omz_reid_0095_v1", "sface_2021dec_v1")
    assert det.app is None


@pytest.mark.real_model
@pytest.mark.skipif(not (MODELS_DIR / "face" / "face_recognition_sface_2021dec.onnx").exists(), reason="SFace weights missing")
def test_onnx_apache_yunet_sface_and_stage2_crop():
    det = face_det.CommercialFaceDetector(model_name="onnx_apache", use_gpu=False)
    assert det.embedding_model_version == "sface_2021dec_v1"
    assert det.detection_model_version == "yunet_2023mar_v1"

    face_img = _sample_face_image()
    canvas = np.full((720, 1280, 3), 90, dtype=np.uint8)
    h, w = face_img.shape[:2]
    canvas[120:120 + h, 500:500 + w] = face_img
    # Stage-1 person box around the placed head
    pbox = [(460, 90, 760, 620)]
    faces = det.detect_in_person_boxes(canvas, pbox, min_score=0.35, min_size=20)
    if faces:
        emb = det.extract_embedding(canvas, faces[0])
        assert emb is not None and emb.shape == (512,)
        assert np.isclose(float(np.linalg.norm(emb)), 1.0, atol=1e-4)
        assert np.all(emb[128:] == 0.0)
        bx1, by1, bx2, by2 = faces[0]["bbox"]
        assert 450 <= bx1 < bx2 <= 800 and 80 <= by1 < by2 <= 500


@pytest.mark.real_model
@pytest.mark.skipif(
    not (face_det._openvino_available() and (MODELS_DIR / "face" / "face-reidentification-retail-0095.xml").exists()),
    reason="OpenVINO runtime or OMZ IR face weights unavailable",
)
def test_omz_apache_face_stack_and_age_gender():
    det = face_det.CommercialFaceDetector(model_name="omz_apache", use_gpu=False)
    assert det.embedding_model_version == "omz_reid_0095_v1"
    assert det.detection_model_version == "omz_face_0204_v1"

    face_img = _sample_face_image()
    faces = det.detect(face_img, min_score=0.35, min_size=16)
    assert len(faces) >= 1
    emb = det.extract_embedding(face_img, faces[0])
    assert emb is not None and emb.shape == (512,)
    assert np.isclose(float(np.linalg.norm(emb)), 1.0, atol=1e-4)
    assert np.all(emb[256:] == 0.0)
    assert faces[0].get("gender") in ("male", "female", None)


@pytest.mark.real_model
@pytest.mark.skipif(
    not ((MODELS_DIR / "yolox_s.onnx").exists() and (MODELS_DIR / "rtmpose_s.onnx").exists()),
    reason="YOLOX / RTMPose ONNX weights missing",
)
def test_yolox_rtmpose_hoi_and_vision_registry_without_ultralytics(tmp_path):
    img = _sample_portrait_or_person_image()

    det = yolo_onnx.YoloOnnxDetector(MODELS_DIR / "yolox_s.onnx")
    assert det._format == "yolox" and det.names.get(0) == "person" and det.names.get(67) == "cell phone"
    preds = det.predict(img, conf=0.25)
    assert isinstance(preds, list)

    runner = pose_onnx.PoseOnnxRunner(MODELS_DIR / "rtmpose_s.onnx", det_model_path=MODELS_DIR / "yolox_s.onnx")
    people = runner.predict(img, conf=0.25)
    for p in people:
        assert p.kpts.shape == (17, 3)

    det_file = tmp_path / "det.json"
    det_file.write_text(json.dumps([{
        "id": "industrial_vehicles", "name": "Vehicles", "description": "", "category": "logistics",
        "target": "full_frame", "model_path": "yolox_s.onnx", "labels": ["person", "truck", "car"],
        "confidence_threshold": 0.25, "frame_stride": 1, "enabled": True, "is_builtin": True,
    }, {
        "id": "blocked_pt", "name": "Unsafe PT", "description": "", "category": "custom",
        "target": "full_frame", "model_path": "yolov8n.pt", "labels": ["person"],
        "confidence_threshold": 0.5, "frame_stride": 1, "enabled": True, "is_builtin": False,
    }]))
    reg = vision_registry.VisionModelRegistry(det_file)
    assert isinstance(reg.get_or_load_model(reg.detectors["industrial_vehicles"]), yolo_onnx.YoloOnnxDetector)
    assert reg.get_or_load_model(reg.detectors["blocked_pt"]) is None
    objs = reg.run_inference(img, source="live")
    assert all(isinstance(o, vision_registry.DetectedObject) for o in objs)

    hoi = PoseInteractionDetector(model_path=str(MODELS_DIR / "rtmpose_s.onnx"))
    moved, _ = hoi.process_frame(np.zeros((1620, 2880, 3), dtype=np.uint8), force_detect=True)
    assert moved is True


def test_inference_runtime_provider_selection(monkeypatch, tmp_path):
    dummy = tmp_path / "m.onnx"
    dummy.write_bytes(b"dummy")
    seen = []

    import onnxruntime as ort
    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"])
    monkeypatch.setattr(ort, "InferenceSession", lambda path, opts, providers: seen.append(providers) or "cuda_sess")
    assert inference_runtime.create_onnx_session(dummy, runtime="auto") == "cuda_sess"
    assert seen[-1] == ["CUDAExecutionProvider", "CPUExecutionProvider"]

    monkeypatch.setattr(ort, "get_available_providers", lambda: ["CPUExecutionProvider"])
    assert inference_runtime.create_onnx_session(dummy, runtime="cuda") == "cuda_sess"
    assert seen[-1] == ["CPUExecutionProvider"]
