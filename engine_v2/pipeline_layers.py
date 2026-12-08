"""
Shared multi-layer & person-first orchestration helper for live RTSP and archive ingestion.

Keeps RtspCameraWorker and BatchVideoIngestor consistent without duplicating logic:
  1. Wraps `PersonStage` so workers without visible faces still receive track-level PPE checks
     and static look-alike suppression.
  2. Matches person tracks against face detections so visible faces keep their identity attribution
     without emitting duplicate PPE violation alerts for the same person.
  3. Dispatches active non-PPE `VisionModelRegistry` detectors (`full_frame`, `person_crop`,
     `polygon_zone`) and evaluates `VisionRuleEngine` rules with cooldown debounce.
"""
from __future__ import annotations

import logging
import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

import numpy as np

from .person_stage import PersonObservation, PersonStage
from .ppe_detector import body_box_from_face, get_ppe_detector
from .ppe_policy import required_ppe
from .vision_registry import DetectedObject, get_vision_registry
from .vision_rules import RuleViolation, get_vision_rule_engine

logger = logging.getLogger(__name__)

_IST = timezone(timedelta(hours=5, minutes=30))


def _ist_now() -> datetime:
    return datetime.now(_IST).replace(tzinfo=None)


def _box_iou(a: Sequence[float], b: Sequence[float]) -> float:
    x1 = max(float(a[0]), float(b[0]))
    y1 = max(float(a[1]), float(b[1]))
    x2 = min(float(a[2]), float(b[2]))
    y2 = min(float(a[3]), float(b[3]))
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    if inter <= 0.0:
        return 0.0
    area_a = max(0.0, float(a[2]) - float(a[0])) * max(0.0, float(a[3]) - float(a[1]))
    area_b = max(0.0, float(b[2]) - float(b[0])) * max(0.0, float(b[3]) - float(b[1]))
    denom = area_a + area_b - inter
    return inter / denom if denom > 0.0 else 0.0


def face_matches_person_box(
    face_bbox: Sequence[float],
    person_box: Sequence[float],
    frame_shape: Optional[Tuple[int, ...]] = None,
) -> bool:
    """True when a detected face belongs inside a tracked person bounding box."""
    if len(face_bbox) < 4 or len(person_box) < 4:
        return False
    fx1, fy1, fx2, fy2 = [float(v) for v in face_bbox[:4]]
    px1, py1, px2, py2 = [float(v) for v in person_box[:4]]
    fcx = (fx1 + fx2) * 0.5
    fcy = (fy1 + fy2) * 0.5
    bh = max(1.0, py2 - py1)
    if (px1 <= fcx <= px2) and ((py1 - 0.12 * bh) <= fcy <= (py1 + 0.55 * bh)):
        return True
    shape = frame_shape if frame_shape is not None else (int(max(fy2, py2)) + 1, int(max(fx2, px2)) + 1)
    est_body = body_box_from_face(face_bbox, shape)
    return _box_iou(est_body, person_box) >= 0.25


def unmatched_faceless_observations(
    observations: Sequence[PersonObservation],
    face_bboxes: Sequence[Sequence[float]],
    frame_shape: Tuple[int, ...],
) -> List[PersonObservation]:
    """Non-suppressed tracked people who do not overlap any detected face on this frame."""
    out: List[PersonObservation] = []
    for obs in observations:
        if getattr(obs, "suppressed", False):
            continue
        if any(face_matches_person_box(fb, obs.box, frame_shape) for fb in face_bboxes):
            continue
        out.append(obs)
    return out


def build_person_crops(
    frame_shape: Tuple[int, ...],
    observations: Sequence[PersonObservation],
    face_bboxes: Sequence[Sequence[float]],
) -> List[Dict[str, Any]]:
    """Combine non-suppressed PersonStage boxes with unmatched face body estimates for person_crop layers."""
    crops: List[Dict[str, Any]] = []
    tracked_boxes: List[Tuple[float, float, float, float]] = []
    for obs in observations:
        if getattr(obs, "suppressed", False):
            continue
        box = [int(round(v)) for v in obs.box]
        tracked_boxes.append(obs.box)
        crops.append({
            "person_id": f"trk_{obs.track_id}",
            "bbox": box,
            "keypoints": getattr(obs, "keypoints", None),
        })

    for idx, fb in enumerate(face_bboxes):
        if any(face_matches_person_box(fb, pb, frame_shape) for pb in tracked_boxes):
            continue
        bx1, by1, bx2, by2 = body_box_from_face(fb, frame_shape)
        crops.append({"person_id": f"face_{idx}", "bbox": [int(bx1), int(by1), int(bx2), int(by2)]})
    return crops


