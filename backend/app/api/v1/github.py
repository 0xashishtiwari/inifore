"""GitHub App installation endpoints.

``POST /github/installation/initiate`` (authenticated) issues a
single-use, expiring ``state`` bound to the current user and returns
the GitHub install URL. ``GET /github/callback`` is GitHub's setup-URL
redirect target after the user installs/updates the App: it validates
and consumes the state (never any ``user_id`` from the URL), verifies
the installation with GitHub, and persists the user association. This
is intentionally *not* an OAuth login callback — no authorization
code is involved. Tokens/secrets are never returned.
"""

import math

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.github_client import (
    GitHubAPIError,
    GitHubClient,
    GitHubRateLimitError,
)
from app.api.deps import get_current_user, get_github_client
from app.core.database import get_db
from app.core.logging import get_logger
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository
from app.models.user import User
from app.schemas.github import (
    GitHubInstallationResponse,
    GitHubInstallInitiateResponse,
    GitHubRepositoryListResponse,
    GitHubRepositoryResponse,
)
from app.services.github_auth_service import GitHubAppConfigError
from app.services.github_installation_service import (
    InstallationAlreadyConnectedError,
    InvalidStateError,
    complete_installation,
    consume_installation_state,
    initiate_installation,
)
from app.services.github_repository_service import sync_user_repositories

logger = get_logger(__name__)

router = APIRouter(prefix="/github", tags=["github"])

_ALLOWED_SETUP_ACTIONS = {"install", "update", "request"}


@router.post("/installation/initiate", response_model=GitHubInstallInitiateResponse)
def initiate_github_installation(
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> GitHubInstallInitiateResponse:
    """Start the installation flow for the authenticated user."""
    try:
        state, expires_at, install_url = initiate_installation(db, current_user)
    except GitHubAppConfigError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub App is not configured on the server",
        ) from None
    return GitHubInstallInitiateResponse(
        install_url=install_url,
        state=state,
        state_expires_at=expires_at,
    )


@router.get("/callback", response_model=GitHubInstallationResponse)
def github_installation_callback(
    installation_id: int | None = Query(default=None),
    setup_action: str | None = Query(default=None),
    state: str | None = Query(default=None),
    db: Session = Depends(get_db),  # noqa: B008
    client: GitHubClient = Depends(get_github_client),  # noqa: B008
) -> GitHubInstallationResponse:
    """Handle GitHub's post-installation redirect and connect the App.

    Query parameters are GitHub's ``installation_id``, ``setup_action``
    and the echoed ``state``. The associated user comes exclusively
    from the consumed state row — never from the URL.
    """
    if setup_action is not None and setup_action not in _ALLOWED_SETUP_ACTIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported setup_action",
        )
    if installation_id is None or installation_id <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="installation_id is required",
        )
    if not state:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired installation state",
        )

    try:
        user_id = consume_installation_state(db, state)
    except InvalidStateError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired installation state",
        ) from None

    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired installation state",
        )

    try:
        installation: GitHubInstallation = complete_installation(
            db, user_id=user_id, installation_id=installation_id, client=client
        )
    except InstallationAlreadyConnectedError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="GitHub installation is already connected to another account",
        ) from None
    except GitHubAppConfigError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub App is not configured on the server",
        ) from None
    except GitHubAPIError as exc:
        logger.warning(
            "GitHub installation verification failed",
            extra={"github_installation_id": str(installation_id)},
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not verify the GitHub installation",
        ) from exc
    finally:
        client.close()

    return GitHubInstallationResponse(
        id=installation.id,
        installation_id=installation.installation_id,
        account_login=installation.account_login,
        account_type=installation.account_type,
    )


@router.get("/repositories", response_model=GitHubRepositoryListResponse)
def list_github_repositories(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    client: GitHubClient = Depends(get_github_client),  # noqa: B008
) -> GitHubRepositoryListResponse:
    """Sync and list repositories from the current user's installations.

    Sync-on-read: metadata is refreshed from GitHub (using short-lived
    installation tokens that are never exposed) and persisted, then a
    paginated page of accessible repositories is returned from the
    database. Only installations owned by the authenticated user are
    ever accessed. Errors: 503 GitHub not configured, 429 rate
    limited, 502 other GitHub API failures (incl. expired tokens).
    """
    try:
        sync_user_repositories(db, current_user, client)
    except GitHubRateLimitError as exc:
        headers = (
            {"Retry-After": str(exc.retry_after_seconds)}
            if exc.retry_after_seconds
            else None
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="GitHub API rate limit exceeded; retry later",
            headers=headers,
        ) from exc
    except GitHubAppConfigError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="GitHub App is not configured on the server",
        ) from None
    except GitHubAPIError as exc:
        logger.warning(
            "GitHub repository sync failed",
            extra={"user_id": str(current_user.id)},
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Could not fetch repositories from GitHub",
        ) from exc
    finally:
        client.close()

    accessible = (
        Repository.user_id == current_user.id,
        Repository.is_accessible.is_(True),
    )
    total = db.scalar(select(func.count()).select_from(Repository).where(*accessible))
    rows = db.scalars(
        select(Repository)
        .where(*accessible)
        .order_by(Repository.full_name)
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()
    return GitHubRepositoryListResponse(
        items=[GitHubRepositoryResponse.model_validate(row) for row in rows],
        total=total,
        page=page,
        per_page=per_page,
        total_pages=math.ceil(total / per_page) if total else 0,
    )
