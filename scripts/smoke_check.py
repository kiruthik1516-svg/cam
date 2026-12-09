#!/usr/bin/env python3
"""Post-deployment smoke test against a running stack (standard library only).

    python scripts/smoke_check.py --base https://sentinel.example.com
    python scripts/smoke_check.py --base https://10.0.0.5 --insecure --user pilot_viewer --password '...'

Without --user/--password only the unauthenticated checks run. Exit code 1 if any check fails.
Use a read-only account (viewer) for routine checks; the script never writes anything.
"""
from __future__ import annotations

import argparse
import json
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):  # noqa: D401 - urllib hook
        return None


def make_opener(insecure: bool, follow: bool = True) -> urllib.request.OpenerDirector:
    ctx = ssl.create_default_context()
    if insecure:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    handlers: List[Any] = [urllib.request.HTTPSHandler(context=ctx)]
    if not follow:
        handlers.append(NoRedirect())
    return urllib.request.build_opener(*handlers)


def call(opener, url: str, *, method: str = "GET", headers: Optional[Dict[str, str]] = None,
         data: Optional[bytes] = None, timeout: float = 20.0) -> Tuple[int, Dict[str, str], bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def run(base: str, insecure: bool, user: Optional[str], password: Optional[str]) -> int:
    base = base.rstrip("/")
    opener = make_opener(insecure)
    no_redirect = make_opener(insecure, follow=False)
    results: List[Tuple[bool, str]] = []

    def check(name: str, fn: Callable[[], Optional[str]]) -> None:
        try:
            problem = fn()
        except Exception as exc:  # noqa: BLE001 - report every failure mode
            problem = f"{exc.__class__.__name__}: {exc}"
        results.append((problem is None, name if problem is None else f"{name}: {problem}"))

    def dashboard() -> Optional[str]:
        code, _, body = call(opener, base + "/")
        return None if code == 200 and b"<html" in body.lower() else f"HTTP {code}"

    def health() -> Optional[str]:
        code, _, body = call(opener, base + "/health")
        return None if code == 200 and json.loads(body).get("status") == "ok" else f"HTTP {code}"

    def deep_health_hidden() -> Optional[str]:
        code, _, body = call(opener, base + "/health?deep=true")
        return None if code in (404, 405) or b"subsystems" not in body else "deep health probe is publicly readable"

    def docs_hidden() -> Optional[str]:
        code, _, body = call(opener, base + "/docs")
        return None if code == 404 or b"swagger" not in body.lower() else "API docs are exposed"

    def hsts() -> Optional[str]:
        _, headers, _ = call(opener, base + "/")
        return None if "strict-transport-security" in headers else "HSTS header missing"

    def http_redirects() -> Optional[str]:
        if not base.startswith("https://"):
            return None  # nothing to redirect to
        plain = "http://" + base[len("https://"):]
        try:
            code, headers, _ = call(no_redirect, plain, timeout=10)
        except urllib.error.URLError as exc:
            return f"port 80 not answering ({exc.reason})"
        return None if code in (301, 302, 307, 308) and headers.get("location", "").startswith("https://") else f"HTTP {code}, no https redirect"

    def api_requires_login() -> Optional[str]:
        code, _, _ = call(opener, base + "/api/cameras")
        return None if code in (401, 403) else f"unauthenticated GET /api/cameras returned HTTP {code}"

    check("dashboard loads over HTTPS" if base.startswith("https://") else "dashboard loads", dashboard)
    check("/health is ok", health)
    check("deep health probe is not public", deep_health_hidden)
    check("API docs are hidden", docs_hidden)
    check("HSTS header present", hsts)
    check("port 80 redirects to https", http_redirects)
    check("API refuses unauthenticated requests", api_requires_login)

    if user and password:
        token: Dict[str, str] = {}

        def login() -> Optional[str]:
            form = urllib.parse.urlencode({"username": user, "password": password}).encode()
            code, _, body = call(opener, base + "/api/auth/login", method="POST", data=form,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
            if code != 200:
                return f"HTTP {code}"
            token["t"] = json.loads(body).get("access_token", "")
            return None if token["t"] else "no access_token in response"

        check(f"login as {user}", login)
        if token.get("t"):
            auth = {"Authorization": f"Bearer {token['t']}"}

            def cameras() -> Optional[str]:
                code, _, body = call(opener, base + "/api/cameras", headers=auth)
                if code != 200:
                    return f"HTTP {code}"
                cams = json.loads(body)
                online = [c.get("id") for c in cams if str(c.get("status", "")).lower().endswith("online")]
                # A fresh install has no cameras yet: informational, never a failure.
                print(f"    cameras: {len(cams)} configured, online: {', '.join(map(str, online)) or 'none'}")
                return None

            def kpis() -> Optional[str]:
                code, _, body = call(opener, base + "/api/kpis", headers=auth)
                return None if code == 200 and isinstance(json.loads(body), dict) else f"HTTP {code}"

            check("camera list readable", cameras)
            check("KPI endpoint answers", kpis)

    failed = [msg for ok, msg in results if not ok]
    for ok, msg in results:
        print(f"  [{'OK' if ok else 'FAIL'}] {msg}")
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True, help="public URL, e.g. https://sentinel.example.com")
    ap.add_argument("--insecure", action="store_true", help="accept a self-signed certificate (IP / internal CA)")
    ap.add_argument("--user")
    ap.add_argument("--password")
    args = ap.parse_args()
    return run(args.base, args.insecure, args.user, args.password)


if __name__ == "__main__":
    sys.exit(main())
