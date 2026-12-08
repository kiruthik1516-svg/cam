"""PPE detection: detector semantics, policy wiring, schema patch, ingestion, alerts and access control."""

import json
import os
import sys
import uuid
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from fastapi.testclient import TestClient

from auth import create_access_token
from config import IST
from main import app
from engine_v2 import ppe_detector as ppe
from engine_v2 import ppe_policy, vision_registry, vision_rules

client = TestClient(app)
EDGE = {"X-API-Key": os.environ["EDGE_API_KEY"]}


def _hdr(role):
    return {"Authorization": "Bearer " + create_access_token({"sub": f"{role}_ppe", "role": role})}


# ---------------------------------------------------------------- synthetic people

def _person(bg, shirt, hat=None, vest=None):
    img = np.full((300, 120, 3), bg, np.uint8)
    cv2.circle(img, (60, 45), 22, (150, 170, 200), -1)
    cv2.rectangle(img, (25, 70), (95, 210), shirt, -1)
    if hat is not None:
        cv2.ellipse(img, (60, 30), (26, 18), 0, 180, 360, hat, -1)
    if vest is not None:
        cv2.rectangle(img, (30, 75), (90, 200), vest, -1)
    return img


BOX = (0, 0, 120, 300)
MODEL_FILE = ppe.MODELS_DIR / "ppe_yolov8m.onnx"


@pytest.fixture(autouse=True)
def _no_real_model_by_default(monkeypatch, request):
    """Heuristic tests run without the ONNX model; tests marked 'real_model' opt back in."""
    if "real_model" not in request.keywords:
        monkeypatch.setenv("PPE_MODEL_DISABLED", "1")


# ---------------------------------------------------------------- detector

@pytest.mark.parametrize("label,expected", [
    ("Hardhat", ("helmet", True)), ("NO-Hardhat", ("helmet", False)), ("no_helmet", ("helmet", False)),
    ("Safety Vest", ("vest", True)), ("NO-Safety Vest", ("vest", False)), ("nohelmet", ("helmet", False)),
    ("Mask", ("mask", True)), ("NO-Mask", ("mask", False)), ("gloves", ("gloves", True)),
    ("Person", (None, False)), ("jacket", (None, False)),
])
def test_model_labels_understand_negative_classes(label, expected):
    assert ppe.classify_model_label(label) == expected


def test_compliance_is_tri_state():
    assert ppe.compliance_for({"helmet": True, "vest": True}, ["helmet", "vest"])[0] is True
    assert ppe.compliance_for({"helmet": False, "vest": None}, ["helmet", "vest"]) == (False, ["helmet"], ["vest"])
    assert ppe.compliance_for({"helmet": None, "vest": True}, ["helmet", "vest"]) == (None, [], ["helmet"])


def test_white_wall_is_not_a_helmet_by_default():
    det = ppe.PPEDetector()
    res = det.evaluate_person_ppe(_person((235, 235, 235), (60, 40, 30)), BOX, required_equipment=["helmet", "vest"])
    assert res.wearing_helmet is None          # helmet colour heuristic is off: undetermined, not "present"
    assert res.wearing_vest is None            # no hi-vis colour is not evidence of "no vest"
    assert res.compliant is None and res.missing_equipment == []
    assert res.undetermined_equipment == ["helmet", "vest"]


def test_colour_check_is_positive_only_and_orange_only_by_default(monkeypatch):
    det = ppe.PPEDetector()
    lime_shirt = _person((90, 90, 90), (40, 255, 200))         # ordinary yellow-green clothing
    assert det.evaluate_person_ppe(lime_shirt, BOX).wearing_vest is None
    monkeypatch.setenv("PPE_VEST_COLOR_LIME", "1")
    monkeypatch.setenv("PPE_VEST_COLOR_NEGATIVES", "1")
    old = ppe.PPEDetector()
    assert old.evaluate_person_ppe(lime_shirt, BOX).wearing_vest is True
    assert old.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30)), BOX).wearing_vest is False


def test_hivis_vest_and_helmet_requirement_without_model():
    det = ppe.PPEDetector()
    res = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30), vest=(0, 120, 255)), BOX,
                                  required_equipment=["helmet", "vest"])
    assert res.wearing_vest is True
    assert res.compliant is None               # helmet cannot be determined without a model -> unknown, not a violation
    vest_only = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30), vest=(0, 120, 255)), BOX,
                                        required_equipment=["vest"])
    assert vest_only.compliant is True


