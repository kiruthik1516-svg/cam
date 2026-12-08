"""
Configuration for Engine v2 (Continuous HOI Computer Vision Incident Engine)
Calibrated to Exact Industrial Ground Truth Targets:
1. Dual Multiport Backwash Valves (ZONE_VALVES) - CRITICAL
2. Main Power Source Breaker (ZONE_MAIN_POWER) - CRITICAL
3. RO Skid Yellow Control Switch (ZONE_YELLOW_SWITCH) - CRITICAL
"""
from dataclasses import dataclass
from typing import Dict, Tuple
from pathlib import Path
import os

REPO_ROOT = Path(__file__).resolve().parent.parent

# Physical File Paths
_default_cctv = r"E:\RO WATER SEP"
if not os.path.exists(_default_cctv):
    for cand in ["/workspace/cctv", "/workspace/RO_WATER_SEP", "/data/RO_WATER_SEP", str(REPO_ROOT / "cctv")]:
        if os.path.exists(cand):
            _default_cctv = cand
            break

CCTV_MASTER_DIR = os.getenv("CCTV_MASTER_DIR", _default_cctv)
OUTPUT_MASTER_DIR = os.getenv("OUTPUT_MASTER_DIR", str(REPO_ROOT / "incident_evidence_v2"))
MODEL_POSE_PATH = os.getenv(
    "MODEL_POSE_PATH",
    str(REPO_ROOT / "models" / "rtmpose_s.onnx") if (REPO_ROOT / "models" / "rtmpose_s.onnx").exists() else "rtmpose_s.onnx",
)

# Frame Geometries
NATIVE_WIDTH = 2880
NATIVE_HEIGHT = 1620

# Active Surveillance Equipment ROI [ymin, xmin, ymax, xmax]
EQUIPMENT_ROI = (0, 0, 1200, 1800)
MOTION_DIFF_THRESHOLD = 25
MOTION_PIXEL_COUNT_THRESHOLD = 300

CAND_WIDTH = 1194
CAND_HEIGHT = 760
STAGE1_CROP_OFFSET_X = 295
STAGE1_CROP_OFFSET_Y = 20

@dataclass
class AssetZone:
    id: str
    name: str
    severity: str
    # Bounding box in Stage 1 candidate crop space [x1, y1, x2, y2] (1194 x 760)
    crop_box: Tuple[int, int, int, int]
    # Bounding box in Native 3K space [x1, y1, x2, y2] (2880 x 1620)
    native_box: Tuple[int, int, int, int]
    # Operational stance envelope in crop space [x1, y1, x2, y2]
    operational_envelope: Tuple[int, int, int, int]
    # Maximum reach radius in pixels for physical contact trigger (calibrated true touch)
    wrist_reach_radius: int = 10
    # Backward-compatible alias
    @property
    def hardware_box(self) -> Tuple[int, int, int, int]:
        return self.crop_box

ASSET_ZONES: Dict[str, AssetZone] = {
    "ZONE_VALVES": AssetZone(
        id="ZONE_VALVES",
        name="Two Multiport Backwash Valves",
        severity="CRITICAL",
        crop_box=(480, 240, 665, 320),
        native_box=(775, 260, 960, 340),
        operational_envelope=(440, 220, 720, 720),
        wrist_reach_radius=10
    ),
    "ZONE_MAIN_POWER": AssetZone(
        id="ZONE_MAIN_POWER",
        name="Main Power Source Breaker",
        severity="CRITICAL",
        crop_box=(700, 165, 765, 235),
        native_box=(995, 185, 1060, 255),
        operational_envelope=(650, 150, 830, 700),
        wrist_reach_radius=10
    ),
    "ZONE_YELLOW_SWITCH": AssetZone(
        id="ZONE_YELLOW_SWITCH",
        name="RO Skid Yellow Control Switch",
        severity="CRITICAL",
        crop_box=(850, 415, 905, 485),
        native_box=(1145, 435, 1200, 505),
        operational_envelope=(800, 350, 960, 720),
        wrist_reach_radius=10
    )
}

# Backward compatibility aliases for any legacy scripts
ASSET_ZONES["ZONE_SWITCH"] = ASSET_ZONES["ZONE_MAIN_POWER"]
ASSET_ZONES["ZONE_RO_SKID"] = ASSET_ZONES["ZONE_YELLOW_SWITCH"]
ASSET_ZONES["ZONE_DOORWAY"] = AssetZone(
    id="ZONE_DOORWAY",
    name="Terrace Walkway Corridor",
    severity="INFORMATIONAL",
    crop_box=(885, 120, 1190, 680),
    native_box=(1180, 140, 1485, 700),
    operational_envelope=(885, 120, 1190, 760),
    wrist_reach_radius=10
)

# COCO 17-Keypoint Indices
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

# Detection & Tracking Hyperparameters
CONF_PERSON_MIN = 0.25
CONF_KEYPOINT_MIN = 0.35
IOU_CLUSTER_EPS = 0.40

# Temporal Clustering Parameters
LEAD_IN_BUFFER_SEC = 5.0
LEAD_OUT_BUFFER_SEC = 5.0
# Zero dwell constraint: preserve all momentary micro-toggles and fast taps
MIN_INTERACTION_DURATION_SEC = 0.0
# Operational visit coalescing window (4 minutes)
MERGE_INCIDENT_GAP_SEC = 240.0
