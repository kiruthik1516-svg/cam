"""Deployment kit: preflight checks, model manifest, and the production compose file's safety properties."""
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_preflight():
    spec = importlib.util.spec_from_file_location("preflight", ROOT / "scripts" / "preflight.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["preflight"] = mod
    spec.loader.exec_module(mod)
    return mod


pf = _load_preflight()

GOOD_ENV = {  # bundled database, no cameras, default address: the minimal universal install
    "SECRET_KEY": "k" * 48,
    "EDGE_API_KEY": "e" * 32,
    "ADMIN_PASSWORD": "a-long-admin-pass-1",
    "COMPOSE_PROFILES": "localdb",
    "POSTGRES_PASSWORD": "pg-long-password-1",
    "FACE_CROP_KEY": "x",
}
EXTERNAL_DB_ENV = {k: v for k, v in GOOD_ENV.items() if k not in ("COMPOSE_PROFILES", "POSTGRES_PASSWORD")}
EXTERNAL_DB_ENV["DATABASE_URL"] = "postgresql://app:s3cretpw@db.internal.corp:5432/facial"


def levels(results):
    return [lvl for lvl, _ in results]


def test_minimal_env_has_no_failures():
    assert pf.FAIL not in levels(pf.check_env(GOOD_ENV))


def test_external_database_env_has_no_failures():
    assert pf.FAIL not in levels(pf.check_env(EXTERNAL_DB_ENV))


def test_no_site_specific_value_is_required():
    # Cameras, DVR, host name and database location are all optional.
    assert set(pf.REQUIRED_ENV) == {"SECRET_KEY", "EDGE_API_KEY", "ADMIN_PASSWORD"}


def test_bundled_database_needs_profile_and_password():
    no_profile = {k: v for k, v in GOOD_ENV.items() if k != "COMPOSE_PROFILES"}
    assert any("localdb" in m for lvl, m in pf.check_env(no_profile) if lvl == pf.FAIL)
    no_pw = {k: v for k, v in GOOD_ENV.items() if k != "POSTGRES_PASSWORD"}
    assert any("POSTGRES_PASSWORD" in m for lvl, m in pf.check_env(no_pw) if lvl == pf.FAIL)
    weak = dict(GOOD_ENV, POSTGRES_PASSWORD="short")
    assert any("POSTGRES_PASSWORD" in m for lvl, m in pf.check_env(weak) if lvl == pf.FAIL)


def test_dvr_without_password_only_warns():
    res = pf.check_env(dict(GOOD_ENV, DVR_IP="10.0.0.9"))
    assert pf.FAIL not in levels(res) and any("DVR_IP" in m for lvl, m in res if lvl == pf.WARN)


def test_unreachable_dvr_only_warns(monkeypatch):
    monkeypatch.setattr(pf, "tcp_reachable", lambda host, port, timeout=5.0: "timed out")
    res = pf.check_network(dict(GOOD_ENV, DVR_IP="10.0.0.9"))
    assert levels(res) == [pf.WARN]


@pytest.mark.parametrize("key", pf.REQUIRED_ENV)
def test_missing_required_value_fails(key):
    env = dict(GOOD_ENV)
    env.pop(key)
    assert any(lvl == pf.FAIL and key in msg for lvl, msg in pf.check_env(env))


def test_placeholders_and_short_secrets_fail():
    env = dict(GOOD_ENV, SECRET_KEY="change-me-to-a-long-random-secret", ADMIN_PASSWORD="short")
    msgs = [m for lvl, m in pf.check_env(env) if lvl == pf.FAIL]
    assert any("SECRET_KEY" in m and "placeholder" in m for m in msgs)
    assert any("ADMIN_PASSWORD" in m and "short" in m for m in msgs)


def test_example_file_is_rejected_until_secrets_are_filled():
    env = pf.parse_env(ROOT / ".env.production.example")
    failed = [m for lvl, m in pf.check_env(env) if lvl == pf.FAIL]
    for key in ("SECRET_KEY", "EDGE_API_KEY", "ADMIN_PASSWORD", "POSTGRES_PASSWORD"):
        assert any(key in m for m in failed), key
    # ...and once the blanks are filled the untouched defaults are acceptable.
    filled = dict(env, SECRET_KEY="s" * 40, EDGE_API_KEY="e" * 30, ADMIN_PASSWORD="admin-password-12", POSTGRES_PASSWORD="pg-password-1234")
    assert pf.FAIL not in levels(pf.check_env(filled))


@pytest.mark.parametrize("host", ["https://x.in", "x.in/path", "x.in:8443"])
def test_public_host_must_be_bare(host):
    assert any("PUBLIC_HOST must be" in m for lvl, m in pf.check_env(dict(GOOD_ENV, PUBLIC_HOST=host)) if lvl == pf.FAIL)


@pytest.mark.parametrize("host", ["localhost", "10.1.2.3", "sentinel.any-company.com"])
def test_any_bare_host_is_accepted(host):
    assert pf.FAIL not in levels(pf.check_env(dict(GOOD_ENV, PUBLIC_HOST=host)))


def test_external_database_on_this_machine_fails():
    env = dict(EXTERNAL_DB_ENV, DATABASE_URL="postgresql://u:p@localhost:5432/db")
    assert any("DATABASE_URL" in m for lvl, m in pf.check_env(env) if lvl == pf.FAIL)


def test_reused_secret_fails():
    env = dict(GOOD_ENV, EDGE_API_KEY=GOOD_ENV["SECRET_KEY"])
    assert any("different" in m for lvl, m in pf.check_env(env) if lvl == pf.FAIL)
    env = dict(GOOD_ENV, POSTGRES_PASSWORD=GOOD_ENV["ADMIN_PASSWORD"])
    assert any("different" in m for lvl, m in pf.check_env(env) if lvl == pf.FAIL)


def test_missing_face_crop_key_only_warns():
    res = pf.check_env({k: v for k, v in GOOD_ENV.items() if k != "FACE_CROP_KEY"})
    assert pf.WARN in levels(res) and pf.FAIL not in levels(res)


def test_parse_env_handles_comments_and_quotes(tmp_path):
    f = tmp_path / ".env"
    f.write_text("# c\nA=1\nB='two words'\nC=\"q\"\n\nbad line\nD=x=y\n", encoding="utf-8")
    assert pf.parse_env(f) == {"A": "1", "B": "two words", "C": "q", "D": "x=y"}


def test_verify_models_detects_missing_wrong_size_and_bad_hash(tmp_path):
    good = tmp_path / "models" / "a.onnx"
    good.parent.mkdir()
    good.write_bytes(b"abc")
    digest = hashlib.sha256(b"abc").hexdigest()
    rows = [
        (digest, 3, "models/a.onnx", "required"),
        (digest, 3, "models/missing_required.onnx", "required"),
        (digest, 3, "models/missing_optional.onnx", "optional"),
        (digest, 99, "models/a.onnx", "required"),
        ("0" * 64, 3, "models/a.onnx", "required"),
    ]
    res = pf.verify_models(tmp_path, rows)
    assert [lvl for lvl, _ in res] == [pf.OK, pf.FAIL, pf.WARN, pf.FAIL, pf.FAIL]
    # Without hashing, the corrupt-but-right-size file passes.
    assert pf.verify_models(tmp_path, rows[-1:], hash_files=False)[0][0] == pf.OK


def test_manifest_parses_and_lists_the_live_pipeline_models():
    rows = pf.parse_manifest(ROOT / "deploy" / "models.sha256")
    required = {rel for _, _, rel, tier in rows if tier == "required"}
    for rel in ("models/yolox_s.onnx", "models/rtmpose_s.onnx", "models/face/face-detection-0204.xml",
                "models/face/face-reidentification-retail-0095.bin"):
        assert rel in required
    assert all(len(d) == 64 and int(d, 16) >= 0 for d, _, _, _ in rows)


def test_manifest_matches_local_models_when_present():
    rows = pf.parse_manifest(ROOT / "deploy" / "models.sha256")
    present = [r for r in rows if (ROOT / r[2]).is_file()]
    if not present:
        pytest.skip("model weights are not on this machine")
    res = pf.verify_models(ROOT, present, hash_files=False)
    assert pf.FAIL not in levels(res), res


def test_manifest_rejects_bad_lines(tmp_path):
    bad = tmp_path / "m"
    bad.write_text("abc 1 models/x sometimes\n", encoding="utf-8")
    with pytest.raises(ValueError):
        pf.parse_manifest(bad)


def test_tcp_reachable_reports_closed_port():
    assert pf.tcp_reachable("127.0.0.1", 1, timeout=0.5) is not None


# ---- production compose file ----------------------------------------------------------------------------------------

yaml = pytest.importorskip("yaml")


@pytest.fixture(scope="module")
def prod_compose():
    return yaml.safe_load((ROOT / "docker-compose.prod.yml").read_text(encoding="utf-8"))


def test_only_caddy_publishes_ports(prod_compose):
    published = {name: svc.get("ports") for name, svc in prod_compose["services"].items() if svc.get("ports")}
    assert set(published) == {"caddy"}
    assert sorted(published["caddy"]) == ["${HTTPS_PORT:-443}:443", "${HTTP_PORT:-80}:80"]


def test_no_fixed_container_names(prod_compose):
    # Fixed names stop two stacks (or a stack next to the single-PC build) from coexisting on one host.
    assert not [n for n, s in prod_compose["services"].items() if "container_name" in s]


def test_database_is_bundled_but_optional(prod_compose):
    pg = prod_compose["services"]["postgres"]
    assert pg["profiles"] == ["localdb"]
    backend = prod_compose["services"]["backend"]
    assert backend["depends_on"]["postgres"]["required"] is False
    assert backend["environment"]["DATABASE_URL"].startswith("${DATABASE_URL:-postgresql://")


def test_no_site_specific_values_are_required_by_compose(prod_compose):
    env = prod_compose["services"]["backend"]["environment"]
    for key, value in env.items():
        if key.startswith("DVR_"):
            assert ":?" not in str(value), f"{key} must be optional"
    assert env["DVR_IP"] == "${DVR_IP:-}"
    assert prod_compose["services"]["caddy"]["environment"]["PUBLIC_HOST"] == "${PUBLIC_HOST:-localhost}"


def test_no_source_code_bind_mounts(prod_compose):
    for name, svc in prod_compose["services"].items():
        for vol in svc.get("volumes", []):
            src = str(vol).split(":")[0]
            assert src not in ("./backend", "./engine_v2", "./facial_recognition"), f"{name} mounts source {vol}"
            assert ":\\" not in str(vol), f"{name} uses a Windows host path: {vol}"


def test_backend_is_production_hardened(prod_compose):
    env = prod_compose["services"]["backend"]["environment"]
    assert env["ENVIRONMENT"] == "production"
    assert env["HAZARD_SEED_DEFAULTS"] == "0"
    assert "*" not in env["CORS_ORIGINS"]
    assert env["FORWARDED_ALLOW_IPS"] == prod_compose["services"]["caddy"]["networks"]["edge"]["ipv4_address"]
    for key in ("SECRET_KEY", "EDGE_API_KEY", "ADMIN_PASSWORD"):
        assert ":?" in env[key], f"{key} must be required, not defaulted"


def test_frontend_image_contains_no_host_name(prod_compose):
    args = prod_compose["services"]["frontend"]["build"]["args"]
    assert args["NEXT_PUBLIC_API_URL"] == "same-origin" and args["NEXT_PUBLIC_WS_URL"] == "same-origin"
    dockerfile = (ROOT / "facial-recognition-dashboard" / "Dockerfile").read_text(encoding="utf-8")
    assert "ARG NEXT_PUBLIC_API_URL" in dockerfile and "ARG NEXT_PUBLIC_WS_URL" in dockerfile
    cfg = (ROOT / "facial-recognition-dashboard" / "lib" / "api" / "config.ts").read_text(encoding="utf-8")
    assert "same-origin" in cfg and "getWsBase" in cfg


def test_seeded_config_is_site_neutral():
    detectors = json.loads((ROOT / "deploy" / "config" / "vision_detectors.json").read_text(encoding="utf-8"))
    assert {d["id"] for d in detectors} >= {"ppe_safety", "fire_smoke", "industrial_vehicles", "mobile_distraction", "pest_perimeter"}
    assert not any(d["enabled_live"] for d in detectors), "no non-face detector may run live in the seeded config"
    profiles = json.loads((ROOT / "deploy" / "config" / "camera_profiles.json").read_text(encoding="utf-8"))
    assert profiles["cameras"] == {}, "camera ids are site-specific: per-camera tuning belongs in deploy/config/examples"
    assert not (ROOT / "deploy" / "config" / "vision_rules.json").exists(), "zone ids in rules are site-specific"
    for example in (ROOT / "deploy" / "config" / "examples").glob("*.json"):
        json.loads(example.read_text(encoding="utf-8"))


# ---- model bundle -----------------------------------------------------------------------------------------------------

def _bundle_module():
    spec = importlib.util.spec_from_file_location("models_bundle", ROOT / "scripts" / "models_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tiny_site(tmp_path, rel="models/m.bin", payload=b"weights"):
    root = tmp_path / "site"
    (root / "models").mkdir(parents=True)
    (root / rel).write_bytes(payload)
    manifest = tmp_path / "manifest"
    manifest.write_text(f"{hashlib.sha256(payload).hexdigest()}  {len(payload)}  {rel}  required\n", encoding="utf-8")
    return root, manifest


def test_bundle_round_trip(tmp_path):
    mb = _bundle_module()
    root, manifest = _tiny_site(tmp_path)
    archive = tmp_path / "b.tar.gz"
    assert mb.pack(archive, root, manifest) == 0
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert mb.unpack(str(archive), fresh, manifest) == 0
    assert (fresh / "models" / "m.bin").read_bytes() == b"weights"


def test_bundle_with_wrong_content_is_rejected_and_installs_nothing(tmp_path):
    mb = _bundle_module()
    root, manifest = _tiny_site(tmp_path)
    (root / "models" / "m.bin").write_bytes(b"tampered")  # same size is not guaranteed; hash must catch it
    archive = tmp_path / "b.tar.gz"
    import tarfile
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(root / "models" / "m.bin", arcname="models/m.bin")
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert mb.unpack(str(archive), fresh, manifest) == 1
    assert not (fresh / "models").exists()


def test_bundle_ignores_entries_outside_the_manifest(tmp_path):
    mb = _bundle_module()
    root, manifest = _tiny_site(tmp_path)
    archive = tmp_path / "b.tar.gz"
    import tarfile
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(root / "models" / "m.bin", arcname="models/m.bin")
        evil = tmp_path / "evil.txt"
        evil.write_text("x", encoding="utf-8")
        tar.add(evil, arcname="../escaped.txt")
        tar.add(evil, arcname="models/not_in_manifest.bin")
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    assert mb.unpack(str(archive), fresh, manifest) == 0
    assert not (tmp_path / "escaped.txt").exists()
    assert not (fresh / "models" / "not_in_manifest.bin").exists()


def test_pack_refuses_when_a_required_file_is_missing(tmp_path):
    mb = _bundle_module()
    root, manifest = _tiny_site(tmp_path)
    (root / "models" / "m.bin").unlink()
    assert mb.pack(tmp_path / "b.tar.gz", root, manifest) == 1