def test_helmet_heuristic_is_opt_in():
    img = _person((90, 90, 90), (60, 40, 30))
    cv2.rectangle(img, (24, 0), (96, 50), (245, 245, 245), -1)   # close-up: hard hat fills the head region
    assert ppe.PPEDetector().evaluate_person_ppe(img, BOX).wearing_helmet is None     # off by default
    res = ppe.PPEDetector(helmet_color_heuristic=True).evaluate_person_ppe(img, BOX)
    assert res.wearing_helmet is True and res.details["methods"]["helmet"] == "color"
    # Documented weakness: a normally framed hard hat covers too little of the head region to be found.
    normal = ppe.PPEDetector(helmet_color_heuristic=True).evaluate_person_ppe(
        _person((90, 90, 90), (60, 40, 30), hat=(245, 245, 245)), BOX)
    assert normal.wearing_helmet is None


def test_tiny_box_is_undetermined_not_a_violation():
    res = ppe.PPEDetector().evaluate_person_ppe(np.zeros((100, 100, 3), np.uint8), (0, 0, 10, 10))
    assert res.compliant is None and res.missing_equipment == []


class _T:
    def __init__(self, v): self.v = np.asarray(v, dtype=np.float32)
    def __getitem__(self, i): return _T(self.v[i]) if self.v.ndim > 1 else self.v[i]
    def cpu(self): return self
    def numpy(self): return self.v


class _Box:
    def __init__(self, cls, conf, xyxy): self.cls, self.conf, self.xyxy = [cls], [conf], _T([xyxy])


class _Model:
    names = {0: "Hardhat", 1: "NO-Hardhat", 2: "Safety Vest", 3: "NO-Safety Vest"}

    def __init__(self, boxes): self._boxes = boxes

    def __call__(self, *a, **k):
        class R: pass
        r = R(); r.boxes = self._boxes
        return [r]


def _with_model(boxes):
    det = ppe.PPEDetector(vest_color_heuristic=False)
    det.model, det.model_loaded = _Model(boxes), True
    det.model_items = {"helmet", "vest"}
    return det


def test_model_negative_class_is_a_violation():
    det = _with_model([_Box(1, 0.9, (10, 5, 110, 60)), _Box(2, 0.8, (20, 90, 100, 200))])
    res = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30)), BOX)
    assert res.wearing_helmet is False and res.wearing_vest is True and res.compliant is False


def test_model_item_not_found_counts_as_missing():
    det = _with_model([_Box(0, 0.9, (10, 5, 110, 60))])
    res = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30)), BOX)
    assert res.wearing_helmet is True and res.wearing_vest is False and res.missing_equipment == ["vest"]


def test_model_with_negative_classes_reports_unseen_items_as_unknown():
    det = _with_model([_Box(0, 0.9, (10, 5, 110, 60))])
    det.model_negative_items = {"helmet", "vest"}       # e.g. the shipped model has NO-Hardhat / NO-Safety Vest
    res = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30)), BOX)
    assert res.wearing_helmet is True and res.wearing_vest is None and res.compliant is None


def test_model_failure_is_unknown_not_a_violation():
    class _Broken(_Model):
        def __call__(self, *a, **k):
            raise RuntimeError("inference crashed")
    det = _with_model([])
    det.model = _Broken([])
    res = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30)), BOX)
    assert res.wearing_helmet is None and res.compliant is None


@pytest.mark.real_model
@pytest.mark.skipif(not MODEL_FILE.exists(), reason="PPE ONNX model not installed (models/ppe_yolov8m.onnx)")
def test_shipped_onnx_model_loads_and_runs():
    det = ppe.PPEDetector(model_path="ppe_yolov8m.onnx")
    assert det.model_loaded and det.model_path.name == "ppe_yolov8m.onnx"
    assert det.vest_color_heuristic is False      # colour check is only a fallback when no model is loaded
    assert {"helmet", "vest"} <= det.model_items and {"helmet", "vest"} <= det.model_negative_items
    res = det.evaluate_person_ppe(_person((90, 90, 90), (60, 40, 30)), BOX)
    assert res.details["methods"].get("helmet") == "model"


# ---------------------------------------------------------------- policy

@pytest.fixture
def policy(tmp_path, monkeypatch):
    det_file, rules_file = tmp_path / "det.json", tmp_path / "rules.json"

    def configure(rules, layer_enabled=True):
        det_file.write_text(json.dumps([{
            "id": "ppe_safety", "name": "PPE", "description": "", "category": "safety", "target": "person_crop",
            "model_path": "yolov8n-ppe.pt", "labels": ["helmet", "vest"], "enabled": layer_enabled, "is_builtin": True,
        }]))
        rules_file.write_text(json.dumps(rules))
        monkeypatch.setattr(vision_registry, "_global_vision_registry", vision_registry.VisionModelRegistry(det_file))
        monkeypatch.setattr(vision_rules, "_global_rule_engine", vision_rules.VisionRuleEngine(rules_file))

    return configure


