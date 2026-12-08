#!/usr/bin/env python3
"""
generate_user_target_roi_mesh.py
Generates the calibrated Computer Vision ROI Mesh matching the user's exact physical specification:
1. Two Multiport Valves (Valve 1 Left & Valve 2 Right)
2. Main Power Source (Wall Breaker Panel)
3. The Yellow Switch (RO Skid Starter / Emergency Cutoff)
"""

import cv2
import numpy as np
import shutil
from pathlib import Path

def draw_dashed_rect(img, pt1, pt2, color, thickness=1, dash_len=6):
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

    user_img_path = brain_dir / ".user_uploaded" / "media_1794475745840_6a66b482.jpg"
    cand_path = Path("data/stage1_candidates/day_01/day01_56_8_DBGT_IPC56_0e0fe7faff914dadb6ffb335e2481c25_20260901175849_w00_00001.jpg")

    clean_frame = cv2.imread(str(cand_path))
    H, W = clean_frame.shape[:2]  # 760, 1194

    # -------------------------------------------------------------
    # 1. PRIMARY CALIBRATED ROI MESH IMAGE (1194 x 760)
    # -------------------------------------------------------------
    mesh_img = clean_frame.copy()

    # Subtle Coordinate Grid
    grid_overlay = mesh_img.copy()
    for x in range(0, W, 50):
        cv2.line(grid_overlay, (x, 0), (x, H), (140, 175, 195), 1)
        if x % 100 == 0 and x > 0:
            cv2.putText(mesh_img, f"X:{x}", (x + 3, 75), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (180, 215, 235), 1)
    for y in range(0, H, 50):
        cv2.line(grid_overlay, (0, y), (W, y), (140, 175, 195), 1)
        if y % 100 == 0 and y > 60:
            cv2.putText(mesh_img, f"Y:{y}", (8, y - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (180, 215, 235), 1)
    cv2.addWeighted(grid_overlay, 0.18, mesh_img, 0.82, 0, mesh_img)

    # 4 Exact Physical Target Zones specified by user
    target_zones = [
        {
            "id": "ZONE 1A",
            "name": "Valve 1: Left Multiport Backwash Valve",
            "short": "Multiport Valve #1",
            "severity": "CRITICAL",
            "bbox_crop": [480, 240, 570, 315],
            "bbox_native": [775, 260, 865, 335],
            "color": (0, 140, 255),      # Vibrant Orange
            "bg_color": (0, 70, 150),
            "badge_pos": (20, 480),
            "badge_size": (350, 48)
        },
        {
            "id": "ZONE 1B",
            "name": "Valve 2: Right Multiport Backwash Valve",
            "short": "Multiport Valve #2",
            "severity": "CRITICAL",
            "bbox_crop": [575, 245, 665, 320],
            "bbox_native": [870, 265, 960, 340],
            "color": (0, 180, 255),      # Amber
            "bg_color": (0, 90, 160),
            "badge_pos": (20, 535),
            "badge_size": (350, 48)
        },
        {
            "id": "ZONE 2",
            "name": "Main Power Source (Wall Dual Breaker)",
            "short": "Main Power Breaker",
            "severity": "SEVERE",
            "bbox_crop": [700, 165, 765, 235],
            "bbox_native": [995, 185, 1060, 255],
            "color": (0, 30, 235),       # Red
            "bg_color": (0, 15, 140),
            "badge_pos": (620, 95),
            "badge_size": (350, 48)
        },
        {
            "id": "ZONE 3",
            "name": "Yellow Switch (RO Skid Starter / Cutoff)",
            "short": "RO Yellow Switch",
            "severity": "SEVERE",
            "bbox_crop": [850, 415, 905, 485],
            "bbox_native": [1145, 435, 1200, 505],
            "color": (0, 230, 255),      # Bright Yellow
            "bg_color": (20, 130, 150),
            "badge_pos": (780, 520),
            "badge_size": (360, 48)
        }
    ]

    for z in target_zones:
        x1, y1, x2, y2 = z["bbox_crop"]
        col = z["color"]

        # 30px Proximity ring
        draw_dashed_rect(mesh_img, (max(0, x1 - 30), max(0, y1 - 30)), 
                         (min(W, x2 + 30), min(H, y2 + 30)), (0, 255, 255), thickness=1, dash_len=5)

        # Translucent fill
        overlay = mesh_img.copy()
        cv2.rectangle(overlay, (x1, y1), (x2, y2), col, -1)
        cv2.addWeighted(overlay, 0.32, mesh_img, 0.68, 0, mesh_img)

        # Solid bounding box
        cv2.rectangle(mesh_img, (x1, y1), (x2, y2), col, 2, cv2.LINE_AA)

        # Crosshair at center
        cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
        cv2.line(mesh_img, (cx - 7, cy), (cx + 7, cy), (255, 255, 255), 1)
        cv2.line(mesh_img, (cx, cy - 7), (cx, cy + 7), (255, 255, 255), 1)

        # Badge Box
        bx1, by1 = z["badge_pos"]
        bw, bh = z["badge_size"]
        bx2, by2 = bx1 + bw, by1 + bh

        cv2.rectangle(mesh_img, (bx1 + 2, by1 + 2), (bx2 + 2, by2 + 2), (10, 10, 10), -1)
        cv2.rectangle(mesh_img, (bx1, by1), (bx2, by2), z["bg_color"], -1)
        cv2.rectangle(mesh_img, (bx1, by1), (bx2, by2), col, 2, cv2.LINE_AA)

        crop_str = f"Crop: [{x1}, {y1}, {x2}, {y2}] ({x2-x1}x{y2-y1})"
        cv2.putText(mesh_img, f"[{z['id']}] {z['severity']} | {crop_str}", (bx1 + 8, by1 + 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.40, (255, 255, 255), 1, cv2.LINE_AA)
        cv2.putText(mesh_img, z["name"], (bx1 + 8, by1 + 39),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.37, (215, 240, 255), 1, cv2.LINE_AA)

        # Connector line
        anchor = (bx1 + bw // 2, by1 if by1 > cy else by2)
        cv2.line(mesh_img, anchor, (cx, cy), col, 1, cv2.LINE_AA)
        cv2.circle(mesh_img, (cx, cy), 3, (255, 255, 255), -1)

    # Combined Valves Enclosure (Dashed Orange Outline around both valves)
    cv2.rectangle(mesh_img, (475, 235), (670, 325), (0, 140, 255), 1, cv2.LINE_AA)
    cv2.putText(mesh_img, "DUAL MULTIPORT VALVES [480, 240, 665, 320]", (475, 230),
                cv2.FONT_HERSHEY_SIMPLEX, 0.40, (0, 180, 255), 1, cv2.LINE_AA)

    # Top Telemetry Header
    hud = mesh_img.copy()
    cv2.rectangle(hud, (0, 0), (W, 60), (12, 16, 22), -1)
    cv2.addWeighted(hud, 0.88, mesh_img, 0.12, 0, mesh_img)
    cv2.line(mesh_img, (0, 60), (W, 60), (0, 215, 255), 2)
    cv2.putText(mesh_img, "USER-CALIBRATED TARGET EQUIPMENT ROI MESH (CAMERA IPC56)", 
                (20, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 255), 2, cv2.LINE_AA)
    cv2.putText(mesh_img, "Locked to Exact User Physical Markup: [Valve 1, Valve 2, Main Power Breaker, RO Yellow Switch]", 
                (20, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.44, (0, 215, 255), 1, cv2.LINE_AA)

    out_cand = out_dir / "User_Calibrated_Target_Equipment_ROI_Mesh.jpg"
    cv2.imwrite(str(out_cand), mesh_img, [cv2.IMWRITE_JPEG_QUALITY, 96])
    shutil.copy2(str(out_cand), str(brain_dir / "User_Calibrated_Target_Equipment_ROI_Mesh.jpg"))
    print("[OK] Saved User_Calibrated_Target_Equipment_ROI_Mesh.jpg")

    # -------------------------------------------------------------
    # 2. SIDE-BY-SIDE VERIFICATION WITH USER'S MARKUP
    # -------------------------------------------------------------
    if user_img_path.exists():
        user_img = cv2.imread(str(user_img_path))
        # Resize both to identical standard dimension (1024 x 652)
        target_w, target_h = 1024, 652
        u_res = cv2.resize(user_img, (target_w, target_h))
        m_res = cv2.resize(mesh_img, (target_w, target_h))

        # Add side titles
        cv2.rectangle(u_res, (0, 0), (target_w, 40), (10, 10, 20), -1)
        cv2.putText(u_res, "A) USER'S PHYSICAL TARGET SPECIFICATION (RED CIRCLES)", (20, 26),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.60, (100, 100, 255), 2, cv2.LINE_AA)

        cv2.rectangle(m_res, (0, 0), (target_w, 40), (10, 20, 15), -1)
        cv2.putText(m_res, "B) CALIBRATED COMPUTER VISION TARGET BOUNDING BOXES", (20, 26),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.60, (0, 230, 200), 2, cv2.LINE_AA)

        side_by_side = np.hstack([u_res, m_res])
        sb_h, sb_w = side_by_side.shape[:2]

        # Master header
        top_bar = np.zeros((65, sb_w, 3), dtype=np.uint8)
        top_bar[:] = (16, 20, 26)
        cv2.putText(top_bar, "ROI VERIFICATION AUDIT: USER PHYSICAL MARKUP VS. CALIBRATED CV EQUIPMENT MESH", 
                    (30, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.72, (255, 255, 255), 2, cv2.LINE_AA)
        cv2.putText(top_bar, "Dual Multiport Valves | Main Power Source (Wall Breaker) | RO Yellow Emergency Switch", 
                    (30, 52), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (0, 215, 255), 1, cv2.LINE_AA)
        cv2.line(top_bar, (0, 64), (sb_w, 64), (0, 215, 255), 2)

        final_comp = np.vstack([top_bar, side_by_side])
        out_comp = out_dir / "User_Markup_vs_Calibrated_ROI_Comparison.jpg"
        cv2.imwrite(str(out_comp), final_comp, [cv2.IMWRITE_JPEG_QUALITY, 95])
        shutil.copy2(str(out_comp), str(brain_dir / "User_Markup_vs_Calibrated_ROI_Comparison.jpg"))
        print("[OK] Saved User_Markup_vs_Calibrated_ROI_Comparison.jpg")

if __name__ == "__main__":
    main()
