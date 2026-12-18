"""Tier-2 language adapter tests (Java, Go, PHP, C#, Ruby) + Tier 3."""

from pathlib import Path

from app.scanner import RepositoryScanner
from app.scanner.adapters import AdapterRegistry
from app.scanner.models import IntegrationType
from tests.scanner_helpers import copy_fixture, scan_text


def _by_url(report):
    return {f.url: f for f in report.findings if f.url}


def test_java_fixture(tmp_path: Path) -> None:
    report = RepositoryScanner().scan(copy_fixture(tmp_path, "java"))
    by_url = _by_url(report)
    assert (
        by_url["https://api.example.com/users"].http_client_library
        == "java.net.http.HttpClient"
    )
    assert by_url["https://api.example.com/users"].function_name == "run"
    assert by_url["https://api.example.com/users"].class_name == "Main"
    assert (
        by_url["https://api.example.com/items"].http_client_library
        == "Spring RestTemplate"
    )
    assert by_url["https://api.example.com/items"].framework == "Spring"
    assert by_url["https://okhttp.example.com/ping"].http_client_library == "OkHttp"
    assert (
        by_url["https://webclient.example.com/things"].http_client_library
        == "WebClient"
    )


def test_java_retrofit_annotation(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "Api.java",
        'interface Api {\n    @POST("orders")\n    Object createOrder();\n}\n',
    )
    retrofit = [
        f for f in report.findings if (f.http_client_library or "") == "retrofit"
    ]
    assert len(retrofit) == 1
    assert retrofit[0].http_method == "POST"
    assert retrofit[0].url_template == "orders"
    assert retrofit[0].function_name == "createOrder"


def test_go_fixture(tmp_path: Path) -> None:
    report = RepositoryScanner().scan(copy_fixture(tmp_path, "go"))
    by_url = _by_url(report)
    assert by_url["https://api.example.com/users"].http_client_library == "net/http"
    assert by_url["https://api.example.com/items"].http_method == "POST"
    assert by_url["https://resty.example.com/things"].http_client_library == "resty"
    assert by_url["https://resty.example.com/things"].function_name == "main"


def test_php_fixture(tmp_path: Path) -> None:
    report = RepositoryScanner().scan(copy_fixture(tmp_path, "php"))
    by_url = _by_url(report)
    assert by_url["https://api.example.com/users"].http_client_library == "Guzzle"
    assert by_url["https://api.example.com/items"].http_method == "POST"
    assert by_url["https://api.example.com/items"].framework == "Laravel"
    assert by_url["https://curl.example.com/things"].http_client_library == "cURL"
    assert by_url["https://curl.example.com/options"].http_client_library == "cURL"


def test_csharp_fixture(tmp_path: Path) -> None:
    report = RepositoryScanner().scan(copy_fixture(tmp_path, "csharp"))
    by_url = _by_url(report)
    assert by_url["https://api.example.com/users"].http_client_library == "HttpClient"
    assert by_url["https://api.example.com/users"].class_name == "Program"
    assert by_url["https://api.example.com/users"].function_name == "Run"
    assert by_url["https://api.example.com/items"].http_method == "POST"
    assert by_url["https://restsharp.example.com/things"].http_method == "PUT"
    assert (
        by_url["https://restsharp.example.com/things"].http_client_library
        == "RestSharp"
    )


def test_ruby_fixture(tmp_path: Path) -> None:
    report = RepositoryScanner().scan(copy_fixture(tmp_path, "ruby"))
    by_url = _by_url(report)
    assert by_url["https://api.example.com/users"].http_client_library == "Net::HTTP"
    assert by_url["https://api.example.com/users"].function_name == "run"
    assert by_url["https://faraday.example.com/things"].http_client_library == "faraday"
    assert by_url["https://httparty.example.com/items"].http_method == "POST"


def test_rust_scanned_via_universal_fallback(tmp_path: Path) -> None:
    report = RepositoryScanner().scan(copy_fixture(tmp_path, "rust"))
    assert report.languages == {"rust": 1}
    assert report.detected_languages == ["rust"]
    assert report.supported_languages == ["rust"]
    assert report.unsupported_languages == []
    assert report.files_scanned == 1
    assert [f.url for f in report.findings if f.url] == [
        "https://rust.example.com/users"
    ]


def test_registry_supported_languages() -> None:
    registry = AdapterRegistry()
    assert registry.supported_languages == {
        "python",
        "javascript",
        "typescript",
        "java",
        "go",
        "php",
        "csharp",
        "ruby",
    }
    # Languages without a dedicated adapter fall back to the
    # universal text scanner instead of being skipped.
    assert registry.specific("rust") is None
    assert registry.specific("kotlin") is None
    assert registry.specific("swift") is None
    assert registry.has_fallback
    fallback = registry.fallback()
    assert fallback is not None and fallback.supports("rust")


def test_csharp_post_async_method(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "P.cs",
        "class P { async Task Run() { var client = new HttpClient(); "
        'await client.PostAsync("https://api.example.com/items", null); } }\n',
    )
    hits = [f for f in report.findings if f.url == "https://api.example.com/items"]
    assert len(hits) == 1
    assert hits[0].http_method == "POST"


def test_ruby_net_http_post_new_method(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.rb",
        'Net::HTTP::Post.new(URI.parse("https://api.example.com/items"))\n',
    )
    hits = [f for f in report.findings if f.url == "https://api.example.com/items"]
    assert len(hits) == 1
    assert hits[0].http_method == "POST"


def test_tier2_sdk_imports(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "Pay.java",
        "import com.stripe.Stripe;\n"
        "import software.amazon.awssdk.services.s3.S3Client;\n"
        "class Pay {}\n",
    )
    sdk_providers = {
        f.provider_name
        for f in report.findings
        if f.integration_type == IntegrationType.SDK
    }
    assert "Stripe" in sdk_providers
    assert "AWS" in sdk_providers
