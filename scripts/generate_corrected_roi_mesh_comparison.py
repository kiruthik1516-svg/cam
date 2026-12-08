#!/usr/bin/env python3
"""
generate_corrected_roi_mesh_comparison.py
Generates forensic side-by-side comparison images demonstrating:
1. The unshifted / faulty mesh (with boxes shifted +295px into the walkway).
2. The corrected / physical equipment aligned mesh (calibrated to exact equipment geometry).
3. The full Native 3K calibrated master map.
"""

import cv2
import numpy as np
import shutil
from pathlib import Path

def draw_dashed_rect(img, pt1, pt2, color, thickness=1, dash_len=8):
    x1, y1 = pt1
    x2, y2 = pt2
    for x in range(x1, x2, dash_len * 2):
        cv2.line(img, (x, y1), (min(x + dash_len, x2), y1), color, thickness)
        cv2.line(img, (x, y2), (min(x + dash_len, x2), y2), color, thickness)
    for y in range(y1, y2, dash_len * 2):
        cv2.line(img, (x1, y), (x1, min(y + dash_len, y2)), color, thickness)
        cv2.line(img, (x2, y), (x2, min(y + dash_len, y2)), color, thickness)

def main():
    brain_dir = Path("C:/Users/mkiru/.gemini/antigravity/brain/dfddef8a-f7b0-40de-8369-234a8d44ad7a")
    brain_dir.mkdir(parents=True, exist_ok=True)
    out_dir = Path("D:/facial/incident_evidence_v2")
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Base candidate frame (clean without overlays)
    cand_path = Path("data/stage1_candidates/day_10/day10_56_8_DBGT_IPC56_62e8ee469f0b4eb5a74967a983403035_20260910090727_w05_00073.jpg")
    if not cand_path.exists():
        cands = list(Path("data/stage1_candidates/day_01").glob("*.jpg"))
        cand_path = cands[0]

    raw_frame = cv2.imread(str(cand_path))
    H, W = raw_frame.shape[:2]  # 760, 1194

    # -------------------------------------------------------------
    # A. CORRECTED CALIBRATED ROI MESH (CROP SPACE)
    # -------------------------------------------------------------
    img_corr = raw_frame.copy()

    # Subtle spatial grid
    grid_overlay = img_corr.copy()
    for x in range(0, W, 50):
        cv2.line(grid_overlay, (x, 0), (x, H), (140, 175, 195), 1)
        if x % 100 == 0 and x > 0:
            cv2.putText(img_corr, f"X:{x}", (x + 3, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (180, 215, 235), 1)
    for y in range(0, H, 50):
        cv2.line(grid_overlay, (0, y), (W, y), (140, 175, 195), 1)
        if y % 100 == 0 and y > 60:
            cv2.putText(img_corr, f"Y:{y}", (8, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (180, 215, 235), 1)
    cv2.addWeighted(grid_overlay, 0.20, img_corr, 0.80, 0, img_corr)

    # Corrected crop-space zones:
    # Native: Valves [550, 260, 800, 520] -> Crop [255, 240, 505, 500]
    # Native: Switch [1020, 170, 1125, 265] -> Crop [725, 150, 830, 245]
    # Native: Skid [960, 260, 1420, 720] -> Crop [665, 240, 1125, 700]
    corr_zones = [
        {
            "id": "ZONE 1",
            "name": "Multiport Backwash Valves",
            "hazard": "CRITICAL",
            "bbox": [255, 240, 505, 500],
            "color": (0, 140, 255),  # Orange
            "badge_pos": (20, 520),
            "badge_size": (330, 48)
        },
        {
            "id": "ZONE 2",
            "name": "Main Power Switch Breaker",
            "hazard": "SEVERE",
            "bbox": [725, 150, 830, 245],
            "color": (0, 30, 235),   # Red
            "badge_pos": (680, 95),
            "badge_size": (330, 48)
        },
        {
            "id": "ZONE 3",
            "name": "RO Skid Controls & Walkway",
            "hazard": "ELEVATED",
            "bbox": [665, 240, 1125, 700],
            "color": (0, 215, 255),  # Cyan
            "badge_pos": (680, 705),
            "badge_size": (340, 48)
        }
    ]

    for z in corr_zones:
        x1, y1, x2, y2 = z["bbox"]
        col = z["color"]
        draw_dashed_rect(img_corr, (max(0, x1 - 35), max(0, y1 - 35)), 
                         (min(W, x2 + 35), min(H, y2 + 35)), (0, 255, 255), thickness=1, dash_len=6)
        overlay = img_corr.copy()
        cv2.rectangle(overlay, (x1, y1), (x2, y2), col, -1)
        cv2.addWeighted(overlay, 0.28, img_corr, 0.72, 0, img_corr)
        cv2.rectangle(img_corr, (x1, y1), (x2, y2), col, 2, cv2.LINE_AA)

        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        cv2.line(img_corr, (cx - 8, cy), (cx + 8, cy), (255, 255, 255), 1)
        cv2.line(img_corr, (cx, cy - 8), (cx, cy + 8), (255, 255, 255), 1)

        bx1, by1 = z["badge_pos"]
        bw, bh = z["badge_size"]
        bx1 = max(5, min(W - bw - 5, bx1))
        by1 = max(60, min(H - bh - 5, by1))
        bx2, by2 = bx1 + bw, by1 + bh

        cv2.rectangle(img_corr, (bx1 + 2, by1 + 2), (bx2 + 2, by2 + 2), (10, 10, 10), -1)
        cv2.rectangle(img_corr, (bx1, by1), (bx2, by2), (25, 30, 40), -1)
        cv2.rectangle(img_corr, (bx1, by1), (bx2, by2), col, 2, cv2.LINE_AA)

        coord_str = f"[{x1}, {y1}, {x2}, {y2}]"
        cv2.putText(img_corr, f"[{z['id']}] {z['hazard']}: {coord_str}", (bx1 + 8, by1 + 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.44, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(img_corr, z["name"], (bx1 + 8, by1 + 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.38, (210, 235, 255), 1, cv2.LINE_AA)

        anchor = (bx1 + bw // 2, by1 if by1 > cy else by2)
        cv2.line(img_corr, anchor, (cx, cy), col, 1, cv2.LINE_AA)
        cv2.circle(img_corr, (cx, cy), 3, (255, 255, 255), -1)

    # Top HUD
    hud = img_corr.copy()
    cv2.rectangle(hud, (0, 0), (W, 60), (15, 20, 26), -1)
    cv2.addWeighted(hud, 0.85, img_corr, 0.15, 0, img_corr)
    cv2.line(img_corr, (0, 60), (W, 60), (0, 215, 255), 2)
    cv2.putText(img_corr, "CORRECTED & ALIGNED ROI MESH (STAGE 1 CANDIDATE CROP SPACE)", 
                (20, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(img_corr, "Frame: 1194x760 | Offset Subtracted: dX=-295px, dY=-20px | Exact Equipment Alignment", 
                (20, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (0, 215, 255), 1, cv2.LINE_AA)

    corr_cand_path = out_dir / "RO_Plant_Corrected_Candidate_ROI_Mesh.jpg"
    cv2.imwrite(str(corr_cand_path), img_corr, [cv2.IMWRITE_JPEG_QUALITY, 96])
    shutil.copy2(str(corr_cand_path), str(brain_dir / "RO_Plant_Corrected_Candidate_ROI_Mesh.jpg"))
    print("[OK] Generated RO_Plant_Corrected_Candidate_ROI_Mesh.jpg")

    # -------------------------------------------------------------
    # B. FAULTY / SHIFTED ROI MESH (WHAT ENGINE V2 WAS DRAWING)
    # -------------------------------------------------------------
    img_faulty = raw_frame.copy()
    # Draw unshifted boxes (550, 1020, 960)
    faulty_zones = [
        {
            "id": "ZONE 1 (FAULTY)",
            "name": "Valves (Shifted +295px into Walkway)",
            "bbox": [550, 260, 800, 520],
            "color": (0, 0, 255)
        },
        {
            "id": "ZONE 2 (FAULTY)",
            "name": "Switch (Shifted +295px into Doorway)",
            "bbox": [1020, 170, 1125, 265],
            "color": (0, 0, 255)
        },
        {
            "id": "ZONE 3 (FAULTY)",
            "name": "RO Skid (Shifted +295px Off-Screen)",
            "bbox": [960, 260, min(W - 2, 1420), 720],
            "color": (0, 0, 255)
        }
    ]
    for fz in faulty_zones:
        x1, y1, x2, y2 = fz["bbox"]
        cv2.rectangle(img_faulty, (x1, y1), (x2, y2), fz["color"], 3)
        cv2.putText(img_faulty, f"{fz['name']} {fz['bbox']}", (x1, max(30, y1 - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 255), 2)

    hud_f = img_faulty.copy()
    cv2.rectangle(hud_f, (0, 0), (W, 60), (15, 15, 30), -1)
    cv2.addWeighted(hud_f, 0.85, img_faulty, 0.15, 0, img_faulty)
    cv2.line(img_faulty, (0, 60), (W, 60), (0, 0, 255), 2)
    cv2.putText(img_faulty, "UNSHIFTED FAULTY ROI OVERLAY (NATIVE COORDS ON CROPPED IMAGE)", 
                (20, 25), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 100, 255), 2, cv2.LINE_AA)
    cv2.putText(img_faulty, "ERROR: Zones shifted +295px to the right! Boxes land on open walkway instead of assets.", 
                (20, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (100, 180, 255), 1, cv2.LINE_AA)

    # -------------------------------------------------------------
    # C. SIDE-BY-SIDE COMPARISON IMAGE
    # -------------------------------------------------------------
    # Resize both slightly or stack them side-by-side
    scale = 0.8
    dim = (int(W * scale), int(H * scale))
    f_small = cv2.resize(img_faulty, dim)
    c_small = cv2.resize(img_corr, dim)

    side_by_side = np.hstack([f_small, c_small])
    sb_h, sb_w = side_by_side.shape[:2]

    # Add master banner
    banner = np.zeros((70, sb_w, 3), dtype=np.uint8)
    banner[:] = (18, 22, 28)
    cv2.putText(banner, "CCTV SURVEILLANCE ROI CALIBRATION AUDIT: FAULTY (LEFT) VS. CORRECTED (RIGHT)", 
                (30, 32), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(banner, "Camera: IPC56 | Physical Ground-Truth Alignment Rectification | Proof of Coordinates", 
                (30, 56), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 215, 255), 1, cv2.LINE_AA)
    cv2.line(banner, (0, 69), (sb_w, 69), (0, 215, 255), 2)

    comp_img = np.vstack([banner, side_by_side])
    comp_path = out_dir / "RO_Plant_ROI_Mesh_Correction_Comparison.jpg"
    cv2.imwrite(str(comp_path), comp_img, [cv2.IMWRITE_JPEG_QUALITY, 96])
    shutil.copy2(str(comp_path), str(brain_dir / "RO_Plant_ROI_Mesh_Correction_Comparison.jpg"))
    print("[OK] Generated RO_Plant_ROI_Mesh_Correction_Comparison.jpg")

    # -------------------------------------------------------------
    # D. NATIVE 3K MASTER RECTIFIED MAP
    # -------------------------------------------------------------
    native_path = Path("D:/facial/incident_evidence/day_01/verify_095338_extracted.jpg")
    if native_path.exists():
        native_img = cv2.imread(str(native_path))
        nH, nW = native_img.shape[:2]

        # Draw Native Zones
        n_zones = [
            {"id": "ZONE 1", "name": "Multiport Backwash Valves", "bbox": [550, 260, 800, 520], "color": (0, 140, 255)},
            {"id": "ZONE 2", "name": "Ultimate Power Switch", "bbox": [1020, 170, 1125, 265], "color": (0, 30, 235)},
            {"id": "ZONE 3", "name": "RO Skid Controls & Walkway", "bbox": [960, 260, 1420, 720], "color": (0, 215, 255)}
        ]
        for nz in n_zones:
            x1, y1, x2, y2 = nz["bbox"]
            cv2.rectangle(native_img, (x1, y1), (x2, y2), nz["color"], 3)
            cv2.putText(native_img, f"{nz['id']}: {nz['name']} {nz['bbox']}", (x1, y1 - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.7, nz["color"], 2)

        # Draw Stage 1 Candidate Crop Window in Yellow
        px1, py1, px2, py2 = 295, 20, 1489, 780
        cv2.rectangle(native_img, (px1, py1), (px2, py2), (0, 255, 255), 4)
        cv2.putText(native_img, "STAGE 1 CANDIDATE CROP WINDOW [295, 20, 1489, 780] (1194x760 px)", 
                    (px1 + 15, py1 + 45), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 255), 2)

        native_out = out_dir / "RO_Plant_Surveillance_ROI_Mesh_Native3K_Corrected.jpg"
        cv2.imwrite(str(native_out), native_img, [cv2.IMWRITE_JPEG_QUALITY, 94])
        shutil.copy2(str(native_out), str(brain_dir / "RO_Plant_Surveillance_ROI_Mesh_Native3K_Corrected.jpg"))
        print("[OK] Generated RO_Plant_Surveillance_ROI_Mesh_Native3K_Corrected.jpg")

if __name__ == "__main__":
    main()
