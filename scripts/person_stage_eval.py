"""
Run the person-first stage (engine_v2/person_stage.py) on recordings or live cameras and write per-person
results for checking by eye.

    python scripts/person_stage_eval.py VIDEO [VIDEO ...] --out DIR [--fps 2] [--start 0] [--duration 0]
    python scripts/person_stage_eval.py --camera CAMERA_ID --seconds 120 --out DIR      # reads rtsp_url from the DB

Writes into DIR, per source:
    <name>_people.json   one entry per tracked person: time span, static/suppressed, per-track PPE verdict
    <name>_people.jpg    one card per person (largest sighting) with the verdict, to check against the footage
    <name>_frames.jpg    annotated frames (every Nth processed frame with people) to check tracking
PPE is required as --required (default helmet,vest) on every person, independent of the rules in the database,
so the numbers measure the detector, not the policy. Camera URLs are never printed.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(REPO / "backend"), str(REPO)]

from engine_v2.camera_profile import load_camera_profile  # noqa: E402
from engine_v2.person_stage import PersonStage  # noqa: E402

SYM = {True: "YES", False: "NO", None: "?"}
COL = {True: (60, 200, 60), False: (40, 40, 230), None: (170, 170, 170)}


def _txt(img, x, y, t, col, s=0.5):
    cv2.putText(img, t, (x, y), cv2.FONT_HERSHEY_SIMPLEX, s, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, t, (x, y), cv2.FONT_HERSHEY_SIMPLEX, s, col, 1, cv2.LINE_AA)


def _grid(tiles, path, cols=4, h=260):
    if not tiles:
        return
    tiles = [cv2.resize(t, (max(1, int(t.shape[1] * h / t.shape[0])), h)) for t in tiles]
    w = max(t.shape[1] for t in tiles)
    tiles = [np.hstack([t, np.zeros((h, w - t.shape[1], 3), np.uint8)]) for t in tiles]
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    cv2.imwrite(str(path), np.vstack([np.hstack(tiles[i:i + cols]) for i in range(0, len(tiles), cols)]),
                [cv2.IMWRITE_JPEG_QUALITY, 85])


def _card(crop, s):
    v = s["ppe"] or {}
    card = cv2.resize(crop, (max(1, int(crop.shape[1] * 220 / max(1, crop.shape[0]))), 220))
    card = np.hstack([card, np.zeros((220, max(0, 200 - card.shape[1]), 3), np.uint8)]) if card.shape[1] < 200 else card
    _txt(card, 4, 16, f"#{s['track_id']} {s['first_t']:.1f}-{s['last_t']:.1f}s", (255, 255, 255))
    if s["suppressed"]:
        _txt(card, 4, 34, "STATIC" if s["static"] else "EXCLUDED", (0, 200, 255))
    y = 210
    for item in ("vest", "helmet"):
        val = v.get(f"wearing_{item}")
        label = "POSSIBLY MISSING" if item in v.get("possibly_missing", []) else SYM[val]
        col = (0, 140, 255) if label.startswith("POSS") else COL[val]
        ev = (v.get("evidence") or {}).get(item, {})
        _txt(card, 4, y, f"{item[0].upper()}:{label} ({ev.get('yes', 0)}/{ev.get('visible', 0)})", col)
        y -= 18
    return card


def _open(src: str, camera: str | None):
    if camera:
        from database import SessionLocal
        from models import Camera
        db = SessionLocal()
        try:
            cam = db.query(Camera).filter(Camera.id == camera).first()
            if not cam or not cam.rtsp_url:
                raise SystemExit(f"camera {camera!r} not found or has no RTSP URL")
            url = cam.rtsp_url
        finally:
            db.close()
        import os
        os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp")
        return cv2.VideoCapture(url), True
    return cv2.VideoCapture(src), False


def run(src: str, out: Path, args, camera: str | None = None):
    name = camera or Path(src).stem
    cap, live = _open(src, camera)
    if not cap.isOpened():
        print(f"{name}: cannot open")
        return None
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    profile = load_camera_profile(camera or name)
    if args.fps is not None:
        profile.process_fps = args.fps
    if args.ppe_interval is not None:
        profile.ppe_eval_interval_sec = args.ppe_interval
    required = [r.strip() for r in args.required.split(",") if r.strip()]
    stage = PersonStage(camera or name, profile, required_fn=lambda trk, shape: required)
    if not live and args.start:
        cap.set(cv2.CAP_PROP_POS_MSEC, args.start * 1000)
    best_crops, frames_img, summaries = {}, [], []
    idx, t0_wall, processed_with_people = 0, time.time(), 0
    step = max(1, int(round(fps / max(profile.process_fps, 0.1)))) if profile.process_fps > 0 else 1
    limit = args.seconds if live else args.duration
    while True:
        ok = cap.grab()
        if not ok:
            break
        t = (time.time() - t0_wall) if live else args.start + idx / fps
        idx += 1
        if limit and t - (0 if live else args.start) > limit:
            break
        if (idx - 1) % step:
            continue
        ok, frame = cap.retrieve()
        if not ok or frame is None:
            continue
        obs = stage.process(frame, t)
        for o in obs:
            x1, y1, x2, y2 = o.box
            area = (x2 - x1) * (y2 - y1)
            if area > best_crops.get(o.track_id, (0, None))[0]:
                pad = int(0.08 * (y2 - y1))
                h, w = frame.shape[:2]
                best_crops[o.track_id] = (area, frame[max(0, y1 - pad):min(h, y2 + pad), max(0, x1 - pad):min(w, x2 + pad)].copy())
        if obs:
            processed_with_people += 1
            if processed_with_people % args.frame_every == 1 and len(frames_img) < 48:
                img = frame.copy()
                for o in obs:
                    v = o.verdict
                    col = (0, 200, 255) if o.suppressed else (255, 255, 255)
                    cv2.rectangle(img, o.box[:2], o.box[2:], col, max(1, img.shape[0] // 360))
                    lab = f"#{o.track_id}" + (" static" if o.suppressed else "")
                    if v:
                        lab += f" H:{SYM[v.items.get('helmet')]} V:{'POSS-MISSING' if 'vest' in v.possibly_missing else SYM[v.items.get('vest')]}"
                    _txt(img, o.box[0], max(14, o.box[1] - 4), lab, col, max(0.4, img.shape[0] / 900))
                _txt(img, 6, 20, f"{name} t={t:.1f}s", (255, 255, 255), max(0.5, img.shape[0] / 800))
                frames_img.append(img)
        summaries += [s.to_dict() for s in stage.pop_finished(t)]
    summaries += [s.to_dict() for s in stage.finish()]
    cap.release()
    summaries.sort(key=lambda s: s["first_t"])
    (out / f"{name}_people.json").write_text(json.dumps({"source": name, "profile": profile.to_dict(), "state": stage.state(),
                                                         "people": summaries}, indent=1, default=str))
    cards = [_card(best_crops[s["track_id"]][1], s) for s in summaries if s["track_id"] in best_crops and s["sightings"] >= args.min_sightings]
    for k in range(0, len(cards), 24):
        _grid(cards[k:k + 24], out / f"{name}_people_{k // 24:02d}.jpg", cols=6)
    for k in range(0, len(frames_img), 12):
        _grid(frames_img[k:k + 12], out / f"{name}_frames_{k // 12:02d}.jpg", cols=3, h=300)
    real = [s for s in summaries if s["sightings"] >= args.min_sightings]
    poss = [s for s in real if s["ppe"] and s["ppe"]["possible_violation"] and not s["suppressed"]]
    print(f"{name}: {len(summaries)} tracks ({len(real)} with >= {args.min_sightings} sightings), "
          f"{sum(s['suppressed'] for s in real)} suppressed, {len(poss)} possible violations; state {stage.state()}")
    return summaries


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("videos", nargs="*")
    ap.add_argument("--camera", action="append", default=[], help="camera id (RTSP URL read from the database)")
    ap.add_argument("--seconds", type=float, default=120.0, help="live: how long to record")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--duration", type=float, default=0.0, help="files: seconds to process (0 = all)")
    ap.add_argument("--fps", type=float, default=None, help="override the profile's process_fps")
    ap.add_argument("--ppe-interval", type=float, default=None, help="override ppe_eval_interval_sec")
    ap.add_argument("--required", default="helmet,vest")
    ap.add_argument("--min-sightings", type=int, default=2)
    ap.add_argument("--frame-every", type=int, default=5)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "sqlalchemy", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for v in args.videos:
        run(v, out, args)
    for c in args.camera:
        run("", out, args, camera=c)


if __name__ == "__main__":
    main()
