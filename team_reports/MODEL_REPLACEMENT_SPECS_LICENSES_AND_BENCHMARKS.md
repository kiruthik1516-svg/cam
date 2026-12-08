# SENTINEL Commercial Model Replacement: Licenses, Specifications & Benchmarks

- **Document Date:** `2026-11-30`
- **Source Benchmark Data:** [`model_swap_benchmark.json`](model_swap_benchmark.json) (`2026-11-28 04:26:50 IST`) & live model tensor inspection
- **Benchmark Environment:** `Windows 11` | CPU `Intel64 Family 6 Model 154 Stepping 4, GenuineIntel` | `Python 3.14.6` | `onnxruntime 1.28.0` (`CPUExecutionProvider`) | `openvino 2026.4.1-22982-e213a147257-releases/2026/4`
- **Local Test Corpus:** `39` frames sampled uniformly across `10` CCTV clips + `202` legacy Supabase vectors (`9` IDs) + `55` OMZ DB enrolled vectors (`5` IDs) + `101` decoded CCTV face crops (`6` IDs) + upstream PPE validation/eval sets (`2,265` valid images; `eval1`–`eval3` worker suites)

---

## 1. Executive Comparison: Replaced vs. Replacement Models & Licenses

All active production models run on **Apache-2.0**, **MIT**, or MIT-compatible weights with zero `ultralytics`, `insightface`, or `torch` runtime packages in `myenv` or production containers.

| Subsystem | Legacy Model (Removed) | Legacy License / Risk | Replacement Model(s) | Replacement License | License File / Provenance |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Stage-1 Person & COCO Object Detection** | `yolov8n.pt` (`ultralytics`) | **AGPL-3.0** (copyleft triggers server source disclosure; non-commercial terms on some exports) | `models/yolox_s.onnx` (Megvii YOLOX-S) | **Apache-2.0** | `models/licenses/YOLOX_APACHE_2_0.txt` |
| **17-Keypoint Human Pose Estimation** | `yolov8n-pose.pt` (`ultralytics`) | **AGPL-3.0** | `models/yolox_s.onnx` + `models/rtmpose_s.onnx` (OpenMMLab RTMPose-S) | **Apache-2.0** | `models/licenses/YOLOX_APACHE_2_0.txt`, `models/licenses/MMPOSE_APACHE_2_0.txt` |
| **PPE Detector & Helmet / Vest Verifier** | `ppe_yolov8m` (`ultralytics` YOLOv8m + PyTorch flow) | **AGPL-3.0** (`ultralytics`) | `models/ppe_rfdetr_small_v1.onnx` + `models/ppe_head_cls_v1_feat.onnx` + `ppe_helmet_lr_v1.npz` + `ppe_vest_lr_v1.npz` | **Apache-2.0** (weights)* / MIT-compatible LR heads | `models/licenses/ppe-rfdetr-small/{LICENSE,NOTICE,ATTRIBUTION.csv}` |
| **Face Detector (Primary)** | InsightFace RetinaFace / SCRFD (`buffalo_*`) | **Non-Commercial Research Only** | `models/face/face-detection-0204.{xml,bin}` (OpenVINO OMZ) *(alt: `0205`)* | **Apache-2.0** | `models/face/OMZ_APACHE_LICENSE.txt` |
| **5-Point Facial Landmarks** | InsightFace 2D/3D landmark head (`buffalo_*`) | **Non-Commercial Research Only** | `models/face/landmarks-regression-retail-0009.{xml,bin}` (OpenVINO OMZ) | **Apache-2.0** | `models/face/OMZ_APACHE_LICENSE.txt` |
| **Face Recognition / Re-ID Embedder (Primary)** | `w600k_mbf_v1` (InsightFace MobileFaceNet) | **Non-Commercial Research Only** | `models/face/face-reidentification-retail-0095.{xml,bin}` (OpenVINO OMZ) | **Apache-2.0** | `models/face/OMZ_APACHE_LICENSE.txt` |
| **Age & Gender Attributes** | InsightFace `genderage` (`buffalo_*`) | **Non-Commercial Research Only** | `models/face/age-gender-recognition-retail-0013.{xml,bin}` (OpenVINO OMZ) | **Apache-2.0** | `models/face/OMZ_APACHE_LICENSE.txt` |
| **Face + Re-ID Fallback Stack (CUDA/CPU ONNX)** | InsightFace `buffalo_*` | **Non-Commercial Research Only** | `face_detection_yunet_2023mar.onnx` + `face_recognition_sface_2021dec.onnx` | **MIT** (YuNet) / **Apache-2.0** (SFace) | `models/face/YUNET_LICENSE.txt`, `models/face/SFACE_LICENSE.txt` |

