"""
Sentinel Industrial AI - Declarative Pydantic v2 Configuration Schemas
Defines resolution-invariant zone policies, confidence profiles, and camera configurations.
Zero magic numbers: all thresholds, envelopes, and multipliers are schema-validated.
"""

from typing import List, Tuple, Optional, Literal
from pydantic import BaseModel, Field


class BiometricPolicyConfig(BaseModel):
    """Governs identity attribution and gallery auto-enrollment anti-poisoning."""
    direct_match_threshold: float = Field(0.60, ge=0.40, le=0.90, description="Direct operator attribution threshold")
    trajectory_assist_threshold: float = Field(0.45, ge=0.30, le=0.70, description="Gray-zone attribution threshold")
    auto_enroll_min_similarity: float = Field(0.74, ge=0.65, le=0.95, description="Strict similarity for auto-enrollment")
    auto_enroll_min_margin: float = Field(0.15, ge=0.05, le=0.40, description="Margin between top-1 and top-2 candidates")
    auto_enroll_min_quality: float = Field(0.75, ge=0.50, le=0.98, description="Minimum face quality score for enrollment")
    max_dynamic_embeddings_per_profile: int = Field(10, ge=1, le=50, description="FIFO buffer size for dynamic embeddings")


class ZonePolicyConfig(BaseModel):
    """Resolution-invariant configuration for an individual equipment or asset zone."""
    zone_id: str = Field(..., description="Unique zone identifier (e.g. ZONE_YELLOW_SWITCH)")
    name: str = Field(..., description="Human-readable zone name")
    severity: Literal["CRITICAL", "HIGH", "ELEVATED", "INFORMATIONAL"] = Field("CRITICAL", description="Incident severity level")
    
    # Normalized polygon vertices [(x, y), ...] in [0.0, 1.0]
    normalized_polygon: List[Tuple[float, float]] = Field(..., min_length=3, description="Normalized boundary vertices")
    
    # Parity mode selector:
    # 'LEGACY_STATIC_NORM' asserts bit-exact 415 parity (10px on 1194 space -> 0.008375 normalized)
    # 'ANATOMICAL_TORSO' activates upper-body torso vector scaling (invariant to leg occlusion)
    reach_mode: Literal["LEGACY_STATIC_NORM", "ANATOMICAL_TORSO"] = Field("ANATOMICAL_TORSO")
    legacy_static_reach_norm: float = Field(10.0 / 1194.0, description="Exact 10px / 1194px normalized ratio")
    
    # Anatomical torso reach hyperparameters
    reach_factor: float = Field(0.05, ge=0.01, le=0.30, description="Fraction of operator scale")
    torso_multiplier: float = Field(3.1, ge=1.5, le=5.0, description="Torso vector multiplier")
    shoulder_multiplier: float = Field(4.0, ge=2.0, le=6.0, description="Shoulder width multiplier (fallback)")
    min_reach_norm: float = Field(0.008, ge=0.001, le=0.05, description="Normalized hard floor for reach")

    # Stance envelope gates [normalized 0.0 - 1.0]
    min_bottom_y_norm: Optional[float] = Field(None, ge=0.0, le=1.0, description="Minimum Y coordinate of operator bottom (feet/stance)")
    stance_cx_bounds_norm: Optional[Tuple[float, float]] = Field(None, description="Permitted operator center X bounds [cx_min, cx_max]")
    stance_deck_max_x1_norm: Optional[float] = Field(None, description="Max operator X1 for deck stance (e.g. valve deck)")
    stance_deck_max_cx_norm: Optional[float] = Field(None, description="Max operator CX for deck stance (e.g. valve deck)")

    # Elevation and reach windows
    elevation_gate: Optional[Tuple[float, float]] = Field(None, description="Permitted wrist Y elevation [y_min, y_max]")
    wrist_window_norm: Optional[Tuple[float, float, float, float]] = Field(None, description="Permitted wrist bounding box [x1, y1, x2, y2]")
    
    min_dwell_seconds: float = Field(0.0, ge=0.0, description="0.0 preserves momentary micro-toggles")
    authorized_roles: List[str] = Field(default_factory=list, description="Roles permitted to operate this asset")


