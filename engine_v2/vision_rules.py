"""
Sentinel Vision OS - Dynamic Rule & Policy Engine.
Evaluates multi-model detections against zone and camera safety/compliance policies.
"""

from __future__ import annotations
import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Set

from .vision_registry import DetectedObject

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
RULES_FILE = REPO_ROOT / "backend" / "data" / "vision_rules.json"


@dataclass
class RuleViolation:
    rule_id: str
    rule_name: str
    severity: str  # "critical", "high", "medium", "low"
    reason: str
    camera_id: str
    zone_id: Optional[str]
    missing_labels: List[str] = field(default_factory=list)
    violating_labels: List[str] = field(default_factory=list)
    person_id: Optional[str] = None
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "severity": self.severity,
            "reason": self.reason,
            "camera_id": self.camera_id,
            "zone_id": self.zone_id,
            "missing_labels": self.missing_labels,
            "violating_labels": self.violating_labels,
            "person_id": self.person_id,
            "timestamp": self.timestamp,
        }


@dataclass
class VisionRule:
    id: str
    name: str
    description: str
    camera_ids: List[str]
    zone_ids: List[str]
    rule_type: str  # "REQUIRED_OBJECTS", "PROHIBITED_OBJECTS", "HAZARD_PRESENCE"
    target_detector: Optional[str] = None
    required_labels: List[str] = field(default_factory=list)
    prohibited_labels: List[str] = field(default_factory=list)
    hazard_labels: List[str] = field(default_factory=list)
    severity: str = "high"
    cooldown_sec: float = 10.0
    enabled: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "camera_ids": self.camera_ids,
            "zone_ids": self.zone_ids,
            "rule_type": self.rule_type,
            "target_detector": self.target_detector,
            "required_labels": self.required_labels,
            "prohibited_labels": self.prohibited_labels,
            "hazard_labels": self.hazard_labels,
            "severity": self.severity,
            "cooldown_sec": self.cooldown_sec,
            "enabled": self.enabled,
        }


