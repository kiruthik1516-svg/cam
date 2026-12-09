"""Multi-frame identity confirmation for live tracks.

A single frame often scores a known person just under the match threshold (small, tilted face on an
overhead camera), so the name flickers between the real name and "Unknown". This keeps a short, per-track
history of the best gallery candidate for every frame, including near-misses, and confirms a name only when
several independent frames agree on the same person with a clear margin over the runner-up.

It never confirms from one frame, never lowers the per-frame threshold, and any competing candidate
in the window blocks confirmation.
"""
from __future__ import annotations

import os
from collections import deque
from typing import Deque, Dict, Optional, Tuple


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return float(default)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return int(default)


SOFT_CONFIRM_ENABLED = os.environ.get("LIVE_SOFT_CONFIRM", "1").strip().lower() in ("1", "true", "yes", "on")
# A frame counts as evidence when its best match is within this distance below the per-frame threshold.
SOFT_BELOW_THRESHOLD = _env_float("LIVE_SOFT_BELOW_THRESHOLD", 0.06)
# Mean score of the agreeing frames must be within this distance below the per-frame threshold.
SOFT_MEAN_BELOW_THRESHOLD = _env_float("LIVE_SOFT_MEAN_BELOW_THRESHOLD", 0.03)
SOFT_MIN_OBSERVATIONS = _env_int("LIVE_SOFT_MIN_OBSERVATIONS", 4)
SOFT_WINDOW_SECONDS = _env_float("LIVE_SOFT_WINDOW_SECONDS", 10.0)
# Gap between the best and second-best identity, averaged over the agreeing frames.
SOFT_MIN_MARGIN = _env_float("LIVE_SOFT_MIN_MARGIN", 0.07)


class SoftIdentityEvidence:
    """Per-track history of (time, label, score, margin) gallery candidates."""

    def __init__(
        self,
        below_threshold: float = SOFT_BELOW_THRESHOLD,
        mean_below_threshold: float = SOFT_MEAN_BELOW_THRESHOLD,
        min_observations: int = SOFT_MIN_OBSERVATIONS,
        window_seconds: float = SOFT_WINDOW_SECONDS,
        min_margin: float = SOFT_MIN_MARGIN,
        enabled: bool = SOFT_CONFIRM_ENABLED,
    ) -> None:
        self.below_threshold = float(below_threshold)
        self.mean_below_threshold = float(mean_below_threshold)
        self.min_observations = max(2, int(min_observations))
        self.window_seconds = float(window_seconds)
        self.min_margin = float(min_margin)
        self.enabled = bool(enabled)
        self._obs: Dict[int, Deque[Tuple[float, str, float, float]]] = {}

    def add(self, tid: int, label: str, score: float, margin: float, now: float, threshold: float) -> bool:
        """Record one frame's best candidate. Returns True when it was close enough to count as evidence."""
        if not self.enabled or not label or label == "Unknown":
            return False
        if score < threshold - self.below_threshold:
            # Clearly not a match: a weak frame is neither support nor a contradiction.
            return False
        dq = self._obs.setdefault(int(tid), deque(maxlen=32))
        dq.append((float(now), str(label), float(score), float(margin)))
        self._prune(dq, now)
        return True

    def _prune(self, dq: Deque[Tuple[float, str, float, float]], now: float) -> None:
        while dq and (now - dq[0][0]) > self.window_seconds:
            dq.popleft()

    def confirmed(self, tid: int, now: float, threshold: float) -> Optional[Tuple[str, float]]:
        """(label, mean_score) when enough independent frames agree on one person, else None."""
        if not self.enabled:
            return None
        dq = self._obs.get(int(tid))
        if not dq:
            return None
        self._prune(dq, now)
        if len(dq) < self.min_observations:
            return None
        by_label: Dict[str, list] = {}
        for _, label, score, margin in dq:
            by_label.setdefault(label, []).append((score, margin))
        lead, rows = max(by_label.items(), key=lambda kv: len(kv[1]))
        if len(rows) < self.min_observations:
            return None
        # Any other candidate seen in the window means the track is ambiguous: do not guess.
        if len(dq) - len(rows) > 0:
            return None
        mean_score = sum(s for s, _ in rows) / len(rows)
        mean_margin = sum(m for _, m in rows) / len(rows)
        if mean_score < threshold - self.mean_below_threshold:
            return None
        if mean_margin < self.min_margin:
            return None
        return lead, float(mean_score)

    def supports(self, tid: int, label: str, now: float) -> bool:
        """True when the track's latest in-window candidate is this label (stops a lock being evicted)."""
        dq = self._obs.get(int(tid))
        if not dq:
            return False
        self._prune(dq, now)
        return bool(dq) and dq[-1][1] == label and (now - dq[-1][0]) <= 2.5

    def contradicts(self, tid: int, label: str, now: float) -> bool:
        """True when this track's latest in-window candidate is a different person than `label`."""
        dq = self._obs.get(int(tid))
        if not dq:
            return False
        self._prune(dq, now)
        return bool(dq) and dq[-1][1] != label and (now - dq[-1][0]) <= 2.5

    def drop(self, tid: int) -> None:
        self._obs.pop(int(tid), None)

    def clear_except(self, keep: set) -> None:
        for tid in [t for t in self._obs if t not in keep]:
            self._obs.pop(tid, None)
