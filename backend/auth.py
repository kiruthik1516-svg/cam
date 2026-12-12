import os
import hmac
import hashlib
import logging
import secrets
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Deque, Dict, Mapping, Optional, Tuple, Any
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy.orm import Session
try:
    import jwt
    _JWT_ERROR = jwt.PyJWTError
except ImportError:
    from jose import jwt
    _JWT_ERROR = getattr(jwt, "JWTError", Exception)
from config import IST, ist_now
from database import get_db

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth", tags=["auth"])

# Values that appeared in examples or older versions and must never be used as a real secret.
_PLACEHOLDER_SECRETS = {"super-secret-key-change-in-production", "change-me", "changeme"}


def load_secret_key(env: Mapping[str, str]) -> str:
    """JWT signing secret from JWT_SECRET / SECRET_KEY.

    Production requires one. Elsewhere, a random per-process secret is generated (sessions end on restart)
    rather than falling back to a value that is public in the source code.
    """
    secret = (env.get("JWT_SECRET") or env.get("SECRET_KEY") or "").strip()
    if secret.lower() in _PLACEHOLDER_SECRETS:
        secret = ""
    if secret:
        return secret
    if env.get("ENVIRONMENT", "development").lower() in ("production", "prod"):
        raise RuntimeError("JWT_SECRET or SECRET_KEY must be configured in production environment!")
    logger.warning("JWT_SECRET / SECRET_KEY is not set: using a random per-process secret, "
                   "so logins are reset whenever the backend restarts.")
    return secrets.token_urlsafe(48)


SECRET_KEY = load_secret_key(os.environ)

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.environ.get("ACCESS_TOKEN_EXPIRE_MINUTES", "720"))  # 12 hours

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)

# Simple brute-force protection: too many failed logins are temporarily refused.
# Three counters: per username+address, per address, and per username alone. The per-username counter
# cannot be bypassed by changing the source address (or a spoofed X-Forwarded-For header).
MAX_FAILED_LOGINS = 5
MAX_FAILED_LOGINS_PER_USERNAME = MAX_FAILED_LOGINS * 2
FAILED_LOGIN_WINDOW_SECONDS = 300
_failed_logins: Dict[str, Deque[float]] = defaultdict(deque)

# Revoked tokens: token identifier -> expiry timestamp. Kept in memory and, when REDIS_URL is set,
# mirrored to Redis so a logout survives a backend restart and is shared between workers.
_revoked_tokens: Dict[str, float] = {}
_REVOKED_KEY_PREFIX = "sentinel:revoked:"
_redis_client: Any = None
_redis_retry_at = 0.0

# Short-lived single-use stream ticket store: ticket -> (camera_id, user, expires_at)
_stream_tickets: Dict[str, Tuple[str, str, float]] = {}


def _redis():
    """Redis client for the shared revocation list, or None when Redis is not configured/reachable."""
    global _redis_client, _redis_retry_at
    url = os.environ.get("REDIS_URL", "").strip()
    if not url:
        return None
    if _redis_client is not None:
        return _redis_client
    if time.time() < _redis_retry_at:
        return None
    try:
        import redis  # type: ignore

        client = redis.Redis.from_url(url, socket_connect_timeout=0.5, socket_timeout=0.5)
        client.ping()
        _redis_client = client
        return client
    except Exception as ex:
        _redis_retry_at = time.time() + 30
        logger.warning("Redis unavailable for token revocation (memory only for now): %s", ex)
        return None


def _token_id(token: str) -> Tuple[str, float]:
    """(revocation key, expiry) for a token; falls back to the signature tail for undecodable tokens."""
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"verify_exp": False})
        return (payload.get("jti") or token[-32:]), float(payload.get("exp", time.time() + 86400))
    except Exception:
        return token[-32:], time.time() + 86400


def revoke_token(token: str) -> None:
    """Add token jti to the revoked list until its expiry (solves S1 logout)."""
    jti, exp = _token_id(token)
    _revoked_tokens[jti] = exp
    client = _redis()
    if client is not None:
        try:
            client.set(_REVOKED_KEY_PREFIX + jti, "1", ex=max(1, int(exp - time.time())))
        except Exception as ex:
            logger.warning("Could not persist token revocation to Redis: %s", ex)


def is_token_revoked(token: str) -> bool:
    """Check if token is revoked, cleaning up expired revocations periodically."""
    now = time.time()
    expired_keys = [k for k, exp in list(_revoked_tokens.items()) if exp < now]
    for k in expired_keys:
        _revoked_tokens.pop(k, None)

    jti, _ = _token_id(token)
    if jti in _revoked_tokens:
        return True
    client = _redis()
    if client is not None:
        try:
            return bool(client.exists(_REVOKED_KEY_PREFIX + jti))
        except Exception:
            return False
    return False


