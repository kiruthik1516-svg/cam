"""Fine-tune a YOLOv8 PPE model on the merged dataset and export it to ONNX for the backend.

Run on a GPU machine (e.g. JarvisLabs) with:  pip install ultralytics
    python train_and_export.py --data /data/ppe_master/data.yaml --base yolov8s.pt --epochs 100 --name ppe_master_v1

Then copy runs/detect/<name>/weights/best.onnx to D:/facial/models/ppe_master_v1.onnx and set
PPE_MODEL_PATH=ppe_master_v1.onnx (or replace models/ppe_yolov8m.onnx). Record source, SHA-256 and licence in
models/README.md.

Choice of base: yolov8s is ~3x faster than yolov8m on CPU (the backend runs PPE on CPU, ~1-2 s per person with
the current m model); start from COCO weights, or from an existing PPE .pt to converge faster.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", required=True)
    ap.add_argument("--base", default="yolov8s.pt")
    ap.add_argument("--epochs", type=int, default=100)
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--batch", type=int, default=32)
    ap.add_argument("--name", default="ppe_master_v1")
    ap.add_argument("--device", default="0")
    args = ap.parse_args()

    from ultralytics import YOLO

    model = YOLO(args.base)
    model.train(
        data=args.data, epochs=args.epochs, imgsz=args.imgsz, batch=args.batch, device=args.device,
        name=args.name, patience=25, cos_lr=True, close_mosaic=10,
        # CCTV is mostly overhead / wide-angle: mild perspective and scale augmentation helps
        degrees=5.0, perspective=0.0005, scale=0.6, fliplr=0.5, hsv_v=0.5,
    )
    metrics = model.val(data=args.data)
    best = Path(model.trainer.best)
    onnx_path = Path(YOLO(str(best)).export(format="onnx", imgsz=args.imgsz, opset=17, simplify=True, dynamic=False))
    sha = hashlib.sha256(onnx_path.read_bytes()).hexdigest()
    summary = {
        "onnx": str(onnx_path), "sha256": sha, "base": args.base, "epochs": args.epochs,
        "mAP50": float(metrics.box.map50), "mAP50_95": float(metrics.box.map),
        "per_class_mAP50_95": {model.names[i]: float(v) for i, v in enumerate(metrics.box.maps)},
    }
    Path(onnx_path.parent / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
