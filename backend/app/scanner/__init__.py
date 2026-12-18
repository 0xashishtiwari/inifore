"""Multi-language repository scanner (static analysis only).

The scanner discovers external API integrations from imported
repository source text.  It never executes repository code, never
installs dependencies, and never follows discovered URLs.
"""

from app.scanner.file_traversal import ScannerConfig
from app.scanner.models import (
    DetectionMethod,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
    ScanReport,
)
from app.scanner.orchestrator import RepositoryScanner, ScanTimeoutError

__all__ = [
    "DetectionMethod",
    "IntegrationType",
    "NormalizedFinding",
    "RepositoryScanner",
    "ResolutionStatus",
    "ScanReport",
    "ScanTimeoutError",
    "ScannerConfig",
]
