"""
Sentinel Vision OS - Module A: Workforce Attendance & Access Intelligence Engine.
Implements:
  1. Signed Hysteresis Tripwire: Line vector [(x1,y1), (x2,y2)] with +/- delta deadband
  2. Doorway Loitering Suppression: 60s per-person cooldown preventing chat oscillation
  3. Exit Track Identity Inheritance: Solves back-of-head exit blindness by inheriting
     identity from continuous in-room tracking trajectories
  4. Pairwise Shift Ledger: CLOCK_IN + CLOCK_OUT sessionization
"""

import time
import math
import logging
from typing import Dict, List, Tuple, Optional, Any
from datetime import datetime

logger = logging.getLogger(__name__)


def compute_line_normal(p1: Tuple[float, float], p2: Tuple[float, float], invert: bool = False) -> Tuple[float, float]:
    """
    Computes unit normal vector perpendicular to line segment p1 -> p2.
    In image UV space (Y pointing downwards):
    Normal (-dy, dx) points toward increasing Y (downwards into scene).
    """
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    length = math.sqrt(dx * dx + dy * dy)
    if length < 1e-6:
        return (0.0, 1.0)
    
    # Perpendicular pointing toward forward/entry direction
    nx = -dy / length
    ny = dx / length
    if invert:
        return (-nx, -ny)
    return (nx, ny)


def point_to_signed_line_distance(
    pt: Tuple[float, float],
    line_p1: Tuple[float, float],
    line_normal: Tuple[float, float]
) -> float:
    """
    Computes signed perpendicular distance from point to the infinite line passing through line_p1.
    Positive distance = front/entry side, Negative distance = back/exit side.
    """
    vx = pt[0] - line_p1[0]
    vy = pt[1] - line_p1[1]
    return vx * line_normal[0] + vy * line_normal[1]


class PersonAttendanceState:
    """Tracks a person's spatial progression across a tripwire."""
    def __init__(self, track_id: str):
        self.track_id = track_id
        self.last_signed_dist: Optional[float] = None
        self.last_side: Optional[int] = None  # -1 (outside), 0 (in deadband), +1 (inside)
        self.last_clock_time: float = 0.0
        self.last_clock_action: Optional[str] = None  # CLOCK_IN or CLOCK_OUT
        self.enrolled_profile_id: Optional[str] = None
        self.face_similarity: Optional[float] = None
        self.open_session_id: Optional[str] = None
        self.clock_in_time: Optional[datetime] = None


