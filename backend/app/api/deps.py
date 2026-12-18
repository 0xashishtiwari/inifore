"""Shared API dependencies."""

from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.github_client import GitHubClient
from app.core.database import get_db
from app.core.security import decode_access_token, oauth2_scheme
from app.models.user import User


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db),  # noqa: B008  (idiomatic FastAPI)
) -> User:
    """Resolve the bearer token to the authenticated user or raise 401.

    Validates the JWT signature and expiry (via PyJWT) and confirms the
    token's subject still exists. Used as ``Depends(get_current_user)``
    on protected endpoints.
    """
    credentials_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_access_token(token)
    except jwt.InvalidTokenError:
        raise credentials_error from None

    subject = payload.get("sub")
    if not subject:
        raise credentials_error
    try:
        user_id = UUID(str(subject))
    except ValueError:
        raise credentials_error from None

    user = db.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise credentials_error
    return user


def get_github_client() -> GitHubClient:
    """Build the GitHub API client for one request (dependency override point)."""
    return GitHubClient()
