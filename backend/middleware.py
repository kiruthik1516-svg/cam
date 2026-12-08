import re
from typing import Optional

try:
    import jwt
except ImportError:
    from jose import jwt  # type: ignore[no-redef]
from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from auth import SECRET_KEY, ALGORITHM, is_token_revoked, resolve_role, validate_and_consume_stream_ticket
from dependencies import edge_key_matches

# The only dashboard-API routes an edge node may call with its API key (everything under /api/internal
# has its own edge-key dependency). The key does not open any other route.
EDGE_ROUTES = {
    ("POST", "/api/detections"),
    ("POST", "/api/detections/batch"),
    ("POST", "/api/detections/reconcile"),
    ("POST", "/api/nodes/health"),
    ("POST", "/api/sentinel/attendance/clock"),
    ("POST", "/api/sentinel/assets/telemetry"),
}

# Live camera media: <img> tags cannot send an Authorization header, so these accept a single-use ticket,
# the HttpOnly cookie, or ?token=<jwt>.
_CAMERA_MEDIA_PATH = re.compile(r"^/api/cameras/([^/]+)/stream(/snapshot)?$")

# Evidence files and report downloads: also loaded by <img>/<video>/<a> tags, so they accept the cookie or
# ?token=<jwt>. They used to be public; they hold CCTV footage, face crops and audit reports.
_EVIDENCE_MEDIA_PATH = re.compile(
    r"^/api/("
    r"hoi/evidence/(video|snapshot)/[^/]+/[^/]+"
    r"|sentinel/evidence/[^/]+/file"
    r"|sentinel/hazards/evidence/[^/]+"
    r"|reports/[^/]+/download"
    r")$"
)

_READ_METHODS = {"GET", "HEAD", "OPTIONS"}

# Writes a viewer may make: they only read or compute, they change nothing.
_VIEWER_WRITES = [
    ("POST", re.compile(r"^/api/cameras/[^/]+/stream-ticket$")),
    ("POST", re.compile(r"^/api/forensic/search$")),
    ("POST", re.compile(r"^/api/tracking/cross-camera-evaluate$")),
]

# Writes only an administrator may make (system management, data purges, simulations).
# Routes with their own require_admin dependency (users, edge keys, retention purge) are listed too,
# so the rule holds even if a route-level check is ever dropped.
_ADMIN_WRITES = [
    ("POST", re.compile(r"^/api/cameras$")),
    ("PUT", re.compile(r"^/api/cameras/[^/]+$")),
    ("DELETE", re.compile(r"^/api/cameras/[^/]+$")),
    ("*", re.compile(r"^/api/users(/.*)?$")),
    ("*", re.compile(r"^/api/edge-keys(/.*)?$")),
    # AI layers/rules: registering a layer makes the server load a model file (.pt files are pickles).
    ("*", re.compile(r"^/api/vision-layers(/.*)?$")),
    ("POST", re.compile(r"^/api/system/retention/purge$")),
    ("POST", re.compile(r"^/api/provenance/retention$")),
    ("DELETE", re.compile(r"^/api/video-audit/batches/[^/]+$")),
    ("POST", re.compile(r"^/api/pipeline/jobs/clear-finished$")),
    ("POST", re.compile(r"^/api/sentinel/hazards/simulate$")),
    ("POST", re.compile(r"^/api/sentinel/assets/simulate-action$")),
    ("POST", re.compile(r"^/api/sentinel/zones/[^/]+/reset-calibrated$")),
]


def _matches(rules, method: str, path: str) -> bool:
    return any((m == "*" or m == method) and rx.match(path) for m, rx in rules)


def required_role(method: str, path: str) -> str:
    """Minimum role for a dashboard API call: viewer for reads, operator for writes, admin for system changes."""
    if method in _READ_METHODS or _matches(_VIEWER_WRITES, method, path):
        return "viewer"
    if _matches(_ADMIN_WRITES, method, path):
        return "admin"
    return "operator"


_ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}


def _decode(token: str) -> Optional[dict]:
    if not token or is_token_revoked(token):
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except Exception:
        return None
    return payload if payload.get("sub") else None


class JWTMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        method = request.method

        # Public or internal paths that don't need dashboard JWT
        if (
            method == "OPTIONS"
            or path.startswith("/api/internal")
            or path.startswith("/api/auth")
            or path.startswith("/ws/")
            or path == "/health"
            or not path.startswith("/api/")
        ):
            return await call_next(request)

        # CORS headers are added by CORSMiddleware (the outermost layer), so a plain response is enough here.
        def _unauthorized(detail: str) -> JSONResponse:
            return JSONResponse(status_code=401, content={"detail": detail})

        # Edge node: API key in the X-API-Key header, on its ingestion routes only.
        api_key = request.headers.get("x-api-key")
        if api_key and (method, path) in EDGE_ROUTES and edge_key_matches(api_key):
            return await call_next(request)

        # Live camera media may authenticate with a short-lived single-use ticket (?ticket=st_...).
        camera_media = _CAMERA_MEDIA_PATH.match(path) if method == "GET" else None
        if camera_media:
            query_ticket = request.query_params.get("ticket")
            if query_ticket:
                user = validate_and_consume_stream_ticket(query_ticket, camera_media.group(1))
                if user:
                    request.state.user = user
                    request.state.role = "viewer"
                    return await call_next(request)
                return _unauthorized("Invalid or expired stream ticket")

        is_media = method == "GET" and (camera_media is not None or _EVIDENCE_MEDIA_PATH.match(path))

        # Credentials: Authorization header, else the HttpOnly cookie; media routes may also fall back to
        # ?token=<jwt> (a stale cookie must not hide a valid query token on an <img> request).
        candidates = []
        auth_header = request.headers.get("Authorization")
        if auth_header and auth_header.startswith("Bearer "):
            candidates.append(auth_header.split(" ", 1)[1].strip())
        elif request.cookies.get("sentinel_token"):
            candidates.append(request.cookies.get("sentinel_token"))
        if is_media and request.query_params.get("token"):
            candidates.append(request.query_params.get("token"))

        if not candidates:
            return _unauthorized("Missing or invalid authorization header")

        payload = None
        for candidate in candidates:
            payload = _decode(candidate)
            if payload is not None:
                break
        if payload is None:
            if any(is_token_revoked(c) for c in candidates):
                return _unauthorized("Token has been revoked")
            return _unauthorized("Could not validate credentials")

        role = resolve_role(payload)
        needed = required_role(method, path)
        if _ROLE_RANK[role] < _ROLE_RANK[needed]:
            return JSONResponse(
                status_code=403,
                content={"detail": f"Forbidden: {needed} privileges required"},
            )

        request.state.user = payload.get("sub")
        request.state.role = role
        return await call_next(request)
