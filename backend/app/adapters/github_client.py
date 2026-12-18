"""HTTPX-based GitHub API client for GitHub App authentication.

Currently implements only the App-JWT → installation-access-token
exchange (``POST /app/installations/{id}/access_tokens``). Repository
listing, cloning, webhooks and OAuth are intentionally not implemented
yet. Access tokens are kept server-side in memory only and are never
logged (instances are also excluded from ``repr`` output).
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Self
from urllib.parse import quote

import httpx

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.services.github_auth_service import GitHubAppJWTService

logger = get_logger(__name__)

GITHUB_API_VERSION = "2022-11-28"
_USER_AGENT = "inifore"


class GitHubAPIError(Exception):
    """Raised when the GitHub API returns an error (never carries tokens)."""

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class GitHubRateLimitError(GitHubAPIError):
    """Raised when GitHub rate-limits a request (HTTP 403/429 + quota exhausted)."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code)
        self.retry_after_seconds = retry_after_seconds


@dataclass(frozen=True)
class InstallationAccessToken:
    """A short-lived GitHub installation access token."""

    token: str = field(repr=False)
    expires_at: datetime
    permissions: dict[str, str]
    repository_selection: str | None = None


@dataclass(frozen=True)
class GitHubInstallationInfo:
    """Verified details of a GitHub App installation."""

    installation_id: int
    account_login: str
    account_type: str | None = None
    account_id: int | None = None


@dataclass(frozen=True)
class GitHubRepositoryInfo:
    """Repository metadata as returned by the GitHub REST API."""

    github_repo_id: int
    name: str
    full_name: str
    description: str | None = None
    is_private: bool = False
    default_branch: str | None = None
    html_url: str | None = None
    owner_login: str | None = None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class GitHubRepositoryPage:
    """One page of installation repositories plus the overall total."""

    repositories: list[GitHubRepositoryInfo]
    total_count: int


