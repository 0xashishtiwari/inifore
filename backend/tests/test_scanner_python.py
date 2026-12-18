"""Python AST adapter tests (labelled fixture + inline patterns)."""

from pathlib import Path

import pytest

from app.scanner import RepositoryScanner
from app.scanner.adapters.base import AdapterContext
from app.scanner.adapters.python_adapter import PythonAdapter
from app.scanner.models import IntegrationType, ResolutionStatus
from tests.scanner_helpers import copy_fixture, line_of


def _direct(report, url):
    return [
        f
        for f in report.findings
        if f.integration_type == IntegrationType.DIRECT_HTTP and f.url == url
    ]


def test_python_fixture_core_calls(tmp_path: Path) -> None:
    workspace = copy_fixture(tmp_path, "python")
    report = RepositoryScanner().scan(workspace)
    content = (workspace / "app.py").read_text(encoding="utf-8")

    users = _direct(report, "https://api.example.com/users")
    assert len(users) == 1
    assert users[0].http_method == "GET"
    assert users[0].http_client_library == "requests"
    assert users[0].line_number == line_of(content, "req.get(BASE_URL")
    assert users[0].function_name == "load_users"
    assert users[0].resolution_status == ResolutionStatus.CONFIRMED
    assert users[0].evidence["pattern"] == "requests.get"

    items = _direct(report, "https://api.example.com/items")
    assert len(items) == 1 and items[0].http_method == "POST"
    assert items[0].function_name == "create_item"

    direct = _direct(report, "https://direct.example.com/things")
    assert len(direct) == 1 and direct[0].http_client_library == "httpx"

    deleted = _direct(report, "https://api.example.com/v1/things/1")
    assert len(deleted) == 1 and deleted[0].http_method == "DELETE"
    assert deleted[0].function_name == "load_with_client"


def test_python_fixture_unresolved_and_sdk(tmp_path: Path) -> None:
    workspace = copy_fixture(tmp_path, "python")
    report = RepositoryScanner().scan(workspace)

    unresolved = [
        f for f in report.findings if f.resolution_status == ResolutionStatus.UNRESOLVED
    ]
    assert len(unresolved) == 2
    templates = {f.url_template for f in unresolved}
    assert "${DYNAMIC_URL}" in templates
    assert "{url}" in templates
    for finding in unresolved:
        assert finding.url is None
        assert finding.evidence["resolution_reason"]

    sdk = [f for f in report.findings if f.integration_type == IntegrationType.SDK]
    assert len(sdk) == 3
    assert {f.sdk_name for f in sdk} == {"OpenAI"}
    operations = [
        f.evidence.get("operation") for f in sdk if f.evidence.get("operation")
    ]
    assert operations == ["chat.completions.create"]
    # No invented HTTP URL for SDK usage.
    assert all(f.url is None for f in sdk)


