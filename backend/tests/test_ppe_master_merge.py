"""scripts/ppe_master: dataset merging into the unified PPE class scheme."""
import json
import sys
from pathlib import Path

import cv2
import numpy as np
import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "ppe_master"))

import merge_datasets as md  # noqa: E402
from prelabel import to_unified  # noqa: E402


def _dataset(root: Path, names, items):
    """items: list of (split, stem, pixel_value, label_lines)."""
    (root).mkdir(parents=True)
    (root / "data.yaml").write_text(yaml.safe_dump({"names": names}))
    for split, stem, value, lines in items:
        (root / split / "images").mkdir(parents=True, exist_ok=True)
        (root / split / "labels").mkdir(parents=True, exist_ok=True)
        img = np.zeros((64, 64, 3), np.uint8)
        cv2.rectangle(img, (value % 50, 5), (value % 50 + 10, 30), (255, 255, 255), -1)  # distinct content per value
        cv2.imwrite(str(root / split / "images" / f"{stem}.jpg"), img)
        (root / split / "labels" / f"{stem}.txt").write_text("\n".join(lines))
    return root


def test_merge_remaps_dedupes_and_splits(tmp_path):
    # Source A: construction-site style names, dict names in data.yaml
    a = _dataset(tmp_path / "a", {0: "Hardhat", 1: "NO-Safety Vest", 2: "Safety Cone", 3: "Person"}, [
        ("train", "a1", 3, ["0 0.5 0.2 0.1 0.1", "1 0.5 0.6 0.2 0.3", "2 0.1 0.9 0.05 0.05"]),
        ("valid", "a2", 17, ["3 0.5 0.5 0.4 0.9"]),
        ("train", "a3", 29, ["2 0.1 0.9 0.05 0.05"]),          # only a cone -> no PPE boxes -> skipped
    ])
    # Source B: other naming, plus an exact duplicate of a1
    b = _dataset(tmp_path / "b", ["no_helmet", "vest", "shoes"], [
        ("train", "b1", 41, ["0 0.4 0.2 0.1 0.1", "1 0.4 0.6 0.2 0.3", "2 0.4 0.95 0.1 0.05"]),
        ("train", "dup_of_a1", 3, ["0 0.5 0.2 0.1 0.1"]),
    ])
    out = tmp_path / "out"
    stats = md.merge({"a": a, "b": b}, out)

    names = md.load_scheme()["names"]
    assert stats["duplicates_skipped"] == 1 and stats["empty_skipped"] == 1
    assert stats["sources"]["a"]["class_map"] == {"Hardhat": "helmet", "NO-Safety Vest": "no_vest", "Person": "person"}
    a1 = (out / "labels" / "train" / "a__a1.txt").read_text().split("\n")
    assert a1[0].split()[0] == str(names.index("helmet")) and a1[1].split()[0] == str(names.index("no_vest"))
    assert len([l for l in a1 if l]) == 2                                   # cone dropped
    assert (out / "images" / "val" / "a__a2.jpg").exists()                 # source "valid" -> val
    b1 = [l.split()[0] for l in (out / "labels" / "train" / "b__b1.txt").read_text().split("\n") if l]
    assert b1 == [str(names.index(n)) for n in ("no_helmet", "vest", "boots")]
    data = yaml.safe_load((out / "data.yaml").read_text())
    assert data["names"][names.index("no_vest")] == "no_vest"
    assert json.loads((out / "stats.json").read_text())["totals"]["helmet"] == 1


def test_source_overrides_resolve_ambiguous_names(tmp_path):
    s = _dataset(tmp_path / "shel", ["head", "helmet"], [("train", "s1", 5, ["0 0.5 0.2 0.1 0.1", "1 0.3 0.2 0.1 0.1"])])
    stats = md.merge({"shel5k": s}, tmp_path / "out")
    assert stats["sources"]["shel5k"]["class_map"] == {"head": "no_helmet", "helmet": "helmet"}


def test_current_model_classes_map_into_unified_scheme():
    hexmon = {0: 'Fall-Detected', 1: 'Gloves', 2: 'Goggles', 3: 'Hardhat', 4: 'Ladder', 5: 'Mask', 6: 'NO-Gloves',
              7: 'NO-Goggles', 8: 'NO-Hardhat', 9: 'NO-Mask', 10: 'NO-Safety Vest', 11: 'Person', 12: 'Safety Cone',
              13: 'Safety Vest'}
    scheme = md.load_scheme()
    m = {hexmon[k]: scheme["names"][v] for k, v in to_unified(hexmon, scheme).items()}
    assert m == {"Gloves": "gloves", "Goggles": "goggles", "Hardhat": "helmet", "Mask": "mask", "NO-Gloves": "no_gloves",
                 "NO-Goggles": "no_goggles", "NO-Hardhat": "no_helmet", "NO-Mask": "no_mask",
                 "NO-Safety Vest": "no_vest", "Person": "person", "Safety Vest": "vest"}
