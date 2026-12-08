"""
Sentinel Industrial AI - Dynamic Normalized Geometry & Spatial Policy Engine
Resolution-invariant Human-Object Interaction (HOI) geometry operating strictly in [0.0, 1.0] UV space.
Eliminates hardcoded pixel boundaries, replaces full bbox scaling with anatomical upper-body torso vectors,
and provides full forensic logging of the normalization branch used on every frame.
"""

from typing import Tuple, List, Dict, Any
import numpy as np

# COCO Keypoint Indices
KPT_NOSE = 0
KPT_LEFT_EYE = 1
KPT_RIGHT_EYE = 2
KPT_LEFT_EAR = 3
KPT_RIGHT_EAR = 4
KPT_LEFT_SHOULDER = 5
KPT_RIGHT_SHOULDER = 6
KPT_LEFT_ELBOW = 7
KPT_RIGHT_ELBOW = 8
KPT_LEFT_WRIST = 9
KPT_RIGHT_WRIST = 10
KPT_LEFT_HIP = 11
KPT_RIGHT_HIP = 12
KPT_LEFT_KNEE = 13
KPT_RIGHT_KNEE = 14
KPT_LEFT_ANKLE = 15
KPT_RIGHT_ANKLE = 16


def compute_operator_scale_norm(
    keypoints_norm: np.ndarray,          # Shape: (17, 3) -> [x_norm, y_norm, conf]
    bbox_norm: Tuple[float, float, float, float],  # (x1, y1, x2, y2) in [0.0, 1.0]
    torso_multiplier: float = 3.1,
    shoulder_multiplier: float = 4.0,
    min_reach_norm: float = 0.008,
    conf_min: float = 0.35,
    aspect_ratio: float = 1.0
) -> Tuple[float, str]:
    """
    Computes an occlusion-invariant operator scale metric in normalized units [0.0, 1.0].
    Prioritizes upper-body torso vectors so lower-body occlusion by machinery does not shrink reach.
    Returns (scale_norm, branch_used) for 100% forensic auditability.
    """
    l_sh = keypoints_norm[KPT_LEFT_SHOULDER]
    r_sh = keypoints_norm[KPT_RIGHT_SHOULDER]
    l_hip = keypoints_norm[KPT_LEFT_HIP]
    r_hip = keypoints_norm[KPT_RIGHT_HIP]

    # Branch 1: Torso length (mid-shoulder to mid-hip)
    if (l_sh[2] >= conf_min and r_sh[2] >= conf_min and
        l_hip[2] >= conf_min and r_hip[2] >= conf_min):
        sh_mid = (l_sh[:2] + r_sh[:2]) / 2.0
        hip_mid = (l_hip[:2] + r_hip[:2]) / 2.0
        # Isotropic vector distance
        dx = sh_mid[0] - hip_mid[0]
        dy = (sh_mid[1] - hip_mid[1]) / aspect_ratio
        torso_len = float(np.hypot(dx, dy))
        if torso_len > 0.02:  # Prevent keypoint collapse
            return max(torso_len * torso_multiplier, min_reach_norm), "TORSO_MIDPOINT"

    # Branch 2: Shoulder width (when hips are occluded by low tanks/skids)
    if l_sh[2] >= conf_min and r_sh[2] >= conf_min:
        dx = l_sh[0] - r_sh[0]
        dy = (l_sh[1] - r_sh[1]) / aspect_ratio
        sh_width = float(np.hypot(dx, dy))
        # Guard against side profiles where shoulder distance collapses
        if sh_width > 0.03:
            return max(sh_width * shoulder_multiplier, min_reach_norm), "SHOULDER_WIDTH"

    # Branch 3: Graceful fallback to bounding-box diagonal
    x1, y1, x2, y2 = bbox_norm
    dx = x2 - x1
    dy = (y2 - y1) / aspect_ratio
    diag = float(np.hypot(dx, dy))
    return max(diag, min_reach_norm), "BBOX_FALLBACK"


