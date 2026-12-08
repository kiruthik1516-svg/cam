import time
import openvino as ov
import numpy as np

core = ov.Core()
model_path = r"D:\facial\incident_evidence_v2\openvino_model\yolov8n-pose_openvino_model\yolov8n-pose.xml"
model = core.read_model(model_path)

dummy_input = np.random.randn(1, 3, 640, 640).astype(np.float32)

print("=== 1. Iris Xe GPU Alone ===", flush=True)
c_gpu = core.compile_model(model, "GPU")
for _ in range(5): c_gpu(dummy_input)
t0 = time.time()
N = 30
for _ in range(N): c_gpu(dummy_input)
t_gpu = (time.time() - t0) / N
print(f"Iris Xe GPU: {t_gpu*1000:.1f} ms/frame ({1.0/t_gpu:.1f} fps)", flush=True)

print("\n=== 2. CPU Alone ===", flush=True)
c_cpu = core.compile_model(model, "CPU")
for _ in range(3): c_cpu(dummy_input)
t0 = time.time()
N = 10
for _ in range(N): c_cpu(dummy_input)
t_cpu = (time.time() - t0) / N
print(f"CPU Alone: {t_cpu*1000:.1f} ms/frame ({1.0/t_cpu:.1f} fps)", flush=True)
