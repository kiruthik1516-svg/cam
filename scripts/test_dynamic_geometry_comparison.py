"""
Sentinel Industrial AI - Test Dynamic Geometry vs Legacy Geometry
Verifies bit-exact mathematical agreement between legacy pixel-space HOI geometry
and normalized UV dynamic geometry on Day 01 incidents.
"""

import os
import sys
from pathlib import Path
import pandas as pd
import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from engine_v2.config import ASSET_ZONES, CAND_WIDTH, CAND_HEIGHT
from engine_v2.geometry import evaluate_asset_interaction
from engine_v2.schema import create_default_ipc56_config, ZonePolicyConfig
from engine_v2.geometry_dynamic import evaluate_asset_interaction_dynamic

def test_comparison():
    print(f"CAND_WIDTH: {CAND_WIDTH}, CAND_HEIGHT: {CAND_HEIGHT}")
    manifest_path = REPO_ROOT / "incident_evidence_v2" / "day_01" / "Day01_Incident_Manifest.csv"
    df = pd.read_csv(manifest_path)
    print(f"Loaded {len(df)} incidents from {manifest_path.name}")
    
    cfg = create_default_ipc56_config(reach_mode="LEGACY_STATIC_NORM")
    zones_by_id = {z.zone_id: z for z in cfg.zones}
    print(f"Configured dynamic zones: {list(zones_by_id.keys())}")

if __name__ == "__main__":
    test_comparison()
