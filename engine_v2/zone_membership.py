"""
Which ROI zones (camera_asset_zones, normalised [0,1] polygons) a person is in.

A person is in a zone when their foot point (bottom-centre of the body box) lies inside the polygon, or when at
least `min_overlap` of the body box overlaps it - equipment zones are often drawn around the machine, so an
operator standing at it overlaps the polygon without standing inside it.

Polygons are loaded from the database per camera and cached for a short time, so the per-face cost is a few
point-in-polygon tests on small rasters.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_GRID = 160  # raster resolution for overlap estimates
CACHE_TTL_SECONDS = 30.0

Polygon = Sequence[Tuple[float, float]]


def _rasterise(poly: Polygon) -> np.ndarray:
    mask = np.zeros((_GRID, _GRID), np.uint8)
    pts = np.array([[int(round(x * (_GRID - 1))), int(round(y * (_GRID - 1)))] for x, y in poly], np.int32)
    if len(pts) >= 3:
        cv2.fillPoly(mask, [pts], 1)
    return mask


class _Zone:
    __slots__ = ("zone_id", "contour", "mask")

    def __init__(self, zone_id: str, poly: Polygon):
        self.zone_id = zone_id
        self.contour = np.array(poly, np.float32).reshape(-1, 1, 2)
        self.mask = _rasterise(poly)


def zones_for_box(
    box_norm: Tuple[float, float, float, float],
    zones: Sequence["_Zone"],
    min_overlap: float = 0.15,
) -> List[str]:
    """Zone ids containing a person box given in normalised (x1, y1, x2, y2)."""
    x1, y1, x2, y2 = [min(1.0, max(0.0, float(v))) for v in box_norm]
    if x2 <= x1 or y2 <= y1:
        return []
    foot = (float((x1 + x2) / 2), float(y2))
    gx1, gy1 = int(x1 * (_GRID - 1)), int(y1 * (_GRID - 1))
    gx2, gy2 = max(gx1 + 1, int(np.ceil(x2 * (_GRID - 1)))), max(gy1 + 1, int(np.ceil(y2 * (_GRID - 1))))
    hits = []
    for z in zones:
        if len(z.contour) >= 3 and cv2.pointPolygonTest(z.contour, foot, False) >= 0:
            hits.append(z.zone_id)
            continue
        window = z.mask[gy1:gy2, gx1:gx2]
        if window.size and float(window.mean()) >= min_overlap:
            hits.append(z.zone_id)
    return hits


class ZoneIndex:
    """Per-camera cache of active ROI zones, loaded through `loader(camera_id) -> [(zone_id, polygon), ...]`."""

    def __init__(self, loader: Callable[[str], List[Tuple[str, Polygon]]], ttl: float = CACHE_TTL_SECONDS):
        self._loader = loader
        self._ttl = ttl
        self._cache: Dict[str, Tuple[float, List[_Zone]]] = {}
        self._lock = threading.Lock()

    def zones(self, camera_id: str) -> List[_Zone]:
        now = time.time()
        with self._lock:
            hit = self._cache.get(camera_id)
            if hit and now - hit[0] < self._ttl:
                return hit[1]
        try:
            loaded = [_Zone(zid, poly) for zid, poly in self._loader(camera_id) if poly and len(poly) >= 3]
        except Exception as exc:
            logger.debug("Zone load failed for %s: %s", camera_id, exc)
            loaded = hit[1] if hit else []
        with self._lock:
            self._cache[camera_id] = (now, loaded)
        return loaded

    def zones_for_person(self, camera_id: str, body_box_px, frame_shape) -> List[str]:
        zones = self.zones(camera_id)
        if not zones:
            return []
        h, w = frame_shape[:2]
        x1, y1, x2, y2 = body_box_px
        return zones_for_box((x1 / w, y1 / h, x2 / w, y2 / h), zones)

    def invalidate(self, camera_id: Optional[str] = None) -> None:
        with self._lock:
            if camera_id is None:
                self._cache.clear()
            else:
                self._cache.pop(camera_id, None)


def db_zone_loader(session_factory: Callable[[], Any], zone_model: Any) -> Callable[[str], List[Tuple[str, Polygon]]]:
    """Loader reading active rows of camera_asset_zones (zone_model = models.CameraAssetZone)."""

    def _load(camera_id: str) -> List[Tuple[str, Polygon]]:
        db = session_factory()
        try:
            rows = db.query(zone_model).filter(zone_model.camera_id == camera_id, zone_model.is_active == True).all()  # noqa: E712
            out = []
            for r in rows:
                try:
                    poly = json.loads(r.normalized_polygon) if isinstance(r.normalized_polygon, str) else r.normalized_polygon
                    out.append((r.zone_id, [(float(p[0]), float(p[1])) for p in poly]))
                except (ValueError, TypeError, IndexError):
                    continue
            return out
        finally:
            db.close()

    return _load
