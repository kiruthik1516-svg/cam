"""RF-DETR PPE backend: decoding, head / vest assignment, frame-edge rule, retrained helmet decision, per-frame
caching, matching a caller's person (box, face, keypoints), PPEDetector integration and the person-first stage."""

import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

backend_dir = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(backend_dir))
sys.path.insert(0, str(backend_dir.parent))

from engine_v2 import ppe_detector as ppe
from engine_v2 import ppe_rfdetr as rf
from engine_v2.camera_profile import CameraProfile
from engine_v2.person_stage import PersonStage

W, H = 1280, 720


def _row(x1, y1, x2, y2, score, cls):
    """dets6 row from pixel coordinates (the model outputs coordinates normalised to the frame)."""
    return [x1 / W, y1 / H, x2 / W, y2 / H, score, float(cls)]


class FakeDet:
    def __init__(self, rows):
        self.rows, self.calls = rows, 0

    def run(self, names, feeds):
        self.calls += 1
        x = feeds["image"]
        assert x.shape == (1, 3, 512, 512) and x.dtype == np.float32 and x.max() > 1.5   # raw 0-255, not normalised
        rows = np.zeros((300, 6), np.float32)
        rows[:len(self.rows)] = self.rows
        return [rows[None]]


class FakeCls:
    """p_helmet from the crop's mean brightness (bright head = helmet); features make the retrained rule testable."""

    def __init__(self, features=True):
        self.features = features

    def get_outputs(self):
        names = ["p_helmet"] + (["/Div_2_output_0", "/Add_1_output_0"] if self.features else [])
        return [SimpleNamespace(name=n) for n in names]

    def run(self, names, feeds):
        x = feeds["image"]
        assert x.shape[1:] == (3, 224, 224)
        bright = x.reshape(len(x), -1).mean(axis=1) / 255.0
        p = bright.astype(np.float32)
        feat = np.zeros((len(x), 768), np.float32)
        feat[:, 0] = bright
        out = {"p_helmet": p, "/Div_2_output_0": feat, "/Add_1_output_0": (bright - 0.5).astype(np.float32)}
        return [out[n] for n in names]


def _frame(bright_heads=()):
    f = np.full((H, W, 3), 40, np.uint8)
    for (x1, y1, x2, y2) in bright_heads:
        f[y1:y2, x1:x2] = 250
    return f


# two workers: A (left, tall, helmet, vest), B (right, tall, dark head = no helmet, no vest)
A, A_HEAD, A_VEST = (200, 100, 360, 600), (250, 100, 310, 160), (210, 220, 350, 400)
B, B_HEAD = (700, 120, 860, 620), (750, 120, 810, 180)
ROWS = [_row(*A, 0.9, 0), _row(*B, 0.88, 0), _row(*A_HEAD, 0.8, 1), _row(*B_HEAD, 0.8, 1), _row(*A_VEST, 0.85, 2)]


def _model(rows=ROWS, cls=None, helmet_head=None):
    return rf.RfdetrPPE.from_sessions(FakeDet(rows), cls if cls is not None else FakeCls(), helmet_head)


def _bright_frame():
    return _frame([(235, 85, 325, 175)])           # A's whole head crop is bright (helmet); B's stays dark


def test_workers_get_their_own_head_and_vest():
    workers = _model().analyse(_bright_frame())
    a = rf.match_worker(workers, A)
    b = rf.match_worker(workers, B)
    assert a.helmet is True and a.vest is True and a.vest_box is not None
    assert b.helmet is False and b.vest is False                 # tall, head seen, no vest found -> "off"
    assert b.head_box == pytest.approx(B_HEAD, abs=0.01)


def test_small_person_without_vest_is_cant_tell_and_missing_head_gets_a_fallback(monkeypatch):
    monkeypatch.delenv("PPE_REAL_HEAD_BELOW", raising=False)      # person score 0.9: above the default 0.7
    small = (900, 300, 930, 350)                                 # 50 px tall: below MIN_H
    rows = [_row(*small, 0.9, 0), _row(*A, 0.9, 0)]              # no head detected for either
    workers = _model(rows).analyse(_frame())
    s = rf.match_worker(workers, small)
    a = rf.match_worker(workers, A)
    assert s.vest is None and s.helmet is None                   # too small: no fallback head, no "off"
    assert a.head_box is not None and a.vest is False            # fallback head at the top of the box


