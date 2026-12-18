"""Request/response schemas for repository import endpoints.

Responses deliberately exclude internal fields: no filesystem paths,
no workspace identifiers, no Celery task ids, and never any tokens.
"""

import re
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

_SHA_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


class StartRepositoryImportRequest(BaseModel):
    """Request body for starting a repository import."""

    branch: str | None = Field(default=None, max_length=255)

    @field_validator("branch")
    @classmethod
    def _validate_branch(cls, value: str | None) -> str | None:
        """Reject branch strings that are unsafe or meaningless as refs."""
        if value is None:
            return None
        branch = value.strip()
        if not branch:
            return None
        if (
            branch.startswith(("-", "/"))
            or branch.endswith(("/", ".lock"))
            or ".." in branch
            or any(c in branch for c in "~^:?*[\\")
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in branch)
        ):
            raise ValueError("Invalid branch name")
        return branch


class RepositoryImportResponse(BaseModel):
    """Public view of an import job (no internal paths/identifiers)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    status: str
    branch: str
    commit_sha: str
    file_count: int | None = None
    size_bytes: int | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("commit_sha")
    @classmethod
    def _validate_sha_shape(cls, value: str) -> str:
        if not _SHA_RE.fullmatch(value.lower()):
            raise ValueError("Invalid commit SHA")
        return value.lower()
