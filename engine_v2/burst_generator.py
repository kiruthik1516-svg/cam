"""
Sentinel Vision OS - 3-Frame WebP Contact Burst Generator.
Captures the essential kinematics of physical interactions:
  1. Approach (T - 0.5s): Hand moving toward asset
  2. Apex (T = 0.0s): Physical contact / micro-toggle moment
  3. Release (T + 0.5s): Hand retreating after operation

Generates compact WebP bursts (<180 KB) with SHA-256 cryptographic provenance,
eliminating the need to store gigabytes of redundant background video.
"""

import hashlib
from typing import List, Optional, Dict, Any
from pathlib import Path
import cv2
import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_DIR = REPO_ROOT / "incident_evidence_v2"
BURST_DIR = EVIDENCE_DIR / "bursts"
BURST_DIR.mkdir(parents=True, exist_ok=True)


def compute_buffer_sha256(data: bytes) -> str:
    """Computes SHA-256 checksum of raw bytes."""
    return hashlib.sha256(data).hexdigest()


class ContactBurstGenerator:
    """
    Creates lightweight 3-frame WebP forensic burst sequences.
    """

    def __init__(self, output_dir: Optional[Path] = None):
        self.output_dir = output_dir or BURST_DIR
        self.output_dir.mkdir(parents=True, exist_ok=True)

    def generate_burst_strip(
        self,
        session_id: str,
        atom_id: str,
        frames: List[np.ndarray],  # Exactly 3 frames: [Approach, Apex, Release]
        labels: Optional[List[str]] = None,
        quality: int = 80
    ) -> Dict[str, Any]:
        """
        Takes 3 BGR frames [Approach, Apex, Release], adds subtle timestamp/phase watermarks,
        and saves an animated WebP sequence plus a side-by-side verification strip.
        """
        if len(frames) < 3:
            raise ValueError(f"Expected at least 3 frames for contact burst, got {len(frames)}")

        default_labels = ["1. APPROACH", "2. APEX CONTACT", "3. RELEASE"]
        step_labels = labels or default_labels

        annotated_pil_frames = []
        for i, frame in enumerate(frames[:3]):
            h, w = frame.shape[:2]
            vis = frame.copy()

            # Add subtle dark banner at top for label
            cv2.rectangle(vis, (0, 0), (w, 32), (0, 0, 0), -1)
            cv2.putText(
                vis,
                f"{step_labels[i]} | {session_id}",
                (12, 22),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 255) if i == 1 else (255, 255, 255),
                2,
                cv2.LINE_AA
            )

            # Convert BGR -> RGB for PIL
            rgb = cv2.cvtColor(vis, cv2.COLOR_BGR2RGB)
            annotated_pil_frames.append(Image.fromarray(rgb))

        # 1. Save multi-frame animated WebP
        burst_filename = f"BURST_{session_id}_{atom_id}.webp"
        burst_path = self.output_dir / burst_filename

        annotated_pil_frames[0].save(
            str(burst_path),
            format="WEBP",
            save_all=True,
            append_images=annotated_pil_frames[1:],
            duration=[500, 700, 500],  # 500ms Approach, 700ms Apex dwell, 500ms Release
            loop=0,
            quality=quality,
            method=4
        )

        file_bytes = burst_path.read_bytes()
        sha256 = compute_buffer_sha256(file_bytes)
        size_bytes = len(file_bytes)

        # 2. Also save static side-by-side triptych strip for easy PDF/Report rendering
        triptych = np.hstack([cv2.cvtColor(np.array(p), cv2.COLOR_RGB2BGR) for p in annotated_pil_frames])
        triptych_filename = f"STRIP_{session_id}_{atom_id}.jpg"
        triptych_path = self.output_dir / triptych_filename
        cv2.imwrite(str(triptych_path), triptych, [cv2.IMWRITE_JPEG_QUALITY, 85])

        return {
            "burst_file_path": str(burst_path),
            "burst_file_name": burst_filename,
            "strip_file_path": str(triptych_path),
            "strip_file_name": triptych_filename,
            "file_size_bytes": size_bytes,
            "sha256_hash": sha256,
            "duration_total_ms": 1700,
            "frames_count": 3
        }


# Global generator instance
burst_generator = ContactBurstGenerator()
