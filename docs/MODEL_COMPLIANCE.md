# AI Model Licensing & Provenance Sheet

**Product:** facial / SENTINEL (face recognition + PPE detection)
**Checked:** 2026-11-30 against the files in `models/` (SHA-256 verified) and the code in `engine_v2/`, `facial_recognition/`, `backend/`
**Overall status:** **Conditionally cleared.** Every model that is loaded at runtime has a permissive code/weights license (Apache-2.0 or MIT) and no AGPL or non-commercial model is loaded. Four open items on *training data* and *ownership* must be closed before a customer freeze (section 3).

---

## 1. Models in production use

| # | File | Role | Source | Weights licence | Verified | Status |
|---|---|---|---|---|---|---|
| 1 | `ppe_rfdetr_small_v1.onnx` | PPE: person / head / vest detector | Infra Intelligence `ppe-rfdetr-small`, fine-tuned from Roboflow RF-DETR Small | Apache-2.0 | Hash matches; LICENSE + NOTICE on file | **Open: training data (3.1)** |
| 2 | `ppe_head_cls_v1_feat.onnx` | Helmet crop features (DINOv2-small) | Same release; unmodified Meta DINOv2-small weights | Apache-2.0 | Hash matches | **Open: training data (3.1)** |
| 3 | `ppe_helmet_lr_v1.npz`, `ppe_vest_lr_v1.npz` | Our linear heads on DINOv2 features | Trained in-house | **None written** | Hash matches | **Open: ownership (3.4)** |
| 4 | `yolox_s.onnx` | Person / object detector | Megvii YOLOX, official release 0.1.1rc0 | Apache-2.0 | **Byte-identical to the official file**; trained on COCO | Cleared |
| 5 | `rtmpose_s.onnx` | 17-point body pose | OpenMMLab RTMPose-S **Body7** (`acd4a1ef`, 2023-05-04) | Apache-2.0 | **All 87 weight tensors identical to the official checkpoint**; graph re-simplified | **Open: dataset terms (3.3)** |
| 6 | `face-detection-0204/0205` | Face detector (OpenVINO) | Intel Open Model Zoo | Apache-2.0 | Hash matches | Cleared on licence; training data undocumented (3.2) |
| 7 | `landmarks-regression-retail-0009` | 5-point landmarks | Intel OMZ | Apache-2.0 | Hash matches | As above |
| 8 | `face-reidentification-retail-0095` | **Face embedder (default pack)** | Intel OMZ | Apache-2.0 | Hash matches | **Open: training data (3.2)** |
| 9 | `age-gender-recognition-retail-0013` | Age / gender | Intel OMZ | Apache-2.0 | Hash matches | As item 8 |
| 10 | `face_detection_yunet_2023mar.onnx` | Fallback face detector | OpenCV Zoo / ShiqiYu | MIT | Hash matches | Cleared on licence |
| 11 | `face_recognition_sface_2021dec.onnx` | Fallback face embedder | OpenCV Zoo | Apache-2.0 | Hash matches | **Open: training data (3.2)** |

All hashes are listed in `models/README.md`. Pose (5) and YOLOX (4) are in the live code path (`engine_v2/detector.py`, `pipeline_layers.py`, `person_stage.py`).

## 2. Excluded and verified absent

| Item | Licence | Evidence it is not used |
|---|---|---|
| `safetyvision_v2_640.onnx` (previous PPE model) | AGPL-3.0 | File no longer in `models/`; `docker-compose.yml` defaults to the RF-DETR model |
| InsightFace `buffalo_s` / `buffalo_l` | Non-commercial | `insightface` not in `backend/requirements.txt`; `ALLOW_NONCOMMERCIAL_INSIGHTFACE` unset in `.env` and compose; `detector.py` forces any `buffalo_*` request to a commercial pack |
| Ultralytics / YOLOv8 weights | AGPL-3.0 | `ultralytics` not in requirements; no matching weight files in `models/` |
| AuraFace `glintr100` | n/a | Removed; only YuNet/SFace copies remain in `models/candidates/auraface_v1/` |

