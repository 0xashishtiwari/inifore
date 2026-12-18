"""Synchronize GitHub repository metadata into PostgreSQL.

Sync is scoped strictly to installations owned by the given user.
For each installation a short-lived access token is exchanged (and
discarded — never stored or returned), all repository pages are
fetched, and metadata is upserted in one transaction keyed by
``(github_installation_id, github_repo_id)``. Repositories that GitHub
no longer returns for an installation are flagged
``is_accessible=False`` instead of being deleted, preserving history.
"""

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.adapters.github_client import GitHubClient, GitHubRepositoryInfo
from app.core.logging import get_logger
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository
from app.models.user import User

logger = get_logger(__name__)

# GitHub's maximum page size for this endpoint; loop until exhausted.
GITHUB_PAGE_SIZE = 100
_MAX_PAGES = 1000  # safety bound against a misbehaving upstream


def _apply_info(row: Repository, info: GitHubRepositoryInfo) -> None:
    """Copy GitHub metadata onto a Repository row (ownership preserved)."""
    row.name = info.name
    row.full_name = info.full_name
    row.description = info.description
    row.is_private = info.is_private
    row.default_branch = info.default_branch
    row.html_url = info.html_url
    row.owner_login = info.owner_login
    row.github_updated_at = info.updated_at
    row.is_accessible = True


def sync_repositories_for_installation(
    db: Session,
    installation: GitHubInstallation,
    client: GitHubClient,
) -> list[Repository]:
    """Fetch and upsert all repositories for one installation.

    Raises:
        GitHubAPIError/GitHubRateLimitError: Propagated from the
            GitHub client (including 401 for an expired/invalid
            installation token); nothing is committed in that case.
    """
    access_token = client.create_installation_access_token(installation.installation_id)

    infos: list[GitHubRepositoryInfo] = []
    page = 1
    while page <= _MAX_PAGES:
        result = client.list_installation_repositories_page(
            installation.installation_id,
            access_token=access_token.token,
            page=page,
            per_page=GITHUB_PAGE_SIZE,
        )
        infos.extend(result.repositories)
        if (
            len(result.repositories) < GITHUB_PAGE_SIZE
            or len(infos) >= result.total_count
        ):
            break
        page += 1

    existing_by_github_id = {
        row.github_repo_id: row
        for row in db.scalars(
            select(Repository).where(
                Repository.github_installation_id == installation.id
            )
        ).all()
    }

    seen_github_ids: set[int] = set()
    synced: list[Repository] = []
    for info in infos:
        seen_github_ids.add(info.github_repo_id)
        row = existing_by_github_id.get(info.github_repo_id)
        if row is None:
            row = Repository(
                user_id=installation.user_id,
                github_installation_id=installation.id,
                github_repo_id=info.github_repo_id,
                name=info.name,
                full_name=info.full_name,
            )
            db.add(row)
            existing_by_github_id[info.github_repo_id] = row
        _apply_info(row, info)
        synced.append(row)

    # Flag repositories GitHub no longer returns (revoked/removed) as
    # inaccessible instead of deleting historical records.
    stale_stmt = update(Repository).where(
        Repository.github_installation_id == installation.id
    )
    if seen_github_ids:
        stale_stmt = stale_stmt.where(Repository.github_repo_id.notin_(seen_github_ids))
    db.execute(stale_stmt.values(is_accessible=False))

    db.commit()  # one transaction per installation
    logger.info(
        "Synced GitHub repositories for installation",
        extra={
            "user_id": str(installation.user_id),
            "github_installation_id": str(installation.installation_id),
        },
    )
    return synced


def sync_user_repositories(db: Session, user: User, client: GitHubClient) -> None:
    """Synchronize every installation owned by ``user`` (and no others)."""
    installations = db.scalars(
        select(GitHubInstallation)
        .where(GitHubInstallation.user_id == user.id)
        .order_by(GitHubInstallation.created_at)
    ).all()
    for installation in installations:
        sync_repositories_for_installation(db, installation, client)
