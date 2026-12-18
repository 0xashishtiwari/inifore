"""Password hashing and JWT primitive tests."""

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from app.core.config import get_settings
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_hash_password_is_not_plaintext_and_verifies() -> None:
    """Argon2id hashes verify correctly and never equal the password."""
    hashed = hash_password("correct horse battery staple")
    assert hashed != "correct horse battery staple"
    assert hashed.startswith("$argon2id$")
    assert verify_password("correct horse battery staple", hashed) is True


def test_verify_password_rejects_wrong_password() -> None:
    """A wrong password does not verify against the stored hash."""
    hashed = hash_password("correct horse battery staple")
    assert verify_password("Tr0ub4dor&3", hashed) is False


def test_hash_password_is_salted() -> None:
    """Hashing the same password twice yields different hashes."""
    first = hash_password("same-password-123")
    second = hash_password("same-password-123")
    assert first != second
    assert verify_password("same-password-123", first) is True
    assert verify_password("same-password-123", second) is True


def test_verify_password_rejects_malformed_hash() -> None:
    """A malformed stored hash verifies as False instead of raising."""
    assert verify_password("whatever-123", "not-a-real-hash") is False


def test_access_token_roundtrip() -> None:
    """A created token decodes to sub/type claims."""
    token = create_access_token(subject="user-123")
    payload = decode_access_token(token)
    assert payload["sub"] == "user-123"
    assert payload["type"] == "access"
    assert "exp" in payload and "iat" in payload


def test_decode_rejects_expired_token() -> None:
    """An expired token raises ExpiredSignatureError."""
    token = create_access_token(subject="user-123", expires_delta=timedelta(minutes=-1))
    with pytest.raises(jwt.ExpiredSignatureError):
        decode_access_token(token)


def test_decode_rejects_wrong_secret() -> None:
    """A token signed with another secret raises InvalidTokenError."""
    settings = get_settings()
    now = datetime.now(UTC)
    forged = jwt.encode(
        {
            "sub": "user-123",
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        "wrong-secret-value-that-nobody-should-know-0123",
        algorithm=settings.auth_algorithm,
    )
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(forged)


def test_decode_rejects_non_access_token_type() -> None:
    """A correctly signed token of another type is not an access token."""
    settings = get_settings()
    now = datetime.now(UTC)
    other = jwt.encode(
        {
            "sub": "user-123",
            "type": "refresh",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.auth_secret_key,
        algorithm=settings.auth_algorithm,
    )
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token(other)


def test_decode_rejects_malformed_token() -> None:
    """Garbage input raises InvalidTokenError rather than returning data."""
    with pytest.raises(jwt.InvalidTokenError):
        decode_access_token("abc.def.ghi")
