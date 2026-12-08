"""
Per-person (per-track) PPE verdict from many single-frame checks.

Single frames are noisy: the PPE model answers "can't tell" on most frames, and it almost never reports
"NO-Safety Vest" even for people without one. Over a track the evidence is much clearer, so the verdict per
item is:

  present (True)      seen in at least `min_yes` checks and at least as often as explicitly reported missing
  missing (False)     the model explicitly reported it missing in at least 2 checks, more often than present
  possibly missing    never seen in `absence_min_visible_evals` checks where that body part was clearly visible,
                      while the model did decide another item for this person (so it could see them well).
                      Only for items in `absence_items` (default: vest).
  can't tell (None)   otherwise

"Possibly missing" never makes the person non-compliant (compliant stays None): it is reported separately
as a possible violation for review. Measured on the two test videos (2026-11-19), it marks both people
without vests and none of the three with vests; it has not yet been measured on our own cameras.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional

from .ppe_detector import PPE_ITEMS, PPESafetyStatus, compliance_for


@dataclass
class ItemEvidence:
    yes: int = 0
    no: int = 0
    unknown: int = 0
    visible: int = 0            # checks where the body part for this item was visible
    best_conf: float = 0.0

    def to_dict(self):
        return {"yes": self.yes, "no": self.no, "unknown": self.unknown, "visible": self.visible,
                "best_conf": round(self.best_conf, 3)}


@dataclass
class TrackPPEVerdict:
    items: Dict[str, Optional[bool]]
    compliant: Optional[bool]
    required: List[str]
    missing: List[str]
    undetermined: List[str]
    possibly_missing: List[str]
    evaluations: int
    evidence: Dict[str, Dict[str, int]] = field(default_factory=dict)

    @property
    def possible_violation(self) -> bool:
        return self.compliant is not False and bool(self.possibly_missing)

    def to_dict(self):
        return {
            "wearing_helmet": self.items.get("helmet"), "wearing_vest": self.items.get("vest"),
            "wearing_mask": self.items.get("mask"), "wearing_gloves": self.items.get("gloves"),
            "compliant": self.compliant, "required_equipment": self.required,
            "missing_equipment": self.missing, "undetermined_equipment": self.undetermined,
            "possibly_missing": self.possibly_missing, "possible_violation": self.possible_violation,
            "evaluations": self.evaluations, "evidence": self.evidence,
        }


class TrackPPE:
    def __init__(self, required: Iterable[str], absence_items: Iterable[str] = ("vest",),
                 absence_min_visible_evals: int = 6, min_yes: int = 2):
        self.required = sorted(set(required))
        self.absence_items = {a for a in absence_items}
        self.absence_min_visible_evals = absence_min_visible_evals
        self.min_yes = min_yes
        self.evidence: Dict[str, ItemEvidence] = {i: ItemEvidence() for i in PPE_ITEMS}
        self.evaluations = 0

    def add(self, status: PPESafetyStatus, visible: Dict[str, bool]) -> None:
        """One single-frame check. `visible[item]` says whether the body part for that item could be seen."""
        self.evaluations += 1
        for item in PPE_ITEMS:
            ev = self.evidence[item]
            v = status.item(item)
            if visible.get(item, True):
                ev.visible += 1
            if v is True:
                ev.yes += 1
                ev.best_conf = max(ev.best_conf, float(status.confidence_scores.get(item, 0.0)))
            elif v is False:
                ev.no += 1
            else:
                ev.unknown += 1

    def verdict(self) -> TrackPPEVerdict:
        items: Dict[str, Optional[bool]] = {}
        for item, ev in self.evidence.items():
            need_yes = self.min_yes if self.evaluations >= 4 else 1
            if ev.yes >= need_yes and ev.yes >= ev.no:
                items[item] = True
            elif ev.no >= 2 and ev.no > ev.yes:
                items[item] = False
            else:
                items[item] = None
        decided_any = {i for i, v in items.items() if v is not None}
        possibly = sorted(
            i for i in self.required
            if i in self.absence_items and items.get(i) is None and self.evidence[i].yes == 0
            and self.evidence[i].visible >= self.absence_min_visible_evals
            and (decided_any - {i})
        )
        compliant, missing, undetermined = compliance_for(items, self.required)
        return TrackPPEVerdict(items=items, compliant=compliant, required=self.required, missing=missing,
                               undetermined=undetermined, possibly_missing=possibly, evaluations=self.evaluations,
                               evidence={i: e.to_dict() for i, e in self.evidence.items() if i in self.required or e.yes or e.no})
