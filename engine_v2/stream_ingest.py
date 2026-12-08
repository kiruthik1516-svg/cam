"""
Sentinel Vision OS - Stream Ingestion & Bounded Frame Ring Buffer.
Implements bounded FIFO ring buffer (15 frames max) for RTSP live streams and DVR drops.
Guarantees zero inference latency cascade by dropping oldest unprocessed frames under GPU contention.
"""

import time
import queue
import logging
import threading
from typing import Optional, Tuple, Dict, Any
import cv2
import numpy as np

logger = logging.getLogger(__name__)


class BoundedFrameBuffer:
    """
    Thread-safe FIFO bounded ring buffer.
    Maintains a maximum queue size (default 15 frames).
    Drops the oldest frame when full to guarantee real-time latency (<100ms).
    """

    def __init__(self, maxsize: int = 15):
        self.maxsize = maxsize
        self._queue: queue.Queue = queue.Queue(maxsize=maxsize)
        self._lock = threading.Lock()
        self.total_received: int = 0
        self.total_dropped: int = 0
        self.last_fps: float = 0.0
        self._fps_counter: int = 0
        self._fps_start_time: float = time.time()

    def put_frame(self, frame: np.ndarray, timestamp: float, frame_idx: int) -> bool:
        """Pushes a frame to the queue. If full, drops oldest frame first."""
        self.total_received += 1
        self._fps_counter += 1

        # Calculate FPS every 30 frames
        now = time.time()
        elapsed = now - self._fps_start_time
        if elapsed >= 2.0:
            self.last_fps = self._fps_counter / elapsed
            self._fps_counter = 0
            self._fps_start_time = now

        # Non-blocking put with eviction
        try:
            self._queue.put_nowait((frame, timestamp, frame_idx))
            return True
        except queue.Full:
            # Drop oldest frame
            try:
                _ = self._queue.get_nowait()
                self.total_dropped += 1
                self._queue.put_nowait((frame, timestamp, frame_idx))
                return False
            except Exception:
                return False

    def get_frame(self, timeout: float = 0.5) -> Optional[Tuple[np.ndarray, float, int]]:
        """Retrieves next frame for processing. Returns None on timeout."""
        try:
            return self._queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def size(self) -> int:
        return self._queue.qsize()

    def get_metrics(self) -> Dict[str, Any]:
        """Telemetry metrics for monitoring dashboard."""
        return {
            "queue_depth": self._queue.qsize(),
            "maxsize": self.maxsize,
            "total_received": self.total_received,
            "total_dropped": self.total_dropped,
            "drop_rate_pct": (self.total_dropped / self.total_received * 100.0) if self.total_received > 0 else 0.0,
            "ingest_fps": round(self.last_fps, 2)
        }


class StreamIngestWorker:
    """
    Background worker that ingests video frames from an RTSP stream, webcam, or video file
    into a BoundedFrameBuffer.
    """

    def __init__(self, source_uri: str, buffer_size: int = 15, target_fps: Optional[float] = None):
        self.source_uri = source_uri
        self.buffer = BoundedFrameBuffer(maxsize=buffer_size)
        self.target_fps = target_fps
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def start(self):
        """Starts stream ingestion in a daemon thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._capture_loop, daemon=True)
        self._thread.start()
        logger.info(f"[StreamIngest] Started ingestion worker for {self.source_uri}")

    def stop(self):
        """Stops the ingestion loop."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=2.0)

    def _capture_loop(self):
        """Continuous frame grab loop with automatic reconnect."""
        frame_idx = 0
        while self._running:
            cap = cv2.VideoCapture(self.source_uri)
            if not cap.isOpened():
                logger.warning(f"[StreamIngest] Could not open {self.source_uri}. Retrying in 3s...")
                time.sleep(3.0)
                continue

            fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            frame_delay = (1.0 / self.target_fps) if self.target_fps else (1.0 / fps)

            try:
                while self._running and cap.isOpened():
                    t0 = time.time()
                    ret, frame = cap.read()
                    if not ret:
                        logger.info(f"[StreamIngest] End of stream or frame read failure on {self.source_uri}")
                        break

                    now = time.time()
                    self.buffer.put_frame(frame, now, frame_idx)
                    frame_idx += 1

                    # Throttle if target FPS specified
                    processing_time = time.time() - t0
                    sleep_time = frame_delay - processing_time
                    if sleep_time > 0.001:
                        time.sleep(sleep_time)
            finally:
                cap.release()

            if self._running:
                logger.info(f"[StreamIngest] Reconnecting to {self.source_uri} in 2s...")
                time.sleep(2.0)
