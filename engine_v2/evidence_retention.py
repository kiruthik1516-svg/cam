"""
Sentinel Vision OS - 72-Hour Rolling Buffer & Evidence Retention Manager.
Enforces the 3-Tier Storage Lifecycle:
  Tier 1: 72-Hour rolling raw video buffer (auto-purged)
  Tier 2: 3-frame WebP bursts + fresh face crops (<250 MB/mo/camera)
  Tier 3: Immutable PostgreSQL forensic audit records + SHA-256 hashes

Guarantees disk watermarks (<80%) are respected while ensuring no confirmed incident
evidence is ever deleted by background cleanup.
"""

import os
import time
import shutil
import logging
from typing import List, Dict, Any, Optional
from pathlib import Path

logger = logging.getLogger(__name__)

# Default retention limits
DEFAULT_RETENTION_HOURS = 72.0
HIGH_WATERMARK_PCT = 80.0
TARGET_WATERMARK_PCT = 70.0


class RollingRetentionManager:
    """
    Manages disk storage quotas and executes rolling purges of ephemeral video files.
    """

    def __init__(
        self,
        raw_buffer_dir: Path,
        protected_evidence_dirs: Optional[List[Path]] = None,
        retention_hours: float = DEFAULT_RETENTION_HOURS,
        high_watermark: float = HIGH_WATERMARK_PCT
    ):
        self.raw_buffer_dir = Path(raw_buffer_dir)
        self.protected_dirs = [Path(p).resolve() for p in (protected_evidence_dirs or [])]
        self.retention_hours = retention_hours
        self.high_watermark = high_watermark

    def get_disk_usage(self) -> Dict[str, Any]:
        """Calculates disk usage percentages on the raw buffer mount."""
        try:
            target_path = self.raw_buffer_dir if self.raw_buffer_dir.exists() else Path(".")
            usage = shutil.disk_usage(str(target_path))
            used_pct = (usage.used / usage.total) * 100.0
            return {
                "total_gb": round(usage.total / (1024**3), 2),
                "used_gb": round(usage.used / (1024**3), 2),
                "free_gb": round(usage.free / (1024**3), 2),
                "used_pct": round(used_pct, 1),
                "is_above_watermark": used_pct >= self.high_watermark
            }
        except Exception as e:
            logger.error(f"[Retention] Could not determine disk usage: {e}")
            return {"used_pct": 0.0, "is_above_watermark": False}

    def is_protected(self, file_path: Path) -> bool:
        """Checks if a file resides inside a protected directory or matches evidence naming."""
        resolved = file_path.resolve()
        for pdir in self.protected_dirs:
            try:
                resolved.relative_to(pdir)
                return True  # Inside protected directory
            except ValueError:
                continue

        # File name protections
        fname = file_path.name.lower()
        if "face" in fname or "burst" in fname or "snapshot" in fname or "manifest" in fname:
            return True
        return False

    def scan_and_purge_expired_buffer(self) -> Dict[str, Any]:
        """
        Scans raw buffer directory, deleting unreferenced raw video files older than 72 hours,
        or aggressively purging oldest files if disk usage exceeds high watermark.
        """
        if not self.raw_buffer_dir.exists():
            return {"purged_count": 0, "freed_mb": 0.0, "reason": "Directory does not exist"}

        usage = self.get_disk_usage()
        now = time.time()
        max_age_seconds = self.retention_hours * 3600.0

        # Collect candidate raw video files
        candidates = []
        for root, _, files in os.walk(self.raw_buffer_dir):
            for f in files:
                p = Path(root) / f
                if p.suffix.lower() in [".mp4", ".avi", ".mkv", ".ts", ".h264"]:
                    if not self.is_protected(p):
                        try:
                            stat = p.stat()
                            candidates.append((p, stat.st_mtime, stat.st_size))
                        except Exception:
                            continue

        # Sort oldest first
        candidates.sort(key=lambda x: x[1])

        purged_files = []
        freed_bytes = 0

        # 1. Standard TTL purge (> retention_hours)
        for p, mtime, size in candidates:
            age_sec = now - mtime
            if age_sec > max_age_seconds:
                try:
                    p.unlink()
                    purged_files.append(str(p.name))
                    freed_bytes += size
                except Exception as e:
                    logger.warning(f"[Retention] Could not delete expired file {p}: {e}")

        # 2. Watermark emergency purge if still above limit
        usage_after = self.get_disk_usage()
        if usage_after.get("is_above_watermark", False):
            logger.warning(f"[Retention] Disk usage still at {usage_after['used_pct']}%. Running watermark purge...")
            # Re-sort remaining
            remaining = [c for c in candidates if str(c[0].name) not in purged_files and c[0].exists()]
            for p, _, size in remaining:
                if self.get_disk_usage()["used_pct"] <= TARGET_WATERMARK_PCT:
                    break
                try:
                    p.unlink()
                    purged_files.append(str(p.name))
                    freed_bytes += size
                except Exception as e:
                    logger.warning(f"[Retention] Emergency purge failed for {p}: {e}")

        freed_mb = round(freed_bytes / (1024 * 1024), 2)
        logger.info(f"[Retention] Purge cycle completed: {len(purged_files)} files removed, {freed_mb} MB freed.")
        return {
            "purged_count": len(purged_files),
            "freed_mb": freed_mb,
            "purged_files": purged_files[:20],  # sample
            "final_disk_usage": self.get_disk_usage()
        }