class CameraProfileConfig(BaseModel):
    """Top-level configuration profile for an individual camera stream."""
    camera_id: str = Field(..., description="Unique camera identifier (e.g. IPC56)")
    name: str = Field(..., description="Camera display name")
    config_version: int = Field(1, ge=1, description="Incrementing version number")
    
    # Reference frame calibration aspect ratio (W / H)
    reference_aspect_ratio: float = Field(1194.0 / 760.0, description="W / H of calibration frame")
    
    # Operational visit clustering window in seconds (merges rapid multi-action visits)
    session_gap_seconds: float = Field(240.0, ge=10.0, le=1800.0)
    
    # Keypoint and person detection confidence thresholds
    person_confidence: float = Field(0.25, ge=0.1, le=0.9)
    keypoint_confidence: float = Field(0.35, ge=0.1, le=0.9)
    
    # Biometric policies
    biometrics: BiometricPolicyConfig = Field(default_factory=BiometricPolicyConfig)
    
    # Camera structural drift detection
    drift_threshold_pct: float = Field(2.0, ge=0.5, le=10.0, description="Alert if structural landmark shifts > pct")
    structural_anchor_boxes: List[Tuple[float, float, float, float]] = Field(
        default_factory=list, description="Normalized boxes on static pillars/beams for drift check"
    )
    
    # Monitored asset zones
    zones: List[ZonePolicyConfig] = Field(default_factory=list)


def create_default_ipc56_config(reach_mode: str = "ANATOMICAL_TORSO") -> CameraProfileConfig:
    """
    Factory function generating the calibrated default configuration for camera IPC56
    (RO Water Treatment Facility), normalized to [0.0, 1.0] coordinates.
    Works identically on candidate crop (1194x760) and native 3K (2880x1620).
    """
    W = 1194.0
    H = 760.0

    # 1. Multiport Backwash Valves
    # Pixel box: (480, 240, 665, 320)
    valves_poly = [
        (480.0 / W, 240.0 / H),
        (665.0 / W, 240.0 / H),
        (665.0 / W, 320.0 / H),
        (480.0 / W, 320.0 / H)
    ]
    # Stance: person X1 <= 740 or CX <= 720, bottom Y >= 400
    # Wrist contact window: X in [450, 695], Y in [215, 345]
    zone_valves = ZonePolicyConfig(
        zone_id="ZONE_VALVES",
        name="Two Multiport Backwash Valves",
        severity="CRITICAL",
        normalized_polygon=valves_poly,
        reach_mode=reach_mode,
        min_bottom_y_norm=400.0 / H,
        stance_deck_max_x1_norm=740.0 / W,
        stance_deck_max_cx_norm=720.0 / W,
        wrist_window_norm=(450.0 / W, 215.0 / H, 695.0 / W, 345.0 / H),
        reach_factor=0.05,
        min_reach_norm=0.008
    )

    # 2. Main Power Source Breaker
    # Pixel box: (700, 165, 765, 235)
    breaker_poly = [
        (700.0 / W, 165.0 / H),
        (765.0 / W, 165.0 / H),
        (765.0 / W, 235.0 / H),
        (700.0 / W, 235.0 / H)
    ]
    # Stance bottom Y >= 420px -> y_bottom_norm >= 420 / 760
    # Hand elevation Y <= 260px -> y_hand_norm <= 260 / 760
    zone_breaker = ZonePolicyConfig(
        zone_id="ZONE_MAIN_POWER",
        name="Main Power Source Breaker",
        severity="CRITICAL",
        normalized_polygon=breaker_poly,
        reach_mode=reach_mode,
        min_bottom_y_norm=420.0 / H,
        elevation_gate=(0.0, 260.0 / H),
        reach_factor=0.05,
        min_reach_norm=0.008
    )

    # 3. RO Skid Yellow Control Switch
    # Pixel box: (850, 415, 905, 485)
    switch_poly = [
        (850.0 / W, 415.0 / H),
        (905.0 / W, 415.0 / H),
        (905.0 / W, 485.0 / H),
        (850.0 / W, 485.0 / H)
    ]
    # Stance: CX in [760, 980], bottom Y >= 420
    # Wrist contact window: X in [820, 935], Y in [385, 515]
    zone_switch = ZonePolicyConfig(
        zone_id="ZONE_YELLOW_SWITCH",
        name="RO Skid Yellow Control Switch",
        severity="CRITICAL",
        normalized_polygon=switch_poly,
        reach_mode=reach_mode,
        min_bottom_y_norm=420.0 / H,
        stance_cx_bounds_norm=(760.0 / W, 980.0 / W),
        wrist_window_norm=(820.0 / W, 385.0 / H, 935.0 / W, 515.0 / H),
        elevation_gate=(385.0 / H, 515.0 / H),
        reach_factor=0.05,
        min_reach_norm=0.008
    )

    return CameraProfileConfig(
        camera_id="IPC56",
        name="RO Plant Primary Surveillance (IPC56)",
        config_version=1,
        reference_aspect_ratio=W / H,
        session_gap_seconds=240.0,
        zones=[zone_valves, zone_breaker, zone_switch]
    )