def test_no_verdicts_against_a_person_whose_head_was_not_found(monkeypatch):
    """A look-alike (e.g. a water tank) is found as a 'person' without a head: no violation may follow."""
    monkeypatch.delenv("PPE_REAL_HEAD_BELOW", raising=False)      # default 0.7
    tank = (600, 200, 800, 600)
    w = _model([_row(*tank, 0.45, 0)]).analyse(_frame())[0]       # low score, no head: look-alike
    assert w.helmet is None and w.vest is None and "no head found" in w.notes
    real = _model([_row(*tank, 0.9, 0)]).analyse(_frame())[0]     # confident person whose head was not found
    assert real.vest is False                                     # still judged (stand-in head)
    # a vest seen on the body still counts without a head
    w2 = _model([_row(*A, 0.45, 0), _row(*A_VEST, 0.85, 2)]).analyse(_frame())[0]
    assert w2.vest is True and w2.helmet is None
    monkeypatch.setenv("PPE_REAL_HEAD_BELOW", "always")
    assert _model([_row(*tank, 0.9, 0)]).analyse(_frame())[0].vest is None


def test_frame_edge_rule_default_is_vest_only(monkeypatch):
    edge_person, edge_head = (0, 100, 150, 600), (0, 100, 50, 160)   # standing at the left edge
    rows = [_row(*edge_person, 0.9, 0), _row(*edge_head, 0.8, 1)]
    w = _model(rows).analyse(_frame())[0]
    assert w.vest is None and "body at frame edge" in w.notes            # default: "no vest" -> can't tell
    assert w.helmet is False                                            # the head part is not on by default
    monkeypatch.setenv("PPE_EDGE_RULE", "all")
    w = _model(rows).analyse(_frame())[0]
    assert w.helmet is None and "head at frame edge" in w.notes and w.vest is None
    monkeypatch.setenv("PPE_EDGE_RULE", "off")
    w = _model(rows).analyse(_frame())[0]
    assert w.helmet is False and w.vest is False and not w.notes


def test_bottom_edge_only_matters_when_just_the_upper_body_is_in_view(monkeypatch):
    monkeypatch.delenv("PPE_EDGE_RULE", raising=False)
    portrait, portrait_head = (500, 200, 900, 720), (640, 210, 760, 330)   # head and shoulders, cut by the bottom edge
    standing, standing_head = (300, 200, 420, 720), (330, 210, 390, 270)   # whole body down to the bottom edge
    p = _model([_row(*portrait, 0.9, 0), _row(*portrait_head, 0.8, 1)]).analyse(_frame())[0]
    s = _model([_row(*standing, 0.9, 0), _row(*standing_head, 0.8, 1)]).analyse(_frame())[0]
    assert p.vest is None and s.vest is False


def test_retrained_decision_overrides_the_original_rule():
    # weights that call every head a helmet, whatever p_helmet says
    hh = {"w": np.r_[np.zeros(768), 0.0, 5.0], "dec_mu": 0.0, "dec_sd": 1.0, "threshold": 0.39}
    b = rf.match_worker(_model(helmet_head=hh).analyse(_bright_frame()), B)
    assert b.helmet is True and b.p_helmet > 0.9
    # without feature outputs the retrained weights cannot be used: the original rule applies
    m = _model(cls=FakeCls(features=False), helmet_head=hh)
    assert m.helmet_rule == "original" and rf.match_worker(m.analyse(_bright_frame()), B).helmet is False


def test_one_model_pass_per_frame():
    m = _model()
    f = _bright_frame()
    m.analyse(f); m.analyse(f.copy())
    assert m.det.calls == 1
    g = f.copy(); g[400:500, 400:500] = 0
    m.analyse(g)
    assert m.det.calls == 2


def test_match_by_head_keypoints_beats_box_overlap():
    workers = _model().analyse(_bright_frame())
    k = np.zeros((17, 3), np.float32)
    k[0] = (780, 150, 0.9)                                       # nose inside B's head
    assert rf.match_worker(workers, A, keypoints=k).head_box == pytest.approx(B_HEAD, abs=0.01)
    assert rf.match_worker(workers, (1000, 0, 1100, 100)) is None   # nobody there


@pytest.fixture
def detector():
    d = ppe.PPEDetector(model_path="__none__.onnx")
    d.rfdetr = d.model = _model()
    d.model_loaded, d.model_items, d.model_negative_items = True, {"helmet", "vest"}, {"helmet", "vest"}
    return d


def test_ppe_detector_uses_the_rfdetr_backend(detector):
    f = _bright_frame()
    face_b = (765, 130, 795, 170)                                   # B's face; the caller's box is only a guess
    res = detector.evaluate_person_ppe(f, (690, 90, 880, 640), required_equipment=["helmet", "vest"], face_box=face_b)
    assert res.wearing_helmet is False and res.wearing_vest is False and res.compliant is False
    assert res.details["backend"] == "rfdetr" and res.details["matched"]
    ok = detector.evaluate_person_ppe(f, A, required_equipment=["helmet", "vest"])
    assert ok.compliant is True and detector.rfdetr.det.calls == 1     # same frame: one model pass
    none = detector.evaluate_person_ppe(f, (1000, 300, 1100, 600), required_equipment=["vest"])
    assert none.compliant is None and none.details["reason"] == "person not found by the PPE model"