def point_in_polygon_norm(pt: Tuple[float, float], polygon: List[Tuple[float, float]]) -> bool:
    """Ray-casting algorithm to determine if normalized point (x, y) is inside polygon."""
    x, y = pt
    inside = False
    n = len(polygon)
    p1x, p1y = polygon[0]
    for i in range(1, n + 1):
        p2x, p2y = polygon[i % n]
        if y > min(p1y, p2y):
            if y <= max(p1y, p2y):
                if x <= max(p1x, p2x):
                    if p1y != p2y:
                        xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                    if p1x == p2x or x <= xinters:
                        inside = not inside
        p1x, p1y = p2x, p2y
    return inside


def point_to_segment_distance_norm(
    pt: Tuple[float, float],
    p1: Tuple[float, float],
    p2: Tuple[float, float]
) -> float:
    """Euclidean distance from point to line segment in isotropic space."""
    px, py = pt
    x1, y1 = p1
    x2, y2 = p2
    dx = x2 - x1
    dy = y2 - y1
    if dx == 0.0 and dy == 0.0:
        return float(np.hypot(px - x1, py - y1))
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    proj_x = x1 + t * dx
    proj_y = y1 + t * dy
    return float(np.hypot(px - proj_x, py - proj_y))


def point_to_polygon_distance_norm(
    pt: Tuple[float, float],
    polygon: List[Tuple[float, float]],
    aspect_ratio: float = 1.0
) -> float:
    """
    Shortest isotropic Euclidean distance from normalized point to polygon boundary.
    0.0 if inside polygon.
    Aspect ratio scales vertical coordinates to guarantee true metric distance.
    """
    if point_in_polygon_norm(pt, polygon):
        return 0.0

    # Project to isotropic coordinate space
    pt_iso = (pt[0], pt[1] / aspect_ratio)
    poly_iso = [(p[0], p[1] / aspect_ratio) for p in polygon]

    min_dist = 9999.0
    n = len(poly_iso)
    for i in range(n):
        p1 = poly_iso[i]
        p2 = poly_iso[(i + 1) % n]
        d = point_to_segment_distance_norm(pt_iso, p1, p2)
        if d < min_dist:
            min_dist = d
    return min_dist


