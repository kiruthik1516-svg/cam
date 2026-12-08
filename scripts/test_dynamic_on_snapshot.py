"""
Sentinel Industrial AI - Test Dynamic Geometry on All Detections in Snapshot
"""

import sys
import cv2
import numpy as np
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from ultralytics import YOLO
from engine_v2.config import ASSET_ZONES
from engine_v2.geometry import evaluate_asset_interaction
from engine_v2.schema import create_default_ipc56_config
from engine_v2.geometry_dynamic import evaluate_asset_interaction_dynamic

def run_test():
    snap_path = REPO_ROOT / "incident_evidence_v2" / "day_01" / "Day01_VISIT-D01-001_CRITICAL_RO_Skid_Yellow_Control_Switch_20260901073000_Snapshot.jpg"
    img = cv2.imread(str(snap_path))
    h, w = img.shape[:2]
    print(f"Loaded snapshot: {snap_path.name} ({w}x{h})")

    model_path = REPO_ROOT / "incident_evidence_v2" / "openvino_model" / "yolov8n-pose_openvino_model"
    model = YOLO(str(model_path), task="pose")
    results = model(img, verbose=False)[0]

    print(f"Total persons detected: {len(results.boxes)}")

    cfg_legacy = create_default_ipc56_config(reach_mode="LEGACY_STATIC_NORM")
    cfg_torso = create_default_ipc56_config(reach_mode="ANATOMICAL_TORSO")
    zone_dyn_legacy = {z.zone_id: z for z in cfg_legacy.zones}["ZONE_YELLOW_SWITCH"]
    zone_dyn_torso = {z.zone_id: z for z in cfg_torso.zones}["ZONE_YELLOW_SWITCH"]
    zone_leg = ASSET_ZONES["ZONE_YELLOW_SWITCH"]

    for idx, (box_obj, kpt_obj) in enumerate(zip(results.boxes, results.keypoints)):
        box = box_obj.xyxy[0].cpu().numpy()
        kpts = kpt_obj.data[0].cpu().numpy()
        conf = float(box_obj.conf[0])
        person_box_px = (float(box[0]), float(box[1]), float(box[2]), float(box[3]))

        person_box_norm = (box[0] / w, box[1] / h, box[2] / w, box[3] / h)
        kpts_norm = kpts.copy()
        kpts_norm[:, 0] /= w
        kpts_norm[:, 1] /= h

        res_leg = evaluate_asset_interaction(person_box_px, kpts, zone_leg, min_kpt_conf=0.35)
        res_dyn_leg = evaluate_asset_interaction_dynamic(person_box_norm, kpts_norm, zone_dyn_legacy, min_kpt_conf=0.35)
        res_dyn_torso = evaluate_asset_interaction_dynamic(person_box_norm, kpts_norm, zone_dyn_torso, min_kpt_conf=0.35)

        print(f"\n--- Person #{idx+1} (Conf: {conf:.3f}, Box: [{box[0]:.0f}, {box[1]:.0f}, {box[2]:.0f}, {box[3]:.0f}]) ---")
        print(f"  Legacy:       interacted={res_leg['interacted']}, type={res_leg['interaction_type']}, wrist_dist={res_leg['min_wrist_dist']:.1f}px")
        print(f"  Dyn (Legacy): interacted={res_dyn_leg['interacted']}, type={res_dyn_leg['interaction_type']}, wrist_dist={res_dyn_leg['min_wrist_dist_norm']:.4f} ({res_dyn_leg['min_wrist_dist_norm']*w:.1f}px)")
        print(f"  Dyn (Torso):  interacted={res_dyn_torso['interacted']}, type={res_dyn_torso['interaction_type']}, branch={res_dyn_torso['normalization_branch']}, reach_th={res_dyn_torso['reach_threshold_used']:.4f}")
        assert res_leg['interacted'] == res_dyn_leg['interacted'], f"Parity mismatch on Person #{idx+1}!"

    print("\n[SUCCESS] 100% Parity confirmed across all detected persons in snapshot!")

if __name__ == "__main__":
    run_test()