def test_person_stage_takes_people_from_the_ppe_model(detector):
    stage = PersonStage("cam", CameraProfile(tiling="off", process_fps=0, min_person_height_frac=0.05),
                        ppe_detector=detector, required_fn=lambda trk, shape: ["helmet", "vest"])
    assert stage.person_source == "ppe_model" and stage.pose is None
    for i in range(4):
        f = _bright_frame()
        f[0:5, 0:5] = i * 10                                       # different frames, same people
        stage.process(f, i * 0.5)
    out = {round(s.best_box[0], -2): s for s in stage.finish()}
    a, b = out[200], out[700]
    assert a.ppe.items["helmet"] is True and a.ppe.items["vest"] is True and a.ppe.compliant is True
    assert b.ppe.items["helmet"] is False and b.ppe.items["vest"] is False and b.ppe.compliant is False


def test_companion_file_settings_cannot_leave_the_models_folder(monkeypatch, tmp_path):
    det_file = tmp_path / "ppe_rfdetr_small_v1.onnx"
    det_file.write_bytes(b"x")
    monkeypatch.setenv("PPE_HEAD_CLS_PATH", str(Path("..") / "elsewhere" / "evil.onnx"))
    monkeypatch.setenv("PPE_HELMET_HEAD_PATH", r"C:\Windows\evil.npz")
    captured = {}
    monkeypatch.setenv("PPE_VEST_CHECK_PATH", r"..\..\evil.npz")
    monkeypatch.setattr(rf, "RfdetrPPE", lambda d, h, hh, threads, vest_check_path=None:
                        captured.update(d=d, h=h, hh=hh, vc=vest_check_path))
    rf.load_rfdetr(det_file)
    assert captured["h"] is None and captured["hh"] is None and captured["vc"] is None   # same-folder names only


LOW_VEST_ROWS = [_row(*A, 0.9, 0), _row(*B, 0.88, 0), _row(*A_HEAD, 0.8, 1), _row(*B_HEAD, 0.8, 1), _row(*A_VEST, 0.6, 2)]


def test_vest_check_rejects_boxes_that_are_not_hi_vis_vests():
    """Plant camera: teal / dark t-shirts were detected as vests (detector score <= 0.73). A rejected box does not
    count as a vest."""
    reject_all = {"w": np.r_[np.zeros(768), -5.0], "threshold": 0.5}
    accept_all = {"w": np.r_[np.zeros(768), 5.0], "threshold": 0.5}
    a = rf.match_worker(rf.RfdetrPPE.from_sessions(FakeDet(LOW_VEST_ROWS), FakeCls(), vest_check=reject_all).analyse(_bright_frame()), A)
    assert a.vest is False and "vest box rejected by vest check" in a.notes      # tall, head found, no real vest
    b = rf.match_worker(rf.RfdetrPPE.from_sessions(FakeDet(LOW_VEST_ROWS), FakeCls(), vest_check=accept_all).analyse(_bright_frame()), A)
    assert b.vest is True
    c = rf.match_worker(rf.RfdetrPPE.from_sessions(FakeDet(LOW_VEST_ROWS), FakeCls(features=False), vest_check=reject_all)
                        .analyse(_bright_frame()), A)
    assert c.vest is True                                                         # no features: check not applied
    # a clearly hi-vis (fluorescent orange) vest box is never rejected
    orange = _bright_frame()
    orange[A_VEST[1]:A_VEST[3], A_VEST[0]:A_VEST[2]] = (0, 120, 255)              # BGR fluorescent orange
    d = rf.match_worker(rf.RfdetrPPE.from_sessions(FakeDet(LOW_VEST_ROWS), FakeCls(), vest_check=reject_all).analyse(orange), A)
    assert d.vest is True


def test_vest_box_the_detector_is_sure_about_is_not_rejected_by_the_check():
    """Plant camera, orange vest seen from the side: check score 0.04-0.30, detector score 0.55-0.94."""
    reject_all = {"w": np.r_[np.zeros(768), -5.0], "threshold": 0.5}
    sure = rf.match_worker(rf.RfdetrPPE.from_sessions(FakeDet(ROWS), FakeCls(), vest_check=reject_all).analyse(_bright_frame()), A)
    assert sure.vest is True and "vest box rejected by vest check" not in sure.notes     # ROWS: vest box at 0.85


def test_openvino_runtime_falls_back_to_onnxruntime_when_unavailable(monkeypatch, tmp_path):
    import onnxruntime
    monkeypatch.setenv("PPE_RUNTIME", "openvino")
    monkeypatch.setitem(sys.modules, "openvino", None)              # "import openvino" fails
    made = []
    monkeypatch.setattr(onnxruntime, "InferenceSession", lambda path, opts, providers: made.append(providers) or "ort")
    assert rf._make_session(tmp_path / "m.onnx", 2) == "ort" and made == [["CPUExecutionProvider"]]