def evaluate_asset_interaction_dynamic(
    person_box_norm: Tuple[float, float, float, float],
    keypoints_norm: np.ndarray,
    zone_policy: Any,
    min_kpt_conf: float = 0.35,
    aspect_ratio: float = 1194.0 / 760.0
) -> Dict[str, Any]:
    """
    Evaluates whether a detected person is physically interacting with a zone policy.
    Operates strictly in normalized [0.0, 1.0] UV coordinates with isotropic aspect-ratio scaling.
    """
    polygon = zone_policy.normalized_polygon
    lw = keypoints_norm[KPT_LEFT_WRIST]   # [x_norm, y_norm, conf]
    rw = keypoints_norm[KPT_RIGHT_WRIST]  # [x_norm, y_norm, conf]

    lw_valid = lw[2] >= min_kpt_conf
    rw_valid = rw[2] >= min_kpt_conf

    lw_dist = point_to_polygon_distance_norm((lw[0], lw[1]), polygon, aspect_ratio=aspect_ratio) if lw_valid else 9999.0
    rw_dist = point_to_polygon_distance_norm((rw[0], rw[1]), polygon, aspect_ratio=aspect_ratio) if rw_valid else 9999.0
    min_wrist_dist = min(lw_dist, rw_dist)

    cx = (person_box_norm[0] + person_box_norm[2]) / 2.0
    person_bottom_y = person_box_norm[3]

    # Stance bottom Y check
    if zone_policy.min_bottom_y_norm is not None:
        if person_bottom_y < zone_policy.min_bottom_y_norm:
            return {
                "interacted": False,
                "interaction_type": "NONE",
                "wrist_contact": False,
                "active_wrist": None,
                "min_wrist_dist_norm": min_wrist_dist,
                "normalization_branch": "STANCE_FILTERED",
                "scale_norm": 0.0,
                "reach_threshold_used": 0.0
            }

    # Stance CX bounds check
    if zone_policy.stance_cx_bounds_norm is not None:
        cx_min, cx_max = zone_policy.stance_cx_bounds_norm
        if not (cx_min <= cx <= cx_max):
            return {
                "interacted": False,
                "interaction_type": "NONE",
                "wrist_contact": False,
                "active_wrist": None,
                "min_wrist_dist_norm": min_wrist_dist,
                "normalization_branch": "STANCE_FILTERED",
                "scale_norm": 0.0,
                "reach_threshold_used": 0.0
            }

    # Stance deck check (e.g. valve deck: person X1 <= max_x1 or CX <= max_cx)
    if zone_policy.stance_deck_max_x1_norm is not None or zone_policy.stance_deck_max_cx_norm is not None:
        on_deck = False
        if zone_policy.stance_deck_max_x1_norm is not None and person_box_norm[0] <= zone_policy.stance_deck_max_x1_norm:
            on_deck = True
        if zone_policy.stance_deck_max_cx_norm is not None and cx <= zone_policy.stance_deck_max_cx_norm:
            on_deck = True
        if not on_deck:
            return {
                "interacted": False,
                "interaction_type": "NONE",
                "wrist_contact": False,
                "active_wrist": None,
                "min_wrist_dist_norm": min_wrist_dist,
                "normalization_branch": "STANCE_FILTERED",
                "scale_norm": 0.0,
                "reach_threshold_used": 0.0
            }

    # Reach threshold determination
    if getattr(zone_policy, "reach_mode", "ANATOMICAL_TORSO") == "LEGACY_STATIC_NORM":
        reach_threshold = zone_policy.legacy_static_reach_norm
        branch = "LEGACY_STATIC_NORM"
        scale_norm = reach_threshold
    else:
        scale_norm, branch = compute_operator_scale_norm(
            keypoints_norm=keypoints_norm,
            bbox_norm=person_box_norm,
            torso_multiplier=getattr(zone_policy, "torso_multiplier", 3.1),
            shoulder_multiplier=getattr(zone_policy, "shoulder_multiplier", 4.0),
            min_reach_norm=getattr(zone_policy, "min_reach_norm", 0.008),
            conf_min=min_kpt_conf,
            aspect_ratio=aspect_ratio
        )
        reach_threshold = max(zone_policy.reach_factor * scale_norm, zone_policy.min_reach_norm)

    # Elevation gate check (if configured)
    lw_elev_ok = True
    rw_elev_ok = True
    if zone_policy.elevation_gate is not None:
        y_min_g, y_max_g = zone_policy.elevation_gate
        lw_elev_ok = (y_min_g <= lw[1] <= y_max_g)
        rw_elev_ok = (y_min_g <= rw[1] <= y_max_g)

    # Wrist window check (if configured)
    lw_win_ok = True
    rw_win_ok = True
    if zone_policy.wrist_window_norm is not None:
        wx1, wy1, wx2, wy2 = zone_policy.wrist_window_norm
        lw_win_ok = (wx1 <= lw[0] <= wx2 and wy1 <= lw[1] <= wy2)
        rw_win_ok = (wx1 <= rw[0] <= wx2 and wy1 <= rw[1] <= wy2)

    lw_contact = lw_valid and lw_elev_ok and lw_win_ok and (lw_dist <= reach_threshold)
    rw_contact = rw_valid and rw_elev_ok and rw_win_ok and (rw_dist <= reach_threshold)

    interacted = False
    interaction_type = "NONE"
    wrist_contact = False
    active_wrist = None

    if lw_contact and rw_contact:
        wrist_contact = True
        active_wrist = "BOTH"
        interacted = True
        interaction_type = "WRIST_CONTACT"
    elif lw_contact:
        wrist_contact = True
        active_wrist = "LEFT"
        interacted = True
        interaction_type = "WRIST_CONTACT"
    elif rw_contact:
        wrist_contact = True
        active_wrist = "RIGHT"
        interacted = True
        interaction_type = "WRIST_CONTACT"
    elif (lw_valid and lw_elev_ok and lw_dist <= reach_threshold) or (rw_valid and rw_elev_ok and rw_dist <= reach_threshold):
        interacted = True
        interaction_type = "INSTANT_MICRO_TOGGLE"
        active_wrist = "LEFT" if (lw_valid and lw_elev_ok and lw_dist <= reach_threshold) else "RIGHT"

    return {
        "interacted": interacted,
        "interaction_type": interaction_type,
        "wrist_contact": wrist_contact,
        "active_wrist": active_wrist,
        "min_wrist_dist_norm": min_wrist_dist,
        "normalization_branch": branch,
        "scale_norm": scale_norm,
        "reach_threshold_used": reach_threshold
    }
