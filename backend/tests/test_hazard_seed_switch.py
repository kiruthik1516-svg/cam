"""HAZARD_SEED_DEFAULTS switch: demo hazard zones on the camera named "lab" can be turned off."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine_v2.pest_hazard_engine import HazardEngineManager


def test_lab_engine_is_seeded_by_default(monkeypatch):
    monkeypatch.delenv("HAZARD_SEED_DEFAULTS", raising=False)
    eng = HazardEngineManager().get_engine("lab")
    assert {"TRENCH_EAST", "CLEAN_ROOM_BAY", "PERIMETER_WALL_NORTH"} <= set(eng.zones)


def test_seed_can_be_turned_off(monkeypatch):
    for value in ("0", "false", "off", "no"):
        monkeypatch.setenv("HAZARD_SEED_DEFAULTS", value)
        assert HazardEngineManager().get_engine("lab").zones == {}


def test_other_cameras_are_never_seeded(monkeypatch):
    monkeypatch.delenv("HAZARD_SEED_DEFAULTS", raising=False)
    assert HazardEngineManager().get_engine("lab-bay-b").zones == {}
