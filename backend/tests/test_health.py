"""Tests for GET /api/v1/health."""

from fastapi.testclient import TestClient


def test_health_returns_200(client: TestClient) -> None:
    """Health endpoint responds with HTTP 200."""
    response = client.get("/api/v1/health")
    assert response.status_code == 200


def test_health_returns_expected_json(client: TestClient) -> None:
    """Health endpoint returns the expected status payload."""
    response = client.get("/api/v1/health")
    assert response.json() == {
        "status": "healthy",
        "service": "inifore",
    }
