# Model Inventory & Licensing

All **active** runtime models under `models/` and `models/face/` use commercially permissive licenses (**Apache-2.0** or **MIT**). No InsightFace non-commercial (`buffalo_*`) or Ultralytics (`AGPL-3.0`) checkpoints are loaded by default.

## Active Commercial Models

### 1. PPE Detection (`models/`)
| File | Role | License | Size | SHA-256 |
| :--- | :--- | :--- | ---: | :--- |
| `ppe_rfdetr_small_v1.onnx` | Whole-frame Person / Head / Vest detector (`RF-DETR Small`, `512x512` RGB `0..255`) | **Apache-2.0** (weights)* | 114,291,832 | `BDA7B9BC61290D315AD37FB272E50B0C97D37CD678B6083A77FA662F3AB45670` |
| `ppe_head_cls_v1_feat.onnx` | Head/vest crop feature + helmet classifier (`DINOv2-small` backbone, `224x224`) | **Apache-2.0** | 94,689,593 | `3123A86ADC7BB9844687C0200013AA64FF96E69B3F203DBAC428C817003C3538` |
| `ppe_helmet_lr_v1.npz` | Calibrated linear helmet classifier head | Project-owned (no license file; see note ‡) | 7,424 | `B1675120E471C4C02B58F64462AB938799DD8449CBC452B9AFEC5BCC07AC3931` |
| `ppe_vest_lr_v1.npz` | Calibrated linear hi-vis vest verifier head | Project-owned (no license file; see note ‡) | 6,912 | `1651251CB6EF0C4F116BFD498BDF0388BFBA3D05B64853CE23579369DEAD8B7D` |

‡ These two files are our own small classifier heads (trained on DINOv2-small features from `ppe_head_cls_v1_feat.onnx`). "MIT-compatible" is not a license grant. No license file exists for them; the project owner must decide the terms (and whether the training images used carry restrictions) before they are distributed to customers.

*\*Provenance note: While `ppe_rfdetr_small_v1.onnx` weights carry Apache-2.0 (`models/licenses/ppe-rfdetr-small/LICENSE`), `models/licenses/ppe-rfdetr-small/ATTRIBUTION.csv` lists 351 CC BY-SA Wikimedia training images. Legal review of training-data share-alike terms is recommended before final customer freeze.*

### 2. Object Detection, Configurable Layers & 17-Keypoint Pose (`models/`)
| File | Role | License | Size | SHA-256 |
| :--- | :--- | :--- | ---: | :--- |
| `yolox_s.onnx` | General COCO-80 object detector & Stage-1 person box detector (`640x640` BGR `0..255`) | **Apache-2.0** (Megvii YOLOX) | 35,858,002 | `C5C2D13E59AE883E6AF3B45DAEA64AF4833A4951C92D116EC270D9DDBE998063` |
| `rtmpose_s.onnx` | 17-keypoint top-down body pose estimator (`SimCC`, `192x256` RGB ImageNet) | **Apache-2.0** code & weights (OpenMMLab RTMPose-S **Body7**)§ | 21,889,761 | `D869413CCFBC0ED027337C773F124D6362436239A83FD0A6E2D43B7A8377792E` |

**Provenance (verified 2026-11-30):**
- `yolox_s.onnx` is **byte-identical** to the official release `https://github.com/Megvii-BaseDetection/YOLOX/releases/download/0.1.1rc0/yolox_s.onnx` (same SHA-256). Trained on COCO.
- `rtmpose_s.onnx` is the official **`rtmpose-s_simcc-body7_pt-body7_420e-256x192-acd4a1ef_20230504`** checkpoint (mmpose 1.1.0, from `https://download.openmmlab.com/mmpose/v1/projects/rtmposev1/onnx_sdk/rtmpose-s_simcc-body7_pt-body7_420e-256x192-acd4a1ef_20230504.zip`, `end2end.onnx` SHA-256 `9AEB635B83F86AEA45CF45D85798F7EBA1A162DE8E0D721C44E54FE5EEBAF47D`). Our file is not byte-identical (graph re-simplified: 185 vs 188 nodes, 411 bytes smaller) but **all 87 large weight tensors are bit-identical** (max abs diff 0.0).

§ **Open item:** "Body7" means trained on a mix of 7 public datasets: AI Challenger, MS COCO, CrowdPose, MPII, sub-JHMDB, Halpe, PoseTrack18. The code/weights license is Apache-2.0, but each dataset has its own terms and the upstream project does not state that they all permit commercial use. These terms have **not** been reviewed here. See `docs/MODEL_COMPLIANCE.md`.

### 3. Face Detection, Landmarks, Recognition & Age/Gender (`models/face/`)
Default pack `omz_apache` runs Intel OMZ IR models via OpenVINO (`GPU` `fp32` on Intel iGPU/Arc, `CPU` everywhere else); `onnx_apache` provides a pure-ONNX CUDA/CPU fallback (`YuNet + SFace`). Embeddings (`256-d` / `128-d`) are L2-normalized and right-padded with zeros to `512-d` for `pgvector`.

