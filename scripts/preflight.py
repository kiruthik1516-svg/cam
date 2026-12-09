#!/usr/bin/env python3
"""Pre-deployment checks for docker-compose.prod.yml (standard library only, run on the target machine).

    python scripts/preflight.py                 # full check, reads ./.env
    python scripts/preflight.py --env /path/.env --skip-network

Exit code 0 = safe to start; 1 = at least one FAIL. WARN lines are worth reading but do not block.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import socket
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]

OK, WARN, FAIL = "OK", "WARN", "FAIL"
Result = Tuple[str, str]  # (level, message)

PLACEHOLDER_MARKERS = ("change-me", "changeme", "your-app", "your_password", "your-password", "example.com",
                       ":password@", "postgres.project:", "<", "xxxx")
REQUIRED_ENV = ("SECRET_KEY", "EDGE_API_KEY", "ADMIN_PASSWORD")  # everything else has a working default
MIN_LENGTH = {"SECRET_KEY": 32, "EDGE_API_KEY": 24, "ADMIN_PASSWORD": 12, "POSTGRES_PASSWORD": 12}
MIN_FREE_GB = 20
MIN_CPUS_WARN = 8


def parse_env(path: Path) -> Dict[str, str]:
    """KEY=VALUE lines; blank lines, comments and surrounding quotes are ignored."""
    env: Dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        env[key.strip()] = value
    return env


def _looks_placeholder(value: str) -> bool:
    low = value.lower()
    return any(m in low for m in PLACEHOLDER_MARKERS)


def check_env(env: Dict[str, str]) -> List[Result]:
    out: List[Result] = []
    for key in REQUIRED_ENV:
        value = env.get(key, "").strip()
        if not value:
            out.append((FAIL, f"{key} is not set"))
        elif _looks_placeholder(value):
            out.append((FAIL, f"{key} still has a placeholder value"))
        elif len(value) < MIN_LENGTH.get(key, 0):
            out.append((FAIL, f"{key} is too short (need at least {MIN_LENGTH[key]} characters)"))
        else:
            out.append((OK, f"{key} is set"))

    host = env.get("PUBLIC_HOST", "")
    if host and ("://" in host or "/" in host or host.count(":") == 1):
        out.append((FAIL, "PUBLIC_HOST must be a bare host name or IP: no scheme, path or port"))

    db = env.get("DATABASE_URL", "").strip()
    if db:
        # External PostgreSQL.
        parsed = urlparse(db)
        if _looks_placeholder(db):
            out.append((FAIL, "DATABASE_URL still has a placeholder value"))
        if parsed.hostname in ("localhost", "127.0.0.1", "::1", "postgres"):
            out.append((FAIL, "DATABASE_URL points at this machine / the bundled service name, which is not reachable "
                              "from inside the backend container; use the database's real address, or unset it to use the bundled database"))
        if parsed.scheme not in ("postgresql", "postgres", "postgresql+psycopg2"):
            out.append((FAIL, f"DATABASE_URL scheme '{parsed.scheme}' is not a PostgreSQL URL"))
    else:
        # Bundled database: needs its profile and a password.
        profiles = [p.strip() for p in env.get("COMPOSE_PROFILES", "").split(",")]
        if "localdb" not in profiles:
            out.append((FAIL, "no DATABASE_URL and COMPOSE_PROFILES does not include localdb: there would be no database"))
        pw = env.get("POSTGRES_PASSWORD", "").strip()
        if not pw:
            out.append((FAIL, "POSTGRES_PASSWORD is not set (needed by the bundled database)"))
        elif _looks_placeholder(pw) or len(pw) < MIN_LENGTH["POSTGRES_PASSWORD"]:
            out.append((FAIL, f"POSTGRES_PASSWORD is a placeholder or shorter than {MIN_LENGTH['POSTGRES_PASSWORD']} characters"))
        else:
            out.append((OK, "POSTGRES_PASSWORD is set (bundled database)"))

    if env.get("DVR_IP", "").strip() and not env.get("DVR_PASSWORD", "").strip():
        out.append((WARN, "DVR_IP is set without DVR_PASSWORD: DVR cameras will not be bootstrapped"))

    if not env.get("FACE_CROP_KEY", "").strip():
        out.append((WARN, "FACE_CROP_KEY is empty: enrolment face crops will not be stored (re-photographing needed after a model upgrade)"))

    secrets_seen = [env.get(k, "") for k in ("SECRET_KEY", "EDGE_API_KEY", "ADMIN_PASSWORD", "POSTGRES_PASSWORD") if env.get(k)]
    if len(set(secrets_seen)) < len(secrets_seen):
        out.append((FAIL, "SECRET_KEY, EDGE_API_KEY, ADMIN_PASSWORD and POSTGRES_PASSWORD must all be different values"))
    return out


def parse_manifest(path: Path) -> List[Tuple[str, int, str, str]]:
    rows: List[Tuple[str, int, str, str]] = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 4:
            raise ValueError(f"bad manifest line: {raw!r}")
        digest, size, rel, tier = parts
        if tier not in ("required", "optional"):
            raise ValueError(f"bad tier {tier!r} in manifest line: {raw!r}")
        rows.append((digest.lower(), int(size), rel, tier))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_models(root: Path, rows: Iterable[Tuple[str, int, str, str]], *, hash_files: bool = True) -> List[Result]:
    out: List[Result] = []
    for digest, size, rel, tier in rows:
        path = root / rel
        missing_level = FAIL if tier == "required" else WARN
        if not path.is_file():
            out.append((missing_level, f"{rel} is missing ({tier})"))
            continue
        if path.stat().st_size != size:
            out.append((FAIL, f"{rel} has the wrong size ({path.stat().st_size} bytes, expected {size})"))
            continue
        if hash_files and sha256_file(path) != digest:
            out.append((FAIL, f"{rel} does not match its SHA-256 (corrupt or a different model)"))
            continue
        out.append((OK, f"{rel}"))
    return out


def tcp_reachable(host: str, port: int, timeout: float = 5.0) -> Optional[str]:
    """None when the TCP connection opens, otherwise the reason."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return None
    except OSError as exc:
        return str(exc) or exc.__class__.__name__