def _rule(**kw):
    base = {"id": "r1", "name": "PPE", "description": "", "camera_ids": ["all"], "zone_ids": ["all"],
            "rule_type": "REQUIRED_OBJECTS", "target_detector": "ppe_safety",
            "required_labels": ["hard_hat", "safety_vest"], "severity": "critical", "cooldown_sec": 30}
    base.update(kw)
    return base


def test_policy_requires_only_where_a_rule_applies(policy):
    policy([_rule(zone_ids=["ZONE_VALVES"])])
    assert ppe_policy.required_ppe("reception", ["Reception"]) is None     # office camera: nothing required
    assert ppe_policy.required_ppe("IPC56", [None]) is None                # unknown zone: zone rule does not apply
    req = ppe_policy.required_ppe("IPC56", ["zone_valves"])
    assert req.required == ["helmet", "vest"] and req.severity == "critical" and req.cooldown_sec == 30


def test_policy_camera_scope_and_layer_switch(policy):
    policy([_rule(camera_ids=["IPC56"])])
    assert ppe_policy.required_ppe("IPC56").required == ["helmet", "vest"]
    assert ppe_policy.required_ppe("lane") is None
    policy([_rule()], layer_enabled=False)
    assert ppe_policy.required_ppe("IPC56") is None                        # disabling the layer turns PPE off


def test_live_and_archive_switches_are_independent(policy, tmp_path, monkeypatch):
    policy([_rule(camera_ids=["IPC56"])])
    layer = vision_registry.get_vision_registry().detectors["ppe_safety"]
    layer.enabled_live, layer.enabled_archive = True, False
    assert ppe_policy.required_ppe("IPC56", source="live") is not None
    assert ppe_policy.required_ppe("IPC56", source="archive") is None
    layer.enabled_live, layer.enabled_archive = False, True
    assert ppe_policy.required_ppe("IPC56", source="live") is None
    assert ppe_policy.required_ppe("IPC56", source="archive") is not None
    layer.enabled = False                                   # master switch overrides both
    assert ppe_policy.required_ppe("IPC56", source="archive") is None


def test_layer_switches_via_api_are_admin_only_and_persist(tmp_path, monkeypatch):
    det_file = tmp_path / "det.json"
    det_file.write_text(json.dumps([{
        "id": "ppe_safety", "name": "PPE", "description": "", "category": "safety", "target": "person_crop",
        "model_path": "yolov8n-ppe.pt", "labels": ["helmet"], "enabled": True, "is_builtin": True,
    }]))   # old file format without per-source fields -> both default to on
    monkeypatch.setattr(vision_registry, "_global_vision_registry", vision_registry.VisionModelRegistry(det_file))
    assert client.put("/api/vision-layers/ppe_safety", json={"enabled_archive": False}, headers=_hdr("operator")).status_code == 403
    r = client.put("/api/vision-layers/ppe_safety", json={"enabled_archive": False}, headers=_hdr("admin"))
    assert r.status_code == 200 and r.json()["detector"]["enabled_archive"] is False
    assert r.json()["detector"]["enabled_live"] is True
    saved = json.loads(det_file.read_text())[0]
    assert saved["enabled_archive"] is False and saved["enabled_live"] is True


def test_rule_engine_zone_rule_needs_a_zone():
    eng = vision_rules.VisionRuleEngine(Path("does-not-exist.json"))
    eng.rules["r"] = vision_rules.VisionRule(**{k: v for k, v in _rule(zone_ids=["ZONE_VALVES"]).items()})
    assert eng.evaluate("IPC56", None, []) == []


# ---------------------------------------------------------------- ROI zone membership

def test_zone_membership_by_foot_point_and_overlap():
    from engine_v2.zone_membership import ZoneIndex, zones_for_box
    valves = [(0.40, 0.40), (0.60, 0.40), (0.60, 0.70), (0.40, 0.70)]        # equipment drawn mid-frame
    floor = [(0.0, 0.85), (1.0, 0.85), (1.0, 1.0), (0.0, 1.0)]
    idx = ZoneIndex(lambda cam: [("ZONE_VALVES", valves), ("FLOOR", floor)])
    zones = idx.zones("IPC56")
    # Operator standing at the valves: box overlaps the polygon, feet below it
    assert zones_for_box((0.45, 0.30, 0.58, 0.80), zones) == ["ZONE_VALVES"]
    # Person on the floor strip far from the valves: foot point inside FLOOR only
    assert zones_for_box((0.05, 0.50, 0.15, 0.95), zones) == ["FLOOR"]
    # Person elsewhere
    assert zones_for_box((0.80, 0.05, 0.90, 0.40), zones) == []