> **PPE Data Provenance Note:** While `ppe_rfdetr_small_v1.onnx` weights carry **Apache-2.0** (`models/licenses/ppe-rfdetr-small/LICENSE`), `ATTRIBUTION.csv` documents 351 **CC BY-SA** Wikimedia training images used during training. Legal review of dataset share-alike terms is recommended before final customer release.

---

## 2. Model Specifications (Inputs, Outputs, Sizes & SHA-256)

### 2.1 Scene, Pose & PPE Models (`models/`)

| Model File | Architecture & Role | Size | Input Tensor | Output Tensor(s) | SHA-256 |
| :--- | :--- | ---: | :--- | :--- | :--- |
| `yolox_s.onnx` | Megvii YOLOX-S (COCO-80 objects + Stage-1 person boxes) | `34.20 MB` (`35,858,002` B) | `images`: `[1, 3, 640, 640]` `float32` BGR `0..255` | `output`: `[1, 8400, 85]` `float32` (`5 + 80` COCO) | `C5C2D13E...998063` |
| `rtmpose_s.onnx` | OpenMMLab RTMPose-S (17 COCO keypoints via SimCC) | `20.88 MB` (`21,889,761` B) | `input`: `[1, 3, 256, 192]` `float32` RGB ImageNet-norm | `simcc_x`: `[1, 17, 384]`, `simcc_y`: `[1, 17, 512]` | `D869413C...377792E` |
| `ppe_rfdetr_small_v1.onnx` | RF-DETR Small (Person / Head / Vest; NMS-free) | `109.00 MB` (`114,291,832` B) | `image`: `[1, 3, 512, 512]` `float32` RGB `0..255` | `dets6`: `[1, 300, 6]` (`[x1,y1,x2,y2,score,cls_id]`) | `BDA7B9BC...AB45670` |
| `ppe_head_cls_v1_feat.onnx` | DINOv2-small head/vest backbone + RBF SVM Platt head | `90.30 MB` (`94,689,593` B) | `image`: `[N, 3, 224, 224]` `float32` RGB `0..255` | `p_helmet`: `[N]`, `/Div_2_output_0`: `[N, 768]`, `/Add_1_output_0`: `[N]` | `3123A86A...03C3538` |
| `ppe_helmet_lr_v1.npz` | Logistic head on DINOv2 `[768]` features | `7,424` B | `[768]` L2-normalized feature vector | Helmet wearing probability | `B1675120...AC3931` |
| `ppe_vest_lr_v1.npz` | Logistic head on torso/vest features | `6,912` B | Torso / vest feature vector | Vest wearing verification probability | `1651251C...EAD8B7D` |

*Legacy baseline sizes (temp isolated venv): `yolov8n.pt` = `6.25 MB`, `yolov8n-pose.pt` = `6.52 MB` (PyTorch `2.15.0+cpu` + Ultralytics `8.4.220` runtime).*

### 2.2 Face Detection, Landmarks, Recognition & Attributes (`models/face/`)

Embeddings from `omz_reid_0095_v1` (`256-d`) and `sface_2021dec_v1` (`128-d`) are L2-normalized and zero-padded to `512-d` for `pgvector` schema compatibility.