*Swept 2026-11-30:* no model files (`.onnx .pt .pth .engine .tflite .safetensors .weights .rknn`, `buffalo*`, `*safetyvision*`) exist outside `models/` in `backend`, `scripts`, `data`, `backups`, `engine_v2`, `facial_recognition`, `assets`, `dataset`, `docs`, `templates`, `incident_evidence_v2`, `team_reports` or the dashboard `public/` folder, and no `insightface` / `ultralytics` package is installed in `myenv` (searched to depth 6). Not covered: Docker image layers, Docker volumes, and other users' home folders on PC A.

## 3. Open items

| # | Issue | Why it matters | Action | Owner |
|---|---|---|---|---|
| 3.1 | **RF-DETR training data.** 351 of the 10,357 training images are CC BY-SA (Wikimedia). The upstream NOTICE says the Apache-2.0 release rests on the author's interpretation that weights are not the images, and that "no court ruling confirms this". | Possible share-alike claim on the weights. CC BY images also require attribution to ship with the product. | Legal sign-off. If not accepted: retrain without those 351 images (identified in `licenses/ppe-rfdetr-small/ATTRIBUTION.csv`). Ship `NOTICE` + `ATTRIBUTION.csv` with the product. | Legal / ML lead |
| 3.2 | **Face-model training data is undocumented upstream** for OMZ `reid-0095`, `age-gender-0013`, `landmarks-0009`, the OMZ detectors, YuNet and SFace. | Face-recognition datasets are the most common commercial-use blocker. The model licence does not settle it. | Obtain written confirmation from Intel (OMZ) and the OpenCV Zoo maintainers. Check the SFace paper (arXiv 2205.12010) for its training set. Fallback: a face model with documented commercially usable training data (e.g. AuraFace). **Switching embedder means re-enrolling everyone.** | Legal / ML lead |
| 3.3 | **RTMPose Body7** is trained on 7 public datasets (AI Challenger, COCO, CrowdPose, MPII, sub-JHMDB, Halpe, PoseTrack18). Upstream gives Apache-2.0 for the model but does not state that every dataset allows commercial use. | Dataset terms not reviewed. | Review each dataset's terms, or replace pose with a model whose data is clean. Pose is also what the planned person-first stage (RF-DETR based) is meant to make unnecessary. | Legal / ML lead |
| 3.4 | **No licence for our own `.npz` heads** (`ppe_helmet_lr_v1`, `ppe_vest_lr_v1`). | "MIT-compatible" in the old README was not a grant. | Owner decides the terms and adds a licence file; confirm the training images used carry no restriction. | Project owner |
| 3.5 | **Existing database embeddings.** `facial_recognition/version_bundle.py` keeps `buffalo_*` tags for old vectors. If production holds enrolments made with `buffalo_l`, they came from a non-commercial model. | Derived biometric data from a non-commercial model. | Read-only query of the embedding-model tag column in the production database (needs owner's OK per project rules). Re-enrol any buffalo-tagged people with the commercial pack. | Project owner |

## 4. How this was checked

- SHA-256 of every file in `models/` compared with `models/README.md` (all match; candidate copies are identical to the active files).
- Licence files read in `models/licenses/`, `models/face/`, `models/candidates/`.
- `yolox_s.onnx` compared with the official GitHub release by hash. `rtmpose_s.onnx` compared with the official OpenMMLab export tensor by tensor.
- Upstream READMEs read for Intel OMZ and OpenCV Zoo models. Where they are silent on training data, this sheet says so rather than assuming.
- Code and config searched for AGPL / non-commercial packages and for the flag that would enable them.

**Not covered:** legal conclusions. This sheet records licences and facts. It is not legal advice, and items 3.1–3.3 need a lawyer.
