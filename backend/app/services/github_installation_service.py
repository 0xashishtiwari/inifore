"""GitHub App installation flow: state issuance/consumption, verification.

Security model:
- Only an authenticated user can initiate (the route enforces this).
- Initiation issues a cryptographically random ``state``; only its
  SHA-256 hash is stored, bound to that user with a short expiry.
- The callback (an unauthenticated browser redirect from GitHub)
  validates and immediately *consumes* the state — single use, so it
  cannot be replayed — and derives the user solely from the stored
  state row. A ``user_id`` in the callback URL is never trusted.
- The installation is then verified against the GitHub API (fetch the
  installation + exchange an App JWT for an installation token). The
  token is used only to prove access and is then discarded — never
  stored, returned, or logged.
"""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.github_client import GitHubClient
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.github_install_state import GitHubInstallState
from app.models.github_installation import GitHubInstallation
from app.models.user import User
from app.services.github_auth_service import GitHubAppConfigError

logger = get_logger(__name__)

STATE_TOKEN_BYTES = 32  # 256 bits of entropy


class InvalidStateError(Exception):
    """Raised when a callback state is unknown, consumed, or expired."""


class InstallationAlreadyConnectedError(Exception):
    """Raised when an installation already belongs to a different user."""


def _hash_state(raw_state: str) -> str:
    """Return the SHA-256 hex digest stored in place of the raw state."""
    return hashlib.sha256(raw_state.encode("utf-8")).hexdigest()


def initiate_installation(
    db: Session,
    user: User,
    settings: Settings | None = None,
) -> tuple[str, datetime, str]:
    """Create a pending installation state for ``user``.

    Returns:
        ``(raw_state, expires_at, install_url)`` — the raw state is
        returned only here (inside the install URL); at rest only its
        hash exists in the database.

    Raises:
        GitHubAppConfigError: If ``GITHUB_APP_SLUG`` is not configured.
    """
    settings = settings or get_settings()
    if not settings.github_app_slug:
        raise GitHubAppConfigError(
            "GitHub App configuration incomplete; missing environment "
            "variable(s): GITHUB_APP_SLUG (see .env.example)"
        )

    raw_state = secrets.token_urlsafe(STATE_TOKEN_BYTES)
    expires_at = datetime.now(UTC) + timedelta(
        minutes=settings.github_install_state_ttl_minutes
    )
    db.add(
        GitHubInstallState(
            user_id=user.id,
            state_hash=_hash_state(raw_state),
            expires_at=expires_at,
        )
    )
    db.commit()
    install_url = (
        f"https://github.com/apps/{settings.github_app_slug}"
        f"/installations/new?state={raw_state}"
    )
    logger.info(
        "GitHub installation initiated",
        extra={"user_id": str(user.id)},
    )
    return raw_state, expires_at, install_url


def consume_installation_state(db: Session, raw_state: str) -> UUID:
    """Validate and consume ``raw_state``; return the initiating user ID.

    The row is deleted (and committed) before returning — even if a
    later step fails — so one state can never be used twice.

    Raises:
        InvalidStateError: If the state is unknown or expired.
    """
    state_hash = _hash_state(raw_state)
    row = db.scalar(
        select(GitHubInstallState).where(GitHubInstallState.state_hash == state_hash)
    )
    if row is None:
        raise InvalidStateError("unknown installation state")

    user_id = row.user_id
    # Consume unconditionally (single-use): delete now, then check expiry.
    db.execute(
        delete(GitHubInstallState).where(GitHubInstallState.state_hash == state_hash)
    )
    db.commit()

    expires_at = row.expires_at
    if expires_at.tzinfo is None:  # SQLite may return naive datetimes
        expires_at = expires_at.replace(tzinfo=UTC)
    if expires_at <= datetime.now(UTC):
        raise InvalidStateError("expired installation state")
    return user_id


def complete_installation(
    db: Session,
    *,
    user_id: UUID,
    installation_id: int,
    client: GitHubClient,
) -> GitHubInstallation:
    """Verify an installation with GitHub and persist the association.

    Verification = fetch the installation with the App JWT *and*
    successfully exchange it for an installation access token (which
    proves the installation exists and is not revoked). The token is
    discarded immediately; it is never persisted.

    Raises:
        GitHubAPIError: If GitHub verification fails.
        InstallationAlreadyConnectedError: If the installation already
            belongs to a different user.
    """
    info = client.get_installation(installation_id)
    client.create_installation_access_token(installation_id)  # discarded

    existing_for_user = db.scalar(
        select(GitHubInstallation).where(
            GitHubInstallation.user_id == user_id,
            GitHubInstallation.installation_id == installation_id,
        )
    )
    if existing_for_user is not None:
        # Idempotent re-callback for the same user: refresh account details.
        existing_for_user.account_login = info.account_login
        existing_for_user.account_type = info.account_type
        db.commit()
        db.refresh(existing_for_user)
        return existing_for_user

    existing_for_other = db.scalar(
        select(GitHubInstallation).where(
            GitHubInstallation.installation_id == installation_id
        )
    )
    if existing_for_other is not None:
        raise InstallationAlreadyConnectedError

    installation = GitHubInstallation(
        user_id=user_id,
        installation_id=installation_id,
        account_login=info.account_login,
        account_type=info.account_type,
    )
    db.add(installation)
    try:
        db.commit()
    except IntegrityError as exc:
        # Concurrent callback persisted it first; re-read to classify.
        db.rollback()
        existing = db.scalar(
            select(GitHubInstallation).where(
                GitHubInstallation.installation_id == installation_id
            )
        )
        if existing is not None and existing.user_id == user_id:
            return existing
        raise InstallationAlreadyConnectedError from exc
    db.refresh(installation)
    logger.info(
        "GitHub installation connected",
        extra={
            "user_id": str(user_id),
            "github_installation_id": str(installation_id),
        },
    )
    return installation