def resolve_role(payload: Mapping[str, Any]) -> str:
    """Role carried by a decoded JWT. Tokens without a role are viewers, except the root admin account."""
    role = payload.get("role")
    if role in ("admin", "operator", "viewer"):
        return role
    username = payload.get("sub")
    if username and username == os.environ.get("ADMIN_USERNAME", "admin"):
        return "admin"
    return "viewer"


def create_stream_ticket(camera_id: str, user: str, lifetime_seconds: float = 30.0) -> str:
    """Generate a single-use cryptographically random ticket for stream viewing (solves S1/S5 token leakage)."""
    ticket = f"st_{secrets.token_urlsafe(24)}"
    _stream_tickets[ticket] = (camera_id, user, time.time() + lifetime_seconds)
    return ticket


def validate_and_consume_stream_ticket(ticket: str, camera_id: str) -> Optional[str]:
    """Validate stream ticket, ensure camera matches, and consume immediately (single-use)."""
    now = time.time()
    expired = [t for t, (_, _, exp) in list(_stream_tickets.items()) if exp < now]
    for t in expired:
        _stream_tickets.pop(t, None)

    entry = _stream_tickets.pop(ticket, None)
    if not entry:
        return None
    t_cam, t_user, t_exp = entry
    if t_exp >= now and (t_cam == camera_id or t_cam == "*"):
        return t_user
    return None


def _client_id(request: Request, username: Optional[str] = None) -> str:
    """Client identifier, optionally scoped per username (solves S7).

    X-Forwarded-For is NOT read here: uvicorn's --proxy-headers already replaces request.client with the
    forwarded address, but only for proxies listed in FORWARDED_ALLOW_IPS. Reading the header directly would
    let any client choose its own address and step around the login throttle.
    """
    client_ip = request.client.host if request.client else "unknown"
    if username:
        return f"{username.strip().lower()}@{client_ip}"
    return client_ip


def _username_id(username: str) -> str:
    return f"user:{username.strip().lower()}"


def _recent_failures(client: str) -> Deque[float]:
    attempts = _failed_logins[client]
    cutoff = time.monotonic() - FAILED_LOGIN_WINDOW_SECONDS
    while attempts and attempts[0] < cutoff:
        attempts.popleft()
    return attempts


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(IST) + expires_delta
    else:
        expire = datetime.now(IST) + timedelta(minutes=15)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)
    return encoded_jwt


def hash_password(password: str) -> str:
    """Hash password using PBKDF2-HMAC-SHA256 (standard library, zero binary C-dependencies)."""
    salt = secrets.token_hex(16)
    kdf = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return f"pbkdf2_sha256$100000${salt}${kdf.hex()}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify password against PBKDF2-HMAC-SHA256 hash in constant time."""
    try:
        parts = hashed_password.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iterations = int(parts[1])
        salt = parts[2]
        expected_hash = parts[3]
        candidate_kdf = hashlib.pbkdf2_hmac(
            "sha256", plain_password.encode("utf-8"), salt.encode("utf-8"), iterations
        )
        return hmac.compare_digest(candidate_kdf.hex(), expected_hash)
    except Exception:
        return False


class CurrentUser(str):
    """Authenticated user representation that inherits from str (so str(user) == username
    and user == 'admin' evaluates naturally), while exposing RBAC attributes."""

    id: Optional[str]
    role: str
    full_name: Optional[str]

    def __new__(
        cls,
        username: str,
        role: str = "viewer",
        id: Optional[str] = None,
        full_name: Optional[str] = None,
    ):
        instance = super().__new__(cls, username)
        instance.id = id
        instance.role = role
        instance.full_name = full_name
        return instance

    @property
    def username(self) -> str:
        return str(self)

    def is_admin(self) -> bool:
        return self.role == "admin"

    def is_operator(self) -> bool:
        return self.role in ("admin", "operator")

    def is_viewer(self) -> bool:
        return True


def log_audit(
    db: Session,
    action: str,
    username: str,
    role: Optional[str] = None,
    user_id: Optional[str] = None,
    resource_type: Optional[str] = None,
    resource_id: Optional[str] = None,
    client_ip: Optional[str] = None,
    details: Optional[str] = None,
) -> Optional[Any]:
    """Record an entry in the tamper-resistant audit_logs table."""
    try:
        from models import AuditLog
        entry = AuditLog(
            id=str(uuid.uuid4()),
            timestamp=ist_now(),
            user_id=user_id,
            username=username,
            role=role,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            client_ip=client_ip,
            details=details,
        )
        db.add(entry)
        db.commit()
        return entry
    except Exception as ex:
        logger.warning("Failed to record audit log for action '%s': %s", action, ex)
        try:
            db.rollback()
        except Exception:
            pass
        return None


def get_current_user(request: Request, token: Optional[str] = Depends(oauth2_scheme)) -> CurrentUser:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        token = request.cookies.get("sentinel_token")
    if not token:
        raise credentials_exception

    if is_token_revoked(token):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            raise credentials_exception
        role = resolve_role(payload)
        user_id: Optional[str] = payload.get("user_id")
        full_name: Optional[str] = payload.get("full_name")
        if role == "admin" and not payload.get("role"):
            user_id = user_id or "root-admin"

        return CurrentUser(username=username, role=role, id=user_id, full_name=full_name)
    except _JWT_ERROR:
        raise credentials_exception


