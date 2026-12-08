"""Verify local (OpenVINO iGPU/CPU) and cloud (CUDA GPU) inference readiness + installed weights."""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from engine_v2.inference_runtime import (  # noqa: E402
    env_use_gpu,
    has_cuda_provider,
    openvino_available_devices,
)
from engine_v2.vision_registry import get_vision_registry, resolve_model_path  # noqa: E402


def main() -> int:
    cuda_ok = has_cuda_provider()
    ov_devs = openvino_available_devices()
    use_gpu = env_use_gpu()
    print(f"USE_GPU (resolved): {use_gpu}")
    print(f"CUDAExecutionProvider: {cuda_ok}")
    print(f"OpenVINO devices: {ov_devs}")

    core_weights = [
        "yolox_s.onnx",
        "rtmpose_s.onnx",
        "ppe_rfdetr_small_v1.onnx",
        "ppe_head_cls_v1_feat.onnx",
    ]
    print("Core ONNX weights:")
    for name in core_weights:
        found = (REPO_ROOT / "models" / name).is_file()
        print(f"  - {name}: {'INSTALLED' if found else 'MISSING'}")

    reg = get_vision_registry()
    print("VisionModelRegistry layers:")
    for d in reg.detectors.values():
        p = resolve_model_path(d.model_path)
        print(
            f"  - {d.id}: enabled={d.enabled}, live={d.enabled_live}, "
            f"weights={'OK (' + p.name + ')' if p else 'MISSING (' + d.model_path + ')'}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