class VisionRuleEngine:
    """
    Evaluates real-time detections against active multi-model safety policies.
    Maintains debounced temporal alert cooldowns.
    """

    def __init__(self, config_file: Path = RULES_FILE):
        self.config_file = config_file
        self.rules: Dict[str, VisionRule] = {}
        self._last_alert_time: Dict[str, float] = {}  # cooldown cache
        self._confirm_hits: Dict[str, List[float]] = {}  # temporal confirmation buffer for moderate conf detections
        self.load_rules()

    def load_rules(self) -> None:
        """Loads vision rules from JSON configuration."""
        if not self.config_file.exists():
            return
        try:
            with open(self.config_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.rules.clear()
            for r in data:
                rule = VisionRule(**r)
                self.rules[rule.id] = rule
            logger.info(f"[VisionRuleEngine] Loaded {len(self.rules)} active vision rules.")
        except Exception as e:
            logger.error(f"[VisionRuleEngine] Error loading rules: {e}")

    def save_rules(self) -> None:
        """Saves vision rules to JSON disk file."""
        try:
            self.config_file.parent.mkdir(parents=True, exist_ok=True)
            data = [r.to_dict() for r in self.rules.values()]
            with open(self.config_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"[VisionRuleEngine] Failed saving rules: {e}")

    def evaluate(
        self,
        camera_id: str,
        zone_id: Optional[str],
        detected_objects: List[DetectedObject],
        person_id: Optional[str] = None,
        now: Optional[float] = None,
        exclude_target_detectors: Optional[Sequence[str]] = None,
        source: str = "live",
    ) -> List[RuleViolation]:
        """
        Evaluates a set of detections against all applicable rules for a camera/zone.
        Returns triggered violations that have passed cooldown debounce.
        """
        if now is None:
            now = time.time()

        violations: List[RuleViolation] = []
        excluded = set(exclude_target_detectors or ())

        for rule in self.rules.values():
            if not rule.enabled:
                continue
            if rule.target_detector and rule.target_detector in excluded:
                continue

            # Check Camera Scope
            if "all" not in rule.camera_ids and camera_id not in rule.camera_ids:
                continue

            # Check Zone Scope (a zone-scoped rule never applies when the zone is unknown)
            if "all" not in rule.zone_ids and (not zone_id or zone_id not in rule.zone_ids):
                continue

            # Scope label matching to rule's target_detector when specified so one layer cannot satisfy/pollute another.
            scoped_objects = (
                [obj for obj in detected_objects if obj.detector_id == rule.target_detector]
                if rule.target_detector
                else detected_objects
            )
            rule_labels: Set[str] = {obj.label.lower() for obj in scoped_objects}

            # -------------------------------------------------------------
            # Policy 1: REQUIRED_OBJECTS (e.g., must wear helmet and vest)
            # -------------------------------------------------------------
            if rule.rule_type == "REQUIRED_OBJECTS":
                if rule.target_detector and not scoped_objects:
                    # Skip REQUIRED_OBJECTS rules tied to a detector when that detector had no detections in this pass.
                    continue
                missing = [req for req in rule.required_labels if req.lower() not in rule_labels]
                if missing:
                    cooldown_key = f"{rule.id}:{source}:{camera_id}:{zone_id or 'all'}:{person_id or 'anon'}"
                    last_time = self._last_alert_time.get(cooldown_key, -1e18)
                    if (now - last_time) >= rule.cooldown_sec:
                        self._last_alert_time[cooldown_key] = now
                        violations.append(RuleViolation(
                            rule_id=rule.id,
                            rule_name=rule.name,
                            severity=rule.severity,
                            reason=f"Missing Required Safety Equipment: {', '.join(missing).title()}",
                            camera_id=camera_id,
                            zone_id=zone_id,
                            missing_labels=missing,
                            person_id=person_id,
                            timestamp=now,
                        ))

            # -------------------------------------------------------------
            # Policy 2: PROHIBITED_OBJECTS (e.g., no phones in control area)
            # -------------------------------------------------------------
            elif rule.rule_type == "PROHIBITED_OBJECTS":
                found = [pro for pro in rule.prohibited_labels if pro.lower() in rule_labels]
                if found:
                    found_set = {f.lower() for f in found}
                    max_conf = max(
                        (float(obj.confidence) for obj in scoped_objects if obj.label.lower() in found_set),
                        default=1.0,
                    )
                    cooldown_key = f"{rule.id}:{source}:{camera_id}:{zone_id or 'all'}:{person_id or 'anon'}"
                    hits = [t for t in self._confirm_hits.get(cooldown_key, []) if (now - t) <= 4.0]
                    hits.append(now)
                    self._confirm_hits[cooldown_key] = hits[-5:]
                    if max_conf < 0.72 and len(hits) < 2:
                        continue

                    last_time = self._last_alert_time.get(cooldown_key, -1e18)
                    if (now - last_time) >= rule.cooldown_sec:
                        self._last_alert_time[cooldown_key] = now
                        self._confirm_hits.pop(cooldown_key, None)
                        violations.append(RuleViolation(
                            rule_id=rule.id,
                            rule_name=rule.name,
                            severity=rule.severity,
                            reason=f"Prohibited Object Violation: {', '.join(found).title()} Detected",
                            camera_id=camera_id,
                            zone_id=zone_id,
                            violating_labels=found,
                            person_id=person_id,
                            timestamp=now,
                        ))

            # -------------------------------------------------------------
            # Policy 3: HAZARD_PRESENCE (e.g., optical smoke plume / fire)
            # -------------------------------------------------------------
            elif rule.rule_type == "HAZARD_PRESENCE":
                hazards = [h for h in rule.hazard_labels if h.lower() in rule_labels]
                if hazards:
                    cooldown_key = f"{rule.id}:{source}:{camera_id}:{zone_id or 'all'}"
                    last_time = self._last_alert_time.get(cooldown_key, -1e18)
                    if (now - last_time) >= rule.cooldown_sec:
                        self._last_alert_time[cooldown_key] = now
                        violations.append(RuleViolation(
                            rule_id=rule.id,
                            rule_name=rule.name,
                            severity=rule.severity,
                            reason=f"Hazard Sighting: {', '.join(hazards).upper()} Confirmed",
                            camera_id=camera_id,
                            zone_id=zone_id,
                            violating_labels=hazards,
                            timestamp=now,
                        ))

        return violations

    def upsert_rule(self, rule_data: Dict[str, Any]) -> Tuple[bool, str]:
        """Adds or updates a vision policy rule."""
        try:
            rule = VisionRule(**rule_data)
            self.rules[rule.id] = rule
            self.save_rules()
            return True, f"Rule '{rule.name}' saved successfully."
        except Exception as e:
            return False, f"Error saving rule: {str(e)}"

    def delete_rule(self, rule_id: str) -> Tuple[bool, str]:
        """Deletes a rule by ID."""
        if rule_id not in self.rules:
            return False, f"Rule '{rule_id}' not found."
        del self.rules[rule_id]
        self.save_rules()
        return True, f"Rule '{rule_id}' removed."


# Global singleton rule engine
_global_rule_engine: Optional[VisionRuleEngine] = None


def get_vision_rule_engine() -> VisionRuleEngine:
    global _global_rule_engine
    if _global_rule_engine is None:
        _global_rule_engine = VisionRuleEngine()
    return _global_rule_engine
