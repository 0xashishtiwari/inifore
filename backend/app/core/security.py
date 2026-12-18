"""Password hashing (Argon2id) and JWT access-token primitives.

Only hashes are stored and only signed tokens leave the server: plain
passwords are never persisted or logged, and password hashes are
never serialised into API responses.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi.security import OAuth2PasswordBearer

from app.core.config import get_settings

# Argon2id with secure defaults (memory/time/parallelism tuned by argon2-cffi).
_password_hasher = PasswordHasher()

# Bearer-token extraction for `Authorization: Bearer <token>` headers.
oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{get_settings().api_v1_prefix}/auth/login"
)

_dummy_hash: str | None = None


def hash_password(password: str) -> str:
    """Hash a plain-text password with Argon2id (never store the plain text)."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Check ``password`` against a stored Argon2 hash. False on any error."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerificationError, InvalidHashError):
        return False


def get_dummy_hash() -> str:
    """Return a valid hash used to equalise login timing for unknown users."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = _password_hasher.hash("timing-equalisation-dummy")
    return _dummy_hash


def create_access_token(
    subject: str | UUID, expires_delta: timedelta | None = None
) -> str:
    """Create a signed JWT access token for ``subject`` (typically a user ID)."""
    settings = get_settings()
    now = datetime.now(UTC)
    expires = now + (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.access_token_expire_minutes)
    )
    payload: dict[str, Any] = {
        "sub": str(subject),
        "type": "access",
        "iat": now,
        "exp": expires,
    }
    return jwt.encode(
        payload, settings.auth_secret_key, algorithm=settings.auth_algorithm
    )


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate signature + expiry and return the token payload.

    Raises:
        jwt.InvalidTokenError: If the token is malformed, has a bad
            signature, is expired, or is not an access token.
    """
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.auth_secret_key,
        algorithms=[settings.auth_algorithm],
    )
    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Token is not an access token")
    return payload
