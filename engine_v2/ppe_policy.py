"""
Which PPE is required where: connects the PPE detector to the vision registry and rule engine.

PPE is evaluated only when
  - the "ppe_safety" layer in backend/data/vision_detectors.json is enabled, and
  - at least one enabled REQUIRED_OBJECTS rule in backend/data/vision_rules.json covers the camera and zone.

A rule covers a camera when its camera_ids contain the camera id or "all", and a zone when its zone_ids
contain "all" or the zone. A zone-scoped rule does NOT apply when the zone is unknown (previously the rule
engine applied it everywhere in that case, which is how office cameras ended up requiring hard hats).
Zones are compared case-insensitively against the camera's zone name and any zone ids the caller passes.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Iterable, List, Optional

from .ppe_detector import canonical_item

logger = logging.getLogger(__name__)

PPE_LAYER_ID = "ppe_safety"
_SEVERITY_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}


@dataclass
class PPERequirement:
    required: List[str]
    severity: str = "high"
    cooldown_sec: float = 60.0
    rule_ids: List[str] = field(default_factory=list)

    def to_dict(self):
        return {"required": self.required, "severity": self.severity,
                "cooldown_sec": self.cooldown_sec, "rule_ids": self.rule_ids}


def _layer_enabled(source: str = "live") -> bool:
    try:
        from .vision_registry import get_vision_registry
        layer = get_vision_registry().detectors.get(PPE_LAYER_ID)
        return bool(layer and layer.enabled_for(source))
    except Exception as exc:
        logger.debug("PPE layer lookup failed: %s", exc)
        return False


def ppe_classification_needed() -> bool:
    """False only when PPE_LAZY_CLASSIFY is on AND no enabled PPE rule exists anywhere.

    The RF-DETR pass also runs a DINOv2 feature extractor on every detected head and vest to decide helmet / vest
    verdicts. Those verdicts are only used when a REQUIRED_OBJECTS rule applies, so a site without PPE rules can skip
    the cost (seconds per frame in a crowded room). Any doubt or error means "needed".
    """
    if os.environ.get("PPE_LAZY_CLASSIFY", "").strip().lower() not in ("1", "true", "yes", "on"):
        return True
    try:
        if not (_layer_enabled("live") or _layer_enabled("archive")):
            return False
        from .vision_rules import get_vision_rule_engine
        for rule in get_vision_rule_engine().rules.values():
            if not rule.enabled or rule.rule_type != "REQUIRED_OBJECTS":
                continue
            if rule.target_detector not in (None, "", PPE_LAYER_ID):
                continue
            if {canonical_item(lbl) for lbl in rule.required_labels} - {None}:
                return True
        return False
    except Exception as exc:
        logger.debug("PPE classification check failed, classifying: %s", exc)
        return True


def required_ppe(
    camera_id: str,
    zones: Optional[Iterable[Optional[str]]] = None,
    source: str = "live",
) -> Optional[PPERequirement]:
    """PPE required for a person on this camera (and optionally in these zones), or None if none is.

    `source` is "live" or "archive": each has its own on/off switch on the ppe_safety layer.
    """
    if not camera_id or not _layer_enabled(source):
        return None
    try:
        from .vision_rules import get_vision_rule_engine
        rules = list(get_vision_rule_engine().rules.values())
    except Exception as exc:
        logger.debug("PPE rule lookup failed: %s", exc)
        return None

    zone_keys = {z.strip().lower() for z in (zones or []) if z and str(z).strip()}
    required: set = set()
    severity = "low"
    cooldown = None
    rule_ids: List[str] = []
    for rule in rules:
        if not rule.enabled or rule.rule_type != "REQUIRED_OBJECTS":
            continue
        if rule.target_detector not in (None, "", PPE_LAYER_ID):
            continue
        cams = {c.lower() for c in rule.camera_ids}
        if "all" not in cams and camera_id.lower() not in cams:
            continue
        rule_zones = {z.lower() for z in rule.zone_ids}
        if "all" not in rule_zones and not (zone_keys & rule_zones):
            continue
        items = {canonical_item(lbl) for lbl in rule.required_labels} - {None}
        if not items:
            continue
        required |= items
        rule_ids.append(rule.id)
        if _SEVERITY_RANK.get(rule.severity, 2) > _SEVERITY_RANK.get(severity, 0):
            severity = rule.severity
        cooldown = rule.cooldown_sec if cooldown is None else min(cooldown, rule.cooldown_sec)

    if not required:
        return None
    return PPERequirement(sorted(required), severity, float(cooldown if cooldown is not None else 60.0), rule_ids)