| File | Role | License | Format / Runtime | SHA-256 |
| :--- | :--- | :--- | :--- | :--- |
| `face-detection-0204.{xml,bin}` | Primary face detector (`448x448` BGR; `91.5%` recall on `known_faces`) | **Apache-2.0** (OMZ) | OpenVINO IR | `.xml`: `33394C03...7D7EE3` / `.bin`: `0BBC0E08...6E4102` |
| `face-detection-0205.{xml,bin}` | Alternate fast face detector (`416x416` BGR) | **Apache-2.0** (OMZ) | OpenVINO IR | `.xml`: `7ADB0D4C...0FF8EAB` / `.bin`: `E748CF53...0C2255` |
| `landmarks-regression-retail-0009.{xml,bin}` | 5-point facial landmark regressor (`48x48` BGR) | **Apache-2.0** (OMZ) | OpenVINO IR | `.xml`: `636C547F...993F2C` / `.bin`: `0700711A...8C81969` |
| `face-reidentification-retail-0095.{xml,bin}` | Face embedding extractor (`128x128` BGR -> `256-d`, zero-padded `512-d`) | **Apache-2.0** (OMZ) | OpenVINO IR | `.xml`: `6CF60C34...8A80C3` / `.bin`: `21319B95...94EDD62` |
| `age-gender-recognition-retail-0013.{xml,bin}` | Age & gender classifier (`62x62` BGR -> `prob`, `age_conv3`) | **Apache-2.0** (OMZ) | OpenVINO IR | `.xml`: `1F782803...B1B6C6` / `.bin`: `827DD202...90D3A` |
| `face_detection_yunet_2023mar.onnx` | Cross-platform ONNX face + 5-point detector (`yuNet`) | **MIT** (OpenCV Zoo) | `.onnx` (OpenCV DNN) | `8F2383E4DD3CFBB4553EA8718107FC0423210DC964F9F4280604804ED2552FA4` |
| `face_recognition_sface_2021dec.onnx` | Pure-ONNX face embedder (`112x112` RGB `0..255` -> `128-d`, padded `512-d`) | **Apache-2.0** (OpenCV Zoo) | `.onnx` (CUDA / CPU) | `0BA9FBFA01B5270C96627C4EF784DA859931E02F04419C829E83484087C34E79` |

## Staging Notes

- `noncommercial_archive/` and `candidates/auraface_v1/auraface_glintr100.onnx` were removed so non-commercial / AGPL checkpoints cannot be distributed.
- `candidates/auraface_v1/` is misleadingly named: after that removal it holds only copies of `face_detection_yunet_2023mar.onnx` and `face_recognition_sface_2021dec.onnx` (hashes identical to `face/`), plus the AuraFace README/licence text. The face loader still searches this folder (`_CAND_AURA_DIR` in `facial_recognition/detector.py`), so do not delete it without updating that code. AuraFace itself (a commercially-trained ArcFace-style model) is **not** present.
- **Do not reintroduce** `safetyvision_v2_640.onnx` (AGPL-3.0), any InsightFace `buffalo_*` pack (non-commercial), or Ultralytics weights. `insightface` is not in `backend/requirements.txt` and `ALLOW_NONCOMMERCIAL_INSIGHTFACE` must stay unset.

## Training-data & Provenance Status

Model licenses are permissive, but the licenses of the *data the models were trained on* are a separate question. Status as of 2026-11-30 (full table, owners and actions in `docs/MODEL_COMPLIANCE.md`):

| Model | Training data documented upstream? | Status |
| :--- | :--- | :--- |
| `ppe_rfdetr_small_v1` / `ppe_head_cls_v1` | Yes: Roboflow CC BY 4.0 / CC0, Open Images (CC BY), Wikimedia incl. **351 CC BY-SA** images (`licenses/ppe-rfdetr-small/ATTRIBUTION.csv`, 10,357 images) | Legal review pending; CC BY attribution must ship with the product |
| `yolox_s` | COCO (official release, verified identical) | OK |
| `rtmpose_s` (Body7) | 7 mixed public pose datasets | Dataset terms not reviewed |
| `face-detection-0204/0205` | Not stated upstream (WIDER FACE cited only as an evaluation benchmark) | Confirm with Intel/OMZ |
| `landmarks-regression-retail-0009` | Not stated upstream (VGGFace2 cited only for evaluation) | Confirm with Intel/OMZ |
| `face-reidentification-retail-0095` | **Not stated upstream** | Confirm with Intel/OMZ before relying on it commercially |
| `age-gender-recognition-retail-0013` | Not stated upstream ("internal" validation set) | Confirm with Intel/OMZ |
| `face_detection_yunet_2023mar` | Not stated in the OpenCV Zoo README (see libfacedetection.train) | Confirm |
| `face_recognition_sface_2021dec` | Not stated in the OpenCV Zoo README; the SFace paper (arXiv 2205.12010) should be checked | Confirm: face-recognition datasets are a common commercial-use blocker |
- `candidates/ppe-rfdetr-small/` and `candidates/omz_apache/` are upstream staging mirrors of the active models in `models/` and `models/face/`.

## Hardware & Multi-Camera Policy

- **Stage 1 (Full-Frame / Tiled Scene Models, `.onnx`):** Executed via `engine_v2/inference_runtime.py` on `CUDAExecutionProvider` (NVIDIA L4/T4/RTX), `OpenVINO GPU fp32` (Intel iGPU/Arc), or `CPUExecutionProvider`.
- **Stage 2 (Face Recognition, `.xml/.bin` or `.onnx`):** Runs inside Stage-1 upper-body / head ROIs extracted at native unscaled camera resolution (`CommercialFaceDetector.detect_in_person_boxes`), avoiding downscaling losses on 3K/4K cameras and keeping OMZ IR CPU cost minimal on NVIDIA servers.
- **PPE Evaluation Guardrails:** Live/archive RTSP workers run PPE only inside active policy rules (`PPE_EDGE_RULE=vest`, `PPE_REAL_HEAD_BELOW=0.7`, max evaluations capped by `PPE_MAX_EVALS_PER_TRACK`).