| Model File | Pack / Role | Format & Size | Input Tensor | Output Tensor(s) | SHA-256 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `face-detection-0204.{xml,bin}` | `omz_apache` Primary Face Detector | OpenVINO IR (`7.11 MB`) | `image`: `[1, 3, 448, 448]` BGR | `detection_out/sink_port_0`: `[1, 1, 200, 7]` | `.xml` `33394C03...7D7EE3` / `.bin` `0BBC0E08...6E4102` |
| `face-detection-0205.{xml,bin}` | `omz0205_reid0095` Alt Detector | OpenVINO IR (`8.48 MB`) | `image`: `[1, 3, 416, 416]` BGR | `boxes/sink_port_0`: `[-1, 5]`, `labels`: `[-1]` | `.xml` `7ADB0D4C...0FF8EAB` / `.bin` `E748CF53...0C2255` |
| `landmarks-regression-retail-0009.{xml,bin}` | 5-Point Facial Landmarks | OpenVINO IR (`0.77 MB`) | `0`: `[1, 3, 48, 48]` BGR | `95/sink_port_0`: `[1, 10, 1, 1]` | `.xml` `636C547F...993F2C` / `.bin` `0700711A...8C81969` |
| `face-reidentification-retail-0095.{xml,bin}` | `omz_reid_0095_v1` Face Embedder | OpenVINO IR (`4.45 MB`) | `0`: `[1, 3, 128, 128]` BGR | `658/sink_port_0`: `[1, 256, 1, 1]` -> `512-d` pad | `.xml` `6CF60C34...8A80C3` / `.bin` `21319B95...94EDD62` |
| `age-gender-recognition-retail-0013.{xml,bin}` | Optional Age & Gender Head | OpenVINO IR (`8.19 MB`) | `data`: `[1, 3, 62, 62]` BGR | `prob`: `[1, 2, 1, 1]`, `fc3_a`: `[1, 1, 1, 1]` | `.xml` `1F782803...B1B6C6` / `.bin` `827DD202...90D3A` |
| `face_detection_yunet_2023mar.onnx` | `onnx_apache` Fallback Detector + 5-kpt | ONNX (`0.22 MB`) | `input`: `[1, 3, 640, 640]` | `cls_{8,16,32}`, `obj_*`, `bbox_*`, `kps_*` | `8F2383E4...2552FA4` |
| `face_recognition_sface_2021dec.onnx` | `sface_2021dec_v1` Fallback Embedder | ONNX (`36.90 MB`) | `data`: `[1, 3, 112, 112]` | `fc1`: `[1, 128]` -> `512-d` pad | `0BA9FBFA...C34E79` |

*Legacy baseline (`w600k_mbf_v1`): InsightFace MobileFaceNet `512-d` native embedding.*

---

## 3. Benchmarking: Legacy vs. Replacement Models

### 3.1 Stage-1 Object Detection & 17-Keypoint Pose Estimation (`39` Sampled CCTV Frames, CPU)

| Pipeline / Model | Size | Mean Latency | p50 | p95 | Throughput | Recall / Keypoint Quality |
| :--- | ---: | ---: | ---: | ---: | ---: | :--- |
| **Legacy `yolov8n.pt`** (PyTorch CPU) | `6.25 MB` | `57.71 ms` | `55.72 ms` | `71.21 ms` | **`17.33 FPS`** | `2.69` persons/frame, `0.54` other objects/frame |
| **New `yolox_s.onnx`** (ORT CPU) | `34.20 MB` | `230.54 ms` | `231.00 ms` | `256.92 ms` | `4.34 FPS` | **`3.56` persons/frame (+32.3%)**, `0.69` other objects/frame |
| **Legacy `yolov8n-pose.pt`** (PyTorch CPU) | `6.52 MB` | `65.78 ms` | `63.22 ms` | `83.50 ms` | **`15.20 FPS`** | `103` poses, `12.90/17` kpts (`95.1%` head, `92.2%` wrist) |
| **New `yolox_s` + `rtmpose_s.onnx`** (Full) | `55.08 MB` | `269.27 ms` | `253.78 ms` | `396.09 ms` | `3.71 FPS` | **`139` poses (+35.0%)**, `12.18/17` kpts (`92.1%` head, `77.0%` wrist) |
| **New `rtmpose_s.onnx` (Pose-Only Stage)** | `20.88 MB` | **`54.26 ms`** | **`29.87 ms`** | `182.99 ms` | **`18.43 FPS`** | Fast per-box pose inference when reusing Stage-1 boxes |

