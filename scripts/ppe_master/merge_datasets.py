"""Merge several YOLO-format PPE datasets into one dataset with the unified class scheme (classes.yaml).

Each source is a folder as exported by Roboflow ("YOLOv8" format) or Ultralytics:
    <src>/data.yaml            (names: list or {id: name})
    <src>/{train,valid,val,test}/images/*.jpg  and  .../labels/*.txt
Our own reviewed CCTV frames (see prelabel.py) use the same layout.

What it does:
  * remaps every box to the unified classes (aliases + per-source overrides); unknown classes are dropped
  * removes duplicate images across sources (exact bytes, then identical 8x8 average hash) - the public
    Roboflow PPE sets re-use many of the same photos
  * keeps each source's valid/test split as validation, everything else as training
  * writes <out>/data.yaml and <out>/stats.json (per-source, per-class box counts)

    python scripts/ppe_master/merge_datasets.py --out D:/datasets/ppe_master \
        --source combined=D:/datasets/ppe_combined_v4 --source l80fg=D:/datasets/ppe_l80fg \
        --source ours=D:/datasets/ppe_ours_reviewed
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import cv2
import numpy as np
import yaml

HERE = Path(__file__).resolve().parent
IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}
VAL_SPLITS = {"valid", "val", "test"}


def norm(name: str) -> str:
    return str(name).strip().lower().replace("-", "_").replace(" ", "_")


def load_scheme(path: Path = HERE / "classes.yaml") -> dict:
    with open(path, encoding="utf-8") as f:
        scheme = yaml.safe_load(f)
    scheme["aliases"] = {norm(k): v for k, v in (scheme.get("aliases") or {}).items()}
    scheme["overrides"] = {k: {norm(a): b for a, b in (v or {}).items()}
                           for k, v in (scheme.get("overrides") or {}).items()}
    return scheme


def source_names(src: Path) -> List[str]:
    cfg = yaml.safe_load((src / "data.yaml").read_text(encoding="utf-8"))
    names = cfg.get("names", [])
    if isinstance(names, dict):
        return [names[k] for k in sorted(names, key=int)]
    return list(names)


def class_map(src_names: List[str], scheme: dict, source: str) -> Dict[int, int]:
    """Source class id -> unified class id (unmapped ids are absent)."""
    unified = {n: i for i, n in enumerate(scheme["names"])}
    overrides = scheme["overrides"].get(source, {})
    out = {}
    for i, n in enumerate(src_names):
        target = overrides.get(norm(n)) or scheme["aliases"].get(norm(n))
        if target in unified:
            out[i] = unified[target]
    return out


def remap_label_lines(lines: Iterable[str], cmap: Dict[int, int]) -> List[str]:
    out = []
    for line in lines:
        parts = line.split()
        if len(parts) < 5:
            continue
        try:
            cid = int(float(parts[0]))
        except ValueError:
            continue
        if cid in cmap:
            out.append(" ".join([str(cmap[cid]), *parts[1:5]]))
    return out


def ahash(path: Path) -> Optional[str]:
    img = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    small = cv2.resize(img, (8, 8), interpolation=cv2.INTER_AREA)
    bits = (small > small.mean()).flatten()
    return "".join("1" if b else "0" for b in bits)


def iter_split_dirs(src: Path) -> Iterable[Tuple[str, Path, Path]]:
    for split_dir in sorted(p for p in src.iterdir() if p.is_dir()):
        images, labels = split_dir / "images", split_dir / "labels"
        if images.is_dir():
            yield ("val" if split_dir.name.lower() in VAL_SPLITS else "train"), images, labels


def merge(sources: Dict[str, Path], out: Path, keep_empty: bool = False, scheme: Optional[dict] = None) -> dict:
    scheme = scheme or load_scheme()
    for split in ("train", "val"):
        (out / "images" / split).mkdir(parents=True, exist_ok=True)
        (out / "labels" / split).mkdir(parents=True, exist_ok=True)

    seen_bytes, seen_hash = set(), set()
    stats = {"sources": {}, "totals": Counter(), "duplicates_skipped": 0, "empty_skipped": 0}
    for name, src in sources.items():
        cmap = class_map(source_names(src), scheme, name)
        per_class = Counter()
        n_images = 0
        for split, images, labels in iter_split_dirs(src):
            for img in sorted(images.iterdir()):
                if img.suffix.lower() not in IMAGE_EXTS:
                    continue
                digest = hashlib.sha1(img.read_bytes()).hexdigest()
                h = ahash(img)
                if digest in seen_bytes or (h is not None and h in seen_hash):
                    stats["duplicates_skipped"] += 1
                    continue
                lbl = labels / (img.stem + ".txt")
                lines = lbl.read_text(encoding="utf-8").splitlines() if lbl.exists() else []
                mapped = remap_label_lines(lines, cmap)
                if not mapped and not keep_empty:
                    stats["empty_skipped"] += 1
                    continue
                seen_bytes.add(digest)
                if h is not None:
                    seen_hash.add(h)
                stem = f"{name}__{img.stem}"
                shutil.copy2(img, out / "images" / split / f"{stem}{img.suffix.lower()}")
                (out / "labels" / split / f"{stem}.txt").write_text("\n".join(mapped) + ("\n" if mapped else ""), encoding="utf-8")
                for line in mapped:
                    per_class[scheme["names"][int(line.split()[0])]] += 1
                n_images += 1
        stats["sources"][name] = {"images": n_images, "boxes": dict(per_class),
                                  "class_map": {source_names(src)[k]: scheme["names"][v] for k, v in cmap.items()}}
        stats["totals"].update(per_class)

    stats["totals"] = dict(stats["totals"])
    (out / "data.yaml").write_text(yaml.safe_dump({
        "path": str(out.resolve()), "train": "images/train", "val": "images/val",
        "names": {i: n for i, n in enumerate(scheme["names"])},
    }, sort_keys=False), encoding="utf-8")
    (out / "stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", action="append", required=True, help="NAME=PATH to a YOLO-format dataset")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep-empty", action="store_true", help="keep images with no PPE boxes (as negatives)")
    args = ap.parse_args()
    sources = {}
    for s in args.source:
        name, _, path = s.partition("=")
        sources[norm(name)] = Path(path)
    stats = merge(sources, Path(args.out), keep_empty=args.keep_empty)
    print(json.dumps({k: v for k, v in stats.items() if k != "sources"}, indent=2))
    for name, s in stats["sources"].items():
        print(f"{name}: {s['images']} images, boxes {s['boxes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
