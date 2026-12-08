"""
Fast Benchmark Evaluation Suite for PPE & Safety Equipment Detection across Test Videos.
Evaluates compliance rate, helmet/vest detection frequency, and inference throughput.
"""

import sys
import time
from pathlib import Path
import cv2

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from engine_v2.ppe_detector import get_ppe_detector

TEST_VIDEOS_DIR = REPO_ROOT / "incident_evidence_v2" / "test_videos"


def evaluate_all_videos(sample_count: int = 15):
    video_files = sorted(list(TEST_VIDEOS_DIR.glob("*.mp4")))
    if not video_files:
        print(f"No .mp4 files found in {TEST_VIDEOS_DIR}", flush=True)
        return

    print("=" * 86, flush=True)
    print(f"  PPE DETECTION EVALUATION BENCHMARK: {len(video_files)} TEST VIDEOS", flush=True)
    print("=" * 86, flush=True)
    print(f"{'Video File':<22} | {'Res':<9} | {'Tested':<7} | {'Hat %':<7} | {'Vest %':<7} | {'Compliant %':<11} | {'Time (s)':<8}", flush=True)
    print("-" * 86, flush=True)

    detector = get_ppe_detector()
    total_processed_frames = 0
    t0_suite = time.time()

    for vf in video_files:
        cap = cv2.VideoCapture(str(vf))
        if not cap.isOpened():
            print(f"{vf.name:<22} | FAILED TO OPEN", flush=True)
            continue

        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        total_f = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))

        # Uniformly sample frames
        sample_indices = [int(i * (total_f - 1) / max(1, sample_count - 1)) for i in range(sample_count)]

        hat_hits = 0
        vest_hits = 0
        compliant_hits = 0
        tested_frames = 0

        t0_vid = time.time()
        for s_idx in sample_indices:
            cap.set(cv2.CAP_PROP_POS_FRAMES, s_idx)
            ret, frame = cap.read()
            if not ret or frame is None:
                continue

            tested_frames += 1
            res = detector.evaluate_person_ppe(frame, (0, 0, w, h))
            if res.wearing_helmet:
                hat_hits += 1
            if res.wearing_vest:
                vest_hits += 1
            if res.compliant:
                compliant_hits += 1

        cap.release()
        dur_vid = max(0.001, time.time() - t0_vid)
        total_processed_frames += tested_frames

        hat_pct = (hat_hits / max(1, tested_frames)) * 100
        vest_pct = (vest_hits / max(1, tested_frames)) * 100
        comp_pct = (compliant_hits / max(1, tested_frames)) * 100

        print(f"{vf.name:<22} | {w}x{h:<4} | {tested_frames:<7} | {hat_pct:>5.1f}% | {vest_pct:>5.1f}% | {comp_pct:>10.1f}% | {dur_vid:>6.2f}s", flush=True)

    total_time = max(0.001, time.time() - t0_suite)
    overall_fps = total_processed_frames / total_time
    print("-" * 86, flush=True)
    print(f"Benchmark Complete: {total_processed_frames} keyframes evaluated in {total_time:.2f}s ({overall_fps:.1f} FPS)", flush=True)
    print("=" * 86, flush=True)


if __name__ == "__main__":
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    evaluate_all_videos(sample_count=count)
