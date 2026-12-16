"""Tiled person search gives the same people as before, with the pieces searched side by side."""
import threading

import numpy as np

from engine_v2 import pose_onnx


def test_tiles_run_at_once_and_map_back_to_picture_coordinates():
    started = threading.Barrier(2, timeout=10)     # two searches must be running at the same time
    threads = set()

    def predict(img, conf):
        threads.add(threading.get_ident())
        h, w = img.shape[:2]
        if (w, h) == (640, 360):
            return []
        try:
            started.wait()
        except threading.BrokenBarrierError:
            pass
        kpts = np.zeros((17, 3), np.float32)
        return [pose_onnx.PersonPose((10.0, 10.0, 30.0, 60.0), 0.9, kpts)]

    people = pose_onnx.detect_tiled(predict, np.zeros((360, 640, 3), np.uint8), (2, 2), 0.2, 0.35)
    assert len(threads) >= 2
    assert not started.broken
    corners = sorted((round(p.box[0]), round(p.box[1])) for p in people)
    assert len(corners) == 4                       # one person from each tile, moved to where the tile was
    assert corners[0] == (10, 10) and corners[-1][0] > 200 and corners[-1][1] > 100