def test_zone_index_caches_and_survives_loader_errors():
    from engine_v2.zone_membership import ZoneIndex
    calls = {"n": 0}

    def loader(cam):
        calls["n"] += 1
        if calls["n"] > 1:
            raise RuntimeError("db down")
        return [("Z", [(0, 0), (1, 0), (1, 1)])]

    idx = ZoneIndex(loader, ttl=0)
    assert [z.zone_id for z in idx.zones("c")] == ["Z"]
    assert [z.zone_id for z in idx.zones("c")] == ["Z"]      # loader failed: last good zones kept
    assert calls["n"] == 2


def test_rule_applies_through_roi_zone_membership(policy):
    from engine_v2.zone_membership import ZoneIndex
    policy([_rule(zone_ids=["ZONE_VALVES"])])
    idx = ZoneIndex(lambda cam: [("ZONE_VALVES", [(0.4, 0.4), (0.6, 0.4), (0.6, 0.7), (0.4, 0.7)])])
    at_valves = idx.zones_for_person("IPC56", (450, 300, 580, 800), (1000, 1000, 3))
    elsewhere = idx.zones_for_person("IPC56", (800, 50, 900, 400), (1000, 1000, 3))
    assert ppe_policy.required_ppe("IPC56", ["Plant", *at_valves]).required == ["helmet", "vest"]
    assert ppe_policy.required_ppe("IPC56", ["Plant", *elsewhere]) is None


# ---------------------------------------------------------------- schema patch

def test_startup_patch_adds_ppe_columns_to_legacy_table(tmp_path, monkeypatch):
    import database
    from sqlalchemy import create_engine, inspect, text
    legacy = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with legacy.begin() as c:
        c.execute(text("CREATE TABLE detections (id VARCHAR PRIMARY KEY, camera_id VARCHAR, timestamp DATETIME)"))
    monkeypatch.setattr(database, "engine", legacy)
    database.ensure_detection_event_id_column()
    cols = {c["name"] for c in inspect(legacy).get_columns("detections")}
    assert {"wearing_helmet", "wearing_vest", "ppe_compliant", "safety_equipment"} <= cols


# ---------------------------------------------------------------- ingestion + alerts

def _payload(**extra):
    p = {
        "event_id": f"evt_ppe_{uuid.uuid4().hex}", "camera_id": "cam_ppe_01", "confidence": 0.9,
        "bbox": [100, 100, 200, 200], "identity": "Unknown", "timestamp": datetime.now(IST).isoformat(),
        "priority": "normal",
    }
    p.update(extra)
    return p


def test_ingest_without_ppe_stays_not_evaluated():
    r = client.post("/api/detections", json=_payload(), headers=EDGE)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["wearing_helmet"] is None and body["ppe_compliant"] is None


def test_ingest_violation_returns_200_and_raises_one_alert_per_cooldown():
    from database import SessionLocal
    from models import Alert
    eq = {"missing_equipment": ["vest"], "required_equipment": ["helmet", "vest"],
          "requirement": {"severity": "critical", "cooldown_sec": 3600}}
    cam = f"cam_ppe_{uuid.uuid4().hex[:6]}"
    r1 = client.post("/api/detections", headers=EDGE, json=_payload(
        camera_id=cam, wearing_helmet=True, wearing_vest=False, ppe_compliant=False, safety_equipment=eq))
    # Was a 500: the stored JSON string did not validate as a dict in the response model.
    assert r1.status_code == 200, r1.text
    assert r1.json()["safety_equipment"]["missing_equipment"] == ["vest"]
    r2 = client.post("/api/detections", headers=EDGE, json=_payload(
        camera_id=cam, wearing_helmet=True, wearing_vest=False, ppe_compliant=False, safety_equipment=eq))
    assert r2.status_code == 200
    with SessionLocal() as db:
        alerts = db.query(Alert).filter(Alert.camera_id == cam, Alert.reason.like("PPE violation%")).all()
    assert len(alerts) == 1 and alerts[0].severity == "critical"


# ---------------------------------------------------------------- access control

def test_vision_layer_writes_are_admin_only_and_model_paths_are_restricted():
    spec = {"id": "x_layer", "name": "X layer", "model_path": "../../evil.pt", "labels": ["x"]}
    assert client.get("/api/vision-layers", headers=_hdr("viewer")).status_code == 200
    assert client.post("/api/vision-layers", json=spec, headers=_hdr("operator")).status_code == 403
    assert client.post("/api/vision-layers", json=spec, headers=_hdr("admin")).status_code == 400
    assert vision_registry.resolve_model_path("C:/Windows/evil.pt") is None
    assert vision_registry.is_safe_model_path("models/ppe.pt") and not vision_registry.is_safe_model_path("ppe.txt")
