"""Core scanner tests: detection, traversal safety, dedup, limits."""

from pathlib import Path

import pytest

from app.scanner import RepositoryScanner
from app.scanner.file_traversal import (
    ScanLimitExceeded,
    ScannerConfig,
    discover_files,
)
from app.scanner.language_detector import LanguageDetector, normalize_language
from app.scanner.models import IntegrationType
from tests.scanner_helpers import scan_text


def test_language_detector_distinguishes_supported(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    for name in ("a.py", "b.ts", "c.rs", "d.kt", "e.swift", "f.cs", "g.txt"):
        (workspace / name).write_text("x", encoding="utf-8")
    detector = LanguageDetector()
    discovered = discover_files(workspace, ScannerConfig())
    detection = detector.detect(discovered.source_files, workspace)
    assert detection.counts() == {
        "csharp": 1,
        "kotlin": 1,
        "python": 1,
        "rust": 1,
        "swift": 1,
        "typescript": 1,
    }


def test_normalize_language_aliases() -> None:
    assert normalize_language("C#") == "csharp"
    assert normalize_language("TS") == "typescript"
    assert normalize_language("py") == "python"
    assert normalize_language(None) is None


def test_excluded_directories_not_scanned(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    (workspace / "node_modules").mkdir(parents=True)
    (workspace / "node_modules" / "x.js").write_text(
        'fetch("https://excluded.example.com")\n', encoding="utf-8"
    )
    (workspace / "__pycache__").mkdir(parents=True)
    (workspace / "__pycache__" / "y.py").write_text(
        "import requests\nrequests.get('https://excluded.example.com')\n",
        encoding="utf-8",
    )
    (workspace / "ok.py").write_text(
        "import requests\nrequests.get('https://ok.example.com')\n", encoding="utf-8"
    )
    report = RepositoryScanner().scan(workspace)
    urls = [f.url for f in report.findings if f.url]
    assert urls == ["https://ok.example.com"]
    assert report.files_skipped >= 2


def test_oversized_file_skipped(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "big.py").write_text(
        "# "
        + "x" * 5000
        + "\nimport requests\nrequests.get('https://big.example.com')\n",
        encoding="utf-8",
    )
    scanner = RepositoryScanner(config=ScannerConfig(max_file_size_bytes=1024))
    report = scanner.scan(workspace)
    assert report.findings == []
    assert report.files_skipped >= 1
    assert report.files_scanned == 0


def test_real_env_file_never_read(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / ".env").write_text(
        "API_URL=https://env-secret.example.com\nAPI_KEY=super-secret-value\n",
        encoding="utf-8",
    )
    (workspace / "a.py").write_text(
        "import requests\nrequests.get('https://ok.example.com')\n", encoding="utf-8"
    )
    report = RepositoryScanner().scan(workspace)
    blob = repr([f.model_dump(mode="json") for f in report.findings])
    assert "env-secret.example.com" not in blob
    assert "super-secret-value" not in blob


def test_duplicate_findings_collapsed(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "dup.py",
        "import requests\n"
        "requests.get('https://api.example.com/x'); requests.get('https://api.example.com/x')\n",
    )
    hits = [f for f in report.findings if f.url == "https://api.example.com/x"]
    assert len(hits) == 1


def test_scan_timeout_limit() -> None:
    import time

    from app.scanner.file_traversal import DiscoveredFiles

    discovered = DiscoveredFiles(deadline=time.monotonic() - 1)
    with pytest.raises(ScanLimitExceeded):
        discovered.check_timeout(ScannerConfig())


def test_binary_file_skipped(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "data.py").write_bytes(b"\x00\x01\x02binary")
    (workspace / "ok.py").write_text(
        "import requests\nrequests.get('https://ok.example.com')\n", encoding="utf-8"
    )
    report = RepositoryScanner().scan(workspace)
    assert [f.url for f in report.findings if f.url] == ["https://ok.example.com"]


def test_symlink_outside_workspace_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    secret = outside / "secret.py"
    secret.write_text(
        "import requests\nrequests.get('https://outside.example.com')\n",
        encoding="utf-8",
    )
    workspace = tmp_path / "ws"
    workspace.mkdir()
    try:
        (workspace / "link.py").symlink_to(secret)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks unavailable on this platform")
    (workspace / "ok.py").write_text(
        "import requests\nrequests.get('https://ok.example.com')\n", encoding="utf-8"
    )
    report = RepositoryScanner().scan(workspace)
    urls = [f.url for f in report.findings if f.url]
    assert urls == ["https://ok.example.com"]
    assert report.files_skipped >= 1


def test_missing_workspace_raises(tmp_path: Path) -> None:
    with pytest.raises(Exception) as excinfo:
        RepositoryScanner().scan(tmp_path / "missing")
    assert "not available" in str(excinfo.value)


def test_internal_apis_are_classified_not_third_party(tmp_path: Path) -> None:
    """Internal/local findings are retained but classified out of the
    primary third-party listing; third-party calls are kept as such."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "app.ts").write_text(
        'fetch("/api/admin/documents");\n'  # in-house route
        'fetch("http://localhost:3000/api/me");\n'  # local dev server
        'fetch("http://192.168.1.10:8000/v1");\n'  # private network
        'fetch("http://backend:8000/internal");\n'  # intranet hostname
        'fetch("https://api.example.com/users");\n'  # third-party
        'const u = true ? "/api/items/1" : "/api/items";\n'
        "fetch(u);\n"  # in-house via ternary assignment
        "fetch(`${process.env.SUPABASE_URL}/rest/v1/items`);\n",  # unresolved destination
        encoding="utf-8",
    )
    (workspace / "svc.py").write_text(
        "import requests\n"
        "requests.get('http://10.0.0.5/admin')\n"  # private network
        "requests.get('https://api.stripe.com/v1/charges')\n"  # third-party
        "from openai import OpenAI\n",  # SDK import without an operation
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    by_endpoint = {
        f.url or f.url_template: f.api_classification.value for f in report.findings
    }
    assert by_endpoint["https://api.example.com/users"] == "THIRD_PARTY_API"
    assert by_endpoint["https://api.stripe.com/v1/charges"] == "THIRD_PARTY_API"
    assert by_endpoint["/api/admin/documents"] == "INTERNAL_API"
    assert by_endpoint["http://localhost:3000/api/me"] == "LOCAL_OR_DEVELOPMENT"
    assert by_endpoint["http://192.168.1.10:8000/v1"] == "LOCAL_OR_DEVELOPMENT"
    assert by_endpoint["http://backend:8000/internal"] == "LOCAL_OR_DEVELOPMENT"
    assert by_endpoint["http://10.0.0.5/admin"] == "LOCAL_OR_DEVELOPMENT"
    # An environment reference preserves the outbound-call evidence,
    # but does not prove which external service receives the request.
    assert any(
        f.api_classification.value == "UNKNOWN_EXTERNAL"
        and "${SUPABASE_URL}" in (f.url_template or "")
        for f in report.findings
    )
    assert any(f.sdk_name == "OpenAI" for f in report.findings)
    # Primary listing = third-party only.
    third_party = [
        f for f in report.findings if f.api_classification.value == "THIRD_PARTY_API"
    ]
    assert report.third_party_findings == len(third_party) == 2
    assert report.internal_findings_skipped == len(report.findings) - 2
    assert report.classification_counts["INTERNAL_API"] == 2
    assert report.classification_counts["LOCAL_OR_DEVELOPMENT"] == 4


def test_integration_types_present(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.py",
        "import requests\n"
        "requests.get('https://api.example.com/x')\n"
        "API_URL = 'https://unused.example.com/y'\n",
    )
    types = {f.integration_type for f in report.findings}
    assert IntegrationType.DIRECT_HTTP in types
    assert IntegrationType.CONFIGURATION in types
