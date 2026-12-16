"""The person detector gives the same answers on OpenVINO as on onnxruntime, also from many threads at once."""
import threading
from pathlib import Path

import numpy as np
import pytest

MODEL = Path(__file__).resolve().parents[2] / "models" / "yolox_s.onnx"


@pytest.mark.real_model
def test_openvino_person_detector_matches_onnxruntime(monkeypatch):
    pytest.importorskip("openvino")
    if not MODEL.exists():
        pytest.skip("models/yolox_s.onnx not installed")
    from engine_v2.yolo_onnx import YoloOnnxDetector

    monkeypatch.delenv("YOLOX_RUNTIME", raising=False)
    plain = YoloOnnxDetector(MODEL, intra_op_threads=1)
    monkeypatch.setenv("YOLOX_RUNTIME", "openvino")
    monkeypatch.setenv("RTSP_MAX_CONCURRENT_AI", "4")
    fast = YoloOnnxDetector(MODEL, intra_op_threads=1)
    assert getattr(fast.session, "parallel", False) is True

    rng = np.random.default_rng(3)
    images = [rng.integers(0, 255, (360, 640, 3), dtype=np.uint8) for _ in range(4)]
    name = plain.input_name
    canvas = np.stack([plain._letterbox_topleft(im)[0].astype(np.float32).transpose(2, 0, 1) for im in images])
    expected = [plain.session.run(None, {name: canvas[i:i + 1]})[0] for i in range(4)]
    got = [None] * 4

    def work(i):
        for _ in range(3):
            got[i] = fast.session.run(None, {fast.input_name: canvas[i:i + 1]})[0]

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for i in range(4):                       # each thread got the answer to its own picture
        assert got[i].shape == expected[i].shape
        assert float(np.abs(got[i][..., 4:] - expected[i][..., 4:]).max()) < 0.05      # object and class scores


@pytest.mark.real_model
def test_face_stack_gives_the_same_answers_with_parallel_requests(monkeypatch):
    pytest.importorskip("openvino")
    from facial_recognition.detector import CommercialFaceDetector, _resolve_face_asset
    if _resolve_face_asset("face-reidentification-retail-0095.xml") is None:
        pytest.skip("OMZ face models not installed")

    monkeypatch.delenv("OV_CPU_STREAMS", raising=False)
    plain = CommercialFaceDetector(model_name="omz_apache")
    monkeypatch.setenv("OV_CPU_STREAMS", "4")
    fast = CommercialFaceDetector(model_name="omz_apache")
    assert getattr(fast._omz_reid, "parallel", False) is True
    assert not isinstance(fast._infer_lock, type(threading.Lock()))

    rng = np.random.default_rng(5)
    frame = rng.integers(0, 255, (360, 640, 3), dtype=np.uint8)
    face = {"bbox": [200, 80, 300, 200]}
    expected = plain.extract_embedding(frame, dict(face))
    got = [None] * 4

    def work(i):
        for _ in range(3):
            got[i] = fast.extract_embedding(frame, dict(face))

    threads = [threading.Thread(target=work, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for emb in got:
        assert float(np.dot(emb, expected)) > 0.999
