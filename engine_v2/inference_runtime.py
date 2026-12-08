"""
Shared cross-site inference runtime selector for ONNX and OpenVINO IR models.

Supports:
  - NVIDIA GPU sites via onnxruntime-gpu (CUDAExecutionProvider -> CPUExecutionProvider)
  - Intel iGPU / Arc / NPU sites via OpenVINO Runtime (GPU with fp32 precision hint)
  - Any x86/ARM CPU site via onnxruntime or OpenVINO CPU
"""
from __future__ import annotations

import logging
import multiprocessing
import os
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

logger = logging.getLogger(__name__)

_OV_CORE = None
_OV_CORE_LOCK = threading.Lock()


def _get_ov_core():
    global _OV_CORE
    with _OV_CORE_LOCK:
        if _OV_CORE is None:
            import openvino as ov
            _OV_CORE = ov.Core()
            cache_dir = Path(
                os.environ.get(
                    "OV_CACHE_DIR",
                    str(Path(__file__).resolve().parent.parent / "backend" / "data" / "ov_cache"),
                )
            )
            try:
                cache_dir.mkdir(parents=True, exist_ok=True)
                _OV_CORE.set_property({"CACHE_DIR": str(cache_dir)})
            except Exception:
                pass
        return _OV_CORE


def default_intra_threads(requested: int = 0) -> int:
    if requested and requested > 0:
        return int(requested)
    try:
        cores = max(1, multiprocessing.cpu_count() // 2)
    except Exception:
        cores = 2
    return min(4, max(1, cores))


class OpenVinoSessionWrapper:
    """onnxruntime-compatible wrapper around a compiled OpenVINO model."""

    def __init__(self, path: Path, device: str = "CPU", model_meta: Optional[Dict[str, str]] = None):
        core = _get_ov_core()
        dev = (device or "CPU").strip().upper() or "CPU"
        # Intel iGPUs default to fp16, which can distort detection boxes/scores on calibrated models; force fp32.
        cfg = {"INFERENCE_PRECISION_HINT": "f32"} if dev.startswith(("GPU", "AUTO")) else {}
        self.model_path = Path(path)
        self.device = dev
        self.compiled = core.compile_model(str(self.model_path), dev, cfg)
        self._lock = threading.Lock()
        self.request = self.compiled.create_infer_request()
        self._input_names = [inp.get_any_name() for inp in self.compiled.inputs]
        self._input_shapes = [
            [d.get_length() if d.is_static else None for d in inp.get_partial_shape()]
            for inp in self.compiled.inputs
        ]
        self._output_names = [out.get_any_name() for out in self.compiled.outputs]
        self._output_shapes = [
            [d.get_length() if d.is_static else None for d in out.get_partial_shape()]
            for out in self.compiled.outputs
        ]
        self._meta = dict(model_meta or {})

    def get_inputs(self):
        return [
            SimpleNamespace(name=name, shape=shape)
            for name, shape in zip(self._input_names, self._input_shapes)
        ]

    def get_outputs(self):
        return [
            SimpleNamespace(name=name, shape=shape)
            for name, shape in zip(self._output_names, self._output_shapes)
        ]

    def get_modelmeta(self):
        return SimpleNamespace(custom_metadata_map=self._meta)

    def run(self, output_names: Optional[Sequence[str]], feeds: Dict[str, Any]) -> List[np.ndarray]:
        feed_dict: Any = feeds
        if len(self._input_names) == 1 and feeds:
            first_key = self._input_names[0]
            if first_key not in feeds:
                feed_dict = {0: next(iter(feeds.values()))}
        with self._lock:
            res = self.request.infer(feed_dict)
            targets = list(output_names) if output_names is not None else self._output_names
            out = []
            for target in targets:
                if target in self._output_names:
                    out.append(np.array(res[self.compiled.output(target)]))
                elif len(self._output_names) == 1 and len(targets) == 1:
                    out.append(np.array(res[self.compiled.output(0)]))
                else:
                    raise KeyError(f"Output '{target}' not found in OpenVINO model {self.model_path.name}")
            return out


def openvino_available_devices() -> List[str]:
    try:
        return list(_get_ov_core().available_devices)
    except Exception:
        return []


def has_cuda_provider() -> bool:
    try:
        import onnxruntime as ort
        return "CUDAExecutionProvider" in ort.get_available_providers()
    except Exception:
        return False


def env_use_gpu(explicit: Optional[bool] = None) -> bool:
    if explicit is not None:
        return bool(explicit)
    v = os.environ.get("USE_GPU", "").strip().lower()
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    # Auto-detect GPU: NVIDIA CUDA (Cloud VM) or Intel OpenVINO iGPU/Arc (Local Dev PC)
    if has_cuda_provider():
        return True
    return any(d.startswith("GPU") for d in openvino_available_devices())


def create_openvino_session(
    xml_path: Path,
    device: Optional[str] = None,
    use_gpu: Optional[bool] = None,
) -> OpenVinoSessionWrapper:
    """Compile an OpenVINO IR (.xml/.bin) model on Intel GPU (when requested & present) or CPU anywhere."""
    req_dev = (device or os.environ.get("VISION_DEVICE") or "auto").strip().upper()
    avail = openvino_available_devices()
    want_gpu = env_use_gpu(use_gpu)
    if req_dev == "AUTO":
        chosen = "GPU" if (want_gpu and any(d.startswith("GPU") for d in avail)) else "CPU"
    elif req_dev.startswith("GPU") and not any(d.startswith("GPU") for d in avail):
        logger.warning("OpenVINO GPU requested for %s but unavailable (%s); using CPU", Path(xml_path).name, avail)
        chosen = "CPU"
    else:
        chosen = req_dev
    try:
        return OpenVinoSessionWrapper(Path(xml_path), chosen)
    except Exception as exc:
        if chosen != "CPU":
            logger.warning("OpenVINO %s failed for %s (%s); falling back to CPU", chosen, Path(xml_path).name, exc)
            return OpenVinoSessionWrapper(Path(xml_path), "CPU")
        raise


def create_onnx_session(
    onnx_path: Path,
    *,
    providers: Optional[List[str]] = None,
    runtime: Optional[str] = None,
    device: Optional[str] = None,
    threads: int = 0,
    use_gpu: Optional[bool] = None,
):
    """Create an ORT or OpenVINO session for an .onnx model based on site hardware & overrides."""
    path = Path(onnx_path)
    if providers is not None:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        t = default_intra_threads(threads)
        if t > 0:
            opts.intra_op_num_threads = t
            opts.inter_op_num_threads = 1
        return ort.InferenceSession(str(path), sess_options=opts, providers=providers)

    rt = (runtime or os.environ.get("VISION_RUNTIME") or "auto").strip().lower()
    dev = (device or os.environ.get("VISION_DEVICE") or "GPU").strip().upper() or "GPU"
    want_gpu = env_use_gpu(use_gpu)

    # 1. Explicit OpenVINO (e.g. Intel iGPU site) or Intel GPU auto-selection when CUDA is absent
    if rt == "openvino":
        try:
            sess = OpenVinoSessionWrapper(path, dev)
            logger.info("Loaded %s on OpenVINO %s (fp32)", path.name, dev)
            return sess
        except Exception as exc:
            logger.warning("OpenVINO %s unavailable for %s (%s); using onnxruntime", dev, path.name, exc)

    if rt == "auto" and want_gpu and not has_cuda_provider():
        avail = openvino_available_devices()
        if any(d.startswith("GPU") for d in avail):
            try:
                sess = OpenVinoSessionWrapper(path, "GPU")
                logger.info("Auto-selected OpenVINO GPU (fp32) for %s", path.name)
                return sess
            except Exception as exc:
                logger.warning("OpenVINO GPU auto-select failed for %s (%s); falling back", path.name, exc)

    # 2. ONNX Runtime (CUDA on NVIDIA sites when enabled/available, else CPU)
    import onnxruntime as ort
    opts = ort.SessionOptions()
    if threads and threads > 0:
        opts.intra_op_num_threads = threads
    if rt == "cuda":
        chosen_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"] if has_cuda_provider() else ["CPUExecutionProvider"]
    elif rt != "cpu" and has_cuda_provider():
        chosen_providers = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    else:
        chosen_providers = ["CPUExecutionProvider"]
    return ort.InferenceSession(str(path), opts, providers=chosen_providers)
