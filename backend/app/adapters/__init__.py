"""Adapters for external systems (GitHub client)."""

from app.adapters.github_client import (
    GitHubAPIError,
    GitHubClient,
    GitHubInstallationInfo,
    GitHubRateLimitError,
    GitHubRepositoryInfo,
    GitHubRepositoryPage,
    InstallationAccessToken,
)

__all__ = [
    "GitHubAPIError",
    "GitHubClient",
    "GitHubInstallationInfo",
    "GitHubRateLimitError",
    "GitHubRepositoryInfo",
    "GitHubRepositoryPage",
    "InstallationAccessToken",
]
