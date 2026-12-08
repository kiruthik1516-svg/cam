# PPE master model: build, merge, train

Goal: a PPE detector that works on **our** cameras (overhead / fisheye CCTV, Indian plant and offices).
Public datasets are mostly construction-site photos, so the biggest gain comes from adding our own reviewed frames.

| Step | Script | Needs |
|---|---|---|
| 1. Public data | `download_roboflow.py` (Roboflow Universe), Kaggle CLI for Kaggle datasets | Roboflow API key / Kaggle token |
| 2. Our frames | `extract_frames.py` on the footage folders | footage |
| 3. Pre-label | `prelabel.py` (current ONNX model) | - |
| 4. Review | correct every pre-labelled image in CVAT / Roboflow / Label Studio | people, a few hours per 1,000 images |
| 5. Merge | `merge_datasets.py` -> one YOLO dataset in the classes of `classes.yaml`, de-duplicated | - |
| 6. Train + export | `train_and_export.py` on a GPU, exports ONNX | GPU (e.g. JarvisLabs), `pip install ultralytics` |
| 7. Deploy | copy the `.onnx` to `models/`, set `PPE_MODEL_PATH`, rebuild backend | - |

Candidate public sources (check each licence in `SOURCE.json` after download):
- Roboflow "Personal Protective Equipment - Combined Model" (~44k images, 14 classes; the current model's training data)
- Roboflow `mohamed-traore-2ekkp/ppe-detection-l80fg` (helmet/glove/goggles/mask/shoes + no_ classes; no vest)
- Kaggle "Construction Site Safety Image Dataset (Roboflow)" (Hardhat/Safety Vest + NO- classes)
- SH17 (8,099 manufacturing images, 17 classes) - CC BY-NC-SA 4.0: **non-commercial only**

Example (PowerShell, on PC A for steps 1-5):
```powershell
$env:ROBOFLOW_API_KEY = "<key>"
python scripts\ppe_master\download_roboflow.py --out D:\datasets roboflow-universe-projects/personal-protective-equipment-combined-model mohamed-traore-2ekkp/ppe-detection-l80fg
python scripts\ppe_master\extract_frames.py --out D:\datasets\ppe_ours_raw --every 5 "D:\DBGT POC"
python scripts\ppe_master\prelabel.py --images D:\datasets\ppe_ours_raw --out D:\datasets\ppe_ours_prelabelled
#   ... review/correct labels, export as YOLOv8 to D:\datasets\ppe_ours_reviewed ...
python scripts\ppe_master\merge_datasets.py --out D:\datasets\ppe_master `
    --source combined=D:\datasets\personal-protective-equipment-combined-model_v4 `
    --source l80fg=D:\datasets\ppe-detection-l80fg_v1 --source ours=D:\datasets\ppe_ours_reviewed
```
Evaluate the new model on a held-out set of **our** reviewed frames before switching over.