def test_imported_custom_python_wrapper_preserves_both_locations(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "client.py").write_text(
        "import requests\n"
        "def send(url):\n"
        "    return requests.post(url)\n",
        encoding="utf-8",
    )
    (workspace / "payments.py").write_text(
        "from client import send as requestService\n"
        'requestService("https://payments.example.net/v1/payments")\n',
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    findings = [
        finding
        for finding in report.findings
        if finding.source_file == "payments.py"
        and finding.integration_type == IntegrationType.DIRECT_HTTP
    ]
    assert len(findings) == 1
    finding = findings[0]
    assert finding.url == "https://payments.example.net/v1/payments"
    assert finding.http_method == "POST"
    assert finding.http_client_library == "requests"
    assert finding.line_number == 2
    assert finding.evidence["wrapper_definition"]["line_number"] == 2
    assert finding.evidence["underlying_request"]["line_number"] == 3


def test_python_fixture_config_constants_and_broken_file(tmp_path: Path) -> None:
    workspace = copy_fixture(tmp_path, "python")
    report = RepositoryScanner().scan(workspace)
    content = (workspace / "app.py").read_text(encoding="utf-8")

    config = [
        f
        for f in report.findings
        if f.integration_type == IntegrationType.CONFIGURATION
    ]
    config_urls = {f.url for f in config}
    assert "https://unused.example.com/status" in config_urls
    assert "https://api.example.com" in config_urls  # httpx.Client base_url
    unused = next(f for f in config if f.url == "https://unused.example.com/status")
    assert unused.line_number == line_of(content, "UNUSED_API_URL")

    # Malformed file is reported, never crashes the scan.
    assert report.files_failed == 1
    assert report.errors[0]["source_file"] == "broken.py"


def test_python_secret_redaction(tmp_path: Path) -> None:
    workspace = copy_fixture(tmp_path, "python")
    report = RepositoryScanner().scan(workspace)
    blob = repr([f.model_dump(mode="json") for f in report.findings])
    assert "super-secret-token-value" not in blob
    assert "[REDACTED]" in blob


def test_python_adapter_direct(tmp_path: Path) -> None:
    adapter = PythonAdapter()
    assert adapter.supports("python")
    assert not adapter.supports("javascript")
    result = adapter.scan(
        AdapterContext(
            language="python",
            relative_path="x.py",
            source_text=(
                "from requests import get as fetch_it\n"
                "fetch_it('https://api.example.com/a')\n"
                "import urllib.request\n"
                "urllib.request.urlopen('https://api.example.com/b')\n"
            ),
        )
    )
    urls = sorted(f.url for f in result.findings if f.url)
    assert urls == ["https://api.example.com/a", "https://api.example.com/b"]


def test_python_aiohttp_and_urllib_request(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "svc.py").write_text(
        "import aiohttp\n"
        "import urllib.request\n"
        "\n"
        "async def go():\n"
        "    async with aiohttp.ClientSession() as session:\n"
        "        await session.post('https://api.example.com/aio', json={})\n"
        "    req = urllib.request.Request('https://api.example.com/urllib', method='PUT')\n"
        "    urllib.request.urlopen(req)\n",
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    by_url = {f.url: f for f in report.findings if f.url}
    assert by_url["https://api.example.com/aio"].http_method == "POST"
    assert by_url["https://api.example.com/aio"].http_client_library == "aiohttp"
    assert by_url["https://api.example.com/urllib"].http_method == "PUT"
    assert by_url["https://api.example.com/urllib"].http_client_library == "urllib"


def test_python_requests_request_method_and_session(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "svc.py").write_text(
        "import requests\n"
        "s = requests.Session()\n"
        "s.request('PATCH', 'https://api.example.com/x')\n"
        "requests.request('DELETE', 'https://api.example.com/y')\n",
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    methods = {f.url: f.http_method for f in report.findings if f.url}
    assert methods == {
        "https://api.example.com/x": "PATCH",
        "https://api.example.com/y": "DELETE",
    }


def test_python_self_client_attribute_pattern(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "svc.py").write_text(
        "import httpx\n"
        "class Svc:\n"
        "    def __init__(self):\n"
        "        self.client = httpx.Client(base_url='https://api.example.com')\n"
        "    def load(self):\n"
        "        return self.client.get('/users')\n"
        "    def remove(self):\n"
        "        return self.client.request('DELETE', '/users/1')\n",
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    by_url = {f.url: f for f in report.findings if f.url}
    assert by_url["https://api.example.com/users"].function_name == "load"
    assert by_url["https://api.example.com/users"].class_name == "Svc"
    assert by_url["https://api.example.com/users/1"].http_method == "DELETE"


def test_python_malformed_file_does_not_crash(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "bad.py").write_text("def broken(:\n", encoding="utf-8")
    (workspace / "good.py").write_text(
        "import requests\nrequests.get('https://api.example.com/ok')\n",
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    assert report.files_failed == 1
    assert _direct(report, "https://api.example.com/ok")


@pytest.mark.parametrize(
    "source,expected_url,expected_method",
    [
        (
            "import requests\nrequests.put('https://h.example.com/a')\n",
            "https://h.example.com/a",
            "PUT",
        ),
        (
            "import requests\nrequests.patch('https://h.example.com/b')\n",
            "https://h.example.com/b",
            "PATCH",
        ),
        (
            "import httpx\nhttpx.post('https://h.example.com/c')\n",
            "https://h.example.com/c",
            "POST",
        ),
    ],
)
def test_python_verbs(
    tmp_path: Path, source: str, expected_url: str, expected_method: str
) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "m.py").write_text(source, encoding="utf-8")
    report = RepositoryScanner().scan(workspace)
    found = _direct(report, expected_url)
    assert len(found) == 1
    assert found[0].http_method == expected_method
