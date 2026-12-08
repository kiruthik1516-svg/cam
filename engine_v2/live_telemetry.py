"""
Live Spatial Telemetry Coordinator for RTSP Camera Streams.

Bridges `PersonStage` tracks (bounding boxes + 17 COCO keypoints + fused face IDs)
into:
  1. `AttendanceTripwireEngine` for active `ATTENDANCE_GATE` zones (CLOCK_IN / CLOCK_OUT)
  2. `evaluate_asset_interaction_dynamic` for active `EQUIPMENT` zones (Live HOI / Actuator reach)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .attendance_engine import AttendanceTripwireEngine
from .geometry_dynamic import evaluate_asset_interaction_dynamic
from .schema import ZonePolicyConfig

logger = logging.getLogger(__name__)
LIVE_ROI_EVIDENCE_DIR = Path(__file__).resolve().parent.parent / "incident_evidence_v2" / "live_roi"


def tripwire_from_zone(
    polygon_uv: Sequence[Tuple[float, float]],
    policy_params: Optional[Dict[str, Any]] = None,
) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    """Derive a tripwire segment ((x1, y1), (x2, y2)) from policy_params or a polygon's midline."""
    if isinstance(policy_params, dict):
        tw = policy_params.get("tripwire")
        if isinstance(tw, (list, tuple)) and len(tw) >= 2:
            p1, p2 = tw[0], tw[1]
            if len(p1) >= 2 and len(p2) >= 2:
                return ((float(p1[0]), float(p1[1])), (float(p2[0]), float(p2[1])))

    pts = [(float(p[0]), float(p[1])) for p in polygon_uv]
    if len(pts) == 2:
        return pts[0], pts[1]
    if not pts:
        return (0.2, 0.5), (0.8, 0.5)

    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    if (max_y - min_y) > 1.6 * max(1e-4, (max_x - min_x)):
        mid_x = (min_x + max_x) * 0.5
        return (mid_x, min_y), (mid_x, max_y)
    mid_y = (min_y + max_y) * 0.5
    return (min_x, mid_y), (max_x, mid_y)


def _norm_box(box: Sequence[float], w: float, h: float) -> Tuple[float, float, float, float]:
    return (
        max(0.0, min(1.0, float(box[0]) / w)),
        max(0.0, min(1.0, float(box[1]) / h)),
        max(0.0, min(1.0, float(box[2]) / w)),
        max(0.0, min(1.0, float(box[3]) / h)),
    )


def _norm_keypoints(kpts: Any, w: float, h: float) -> Optional[np.ndarray]:
    if kpts is None:
        return None
    arr = np.asarray(kpts, dtype=np.float32)
    if arr.shape != (17, 3) or float(arr[:, 2].max()) <= 0.0:
        return None
    norm = arr.copy()
    norm[:, 0] = np.clip(norm[:, 0] / w, 0.0, 1.0)
    norm[:, 1] = np.clip(norm[:, 1] / h, 0.0, 1.0)
    return norm


def _zone_policy_from_row(row: Any, poly: List[Tuple[float, float]], params: Dict[str, Any]) -> ZonePolicyConfig:
    reach_mode = getattr(row, "reach_mode", "ANATOMICAL_TORSO") or "ANATOMICAL_TORSO"
    if reach_mode not in ("LEGACY_STATIC_NORM", "ANATOMICAL_TORSO"):
        reach_mode = "ANATOMICAL_TORSO"
    severity = str(getattr(row, "severity", "CRITICAL") or "CRITICAL").upper()
    if severity not in ("CRITICAL", "HIGH", "ELEVATED", "INFORMATIONAL"):
        severity = "CRITICAL"
    return ZonePolicyConfig(
        zone_id=row.zone_id,
        name=row.name,
        severity=severity,
        normalized_polygon=poly,
        reach_mode=reach_mode,
        reach_factor=max(0.01, min(0.30, float(getattr(row, "reach_factor", 0.05) or 0.05))),
        min_reach_norm=max(0.001, min(0.05, float(getattr(row, "min_reach_norm", 0.008) or 0.008))),
        min_bottom_y_norm=params.get("min_bottom_y_norm"),
        stance_cx_bounds_norm=tuple(params["stance_cx_bounds_norm"]) if params.get("stance_cx_bounds_norm") else None,
        stance_deck_max_x1_norm=params.get("stance_deck_max_x1_norm"),
        stance_deck_max_cx_norm=params.get("stance_deck_max_cx_norm"),
        elevation_gate=tuple(params["elevation_gate"]) if params.get("elevation_gate") else None,
        wrist_window_norm=tuple(params["wrist_window_norm"]) if params.get("wrist_window_norm") else None,
    )


