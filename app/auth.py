"""Accounts and login tokens.

Passwords are hashed with scrypt (standard library), never stored. A login returns a signed JWT that the
browser sends back as "Authorization: Bearer <token>". Login is optional: with REQUIRE_LOGIN unset the app
runs for one local user exactly as before; set REQUIRE_LOGIN=1 before putting it on a shared server.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from pathlib import Path

import jwt  # PyJWT

SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1
TOKEN_HOURS = 12
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")
MIN_PASSWORD, MAX_PASSWORD = 8, 128


class AuthError(Exception):
    """Raised for any login problem. The message is safe to show to the person."""

    def __init__(self, message: str, status: int = 401):
        super().__init__(message)
        self.status = status


# ---- settings ---------------------------------------------------------------------------------

def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in {"1", "true", "yes", "on"}


def login_required() -> bool:
    return _flag("REQUIRE_LOGIN", "0")


def registration_open() -> bool:
    return _flag("ALLOW_REGISTRATION", "1")


def get_secret(secret_file: Path | None = None) -> str:
    """JWT_SECRET from the environment, else a random secret kept in data/.jwt_secret so that restarting
    the server does not log everyone out. Never commit this file (data/ is git-ignored)."""
    env = os.environ.get("JWT_SECRET")
    if env:
        return env
    from .store import DEFAULT_DB

    path = secret_file or DEFAULT_DB.parent / ".jwt_secret"
    if path.exists():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    value = secrets.token_hex(32)
    path.write_text(value)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return value


# ---- passwords --------------------------------------------------------------------------------

def validate_credentials(username: str, password: str) -> None:
    if not USERNAME_RE.fullmatch(username or ""):
        raise ValueError("Username must be 3 to 30 characters: letters, numbers, dot, dash or underscore.")
    if not (MIN_PASSWORD <= len(password or "") <= MAX_PASSWORD):
        raise ValueError(f"Password must be {MIN_PASSWORD} to {MAX_PASSWORD} characters.")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(candidate, bytes.fromhex(digest))
    except (ValueError, TypeError):
        return False


# Checked when the username does not exist, so a missing user takes as long as a wrong password.
DUMMY_HASH = hash_password("not-a-real-password")


# ---- tokens -----------------------------------------------------------------------------------

def create_token(user_id: int, username: str, secret: str, hours: float = TOKEN_HOURS, now: float | None = None) -> str:
    issued = int(now if now is not None else time.time())
    payload = {"sub": str(user_id), "name": username, "iat": issued, "exp": issued + int(hours * 3600)}
    return jwt.encode(payload, secret, algorithm="HS256")


def decode_token(token: str, secret: str) -> int:
    try:
        payload = jwt.decode(token, secret, algorithms=["HS256"], options={"require": ["exp", "sub"]})
        return int(payload["sub"])
    except jwt.ExpiredSignatureError:
        raise AuthError("Your session expired. Log in again.") from None
    except (jwt.InvalidTokenError, ValueError, KeyError):
        raise AuthError("Not logged in.") from None


def user_from_header(authorization: str | None, secret: str) -> int:
    if not authorization:
        raise AuthError("Not logged in.")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthError("Not logged in.")
    return decode_token(token.strip(), secret)


# ---- slowing down password guessing -----------------------------------------------------------

class LoginLimiter:
    """At most `limit` failed logins per username in `window` seconds (kept in memory)."""

    def __init__(self, limit: int = 5, window: float = 300.0, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._fails: dict[str, list[float]] = {}

    def _recent(self, key: str) -> list[float]:
        cutoff = self.clock() - self.window
        recent = [t for t in self._fails.get(key.lower(), []) if t > cutoff]
        self._fails[key.lower()] = recent
        return recent

    def check(self, key: str) -> None:
        if len(self._recent(key)) >= self.limit:
            raise AuthError("Too many failed attempts. Wait a few minutes and try again.", status=429)

    def fail(self, key: str) -> None:
        self._recent(key).append(self.clock())

    def reset(self, key: str) -> None:
        self._fails.pop(key.lower(), None)
