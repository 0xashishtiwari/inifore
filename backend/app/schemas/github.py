"""Request/response schemas for GitHub installation endpoints."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class GitHubInstallInitiateResponse(BaseModel):
    """Response for initiating the GitHub App installation flow.

    The browser is redirected to ``install_url``; GitHub echoes the
    ``state`` back to our callback, binding it to the initiating user.
    """

    install_url: str
    state: str
    state_expires_at: datetime


class GitHubInstallationResponse(BaseModel):
    """Safe summary of a connected GitHub installation (no tokens/secrets)."""

    status: str = "connected"
    id: UUID
    installation_id: int
    account_login: str
    account_type: str | None = None


class GitHubRepositoryResponse(BaseModel):
    """One synchronized GitHub repository (no tokens/secrets)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    github_installation_id: UUID
    github_repo_id: int
    name: str
    full_name: str
    description: str | None = None
    is_private: bool = False
    default_branch: str | None = None
    html_url: str | None = None
    owner_login: str | None = None
    github_updated_at: datetime | None = None
    is_accessible: bool = True


class GitHubRepositoryListResponse(BaseModel):
    """Paginated list of the current user's synchronized repositories."""

    items: list[GitHubRepositoryResponse]
    total: int
    page: int
    per_page: int
    total_pages: int
