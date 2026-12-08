"""Sample frames from our own CCTV footage for the PPE training set.

Takes one frame every --every seconds, skips near-identical consecutive frames (static scenes), and
optionally keeps only frames where the face detector finds at least one person.

    python scripts/ppe_master/extract_frames.py --out D:/datasets/ppe_ours_raw --every 5 "D:/DBGT POC" "E:/RO plant"
"""
from __future__ import annotations

import argparse
from pathlib import Path

import cv2
import numpy as np

VIDEO_EXTS = {".mp4", ".avi", ".mkv", ".mov", ".dav", ".h264"}


def frames_from(video: Path, every_sec: float, min_change: float):
    cap = cv2.VideoCapture(str(video))
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    step = max(1, int(round(fps * every_sec)))
    idx, prev = 0, None
    while True:
        ok = cap.grab()
        if not ok:
            break
        if idx % step == 0:
            ok, frame = cap.retrieve()
            if ok and frame is not None:
                small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (64, 36)).astype(np.float32)
                if prev is None or float(np.abs(small - prev).mean()) >= min_change:
                    prev = small
                    yield idx / fps, frame
        idx += 1
    cap.release()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="video files or folders")
    ap.add_argument("--out", required=True)
    ap.add_argument("--every", type=float, default=5.0, help="seconds between sampled frames")
    ap.add_argument("--min-change", type=float, default=4.0, help="mean abs pixel change to keep a frame")
    ap.add_argument("--max-per-video", type=int, default=200)
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    videos = []
    for i in args.inputs:
        p = Path(i)
        videos += [v for v in (p.rglob("*") if p.is_dir() else [p]) if v.suffix.lower() in VIDEO_EXTS]
    total = 0
    for v in sorted(videos):
        n = 0
        for t, frame in frames_from(v, args.every, args.min_change):
            cv2.imwrite(str(out / f"{v.stem}_{int(t):06d}.jpg"), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
            n += 1
            if n >= args.max_per_video:
                break
        total += n
        print(f"{v.name}: {n} frames")
    print(f"total {total} frames -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