class LiveSpatialTelemetryCoordinator:
    """Thread-safe coordinator evaluating live Attendance Tripwires and Equipment Actuator Reach."""

    def __init__(
        self,
        ttl_seconds: float = 30.0,
        actuator_cooldown_sec: float = 15.0,
        min_contact_frames: Optional[int] = None,
        actuator_confirm_window_sec: float = 2.5,
    ):
        self._ttl = ttl_seconds
        self._actuator_cooldown_sec = float(os.environ.get("LIVE_ACTUATOR_COOLDOWN_SEC", str(actuator_cooldown_sec)))
        env_min_frames = os.environ.get("LIVE_ACTUATOR_MIN_FRAMES", "2").strip()
        self._min_contact_frames = max(1, int(min_contact_frames if min_contact_frames is not None else (env_min_frames or "2")))
        self._confirm_window_sec = max(0.5, float(actuator_confirm_window_sec))
        self._lock = threading.Lock()
        self._last_sync: Dict[str, float] = {}
        self._zone_sigs: Dict[str, Dict[str, Tuple[Any, ...]]] = {}
        self._attendance_gates: Dict[str, Dict[str, AttendanceTripwireEngine]] = {}
        self._equipment_zones: Dict[str, Dict[str, Tuple[ZonePolicyConfig, int]]] = {}
        self._overlay_zones: Dict[str, List[Dict[str, Any]]] = {}
        self._recent_triggers: Dict[Tuple[str, str], float] = {}
        self._actuator_cooldowns: Dict[Tuple[str, str, int], float] = {}
        self._pending_contacts: Dict[Tuple[str, str, int], Tuple[int, float]] = {}
        self._track_best_identity: Dict[Tuple[str, int], Tuple[str, float, float]] = {}
        self._pending_upgrades: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}

    def invalidate(self, camera_id: Optional[str] = None) -> None:
        with self._lock:
            if camera_id is None:
                self._last_sync.clear()
                self._zone_sigs.clear()
                self._attendance_gates.clear()
                self._equipment_zones.clear()
                self._overlay_zones.clear()
            else:
                self._last_sync.pop(camera_id, None)

    def mark_trigger(self, camera_id: str, zone_id: str, now: Optional[float] = None) -> None:
        with self._lock:
            self._recent_triggers[(camera_id, zone_id)] = float(now if now is not None else time.time())

    def overlay_zones(self, camera_id: str, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Return active ROI polygons for live HUD rendering, flagging recently triggered zones."""
        t = float(now if now is not None else time.time())
        with self._lock:
            zones = list(self._overlay_zones.get(camera_id, []))
            return [
                {
                    "zone_id": z["zone_id"],
                    "name": z["name"],
                    "zone_type": z["zone_type"],
                    "polygon_uv": z["polygon_uv"],
                    "triggered": (t - self._recent_triggers.get((camera_id, z["zone_id"]), -1e18)) <= 3.0,
                }
                for z in zones
            ]

    def sync_from_db(self, session_factory: Callable[[], Any], zone_model: Any, camera_id: str) -> None:
        now = time.time()
        with self._lock:
            if (now - self._last_sync.get(camera_id, 0.0)) < self._ttl:
                return

        db = session_factory()
        try:
            rows = db.query(zone_model).filter(
                zone_model.camera_id == camera_id,
                zone_model.is_active == True,  # noqa: E712
            ).all()
        except Exception as exc:
            logger.debug("LiveSpatialTelemetryCoordinator DB sync failed for %s: %s", camera_id, exc)
            return
        finally:
            db.close()

        new_att_sigs: Dict[str, Tuple[Any, ...]] = {}
        new_gates: Dict[str, AttendanceTripwireEngine] = {}
        new_equip: Dict[str, Tuple[ZonePolicyConfig, int]] = {}
        new_overlays: List[Dict[str, Any]] = []

        with self._lock:
            existing_sigs = self._zone_sigs.get(camera_id, {})
            existing_gates = self._attendance_gates.get(camera_id, {})

            for r in rows:
                try:
                    poly_raw = json.loads(r.normalized_polygon) if isinstance(r.normalized_polygon, str) else r.normalized_polygon
                    poly = [(float(p[0]), float(p[1])) for p in (poly_raw or [])]
                    if len(poly) < 2:
                        continue
                    new_overlays.append({
                        "zone_id": r.zone_id,
                        "name": r.name or r.zone_id,
                        "zone_type": r.zone_type,
                        "polygon_uv": poly,
                    })
                    params = json.loads(r.policy_params) if isinstance(r.policy_params, str) and r.policy_params else (r.policy_params or {})
                    if not isinstance(params, dict):
                        params = {}
                    cfg_ver = int(getattr(r, "config_version", 1) or 1)

                    if r.zone_type == "ATTENDANCE_GATE":
                        tw = tripwire_from_zone(poly, params)
                        sig = (cfg_ver, tw, int(params.get("entry_normal_sign", 1)))
                        new_att_sigs[r.zone_id] = sig
                        if r.zone_id in existing_gates and existing_sigs.get(r.zone_id) == sig:
                            new_gates[r.zone_id] = existing_gates[r.zone_id]
                        else:
                            new_gates[r.zone_id] = AttendanceTripwireEngine(
                                gate_name=r.name or r.zone_id,
                                tripwire_coords=tw,
                                hysteresis_delta=float(params.get("hysteresis_delta", 0.03)),
                                cooldown_sec=float(params.get("cooldown_sec", 60.0)),
                                entry_normal_sign=int(params.get("entry_normal_sign", 1)),
                                allow_exit_inheritance=bool(params.get("allow_exit_inheritance", True)),
                            )
                    elif r.zone_type == "EQUIPMENT" and len(poly) >= 3:
                        new_equip[r.zone_id] = (_zone_policy_from_row(r, poly, params), cfg_ver)
                except Exception as exc:
                    logger.debug("Skipping invalid zone row %s on %s: %s", getattr(r, "zone_id", "?"), camera_id, exc)

            self._zone_sigs[camera_id] = new_att_sigs
            self._attendance_gates[camera_id] = new_gates
            self._equipment_zones[camera_id] = new_equip
            self._overlay_zones[camera_id] = new_overlays
            self._last_sync[camera_id] = now

    def process_frame(
        self,
        camera_id: str,
        observations: Sequence[Any],
        track_identities: Dict[int, Dict[str, Any]],
        frame_shape: Tuple[int, ...],
        now: Optional[float] = None,
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """Evaluate AttendanceTripwire + Actuator Reach for a single camera frame.

        Returns ``(events, hud_items)``.
        """
        t = float(now if now is not None else time.time())
        h, w = float(max(1, frame_shape[0])), float(max(1, frame_shape[1]))
        aspect = w / h

        with self._lock:
            gates = list(self._attendance_gates.get(camera_id, {}).items())
            equip = list(self._equipment_zones.get(camera_id, {}).items())

        if not gates and not equip:
            return [], []

        events: List[Dict[str, Any]] = []
        hud_items: List[Dict[str, Any]] = []
        active_tids: List[str] = []

        for obs in observations:
            if getattr(obs, "suppressed", False):
                continue
            tid = int(obs.track_id)
            tid_str = str(tid)
            active_tids.append(tid_str)
            box_norm = _norm_box(obs.box, w, h)
            kpts_norm = _norm_keypoints(getattr(obs, "keypoints", None), w, h)

            id_info = track_identities.get(tid)
            now_rec_name = id_info["name"] if (id_info and id_info.get("is_recognized")) else None
            now_rec_score = float(id_info["score"]) if (now_rec_name and id_info.get("score") is not None) else None

            # Remember highest-confidence identity over this track's lifetime & upgrade any recent unverified actuator logs
            with self._lock:
                if now_rec_name and now_rec_score is not None:
                    prev_best = self._track_best_identity.get((camera_id, tid))
                    if prev_best is None or now_rec_score >= prev_best[1] or (t - prev_best[2]) > 30.0:
                        self._track_best_identity[(camera_id, tid)] = (now_rec_name, now_rec_score, t)
                    pending_up = [
                        u for u in self._pending_upgrades.pop((camera_id, tid_str), [])
                        if (t - float(u["ts"])) <= 10.0
                    ]
                    for u in pending_up:
                        events.append({
                            "kind": "attribution_upgrade",
                            "session_id": u["session_id"],
                            "alert_id": u.get("alert_id"),
                            "operator_name": now_rec_name,
                            "biometric_confidence": now_rec_score,
                            "zone_name": u["zone_name"],
                            "interaction_type": u["interaction_type"],
                            "active_hand": u.get("active_hand"),
                        })
                    match_name, match_score = now_rec_name, now_rec_score
                else:
                    cached_best = self._track_best_identity.get((camera_id, tid))
                    if cached_best and (t - cached_best[2]) <= 30.0:
                        match_name, match_score = cached_best[0], cached_best[1]
                    else:
                        match_name, match_score = None, None

            for zone_id, gate_eng in gates:
                att_ev = gate_eng.process_person_track(
                    track_id=tid_str,
                    bbox_norm=box_norm,
                    keypoints_norm=kpts_norm.tolist() if kpts_norm is not None else None,
                    facial_match_id=now_rec_name,
                    facial_similarity=now_rec_score,
                    current_time=t,
                )
                if att_ev is not None:
                    self.mark_trigger(camera_id, zone_id, t)
                    att_ev["kind"] = "attendance"
                    att_ev["zone_id"] = zone_id
                    events.append(att_ev)
                    hud_items.append({
                        "bbox": [int(round(v)) for v in obs.box[:4]],
                        "label": f"{att_ev['action']}: {att_ev['subject_id']}",
                        "conf": float(match_score or obs.conf),
                    })

            if equip and kpts_norm is not None:
                for zone_id, (policy, cfg_ver) in equip:
                    res = evaluate_asset_interaction_dynamic(
                        person_box_norm=box_norm,
                        keypoints_norm=kpts_norm,
                        zone_policy=policy,
                        aspect_ratio=aspect,
                    )
                    pend_key = (camera_id, zone_id, tid)
                    if not res.get("interacted"):
                        with self._lock:
                            prev_p = self._pending_contacts.get(pend_key)
                            if prev_p and (t - prev_p[1]) > self._confirm_window_sec:
                                self._pending_contacts.pop(pend_key, None)
                        continue

                    with self._lock:
                        prev_cnt, prev_t = self._pending_contacts.get(pend_key, (0, -1e18))
                        cnt = (prev_cnt + 1) if (t - prev_t) <= self._confirm_window_sec else 1
                        self._pending_contacts[pend_key] = (cnt, t)
                        if cnt < self._min_contact_frames:
                            continue

                    self.mark_trigger(camera_id, zone_id, t)
                    hud_items.append({
                        "bbox": [int(round(v)) for v in obs.box[:4]],
                        "label": f"ACT: {zone_id} ({res.get('active_wrist') or 'HAND'})",
                        "conf": float(obs.conf),
                    })
                    cd_key = (camera_id, zone_id, tid)
                    with self._lock:
                        last_t = self._actuator_cooldowns.get(cd_key, -1e18)
                        if (t - last_t) < self._actuator_cooldown_sec:
                            continue
                        self._actuator_cooldowns[cd_key] = t

                    session_id = f"HOI-LIVE-{zone_id}-{uuid.uuid4().hex[:8]}"
                    alert_id = str(uuid.uuid4())
                    attr_tier = (
                        "DIRECT_MATCH"
                        if now_rec_name
                        else ("TRACK_INHERITED" if match_name else "UNVERIFIED")
                    )
                    if not match_name:
                        with self._lock:
                            self._pending_upgrades.setdefault((camera_id, tid_str), []).append({
                                "session_id": session_id,
                                "alert_id": alert_id,
                                "zone_name": policy.name,
                                "interaction_type": res["interaction_type"],
                                "active_hand": res.get("active_wrist"),
                                "ts": t,
                            })

                    events.append({
                        "kind": "actuator",
                        "session_id": session_id,
                        "alert_id": alert_id,
                        "zone_id": zone_id,
                        "zone_name": policy.name,
                        "severity": policy.severity,
                        "config_version": cfg_ver,
                        "track_id": tid_str,
                        "operator_name": match_name,
                        "biometric_confidence": match_score,
                        "attribution_tier": attr_tier,
                        "interaction_type": res["interaction_type"],
                        "active_hand": res.get("active_wrist"),
                        "min_wrist_distance_px": round(float(res.get("min_wrist_dist_norm", 0.0)) * w, 2),
                        "normalization_branch": res.get("normalization_branch", "TORSO_MIDPOINT"),
                        "scale_norm": float(res.get("scale_norm", 0.0)),
                        "reach_threshold_used": float(res.get("reach_threshold_used", 0.0)),
                        "person_box_norm": list(box_norm),
                        "polygon_uv": list(policy.normalized_polygon),
                    })

        for _, gate_eng in gates:
            gate_eng.cleanup_old_tracks(active_tids)

        return events, hud_items


_LIVE_TELEMETRY_COORDINATOR: Optional[LiveSpatialTelemetryCoordinator] = None
_LIVE_TELEMETRY_LOCK = threading.Lock()


def get_live_telemetry_coordinator() -> LiveSpatialTelemetryCoordinator:
    global _LIVE_TELEMETRY_COORDINATOR
    with _LIVE_TELEMETRY_LOCK:
        if _LIVE_TELEMETRY_COORDINATOR is None:
            _LIVE_TELEMETRY_COORDINATOR = LiveSpatialTelemetryCoordinator()
        return _LIVE_TELEMETRY_COORDINATOR


def save_annotated_snapshot(
    frame: np.ndarray,
    prefix: str,
    zone_id: str,
    *,
    poly_uv: Sequence[Tuple[float, float]] = (),
    bbox_norm: Sequence[float] = (),
    bbox_px: Sequence[float] = (),
    label: str = "",
) -> Optional[Tuple[str, str, int, str]]:
    """Save an annotated JPEG snapshot under incident_evidence_v2/live_roi; return (path, fname, size, sha256)."""
    try:
        LIVE_ROI_EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
        canvas = frame.copy()
        fh, fw = canvas.shape[:2]
        if poly_uv and len(poly_uv) >= 3:
            pts = np.array([[int(round(p[0] * fw)), int(round(p[1] * fh))] for p in poly_uv], np.int32)
            cv2.polylines(canvas, [pts], True, (0, 0, 255), 2, cv2.LINE_AA)
        if bbox_px and len(bbox_px) == 4:
            x1, y1, x2, y2 = [int(round(v)) for v in bbox_px]
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (0, 200, 255), 2)
        elif bbox_norm and len(bbox_norm) == 4:
            x1, y1, x2, y2 = [int(round(bbox_norm[i] * (fw if i % 2 == 0 else fh))) for i in range(4)]
            cv2.rectangle(canvas, (x1, y1), (x2, y2), (0, 200, 255), 2)
        if label:
            cv2.putText(canvas, label[:72], (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 0, 255), 2, cv2.LINE_AA)
        safe_zone = "".join(c if c.isalnum() or c in "-_" else "_" for c in (zone_id or "CAM"))[:24]
        fname = f"{prefix}_{safe_zone}.jpg"
        out_path = LIVE_ROI_EVIDENCE_DIR / fname
        ok, buf = cv2.imencode(".jpg", canvas, [cv2.IMWRITE_JPEG_QUALITY, 88])
        if not ok:
            return None
        raw = buf.tobytes()
        out_path.write_bytes(raw)
        return str(out_path), fname, len(raw), hashlib.sha256(raw).hexdigest()
    except Exception:
        return None


def record_evidence_row(
    db: Any,
    models_module: Any,
    *,
    session_id: str,
    frame: Optional[np.ndarray],
    prefix: str,
    zone_id: str,
    now_dt: Any,
    evidence_type: str = "CLEAN_SNAPSHOT",
    poly_uv: Sequence[Tuple[float, float]] = (),
    bbox_norm: Sequence[float] = (),
    bbox_px: Sequence[float] = (),
    label: str = "",
) -> Optional[str]:
    """Save an annotated snapshot and add an EventEvidence row; returns evidence ID or None."""
    if frame is None or not hasattr(models_module, "EventEvidence"):
        return None
    snap = save_annotated_snapshot(
        frame, prefix, zone_id, poly_uv=poly_uv, bbox_norm=bbox_norm, bbox_px=bbox_px, label=label
    )
    if snap is None:
        return None
    fpath, fname, fsize, sha = snap
    evid_id = f"EVID-{uuid.uuid4().hex[:8]}"
    db.add(models_module.EventEvidence(
        id=evid_id,
        session_id=session_id,
        evidence_type=evidence_type,
        file_path=fpath,
        file_name=fname,
        file_size_bytes=fsize,
        sha256_hash=sha,
        view_type="OVERVIEW",
        created_at=now_dt,
    ))
    return evid_id


def persist_live_telemetry_events(
    db: Any,
    models_module: Any,
    camera_id: str,
    events: Sequence[Dict[str, Any]],
    *,
    now_fn: Callable[[], Any],
    attendance_persister: Optional[Callable[..., Dict[str, Any]]] = None,
    frame: Optional[np.ndarray] = None,
) -> List[Dict[str, Any]]:
    """Persist live attendance clock events, actuator reach interactions, and retroactive upgrades."""
    if not events:
        return []
    now_dt = now_fn()
    ws_events: List[Dict[str, Any]] = []
    att_fn = attendance_persister
    if att_fn is None:
        try:
            from routers.sentinel_attendance import persist_attendance_clock_event
        except ImportError:
            from backend.routers.sentinel_attendance import persist_attendance_clock_event
        att_fn = persist_attendance_clock_event

    try:
        from routers.sentinel_attendance import _resolve_profile_id
    except ImportError:
        from backend.routers.sentinel_attendance import _resolve_profile_id

    for ev in events:
        kind = ev.get("kind")
        if kind == "attribution_upgrade":
            db.flush()
            matched_id = _resolve_profile_id(db, ev.get("operator_name"))
            sess = db.query(models_module.TelemetrySession).filter_by(id=ev["session_id"]).first()
            if sess is not None:
                sess.matched_operator_id = matched_id
                sess.biometric_confidence = ev.get("biometric_confidence")
                sess.attribution_tier = "TRACK_INHERITED"
            if ev.get("alert_id"):
                al = db.query(models_module.Alert).filter_by(id=ev["alert_id"]).first()
                if al is not None:
                    al.profile_id = matched_id
                    who = ev.get("operator_name") or "Identified"
                    al.reason = f"Live Actuator Contact [{ev.get('zone_name')}]: {who} ({ev.get('interaction_type')}, hand={ev.get('active_hand') or 'N/A'})"
                    ws_events.append({
                        "type": "ROI_ATTRIBUTION_UPGRADE",
                        "camera_id": camera_id,
                        "session_id": ev["session_id"],
                        "operator": who,
                    })
            continue

        if kind == "attendance":
            att_res = att_fn(
                db,
                camera_id=camera_id,
                action=ev["action"],
                subject_id=ev["subject_id"],
                gate_name=ev.get("gate_name") or ev.get("zone_id") or "Gate",
                attribution_tier=ev.get("attribution_tier", "UNVERIFIED"),
                biometric_confidence=ev.get("biometric_confidence"),
                timestamp=now_dt,
            )
            if isinstance(att_res, dict) and att_res.get("ws_payload"):
                ws_events.append(att_res["ws_payload"])
            continue

        if kind == "actuator":
            zone_id = str(ev["zone_id"])
            zone_name = str(ev.get("zone_name") or zone_id)
            severity = str(ev.get("severity") or "CRITICAL")
            matched_id = _resolve_profile_id(db, ev.get("operator_name"))
            session_id = str(ev.get("session_id") or f"HOI-LIVE-{zone_id}-{uuid.uuid4().hex[:8]}")

            db.add(models_module.TelemetrySession(
                id=session_id,
                camera_id=camera_id,
                session_type="EQUIPMENT_OPERATION",
                day=1,
                start_time=now_dt,
                end_time=now_dt,
                duration_sec=1.0,
                total_actions=1,
                primary_target=zone_name,
                all_targets_operated=zone_id,
                is_compound=False,
                severity=severity,
                matched_operator_id=matched_id,
                biometric_confidence=ev.get("biometric_confidence"),
                attribution_tier=ev.get("attribution_tier", "UNVERIFIED"),
                config_version_snapshot=int(ev.get("config_version", 1)),
            ))
            db.add(models_module.TelemetryAtom(
                id=f"ATOM-{uuid.uuid4().hex[:8]}",
                session_id=session_id,
                zone_id=zone_id,
                timestamp=now_dt,
                interaction_type=str(ev.get("interaction_type") or "WRIST_CONTACT"),
                active_hand=ev.get("active_hand"),
                min_wrist_distance_px=float(ev.get("min_wrist_distance_px", 0.0)),
                normalization_branch=str(ev.get("normalization_branch") or "TORSO_MIDPOINT"),
                scale_norm=float(ev.get("scale_norm", 0.0)),
                reach_threshold_used=float(ev.get("reach_threshold_used", 0.0)),
                track_id=ev.get("track_id"),
                person_box_json=json.dumps(ev.get("person_box_norm")) if ev.get("person_box_norm") else None,
            ))

            who = ev.get("operator_name") or f"Track #{ev.get('track_id')}"
            record_evidence_row(
                db,
                models_module,
                session_id=session_id,
                frame=frame,
                prefix=session_id,
                zone_id=zone_id,
                now_dt=now_dt,
                poly_uv=ev.get("polygon_uv") or [],
                bbox_norm=ev.get("person_box_norm") or [],
                label=f"ROI ACTUATOR: {zone_name} ({who})",
            )

            if severity in ("CRITICAL", "HIGH"):
                reason = f"Live Actuator Contact [{zone_name}]: {who} ({ev.get('interaction_type')}, hand={ev.get('active_hand') or 'N/A'})"
                db.add(models_module.Alert(
                    id=str(ev.get("alert_id") or uuid.uuid4()),
                    camera_id=camera_id,
                    profile_id=matched_id,
                    timestamp=now_dt,
                    created_at=now_dt,
                    severity="critical" if severity == "CRITICAL" else "high",
                    reason=reason,
                    acknowledged=False,
                    source=models_module.DataSource.live,
                ))
                ws_events.append({
                    "type": "ROI_ACTUATOR_TRIGGER",
                    "camera_id": camera_id,
                    "zone_id": zone_id,
                    "zone_name": zone_name,
                    "operator": who,
                    "severity": severity,
                    "reason": reason,
                })
    db.commit()
    return ws_events