def make_person_stage(
    camera_id: str,
    zone_index: Any = None,
    camera_zone: Optional[str] = None,
    source: str = "live",
    pose_runner: Any = None,
    ppe_detector: Any = None,
) -> Optional[PersonStage]:
    """Construct a PersonStage wired to the camera/ROI zone PPE policy, or None if pose model missing."""
    runner = pose_runner
    if runner is None:
        try:
            from .pose_onnx import get_pose_runner
            runner = get_pose_runner()
        except Exception:
            runner = None
    if runner is None:
        return None

    detector = ppe_detector if ppe_detector is not None else get_ppe_detector()

    def _required_for_track(trk: Any, frame_shape: Any) -> Optional[List[str]]:
        zones = zone_index.zones_for_person(camera_id, trk.box, frame_shape) if zone_index is not None else []
        req = required_ppe(camera_id, [camera_zone, *zones], source=source)
        return list(req.required) if req is not None else None

    return PersonStage(
        camera_id=camera_id,
        pose_runner=runner,
        ppe_detector=detector,
        required_fn=_required_for_track,
    )


def collect_faceless_ppe_alerts(
    camera_id: str,
    camera_zone: Optional[str],
    frame_shape: Tuple[int, ...],
    observations: Sequence[PersonObservation],
    face_bboxes: Sequence[Sequence[float]],
    zone_index: Any = None,
    source: str = "live",
    cooldown_state: Optional[Dict[str, float]] = None,
    batch_id: Optional[str] = None,
    event_dt: Optional[datetime] = None,
    now: Optional[float] = None,
    cooldown_sec: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Produce debounced alert specs for non-suppressed faceless workers with PPE violations."""
    t = float(now if now is not None else time.time())
    cd = float(cooldown_sec if cooldown_sec is not None else os.environ.get("PPE_FACELESS_ALERT_COOLDOWN", "30.0"))
    state = cooldown_state if cooldown_state is not None else {}
    ts = event_dt if event_dt is not None else _ist_now()
    prefix = "Archive" if source == "archive" else "Live"
    alerts: List[Dict[str, Any]] = []

    for obs in unmatched_faceless_observations(observations, face_bboxes, frame_shape):
        verdict = getattr(obs, "verdict", None)
        if verdict is None or verdict.compliant is not False or not verdict.missing:
            continue

        zones = zone_index.zones_for_person(camera_id, obs.box, frame_shape) if zone_index is not None else []
        req = required_ppe(camera_id, [camera_zone, *zones], source=source)
        if req is None:
            continue
        missing = [m for m in verdict.missing if m in req.required]
        if not missing:
            continue

        key = f"{camera_id}:trk:{obs.track_id}:ppe"
        last_t = state.get(key, -1e18)
        if (t - last_t) < cd:
            continue
        state[key] = t

        alerts.append({
            "camera_id": camera_id,
            "batch_id": batch_id,
            "person_id": f"trk_{obs.track_id}",
            "severity": req.severity or "high",
            "reason": f"{prefix} Worker PPE violation (body track #{obs.track_id}): missing {', '.join(missing)}",
            "timestamp": ts,
        })
    return alerts


def _zone_polygons_for_camera(zone_index: Any, camera_id: str) -> List[Tuple[str, List[Tuple[float, float]]]]:
    if zone_index is None:
        return []
    out: List[Tuple[str, List[Tuple[float, float]]]] = []
    try:
        for z in zone_index.zones(camera_id):
            pts = [(float(p[0][0]), float(p[0][1])) for p in z.contour]
            if len(pts) >= 3:
                out.append((z.zone_id, pts))
    except Exception:
        pass
    return out


def evaluate_registry_layers(
    camera_id: str,
    frame: np.ndarray,
    camera_zone: Optional[str] = None,
    source: str = "live",
    person_crops: Sequence[Dict[str, Any]] = (),
    zone_index: Any = None,
    batch_id: Optional[str] = None,
    event_dt: Optional[datetime] = None,
    now: Optional[float] = None,
    registry: Any = None,
    rule_engine: Any = None,
) -> Tuple[List[DetectedObject], List[Dict[str, Any]]]:
    """
    Execute all active non-PPE `VisionModelRegistry` detectors for this camera/source
    and evaluate `VisionRuleEngine` rules with cooldown debounce.

    Returns ``(detected_objects, alert_specs)``.
    """
    reg = registry if registry is not None else get_vision_registry()
    eng = rule_engine if rule_engine is not None else get_vision_rule_engine()

    has_active = any(d.id != "ppe_safety" and d.enabled_for(source) for d in reg.detectors.values())
    if not has_active:
        return [], []

    poly_zones = _zone_polygons_for_camera(zone_index, camera_id)
    detections = reg.run_inference(
        frame,
        person_crops=list(person_crops),
        source=source,
        polygon_zones=poly_zones,
        exclude_detectors=("ppe_safety",),
    )
    if not detections:
        return [], []

    eval_now = float(now if now is not None else time.time())
    ts = event_dt if event_dt is not None else _ist_now()
    prefix = "Archive" if source == "archive" else "Live"
    seen_rules: Set[Tuple[str, Optional[str], Optional[str]]] = set()
    alert_specs: List[Dict[str, Any]] = []

    def _collect(zone_id: Optional[str], subset: List[DetectedObject], person_id: Optional[str]) -> None:
        res: List[RuleViolation] = eng.evaluate(
            camera_id=camera_id,
            zone_id=zone_id,
            detected_objects=subset,
            person_id=person_id,
            now=eval_now,
            exclude_target_detectors=("ppe_safety",),
            source=source,
        )
        for v in res:
            sig = (v.rule_id, v.zone_id, v.person_id)
            if sig not in seen_rules:
                seen_rules.add(sig)
                zone_note = f" [{v.zone_id}]" if v.zone_id else ""
                alert_specs.append({
                    "camera_id": camera_id,
                    "batch_id": batch_id,
                    "person_id": v.person_id,
                    "rule_id": v.rule_id,
                    "violating_labels": list(v.violating_labels),
                    "severity": v.severity or "high",
                    "reason": f"{prefix}{zone_note} {v.reason}",
                    "timestamp": ts,
                })

    by_person: Dict[str, List[DetectedObject]] = {}
    frame_wide: List[DetectedObject] = []
    for det in detections:
        if det.parent_person_id:
            by_person.setdefault(det.parent_person_id, []).append(det)
        else:
            frame_wide.append(det)

    for pid, p_dets in by_person.items():
        p_zones: List[Optional[str]] = [camera_zone]
        if zone_index is not None:
            for d in p_dets:
                if len(d.bbox) == 4:
                    p_zones.extend(zone_index.zones_for_person(camera_id, d.bbox, frame.shape))
        seen_z: Set[Optional[str]] = set()
        for z in p_zones:
            if z in seen_z:
                continue
            seen_z.add(z)
            _collect(z, p_dets, pid)

    if frame_wide:
        zone_buckets: Dict[Optional[str], List[DetectedObject]] = {}
        for d in frame_wide:
            explicit_zone = d.metadata.get("zone_id") if isinstance(d.metadata, dict) else None
            zones_for_obj: List[Optional[str]] = []
            if explicit_zone:
                zones_for_obj.append(str(explicit_zone))
            elif zone_index is not None and len(d.bbox) == 4:
                zones_for_obj.extend(zone_index.zones_for_person(camera_id, d.bbox, frame.shape))
            if camera_zone and camera_zone not in zones_for_obj:
                zones_for_obj.append(camera_zone)
            if not zones_for_obj:
                zones_for_obj.append(None)
            for z in zones_for_obj:
                zone_buckets.setdefault(z, []).append(d)
        for z, z_dets in zone_buckets.items():
            _collect(z, z_dets, None)

    return detections, alert_specs


def build_alert_record(models_module: Any, spec: Dict[str, Any], source_enum: Any) -> Any:
    """Create a SQLAlchemy `Alert` instance using only valid ORM columns."""
    ts = spec.get("timestamp") or _ist_now()
    return models_module.Alert(
        id=spec.get("id") or str(uuid.uuid4()),
        detection_id=spec.get("detection_id"),
        profile_id=spec.get("profile_id"),
        camera_id=spec["camera_id"],
        timestamp=ts,
        created_at=ts,
        severity=spec.get("severity", "high"),
        reason=spec["reason"],
        acknowledged=bool(spec.get("acknowledged", False)),
        source=source_enum,
        batch_id=spec.get("batch_id"),
    )