def require_viewer(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Ensure user is authenticated (viewer, operator, or admin)."""
    return user


def require_operator(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Ensure user has operator or admin privileges."""
    if not user.is_operator():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Operator or Administrator privileges required",
        )
    return user


def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    """Ensure user has administrator privileges."""
    if not user.is_admin():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Administrator privileges required",
        )
    return user


@router.post("/login")
def login_for_access_token(  # sync on purpose: its database calls must not block the event loop
    request: Request,
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    admin_user = os.environ.get("ADMIN_USERNAME", "admin")
    expected_password = os.environ.get("ADMIN_PASSWORD", "")

    client_ip = _client_id(request)
    client_user = _client_id(request, form_data.username)
    username_key = _username_id(form_data.username)

    user_attempts = _recent_failures(client_user)
    ip_attempts = _recent_failures(client_ip)
    username_attempts = _recent_failures(username_key)

    if (
        len(user_attempts) >= MAX_FAILED_LOGINS
        or len(ip_attempts) >= MAX_FAILED_LOGINS * 3
        or len(username_attempts) >= MAX_FAILED_LOGINS_PER_USERNAME
    ):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts. Try again in a few minutes.",
            headers={"Retry-After": str(FAILED_LOGIN_WINDOW_SECONDS)},
        )

    authenticated_user = None
    user_role = "viewer"
    user_id = None
    full_name = None

    # 1. Check database User table first
    try:
        from models import User
        db_user = db.query(User).filter(User.username == form_data.username).first()
        if db_user:
            password_ok = verify_password(form_data.password, db_user.hashed_password)
            # Only reveal that an account is disabled to someone who knows its password.
            if password_ok and not db_user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Account has been disabled",
                    headers={"WWW-Authenticate": "Bearer"},
                )
            if password_ok:
                authenticated_user = db_user.username
                user_role = db_user.role.value if hasattr(db_user.role, "value") else str(db_user.role)
                user_id = db_user.id
                full_name = db_user.full_name
                db_user.last_login = ist_now()
                db.commit()
    except HTTPException:
        raise
    except Exception as ex:
        logger.warning("Error checking database User during login: %s", ex)

    # 2. Fall back to root admin credentials from environment if not authenticated via DB
    if not authenticated_user:
        if form_data.username == admin_user and not expected_password:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="ADMIN_PASSWORD is not configured on the server",
            )
        if expected_password:
            user_ok = hmac.compare_digest(form_data.username.encode("utf-8"), admin_user.encode("utf-8"))
            pwd_ok = hmac.compare_digest(form_data.password.encode("utf-8"), expected_password.encode("utf-8"))
            if user_ok and pwd_ok:
                authenticated_user = admin_user
                user_role = "admin"
                user_id = "root-admin"
                full_name = "Root Administrator"

    if not authenticated_user:
        now_ts = time.monotonic()
        user_attempts.append(now_ts)
        ip_attempts.append(now_ts)
        username_attempts.append(now_ts)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect username or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    _failed_logins.pop(client_user, None)
    _failed_logins.pop(client_ip, None)
    _failed_logins.pop(username_key, None)
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    jti = secrets.token_hex(16)
    access_token = create_access_token(
        data={
            "sub": authenticated_user,
            "role": user_role,
            "user_id": user_id,
            "full_name": full_name,
            "jti": jti,
        },
        expires_delta=access_token_expires,
    )

    log_audit(
        db,
        action="auth.login",
        username=authenticated_user,
        role=user_role,
        user_id=user_id,
        client_ip=client_ip,
        details="User authenticated successfully",
    )

    is_prod = os.environ.get("ENVIRONMENT", "development").lower() in ("production", "prod")
    response = JSONResponse(content={
        "access_token": access_token,
        "token_type": "bearer",
        "role": user_role,
        "username": authenticated_user,
        "user_id": user_id,
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    })
    response.set_cookie(
        key="sentinel_token",
        value=access_token,
        max_age=ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        httponly=True,
        samesite="lax",
        secure=is_prod,
        path="/",
    )
    return response


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db)):  # sync: runs in a worker thread
    """Log out current user: revokes the token and clears the auth cookie (solves S1)."""
    auth_header = request.headers.get("Authorization")
    token = None
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1].strip()
    if not token:
        token = request.cookies.get("sentinel_token")

    username = "unknown"
    if token:
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options={"verify_exp": False})
            username = payload.get("sub", "unknown")
        except Exception:
            pass
        revoke_token(token)

    log_audit(
        db,
        action="auth.logout",
        username=username,
        client_ip=_client_id(request),
        details="User logged out",
    )

    resp = JSONResponse(content={"status": "logged_out", "message": "Session terminated successfully"})
    resp.delete_cookie(key="sentinel_token", path="/")
    return resp