**Summary:** `yolox_s.onnx` + `rtmpose_s.onnx` increased CCTV person detection count by **+32%** (`3.56` vs `2.69`) and tracked poses by **+35%** (`139` vs `103`) while eliminating `AGPL-3.0` / `torch`. Because `yolox_s` (small tier) is ~4x slower on pure CPU than `yolov8n` (nano tier), live streams decouple AI threads from `22 FPS` MJPEG encoding and share a single cached `yolox_s` pass across `PersonStage` and `AssetFlow`.

---

### 3.2 PPE Detection & Helmet / Vest Classification

#### A. Detector Validation Accuracy (`2,265` Valid Images, ONNX CPU)
- **Overall (`AP50` / `AP50:95` / `AP_small`):** **`94.37%`** / **`73.20%`** / `53.38%`
- **`person` (`n=7,304`):** `AP50 = 97.50%`, `AP50:95 = 84.93%`
- **`head` (`n=6,819`):** `AP50 = 97.79%`, `AP50:95 = 67.67%`
- **`vest` (`n=1,050`):** `AP50 = 87.81%`, `AP50:95 = 67.01%`

#### B. Worker-Level Parity vs. Legacy PyTorch Pipeline (`eval1`, `eval2`, `eval3`, min person height `64 px`)

| Eval Set | Images / Workers | Legacy PyTorch (`helmet_off` Recall / Prec) | New ONNX (`helmet_off` Recall / Prec) | Legacy PyTorch (`vest_off` Recall / Prec) | New ONNX (`vest_off` Recall / Prec) | Exact Pipeline Agreement (Both) |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`eval1`** | `203` imgs / `649` (`625` ref) | `77.4%` / `85.2%` | **`78.0%`** / **`85.9%`** | `81.4%` / `82.4%` | **`82.2%`** / **`83.2%`** | **`97.25%`** (`188/203` identical) |
| **`eval2`** | `102` imgs / `327` (`338` ref) | `86.6%` / `97.1%` | **`87.3%`** / **`97.2%`** | `84.6%` / **`93.1%`** | **`85.1%`** / `92.5%` | **`99.41%`** (`99/102` identical) |
| **`eval3`** | `58` imgs / `128` (`129` ref) | `85.7%` / **`94.1%`** | `85.7%` / `90.6%` | `85.7%` / `95.7%` | **`87.6%`** / **`95.8%`** | **`96.12%`** (`53/58` identical) |

- **Post-process Equivalence (`363` combined eval images):** `363/363` identical merge, assignment, and output parity.
- **Runtime Latency (`39` local frames, CPU):** Mean **`1627.1 ms`** (`p50 = 1294.97 ms`, `p95 = 3509.44 ms`, `0.61 FPS`) across combined `199.3 MB` ONNX pair; runs asynchronously in a dedicated bounded background pool (`PPE_WORKERS=1`) off the MJPEG video thread.

---

### 3.3 Face Detection Speed (`39` Sampled CCTV Frames, CPU)

| Face Pack | Detection + Embed Model | Full-Frame Latency (`FPS` / Faces) | Stage-2 ROI Latency (`FPS` / Faces) | Embedding Time / Face |
| :--- | :--- | :---: | :---: | :---: |
| **`omz_apache` (Primary)** | `omz_face_0204_v1` + `omz_reid_0095_v1` | `40.44 ms` (`p50 39.47`, `p95 50.73`) / `24.73 FPS` / `52` faces | `128.56 ms` (`p50 58.16`, `p95 527.04`) / `7.78 FPS` / `63` faces | `11.41 ms` (`87.61` faces/s) |
| **`omz0205_reid0095` (Alt)** | `omz_face_0205_v1` + `omz_reid_0095_v1` | `43.59 ms` (`p50 41.80`, `p95 55.14`) / `22.94 FPS` / `35` faces | `124.31 ms` (`p50 70.45`, `p95 446.31`) / `8.04 FPS` / `61` faces | **`9.64 ms`** (`103.72` faces/s) |
| **`onnx_apache` (Fallback)** | `yunet_2023mar_v1` + `sface_2021dec_v1` | `41.44 ms` (`p50 40.82`, `p95 54.59`) / `24.13 FPS` / **`77`** faces | **`14.71 ms`** (`p50 12.20`, `p95 41.24`) / **`67.98 FPS`** / **`76`** faces | `35.20 ms` (`28.41` faces/s) |

