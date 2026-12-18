"""ORM models.

Importing this package registers every model on ``Base.metadata``,
which is what Alembic uses for autogeneration.
"""

from app.models.api_integration import APIIntegration
from app.models.github_install_state import GitHubInstallState
from app.models.github_installation import GitHubInstallation
from app.models.contract_snapshot import (
    ContractDiscoveryAttempt,
    ContractSnapshot,
)
from app.models.monitored_api import (
    ApiChangeEvent,
    ApprovalStatus,
    ChangeSeverity,
    ChangeStatus,
    MonitoredAPI,
    MonitoringStatus,
    MonitorSource,
    PullRequestRecord,
    PullRequestStatus,
)
from app.models.monitoring_source import MonitoringSource
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus
from app.models.repository_scan import (
    RepositoryScan,
    RepositoryScanFinding,
    RepositoryScanStatus,
    ScanFinding,
)
from app.models.user import User

__all__ = [
    "APIIntegration",
    "ApiChangeEvent",
    "ApprovalStatus",
    "ChangeSeverity",
    "ChangeStatus",
    "ContractDiscoveryAttempt",
    "ContractSnapshot",
    "GitHubInstallState",
    "GitHubInstallation",
    "MonitorSource",
    "MonitoredAPI",
    "MonitoringSource",
    "MonitoringStatus",
    "PullRequestRecord",
    "PullRequestStatus",
    "Repository",
    "RepositoryImport",
    "RepositoryImportStatus",
    "RepositoryScan",
    "RepositoryScanFinding",
    "RepositoryScanStatus",
    "ScanFinding",
    "User",
]
