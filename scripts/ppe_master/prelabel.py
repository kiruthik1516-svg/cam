"""Pre-label our own frames with the current PPE model, for human review (CVAT / Roboflow / Label Studio).

Writes a YOLO-format dataset in the unified class scheme (classes.yaml). The labels are only a starting
point: someone must check and correct every image before it is used for training - otherwise the new model
just learns the old model's mistakes.

    python scripts/ppe_master/prelabel.py --images D:/datasets/ppe_ours_raw --out D:/datasets/ppe_ours_prelabelled
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

import cv2
import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path[:0] = [str(REPO)]

from merge_datasets import load_scheme, norm  # noqa: E402

IMAGE_EXTS = {".jpg", ".jpeg", ".png"}


def to_unified(model_names: dict, scheme: dict) -> dict:
    unified = {n: i for i, n in enumerate(scheme["names"])}
    out = {}
    for cid, name in model_names.items():
        target = scheme["aliases"].get(norm(name))
        if target in unified:
            out[int(cid)] = unified[target]
    return out


def tiled_predict(det, img, conf: float, tile: int, overlap: float = 0.2):
    """Run the detector on overlapping tiles (small people in 2-4K CCTV frames vanish at 640 px) and merge
    the results with class-wise NMS. Returns [(cls_id, conf, (x1, y1, x2, y2))] in full-image pixels."""
    h, w = img.shape[:2]
    if tile <= 0 or max(h, w) <= tile * 1.2:
        return [(d.cls_id, d.conf, d.xyxy) for d in det.predict(img, conf=conf)]
    step = max(1, int(tile * (1 - overlap)))
    xs = list(range(0, max(1, w - tile), step)) + [max(0, w - tile)]
    ys = list(range(0, max(1, h - tile), step)) + [max(0, h - tile)]
    found = []
    for y0 in sorted(set(ys)):
        for x0 in sorted(set(xs)):
            for d in det.predict(img[y0:y0 + tile, x0:x0 + tile], conf=conf):
                x1, y1, x2, y2 = d.xyxy
                found.append((d.cls_id, d.conf, (x1 + x0, y1 + y0, x2 + x0, y2 + y0)))
    merged = []
    for c in {f[0] for f in found}:
        group = [f for f in found if f[0] == c]
        rects = [[b[0], b[1], b[2] - b[0], b[3] - b[1]] for _, _, b in group]
        keep = cv2.dnn.NMSBoxes(rects, [g[1] for g in group], conf, 0.5)
        merged += [group[int(k)] for k in list(keep.reshape(-1)) if True] if len(keep) else []
    return merged


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--images", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default=str(REPO / "models" / "ppe_yolov8m.onnx"))
    ap.add_argument("--conf", type=float, default=0.30)
    ap.add_argument("--val-every", type=int, default=10, help="every Nth image goes to the validation split")
    ap.add_argument("--tile", type=int, default=640, help="tile size for large frames (0 = whole frame)")
    ap.add_argument("--no-face-persons", action="store_true",
                    help="do not add person boxes proposed from face detections (InsightFace)")
    args = ap.parse_args()

    from engine_v2.yolo_onnx import YoloOnnxDetector
    det = YoloOnnxDetector(Path(args.model), intra_op_threads=4)
    scheme = load_scheme()
    cmap = to_unified(det.names, scheme)
    out = Path(args.out)
    for split in ("train", "valid"):
        (out / split / "images").mkdir(parents=True, exist_ok=True)
        (out / split / "labels").mkdir(parents=True, exist_ok=True)

    # The public PPE model rarely finds people in our CCTV views (domain gap), so person boxes are proposed
    # from our face detector with the same face->body expansion the live pipeline uses.
    faces = None
    person_id = scheme["names"].index("person")
    if not args.no_face_persons:
        try:
            from insightface.app import FaceAnalysis
            from engine_v2.ppe_detector import body_box_from_face
            faces = FaceAnalysis(name="buffalo_s", allowed_modules=["detection"], providers=["CPUExecutionProvider"])
            faces.prepare(ctx_id=-1, det_size=(1280, 1280), det_thresh=0.5)
        except Exception as exc:
            print(f"face-based person proposals unavailable ({exc}); continuing without them")
            faces = None

    images = sorted(p for p in Path(args.images).iterdir() if p.suffix.lower() in IMAGE_EXTS)
    for n, img_path in enumerate(images):
        img = cv2.imread(str(img_path))
        if img is None:
            continue
        h, w = img.shape[:2]
        lines = []
        if faces is not None:
            for f in faces.get(img):
                if float(f.det_score) < 0.5:
                    continue
                x1, y1, x2, y2 = body_box_from_face(f.bbox, img.shape)
                lines.append(f"{person_id} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
        for cls_id, _conf, (x1, y1, x2, y2) in tiled_predict(det, img, args.conf, args.tile):
            if cls_id not in cmap:
                continue
            lines.append(f"{cmap[cls_id]} {(x1 + x2) / 2 / w:.6f} {(y1 + y2) / 2 / h:.6f} {(x2 - x1) / w:.6f} {(y2 - y1) / h:.6f}")
        split = "valid" if args.val_every and n % args.val_every == 0 else "train"
        shutil.copy2(img_path, out / split / "images" / img_path.name)
        (out / split / "labels" / f"{img_path.stem}.txt").write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        if n % 50 == 0:
            print(f"{n}/{len(images)}")
    (out / "data.yaml").write_text(yaml.safe_dump({"names": scheme["names"]}, sort_keys=False), encoding="utf-8")
    print(f"pre-labelled {len(images)} images -> {out}  (review before training!)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
