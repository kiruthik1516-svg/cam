"""
Per-camera settings for the person stage.

Everything that differs between cameras lives here, never in code, and every geometric value is relative
(a share of the frame height / diagonal, or normalised 0-1 coordinates), so a 640x360 sub-stream, a 1080p
main stream and a 2880x1620 plant camera behave the same. A camera with no entry runs on the defaults.

File: backend/data/camera_profiles.json (optional)
    {
      "defaults": { "process_fps": 2.0, ... },
      "cameras": {
        "<camera_id>": {
          "tiling": "on",
          "exclusion_areas": [[0.70, 0.10, 0.95, 0.60]],     # normalised x1, y1, x2, y2: never a person
          "static_spots": [[0.10, 0.20, 0.25, 0.70]]         # known posters etc.: suppressed until they move
        }
      }
    }
Unknown keys are ignored and invalid values fall back to the default (with a warning), so a typo in the file
can never stop a camera.
"""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
PROFILES_FILE = REPO_ROOT / "backend" / "data" / "camera_profiles.json"

NormBox = Tuple[float, float, float, float]


@dataclass
class CameraProfile:
    camera_id: str = ""
    # --- finding people
    pose_conf: float = 0.35                  # person score from the pose model
    keypoint_conf: float = 0.35              # a keypoint counts as visible at this confidence
    min_person_height_frac: float = 0.05     # ignore people shorter than this share of the frame height
    tiling: str = "auto"                     # "auto" | "on" | "off"
    tiling_grid: Tuple[int, int] = (2, 2)
    tiling_overlap: float = 0.2
    tiling_small_person_frac: float = 0.12   # auto: tile when the median person is shorter than this share
    tiling_decide_after: int = 15            # auto: decide after this many person sightings
    # --- frame rate and motion gate
    process_fps: float = 2.0                 # person-stage frames per second
    motion_gate_frac: float = 0.002          # share of (downscaled) pixels that must change to count as motion
    # --- tracking
    track_max_gap_sec: float = 2.0
    track_min_iou: float = 0.25
    # --- static look-alikes (posters, bags, mannequins)
    static_window_sec: float = 20.0          # a track that has not moved for this long is "static"
    static_max_move_frac: float = 0.01       # "not moved": centre/size change below this share of the diagonal
    # ... and only a look-alike when its head is rarely found or it is rarely sure it is a person (people stand still too)
    static_max_head_ratio: float = 0.5
    static_max_mean_score: float = 0.6
    exclusion_areas: List[NormBox] = field(default_factory=list)
    static_spots: List[NormBox] = field(default_factory=list)
    # --- PPE per track
    ppe_eval_interval_sec: float = 0.5       # at most one PPE check per track per this many seconds
    ppe_max_evals_per_track: int = 40
    absence_items: List[str] = field(default_factory=lambda: ["vest"])
    absence_min_visible_evals: int = 6       # "never seen in N clear checks" -> possible missing
    # A check only counts as "clear" when the person is at least this many pixels tall. This is a property of
    # the PPE model, not of a camera: on the labelled PPE dataset (954 people) real vests were seen in 12-33 %
    # of single checks below 250 px, 60 % at 250-400 px and 91 % above 400 px.
    absence_min_person_px: int = 250
    # skip a PPE check while this share of the person is covered by another person's box (the crop would mix two people)
    ppe_max_overlap: float = 0.35

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


_DEFAULT = CameraProfile()


def _coerce(name: str, value: Any) -> Any:
    """Validate one override against the default's type; raises ValueError when it does not fit."""
    default = getattr(_DEFAULT, name)
    if name == "tiling":
        v = str(value).strip().lower()
        if v not in ("auto", "on", "off"):
            raise ValueError("tiling must be auto, on or off")
        return v
    if name == "tiling_grid":
        c, r = int(value[0]), int(value[1])
        if not (1 <= c <= 4 and 1 <= r <= 4):
            raise ValueError("tiling_grid must be 1-4 x 1-4")
        return (c, r)
    if name in ("exclusion_areas", "static_spots"):
        out = []
        for b in value:
            x1, y1, x2, y2 = (float(v) for v in b)
            if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
                raise ValueError(f"{name} boxes must be normalised 0-1 x1<x2, y1<y2")
            out.append((x1, y1, x2, y2))
        return out
    if name == "absence_items":
        return [str(v).strip().lower() for v in value]
    if isinstance(default, bool):
        return bool(value)
    if isinstance(default, int):
        v = int(value)
        if v < 0:
            raise ValueError("must be >= 0")
        return v
    if isinstance(default, float):
        v = float(value)
        if v < 0:
            raise ValueError("must be >= 0")
        if name.endswith("_frac") or name.endswith("_conf") or name == "tiling_overlap":
            if v > 1:
                raise ValueError("must be between 0 and 1")
        return v
    return value


def build_profile(camera_id: str, *overrides: Optional[Dict[str, Any]]) -> CameraProfile:
    profile = CameraProfile(camera_id=camera_id)
    names = {f.name for f in fields(CameraProfile)} - {"camera_id"}
    for layer in overrides:
        for k, v in (layer or {}).items():
            if k not in names:
                continue
            try:
                setattr(profile, k, _coerce(k, v))
            except (TypeError, ValueError) as exc:
                logger.warning("camera profile %s: ignoring %s=%r (%s)", camera_id or "<defaults>", k, v, exc)
    return profile


def load_camera_profile(camera_id: str, path: Path = PROFILES_FILE) -> CameraProfile:
    data: Dict[str, Any] = {}
    try:
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8")) or {}
    except Exception as exc:
        logger.warning("Could not read camera profiles %s: %s (using defaults)", path, exc)
    cams = data.get("cameras") or {}
    return build_profile(camera_id, data.get("defaults"), cams.get(camera_id))