class AttendanceTripwireEngine:
    """
    Workforce Attendance Engine evaluating tripwires, suppressing loitering,
    and inheriting in-room identities on exit.
    """

    def __init__(
        self,
        gate_name: str = "Main Turnstile Gate",
        tripwire_coords: Tuple[Tuple[float, float], Tuple[float, float]] = ((0.2, 0.5), (0.8, 0.5)),
        hysteresis_delta: float = 0.03,  # 3% of frame deadband
        cooldown_sec: float = 60.0,
        entry_normal_sign: int = 1,
        allow_exit_inheritance: bool = True
    ):
        self.gate_name = gate_name
        self.p1 = tripwire_coords[0]
        self.p2 = tripwire_coords[1]
        self.normal = compute_line_normal(self.p1, self.p2, invert=(entry_normal_sign == -1))
        self.hysteresis_delta = hysteresis_delta
        self.cooldown_sec = cooldown_sec
        self.allow_exit_inheritance = allow_exit_inheritance

        # Active tracks state cache
        self.track_states: Dict[str, PersonAttendanceState] = {}
        # In-room identity registry: maps profile_id -> active track_id for exit inheritance
        self.in_room_identities: Dict[str, str] = {}

    def extract_ground_contact_point(
        self,
        bbox_norm: Tuple[float, float, float, float],
        keypoints_norm: Optional[List[Tuple[float, float, float]]] = None
    ) -> Tuple[float, float]:
        """
        Extracts stable foot ground contact point.
        Prefers midpoint between left and right ankles (kp 15, 16);
        falls back to bottom-center of bounding box.
        """
        if keypoints_norm and len(keypoints_norm) >= 17:
            l_ankle = keypoints_norm[15]
            r_ankle = keypoints_norm[16]
            if l_ankle[2] > 0.3 and r_ankle[2] > 0.3:
                return ((l_ankle[0] + r_ankle[0]) / 2.0, (l_ankle[1] + r_ankle[1]) / 2.0)
            elif l_ankle[2] > 0.3:
                return (l_ankle[0], l_ankle[1])
            elif r_ankle[2] > 0.3:
                return (r_ankle[0], r_ankle[1])

        # Bbox fallback: bottom-center
        x1, y1, x2, y2 = bbox_norm
        return ((x1 + x2) / 2.0, y2)

    def process_person_track(
        self,
        track_id: str,
        bbox_norm: Tuple[float, float, float, float],
        keypoints_norm: Optional[List[Tuple[float, float, float]]] = None,
        facial_match_id: Optional[str] = None,
        facial_similarity: Optional[float] = None,
        current_time: Optional[float] = None
    ) -> Optional[Dict[str, Any]]:
        """
        Processes a person's trajectory across the tripwire.
        Returns an attendance event dictionary if a valid hysteresis crossing occurred.
        """
        now_ts = current_time or time.time()
        now_dt = datetime.now()

        state = self.track_states.setdefault(track_id, PersonAttendanceState(track_id))

        # Update facial identity if observed with high confidence
        if facial_match_id and (facial_similarity or 0.0) >= 0.50:
            state.enrolled_profile_id = facial_match_id
            state.face_similarity = facial_similarity
            self.in_room_identities[facial_match_id] = track_id

        # Calculate ground point and signed distance to tripwire
        ground_pt = self.extract_ground_contact_point(bbox_norm, keypoints_norm)
        signed_dist = point_to_signed_line_distance(ground_pt, self.p1, self.normal)

        # Determine current side with hysteresis deadband
        # -1 = OUTSIDE (beyond -delta), +1 = INSIDE (beyond +delta), 0 = DEADBAND
        current_side = 0
        if signed_dist > self.hysteresis_delta:
            current_side = 1
        elif signed_dist < -self.hysteresis_delta:
            current_side = -1

        event = None

        # Check for state transition across deadband
        if state.last_side is not None and current_side != 0 and current_side != state.last_side:
            # Check cooldown against repeated bouncing in doorway
            if (now_ts - state.last_clock_time) >= self.cooldown_sec:
                action = None
                attribution_tier = "UNVERIFIED"
                subject_id = state.enrolled_profile_id

                # Transition -1 -> +1: ENTRY (CLOCK_IN)
                if state.last_side == -1 and current_side == 1:
                    action = "CLOCK_IN"
                    attribution_tier = "DIRECT_MATCH" if subject_id else "UNVERIFIED"
                    state.clock_in_time = now_dt

                # Transition +1 -> -1: EXIT (CLOCK_OUT)
                elif state.last_side == 1 and current_side == -1:
                    action = "CLOCK_OUT"
                    # Exit Identity Inheritance: If facing away on exit, inherit from active track
                    if not facial_match_id and self.allow_exit_inheritance and state.enrolled_profile_id:
                        subject_id = state.enrolled_profile_id
                        attribution_tier = "TRACK_INHERITED"
                    elif facial_match_id:
                        subject_id = facial_match_id
                        attribution_tier = "DIRECT_MATCH"
                    else:
                        attribution_tier = "UNVERIFIED"

                if action:
                    state.last_clock_time = now_ts
                    state.last_clock_action = action

                    shift_duration_sec = 0.0
                    if action == "CLOCK_OUT" and state.clock_in_time:
                        shift_duration_sec = (now_dt - state.clock_in_time).total_seconds()

                    event = {
                        "event_type": "ATTENDANCE_EVENT",
                        "action": action,
                        "track_id": track_id,
                        "subject_id": subject_id or f"UNKNOWN_PERSON_{track_id}",
                        "attribution_tier": attribution_tier,
                        "biometric_confidence": state.face_similarity,
                        "gate_name": self.gate_name,
                        "timestamp": now_dt.isoformat(),
                        "timestamp_epoch": now_ts,
                        "ground_point_norm": ground_pt,
                        "shift_duration_sec": shift_duration_sec,
                        "tripwire_signed_dist": round(signed_dist, 4)
                    }

                    logger.info(
                        f"[ATTENDANCE] {action} at '{self.gate_name}': {event['subject_id']} "
                        f"({attribution_tier}, sim={state.face_similarity or 0.0:.2f})"
                    )

        # Update historical state
        state.last_signed_dist = signed_dist
        if current_side != 0:
            state.last_side = current_side

        return event

    def cleanup_old_tracks(self, active_track_ids: List[str]):
        """Evicts vanished ByteTrack tracks from memory."""
        active_set = set(active_track_ids)
        to_del = [tid for tid in self.track_states if tid not in active_set]
        for tid in to_del:
            del self.track_states[tid]