class GitHubClient:
    """Synchronous GitHub API client authenticated as a GitHub App."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        auth_service: GitHubAppJWTService | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._settings = settings or get_settings()
        self._auth_service = auth_service or GitHubAppJWTService(self._settings)
        self._client = httpx.Client(
            base_url=self._settings.github_api_base_url,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": GITHUB_API_VERSION,
                "User-Agent": _USER_AGENT,
            },
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        """Close the underlying HTTP client."""
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def generate_app_jwt(self) -> str:
        """Return a fresh GitHub App JWT (for App-level API calls)."""
        return self._auth_service.generate_jwt()

    def get_installation(self, installation_id: int) -> GitHubInstallationInfo:
        """Fetch and verify an installation via ``GET /app/installations/{id}``.

        Raises:
            GitHubAPIError: On transport failure, a non-2xx response
                (e.g. 404 for an unknown/revoked installation), or an
                unexpected payload shape.
        """
        if installation_id <= 0:
            raise ValueError("installation_id must be a positive integer")

        app_jwt = self.generate_app_jwt()
        try:
            response = self._client.get(
                f"/app/installations/{installation_id}",
                headers={"Authorization": f"Bearer {app_jwt}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                "Could not reach the GitHub API to verify the installation "
                f"(installation_id={installation_id}): {exc}"
            ) from exc

        if response.status_code != 200:
            raise GitHubAPIError(
                "GitHub API could not verify the installation "
                f"(HTTP {response.status_code}, "
                f"installation_id={installation_id}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )

        payload = response.json()
        account = payload.get("account") or {}
        account_login = account.get("login")
        if not account_login:
            raise GitHubAPIError(
                "Unexpected GitHub API response when verifying the "
                f"installation (installation_id={installation_id})"
            )
        return GitHubInstallationInfo(
            installation_id=int(payload.get("id", installation_id)),
            account_login=str(account_login),
            account_type=account.get("type"),
            account_id=account.get("id"),
        )

    def create_installation_access_token(
        self, installation_id: int
    ) -> InstallationAccessToken:
        """Exchange an App JWT for an installation access token.

        Raises:
            GitHubAPIError: On transport failure or a non-2xx response
                (the message contains GitHub's error text only — never
                the App JWT or any access token).
        """
        if installation_id <= 0:
            raise ValueError("installation_id must be a positive integer")

        app_jwt = self.generate_app_jwt()
        try:
            response = self._client.post(
                f"/app/installations/{installation_id}/access_tokens",
                headers={"Authorization": f"Bearer {app_jwt}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                "Could not reach the GitHub API to create an installation "
                f"access token: {exc}"
            ) from exc

        if response.status_code not in (200, 201):
            raise GitHubAPIError(
                "GitHub API rejected installation token creation "
                f"(HTTP {response.status_code}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )

        payload = response.json()
        try:
            # Python 3.11+ fromisoformat accepts the trailing "Z" directly.
            expires_at = datetime.fromisoformat(str(payload["expires_at"]))
            access_token = InstallationAccessToken(
                token=str(payload["token"]),
                expires_at=expires_at,
                permissions=dict(payload.get("permissions") or {}),
                repository_selection=payload.get("repository_selection"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise GitHubAPIError(
                "Unexpected GitHub API response when creating an "
                "installation access token"
            ) from exc

        logger.info(
            "Created GitHub installation access token",
            extra={
                "github_installation_id": str(installation_id),
            },
        )
        return access_token

    def list_installation_repositories_page(
        self,
        installation_id: int,
        *,
        access_token: str,
        page: int = 1,
        per_page: int = 100,
    ) -> GitHubRepositoryPage:
        """Fetch one page via ``GET /installation/repositories``.

        Authenticates with a short-lived installation access token
        (obtained via :meth:`create_installation_access_token`); the
        token is sent only in the ``Authorization`` header and is never
        logged or included in errors. Results reflect the repositories
        granted to the installation (public and private, per the
        App's permissions and repository selection).

        Raises:
            GitHubRateLimitError: If GitHub's quota is exhausted.
            GitHubAPIError: On transport failure (e.g. an expired or
                revoked token yields HTTP 401) or a non-2xx response.
        """
        if installation_id <= 0:
            raise ValueError("installation_id must be a positive integer")
        if page < 1:
            raise ValueError("page must be >= 1")
        if not 1 <= per_page <= 100:
            raise ValueError("per_page must be between 1 and 100")

        try:
            response = self._client.get(
                "/installation/repositories",
                params={"page": page, "per_page": per_page},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                "Could not reach the GitHub API to list repositories "
                f"(installation_id={installation_id}): {exc}"
            ) from exc

        if response.status_code == 429 or (
            response.status_code == 403
            and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            raise GitHubRateLimitError(
                "GitHub API rate limit exceeded while listing repositories "
                f"(installation_id={installation_id})",
                status_code=response.status_code,
                retry_after_seconds=self._retry_after_seconds(response),
            )
        if response.status_code != 200:
            raise GitHubAPIError(
                "GitHub API rejected repository listing "
                f"(HTTP {response.status_code}, "
                f"installation_id={installation_id}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )

        payload = response.json()
        try:
            repositories = [
                self._parse_repository(entry) for entry in payload["repositories"]
            ]
            total_count = int(payload.get("total_count", len(repositories)))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise GitHubAPIError(
                "Unexpected GitHub API response when listing repositories "
                f"(installation_id={installation_id})"
            ) from exc
        return GitHubRepositoryPage(repositories=repositories, total_count=total_count)

    def get_repository(
        self, owner: str, repo: str, *, access_token: str
    ) -> GitHubRepositoryInfo:
        """Fetch one repository via ``GET /repos/{owner}/{repo}``.

        Backs import-time access verification: succeeds only when the
        installation token can see the repository. The token travels
        only in the ``Authorization`` header, never in errors/logs.

        Raises:
            GitHubRateLimitError: If GitHub's quota is exhausted.
            GitHubAPIError: On transport failure or a non-2xx response
                (404 = repository not accessible to this installation).
        """
        path = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
        try:
            response = self._client.get(
                path, headers={"Authorization": f"Bearer {access_token}"}
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                f"Could not reach the GitHub API to fetch repository "
                f"{owner}/{repo}: {exc}"
            ) from exc
        self._raise_for_rate_limit(response, f"repository {owner}/{repo}")
        if response.status_code != 200:
            raise GitHubAPIError(
                "GitHub API could not fetch the repository "
                f"(HTTP {response.status_code}, repository {owner}/{repo}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )
        try:
            return self._parse_repository(response.json())
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise GitHubAPIError(
                f"Unexpected GitHub API response for repository {owner}/{repo}"
            ) from exc

    def get_branch_head_sha(
        self, owner: str, repo: str, branch: str, *, access_token: str
    ) -> str:
        """Resolve a branch head commit SHA via ``GET /repos/…/branches/…``.

        Branch names are URL-quoted as a single path segment (slashes
        become ``%2F``). Returns the commit SHA GitHub reports; callers
        validate its shape before pinning an import to it.

        Raises:
            GitHubRateLimitError: If GitHub's quota is exhausted.
            GitHubAPIError: On transport failure or a non-2xx response
                (404 = branch not found).
        """
        path = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/branches/{quote(branch, safe='')}"
        )
        try:
            response = self._client.get(
                path, headers={"Authorization": f"Bearer {access_token}"}
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                f"Could not reach the GitHub API to resolve branch "
                f"{branch!r} of {owner}/{repo}: {exc}"
            ) from exc
        self._raise_for_rate_limit(response, f"branch {branch!r} of {owner}/{repo}")
        if response.status_code != 200:
            raise GitHubAPIError(
                "GitHub API could not resolve the branch "
                f"(HTTP {response.status_code}, branch {branch!r} "
                f"of {owner}/{repo}): {self._error_detail(response)}",
                status_code=response.status_code,
            )
        commit = (response.json() or {}).get("commit") or {}
        sha = commit.get("sha")
        if not isinstance(sha, str) or not sha:
            raise GitHubAPIError(
                f"Unexpected GitHub API response for branch {branch!r} "
                f"of {owner}/{repo}"
            )
        return sha

    # --- Pull-request write operations (monitoring change PRs) -------------
    # All take a short-lived installation access token and send it only
    # in the Authorization header.  They require the GitHub App to have
    # Contents (write) and Pull requests (write) permissions.

    def create_branch_ref(
        self, owner: str, repo: str, branch: str, sha: str, *, access_token: str
    ) -> None:
        """Create ``refs/heads/{branch}`` at ``sha`` (422 if it exists)."""
        path = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/git/refs"
        try:
            response = self._client.post(
                path,
                json={"ref": f"refs/heads/{branch}", "sha": sha},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                f"Could not reach the GitHub API to create branch {branch!r}: {exc}"
            ) from exc
        self._raise_for_rate_limit(response, f"branch {branch!r}")
        if response.status_code not in (200, 201):
            raise GitHubAPIError(
                "GitHub API could not create the branch "
                f"(HTTP {response.status_code}, branch {branch!r}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )

    def get_file_sha(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        ref: str,
        access_token: str,
    ) -> str | None:
        """Blob SHA of ``path`` on ``ref``, or None when it does not exist."""
        api_path = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/contents/{quote(path, safe='/')}"
        )
        try:
            response = self._client.get(
                api_path,
                params={"ref": ref},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                f"Could not reach the GitHub API to read {path!r}: {exc}"
            ) from exc
        self._raise_for_rate_limit(response, f"file {path!r}")
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            raise GitHubAPIError(
                "GitHub API could not read the file "
                f"(HTTP {response.status_code}, path {path!r}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )
        sha = response.json().get("sha")
        return str(sha) if sha else None

    def create_or_update_file(
        self,
        owner: str,
        repo: str,
        path: str,
        *,
        content_base64: str,
        message: str,
        branch: str,
        sha: str | None,
        access_token: str,
    ) -> str:
        """Create/update a file via the Contents API; returns commit SHA."""
        api_path = (
            f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}"
            f"/contents/{quote(path, safe='/')}"
        )
        payload: dict[str, object] = {
            "message": message,
            "content": content_base64,
            "branch": branch,
        }
        if sha:
            payload["sha"] = sha
        try:
            response = self._client.put(
                api_path,
                json=payload,
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                f"Could not reach the GitHub API to write {path!r}: {exc}"
            ) from exc
        self._raise_for_rate_limit(response, f"file {path!r}")
        if response.status_code not in (200, 201):
            raise GitHubAPIError(
                "GitHub API could not write the file "
                f"(HTTP {response.status_code}, path {path!r}): "
                f"{self._error_detail(response)}",
                status_code=response.status_code,
            )
        commit = response.json().get("commit") or {}
        commit_sha = commit.get("sha")
        if not isinstance(commit_sha, str) or not commit_sha:
            raise GitHubAPIError(
                f"Unexpected GitHub API response writing {path!r}"
            )
        return commit_sha

    def create_pull_request(
        self,
        owner: str,
        repo: str,
        *,
        title: str,
        head: str,
        base: str,
        body: str,
        access_token: str,
    ) -> tuple[int, str]:
        """Open a pull request; returns ``(number, html_url)``."""
        path = f"/repos/{quote(owner, safe='')}/{quote(repo, safe='')}/pulls"
        try:
            response = self._client.post(
                path,
                json={"title": title, "head": head, "base": base, "body": body},
                headers={"Authorization": f"Bearer {access_token}"},
            )
        except httpx.RequestError as exc:
            raise GitHubAPIError(
                "Could not reach the GitHub API to create a pull request: "
                f"{exc}"
            ) from exc
        self._raise_for_rate_limit(response, "pull request creation")
        if response.status_code not in (200, 201):
            raise GitHubAPIError(
                "GitHub API could not create the pull request "
                f"(HTTP {response.status_code}): {self._error_detail(response)}",
                status_code=response.status_code,
            )
        payload = response.json()
        try:
            return int(payload["number"]), str(payload["html_url"])
        except (KeyError, TypeError, ValueError) as exc:
            raise GitHubAPIError(
                "Unexpected GitHub API response creating a pull request"
            ) from exc

    def _raise_for_rate_limit(self, response: httpx.Response, what: str) -> None:
        """Raise GitHubRateLimitError when GitHub reports quota exhaustion."""
        if response.status_code == 429 or (
            response.status_code == 403
            and response.headers.get("x-ratelimit-remaining") == "0"
        ):
            raise GitHubRateLimitError(
                f"GitHub API rate limit exceeded while fetching {what}",
                status_code=response.status_code,
                retry_after_seconds=self._retry_after_seconds(response),
            )

    @staticmethod
    def _parse_repository(entry: dict[str, object]) -> GitHubRepositoryInfo:
        """Parse one GitHub repository object into ``GitHubRepositoryInfo``."""
        owner = entry.get("owner") or {}
        updated_at_raw = entry.get("updated_at")
        return GitHubRepositoryInfo(
            github_repo_id=int(entry["id"]),  # raises KeyError if malformed
            name=str(entry["name"]),
            full_name=str(entry["full_name"]),
            description=entry.get("description"),
            is_private=bool(entry.get("private", False)),
            default_branch=entry.get("default_branch"),
            html_url=entry.get("html_url"),
            owner_login=owner.get("login") if isinstance(owner, dict) else None,
            updated_at=(
                datetime.fromisoformat(str(updated_at_raw)) if updated_at_raw else None
            ),
        )

    @staticmethod
    def _retry_after_seconds(response: httpx.Response) -> int | None:
        """Best-effort Retry-After parsing (seconds) from response headers."""
        raw = response.headers.get("retry-after")
        if raw and raw.isdigit():
            return int(raw)
        return None

    @staticmethod
    def _error_detail(response: httpx.Response) -> str:
        """Extract GitHub's error message (truncated) without echoing secrets."""
        try:
            detail = str(response.json().get("message", "")).strip()
        except (ValueError, AttributeError):
            detail = ""
        return (detail or response.reason_phrase or "request failed")[:200]