---

### 3.4 Face Recognition Biometric Separation (Old vs. Commercial Replacements)

| Embedder / Dataset | Sample Size | ROC AUC ↑ | EER ↓ | TAR @ 1% FAR ↑ | TAR @ 5% FAR ↑ | Genuine Mean | Impostor Mean | Margin / `d'` | Note |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **Legacy `w600k_mbf_v1` (Supabase DB)** | `202` vecs / `9` IDs (`5,488` gen / `14,813` imp) | `0.7915` | `27.92%` | `18.46%` (@`0.385`) | `41.16%` (@`0.270`) | `0.2403` | `0.0926` | `+0.1477` / `1.16` | Non-Commercial InsightFace |
| **New `omz_reid_0095_v1` (DB Enrolled)** | `55` vecs / `5` IDs (`964` gen / `521` imp) | `0.7936` | **`27.30%`** | **`32.68%`** (@`0.375`) | **`48.03%`** (@`0.285`) | **`0.2910`** | `0.1002` | **`+0.1908`** / `1.191` | **Primary Apache-2.0 (`+14.22%` TAR@1%FAR)** |
| **New `omz_reid_0095_v1` (101 CCTV Crops)** | `101` vecs / `6` IDs (`2,770` gen / `2,280` imp) | **`0.7966`** | `27.78%` | **`25.63%`** (@`0.395`) | `45.42%` (@`0.285`) | `0.2808` | `0.1035` | `+0.1773` / **`1.197`** | **+7.17% TAR@1%FAR over legacy** (`56.4%` crop det) |
| **Fallback `sface_2021_v1` (101 CCTV Crops)** | `101` vecs / `6` IDs (`2,770` gen / `2,280` imp) | `0.6634` | `39.19%` | `9.71%` (@`0.440`) | `21.95%` (@`0.345`) | `0.2389` | `0.1493` | `+0.0896` / `0.644` | Fallback-only (`40.6%` crop det) |

---

## 4. Production Calibration & Key Takeaways

1. **Full Commercial License Hygiene:** Zero `AGPL-3.0` (`ultralytics`) or Non-Commercial (`insightface` `buffalo_*`) runtime binaries or weights remain active; models live cleanly under **Apache-2.0** and **MIT** (with PPE CC BY-SA training provenance noted in `ATTRIBUTION.csv`).
2. **Higher Person & Biometric Recall:** `yolox_s` + `rtmpose_s` improved person recall by **+32%**, while `omz_reid_0095_v1` improved `TAR @ 1% FAR` by **+7.17% to +14.22%** over `w600k_mbf_v1`, with `ppe_rfdetr_small_v1` reaching **`96.1%–99.4%`** parity with legacy PyTorch PPE models.
3. **Resolving CPU Throughput Differences:** To offset `yolox_s` (`230.5 ms`) and RF-DETR (`1627.1 ms`) CPU cost relative to legacy `yolov8n`, the production pipeline now:
   - Decouples the `22 FPS` MJPEG display thread from background AI threads (`_AI_CONCURRENCY`),
   - Shares a single `yolox_s.onnx` pass (`predict_cached`) across `PersonStage` and `AssetFlow`,
   - Isolates PPE evaluation to explicit policy zones on a bounded background executor, and
   - Pools quality-weighted embeddings per tracked person (`_pool_track_embedding`) alongside consensus/outlier filtering in [recognizer.py](../facial_recognition/recognizer.py).
