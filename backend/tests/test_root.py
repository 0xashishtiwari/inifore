"""Tests for GET / and the interactive API docs."""

from fastapi.testclient import TestClient

from app.core.config import get_settings


def test_root_returns_200(client: TestClient) -> None:
    """Root endpoint responds with HTTP 200."""
    response = client.get("/")
    assert response.status_code == 200


def test_root_returns_expected_json(client: TestClient) -> None:
    """Root endpoint returns the service message and configured version."""
    response = client.get("/")
    assert response.json() == {
        "message": "Inifore is running",
        "version": get_settings().app_version,
    }


def test_swagger_docs_available(client: TestClient) -> None:
    """Swagger UI is served at /docs."""
    response = client.get("/docs")
    assert response.status_code == 200
