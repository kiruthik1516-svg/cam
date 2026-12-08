"""
Body-part regions from COCO-17 pose keypoints, for PPE checks on the right part of each person.

Everything is derived from the person's own keypoints and box, never from fixed pixel sizes or fixed
face-to-body ratios, so seated, bending, distant and high-mounted views all work at any resolution.
When the needed keypoints are not visible the answer is None ("can't tell"), never a guess.
"""

from __future__ import annotations

from typing import Optional, Sequence, Tuple

import numpy as np

Box = Tuple[int, int, int, int]

HEAD_KPTS = (0, 1, 2, 3, 4)          # nose, eyes, ears
SHOULDER_KPTS = (5, 6)
HIP_KPTS = (11, 12)
TORSO_KPTS = (5, 6, 11, 12)
DEFAULT_KPT_CONF = 0.35


def visible(kpts: Optional[np.ndarray], idxs: Sequence[int], min_conf: float = DEFAULT_KPT_CONF) -> list:
    """The (x, y) of the listed keypoints whose confidence is at least min_conf."""
    if kpts is None:
        return []
    k = np.asarray(kpts, dtype=np.float32).reshape(-1, 3)
    return [(float(k[j, 0]), float(k[j, 1])) for j in idxs if j < len(k) and k[j, 2] >= min_conf]


def head_visible(kpts, min_conf: float = DEFAULT_KPT_CONF) -> bool:
    return bool(visible(kpts, HEAD_KPTS, min_conf))


def torso_visible(kpts, min_conf: float = DEFAULT_KPT_CONF) -> bool:
    """At least one shoulder, plus a hip or the other shoulder: enough of the torso to judge a vest."""
    sh = visible(kpts, SHOULDER_KPTS, min_conf)
    return len(sh) == 2 or (len(sh) == 1 and bool(visible(kpts, HIP_KPTS, min_conf)))


def _clip(x1: float, y1: float, x2: float, y2: float, frame_shape) -> Optional[Box]:
    h, w = frame_shape[:2]
    b = (int(max(0, x1)), int(max(0, y1)), int(min(w, x2)), int(min(h, y2)))
    return b if b[2] > b[0] and b[3] > b[1] else None


def head_box(kpts, person_box, frame_shape, min_conf: float = DEFAULT_KPT_CONF) -> Optional[Box]:
    """Square-ish region around the head, extended upward so a hard hat fits inside.

    Its size follows the person: the larger of 0.75 x shoulder width, 0.45 x box width and 0.12 x box height.
    Measured on the two test videos (2026-11-19), checking helmets on this crop instead of the whole person
    raised definite helmet answers from 30 % to 79 % of checks, with no wrong answers in either case.
    """
    head = visible(kpts, HEAD_KPTS, min_conf)
    if not head:
        return None
    x1, y1, x2, y2 = [float(v) for v in person_box[:4]]
    hx = float(np.mean([p[0] for p in head]))
    hy = float(np.mean([p[1] for p in head]))
    sh = visible(kpts, SHOULDER_KPTS, min_conf)
    shoulder_w = abs(sh[0][0] - sh[1][0]) if len(sh) == 2 else 0.0
    s = max(shoulder_w * 0.75, (x2 - x1) * 0.45, (y2 - y1) * 0.12)
    if s <= 0:
        return None
    return _clip(hx - s, hy - 1.3 * s, hx + s, hy + 0.9 * s, frame_shape)


def torso_box(kpts, person_box, frame_shape, min_conf: float = DEFAULT_KPT_CONF) -> Optional[Box]:
    """Shoulders-to-hips region (padded), or None when the torso is not visible.

    Note: for vests the whole person box worked better in our measurement (96 % vs 67 % definite answers),
    so the PPE detector uses this only for visibility and the colour check, not for the vest model call.
    """
    if not torso_visible(kpts, min_conf):
        return None
    x1, y1, x2, y2 = [float(v) for v in person_box[:4]]
    sh = visible(kpts, SHOULDER_KPTS, min_conf)
    hips = visible(kpts, HIP_KPTS, min_conf)
    xs = [p[0] for p in sh + hips]
    top = min(p[1] for p in sh)
    bottom = max(p[1] for p in hips) if hips else top + (y2 - y1) * 0.35
    span = max(bottom - top, 1.0)
    pad = max((max(xs) - min(xs)) * 0.25, (x2 - x1) * 0.05)
    return _clip(min(xs) - pad, top - span * 0.15, max(xs) + pad, bottom + span * 0.10, frame_shape)
