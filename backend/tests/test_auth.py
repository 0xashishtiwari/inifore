"""Authentication endpoint tests (isolated SQLite test database)."""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import create_access_token, verify_password
from app.models.user import User

EMAIL = "user@example.com"
PASSWORD = "supersecret-password"


def _register(client: TestClient, email: str = EMAIL, password: str = PASSWORD):
    return client.post(
        "/api/v1/auth/register", json={"email": email, "password": password}
    )


def _login(client: TestClient, email: str = EMAIL, password: str = PASSWORD):
    return client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )


def _register_and_login(client: TestClient) -> str:
    assert _register(client).status_code == 201
    response = _login(client)
    assert response.status_code == 200
    return response.json()["access_token"]


def test_register_success(auth_client: TestClient) -> None:
    """Registration returns 201 with public user fields only."""
    response = _register(auth_client)
    assert response.status_code == 201
    body = response.json()
    assert set(body) == {"id", "email", "created_at", "updated_at"}
    assert body["email"] == EMAIL
    uuid.UUID(body["id"])  # parses as UUID
    assert "password" not in body and "password_hash" not in body


def test_register_stores_argon2_hash_not_plaintext(
    auth_client: TestClient, db_session: Session
) -> None:
    """The database holds an Argon2id hash, never the plain password."""
    assert _register(auth_client).status_code == 201
    user = db_session.scalar(select(User).where(User.email == EMAIL))
    assert user is not None
    assert user.password_hash != PASSWORD
    assert user.password_hash.startswith("$argon2id$")
    assert verify_password(PASSWORD, user.password_hash) is True


def test_register_duplicate_email_conflict(auth_client: TestClient) -> None:
    """Registering the same email twice yields 409."""
    assert _register(auth_client).status_code == 201
    response = _register(auth_client)
    assert response.status_code == 409


def test_register_duplicate_email_case_insensitive(
    auth_client: TestClient,
) -> None:
    """Emails differing only by case are also duplicates."""
    assert _register(auth_client, email="User@Example.COM").status_code == 201
    assert _register(auth_client, email="user@example.com").status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "not-an-email", "password": PASSWORD},
        {"email": EMAIL, "password": "short"},
        {"email": EMAIL},
        {"password": PASSWORD},
    ],
)
def test_register_validation_errors(
    auth_client: TestClient, payload: dict[str, str]
) -> None:
    """Malformed emails / short passwords are rejected with 422."""
    response = auth_client.post("/api/v1/auth/register", json=payload)
    assert response.status_code == 422


def test_login_success_returns_bearer_token(auth_client: TestClient) -> None:
    """Login returns a bearer access token with an expiry (seconds)."""
    assert _register(auth_client).status_code == 201
    response = _login(auth_client)
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert isinstance(body["access_token"], str) and body["access_token"]
    assert body["expires_in"] == get_settings().access_token_expire_minutes * 60


def test_login_wrong_password_rejected(auth_client: TestClient) -> None:
    """A wrong password yields 401 without issuing a token."""
    assert _register(auth_client).status_code == 201
    response = _login(auth_client, password="wrong-password")
    assert response.status_code == 401
    assert "access_token" not in response.json()


def test_login_unknown_email_rejected(auth_client: TestClient) -> None:
    """An unregistered email yields the same 401 as a wrong password."""
    response = _login(auth_client, email="nobody@example.com")
    assert response.status_code == 401


def test_me_returns_current_user(auth_client: TestClient) -> None:
    """GET /me with a valid token returns the authenticated user."""
    token = _register_and_login(auth_client)
    response = auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["email"] == EMAIL
    assert "password" not in body and "password_hash" not in body


def test_me_without_token_rejected(auth_client: TestClient) -> None:
    """GET /me without an Authorization header yields 401."""
    assert auth_client.get("/api/v1/auth/me").status_code == 401


def test_me_with_malformed_token_rejected(auth_client: TestClient) -> None:
    """GET /me with a garbage token yields 401."""
    response = auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": "Bearer not-a-jwt"}
    )
    assert response.status_code == 401


def test_me_with_wrong_secret_token_rejected(auth_client: TestClient) -> None:
    """A token signed with a different secret fails validation (401)."""
    now = datetime.now(UTC)
    forged = jwt.encode(
        {
            "sub": str(uuid.uuid4()),
            "type": "access",
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        "attacker-controlled-secret-nobody-knows-0123456789",
        algorithm="HS256",
    )
    response = auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {forged}"}
    )
    assert response.status_code == 401


def test_me_with_expired_token_rejected(auth_client: TestClient) -> None:
    """An expired (but correctly signed) token yields 401."""
    token = create_access_token(
        subject=uuid.uuid4(), expires_delta=timedelta(minutes=-5)
    )
    response = auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401


def test_me_with_token_for_unknown_user_rejected(
    auth_client: TestClient,
) -> None:
    """A valid token whose subject no longer exists yields 401."""
    token = create_access_token(subject=uuid.uuid4())
    response = auth_client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    assert response.status_code == 401