def check_network(env: Dict[str, str]) -> List[Result]:
    out: List[Result] = []
    dvr, port = env.get("DVR_IP", ""), int(env.get("DVR_RTSP_PORT", "554") or 554)
    if dvr:
        err = tcp_reachable(dvr, port)
        if err:
            # Not fatal: the dashboard works without cameras, and cameras can be added later.
            out.append((WARN, f"DVR {dvr}:{port} is not reachable from this machine ({err}). Cameras on a private LAN need a "
                              "route to this machine (VPN or on-site server); see docs/DEPLOYMENT.md"))
        else:
            out.append((OK, f"DVR {dvr}:{port} is reachable"))
    db = urlparse(env.get("DATABASE_URL", ""))
    if db.hostname:  # external database only; the bundled one is started by compose
        err = tcp_reachable(db.hostname, db.port or 5432)
        out.append((FAIL, f"database {db.hostname}:{db.port or 5432} is not reachable ({err})") if err
                   else (OK, f"database {db.hostname}:{db.port or 5432} is reachable"))
    return out


def check_ports(env: Dict[str, str]) -> List[Result]:
    out: List[Result] = []
    for name, default in (("HTTP_PORT", 80), ("HTTPS_PORT", 443)):
        port = int(env.get(name, "") or default)
        if tcp_reachable("127.0.0.1", port, timeout=1.0) is None:
            out.append((WARN, f"port {port} on this machine is already in use: set {name} in .env or stop what uses it"))
        else:
            out.append((OK, f"port {port} is free"))
    return out


def check_machine(root: Path) -> List[Result]:
    out: List[Result] = []
    out.append((OK, "docker is installed") if shutil.which("docker") else (FAIL, "docker is not installed or not on PATH"))
    cpus = os.cpu_count() or 0
    if cpus < MIN_CPUS_WARN:
        out.append((WARN, f"{cpus} CPU threads: live recognition runs on CPU (about 3-4 threads per camera); "
                          f"expect low frame rates below {MIN_CPUS_WARN}. See the sizing table in docs/DEPLOYMENT.md"))
    else:
        out.append((OK, f"{cpus} CPU threads"))
    free_gb = shutil.disk_usage(root).free / 1024 ** 3
    out.append((OK, f"{free_gb:.0f} GB free disk") if free_gb >= MIN_FREE_GB
               else (WARN, f"only {free_gb:.0f} GB free disk (want {MIN_FREE_GB}+ for images, logs and evidence)"))
    for rel in ("deploy/config/camera_profiles.json", "deploy/config/vision_detectors.json", "deploy/Caddyfile", "docker-compose.prod.yml"):
        out.append((OK, rel) if (root / rel).is_file() else (FAIL, f"{rel} is missing from the checkout"))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--env", default=str(ROOT / ".env"), help="env file to check (default ./.env)")
    ap.add_argument("--skip-network", action="store_true", help="skip DVR / database reachability checks")
    ap.add_argument("--skip-hash", action="store_true", help="check model presence and size only (faster)")
    args = ap.parse_args(argv)

    results: List[Tuple[str, List[Result]]] = []
    env_path = Path(args.env)
    env: Dict[str, str] = {}
    if env_path.is_file():
        env = parse_env(env_path)
        results.append(("Settings (" + str(env_path) + ")", check_env(env)))
    else:
        results.append(("Settings", [(FAIL, f"{env_path} does not exist (copy .env.production.example)")]))

    results.append(("Machine and files", check_machine(ROOT) + check_ports(env)))
    results.append(("Models (deploy/models.sha256; install with `python scripts/models_bundle.py unpack <bundle>`)", verify_models(ROOT, parse_manifest(ROOT / "deploy" / "models.sha256"),
                                                                hash_files=not args.skip_hash)))
    if not args.skip_network and env:
        results.append(("Network", check_network(env)))

    fails = warns = 0
    for title, items in results:
        print(f"\n== {title}")
        for level, msg in items:
            print(f"  [{level:<4}] {msg}")
            fails += level == FAIL
            warns += level == WARN
    print(f"\n{fails} failure(s), {warns} warning(s)")
    if fails:
        print("NOT READY: fix the FAIL lines above before `docker compose -f docker-compose.prod.yml up -d --build`.")
        return 1
    print("READY: start with `docker compose -f docker-compose.prod.yml up -d --build`, then run scripts/smoke_check.py.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