REAL = ppe.MODELS_DIR / "ppe_rfdetr_small_v1.onnx"


@pytest.mark.real_model
@pytest.mark.skipif(not REAL.exists(), reason="RF-DETR PPE model not installed")
def test_installed_model_loads_with_the_retrained_helmet_rule(monkeypatch):
    monkeypatch.delenv("PPE_MODEL_DISABLED", raising=False)
    d = ppe.PPEDetector(model_path="ppe_rfdetr_small_v1.onnx")
    assert d.rfdetr is not None and d.model_path.name == "ppe_rfdetr_small_v1.onnx"
    assert d.rfdetr.helmet_rule == "retrained" and d.vest_color_heuristic is False
    res = d.evaluate_person_ppe(np.full((480, 640, 3), 128, np.uint8), (100, 50, 300, 450))
    assert res.compliant is None and res.details["backend"] == "rfdetr"      # empty grey frame: nobody found


# --- skipping helmet / vest classification when no PPE rule can use it --------------------------------------------

class CountingCls(FakeCls):
    def __init__(self):
        super().__init__()
        self.runs = 0

    def run(self, names, feeds):
        self.runs += 1
        return super().run(names, feeds)


def _rule(**kw):
    base = dict(enabled=True, rule_type="REQUIRED_OBJECTS", target_detector="ppe_safety", required_labels=["helmet"])
    base.update(kw)
    return SimpleNamespace(**base)


def test_classification_runs_by_default(monkeypatch):
    monkeypatch.delenv("PPE_LAZY_CLASSIFY", raising=False)
    cls = CountingCls()
    workers = _model(cls=cls).analyse(_bright_frame())
    assert cls.runs > 0
    assert rf.match_worker(workers, A).helmet is True


def test_lazy_classify_skips_the_dinov2_pass_when_no_rule_exists(monkeypatch):
    from engine_v2 import ppe_policy, vision_rules

    monkeypatch.setenv("PPE_LAZY_CLASSIFY", "1")
    monkeypatch.setattr(ppe_policy, "_layer_enabled", lambda source="live": True)
    monkeypatch.setattr(vision_rules, "get_vision_rule_engine", lambda: SimpleNamespace(rules={}))
    assert ppe_policy.ppe_classification_needed() is False

    cls = CountingCls()
    workers = _model(cls=cls).analyse(_bright_frame())
    assert cls.runs == 0                                         # no feature extraction at all
    a = rf.match_worker(workers, A)
    assert a is not None and a.head_found is True                # people / heads / tracking are unaffected
    assert a.helmet is None                                      # "can't tell": no verdict was computed


def test_lazy_classify_turns_itself_back_on_when_a_ppe_rule_is_enabled(monkeypatch):
    from engine_v2 import ppe_policy, vision_rules

    monkeypatch.setenv("PPE_LAZY_CLASSIFY", "1")
    monkeypatch.setattr(ppe_policy, "_layer_enabled", lambda source="live": True)
    monkeypatch.setattr(vision_rules, "get_vision_rule_engine", lambda: SimpleNamespace(rules={"r1": _rule()}))
    assert ppe_policy.ppe_classification_needed() is True
    cls = CountingCls()
    _model(cls=cls).analyse(_bright_frame())
    assert cls.runs > 0


@pytest.mark.parametrize("rule", [_rule(enabled=False), _rule(rule_type="FORBIDDEN_ZONE"), _rule(required_labels=["tractor"])])
def test_lazy_classify_ignores_disabled_or_unrelated_rules(monkeypatch, rule):
    from engine_v2 import ppe_policy, vision_rules

    monkeypatch.setenv("PPE_LAZY_CLASSIFY", "1")
    monkeypatch.setattr(ppe_policy, "_layer_enabled", lambda source="live": True)
    monkeypatch.setattr(vision_rules, "get_vision_rule_engine", lambda: SimpleNamespace(rules={"r": rule}))
    assert ppe_policy.ppe_classification_needed() is False


def test_lazy_classify_is_safe_when_the_lookup_fails(monkeypatch):
    from engine_v2 import ppe_policy, vision_rules

    monkeypatch.setenv("PPE_LAZY_CLASSIFY", "1")
    monkeypatch.setattr(ppe_policy, "_layer_enabled", lambda source="live": True)

    def boom():
        raise RuntimeError("rules unavailable")

    monkeypatch.setattr(vision_rules, "get_vision_rule_engine", boom)
    assert ppe_policy.ppe_classification_needed() is True        # on doubt: classify
