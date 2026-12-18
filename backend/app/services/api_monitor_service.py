"""Periodic checker for approved APIs.

For each active source of an approved, active ``MonitoredAPI``:

- fetch the URL (public http/https only — private/loopback/link-local
  destinations are rejected to prevent SSRF via user-supplied URLs),
  size- and time-capped;
- if it parses as an OpenAPI/Swagger spec, fingerprint it and diff
  against the stored baseline — changes become ``ApiChangeEvent`` rows
  with BREAKING/NON_BREAKING/INFO severity;
- otherwise hash the normalized text — a changed docs/changelog page
  becomes an INFO event.

The first successful fetch of a spec only sets the baseline (no event).
Breaking changes optionally auto-create a pull request
(``monitoring_auto_create_pr``).
"""

from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.openapi_diff import diff_contracts, fingerprint_contract, parse_openapi
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.monitored_api import (
    ApiChangeEvent,
    ApprovalStatus,
    ChangeSeverity,
    ChangeStatus,
    MonitoredAPI,
    MonitoringStatus,
    MonitorSource,
)
from app.scanner.classification import is_internal_host

logger = get_logger(__name__)

FetchResult = tuple[int, bytes]  # (http status, body capped at the limit)
Fetcher = Callable[[str, Settings], FetchResult]


def _now() -> datetime:
    return datetime.now(UTC)


def validate_public_url(url: str) -> str | None:
    """Return a rejection reason, or None when the URL is safe to fetch."""
    if not url.startswith(("https://", "http://")):
        return "Only http(s) URLs can be monitored"
    from urllib.parse import urlparse

    host = urlparse(url).hostname
    if not host:
        return "Source URL has no hostname"
    if is_internal_host(host):
        return "Refusing to fetch internal/localhost URLs"
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return "Refusing to fetch private/internal addresses"
        return None  # literal public IP: no DNS lookup needed
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except (socket.gaierror, UnicodeError):
        return "Source hostname could not be resolved"
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        try:
            resolved = ipaddress.ip_address(sockaddr[0])
        except ValueError:
            continue
        if resolved.is_private or resolved.is_loopback or resolved.is_link_local:
            return "Refusing to fetch hostnames resolving to internal addresses"
    return None


def fetch_public_url(
    url: str,
    settings: Settings,
    *,
    transport: httpx.BaseTransport | None = None,
    max_redirects: int = 5,
) -> FetchResult:
    """GET ``url`` with per-hop SSRF validation and a hard size cap.

    Redirects are followed manually: every hop (initial URL and each
    ``Location`` target) must pass :func:`validate_public_url`, so a
    public URL cannot bounce the fetcher onto a private/internal
    address.  Raises ``ValueError`` for rejected URLs and
    ``httpx.RequestError`` for transport failures.
    """
    limit = settings.monitoring_max_source_bytes
    current = url
    with httpx.Client(
        timeout=settings.monitoring_fetch_timeout_seconds,
        follow_redirects=False,
        headers={"User-Agent": settings.monitoring_user_agent},
        transport=transport,
    ) as client:
        for _hop in range(max_redirects + 1):
            rejection = validate_public_url(current)
            if rejection is not None:
                raise ValueError(rejection)
            with client.stream("GET", current) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        return response.status_code, b""
                    from urllib.parse import urljoin

                    current = urljoin(current, location)
                    continue
                body = b""
                for chunk in response.iter_bytes():
                    body += chunk
                    if len(body) > limit:
                        body = body[:limit]
                        break
                return response.status_code, body
    raise ValueError("Too many redirects")


def default_fetcher(url: str, settings: Settings) -> FetchResult:
    """GET ``url`` with validated redirects, timeout and a size cap."""
    return fetch_public_url(url, settings)


def _normalized_text_hash(body: bytes) -> str:
    text = body.decode("utf-8", errors="ignore")
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", text)
    text = re.sub(r"(?s)<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip().lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _record_event(
    db: Session,
    *,
    monitored_api: MonitoredAPI,
    source: MonitorSource,
    change_type: str,
    severity: str,
    summary: str,
    details: list[dict],
) -> ApiChangeEvent:
    event = ApiChangeEvent(
        monitored_api_id=monitored_api.id,
        monitor_source_id=source.id,
        repository_id=monitored_api.repository_id,
        user_id=monitored_api.user_id,
        change_type=change_type,
        severity=severity,
        summary=summary,
        details=details,
        status=ChangeStatus.NEW,
    )
    db.add(event)
    monitored_api.last_change_at = _now()
    return event


def check_source(
    db: Session,
    source: MonitorSource,
    *,
    settings: Settings | None = None,
    fetcher: Fetcher | None = None,
    db_commit: bool = True,
) -> str:
    """Fetch and diff one source; returns the recorded status string."""
    settings = settings or get_settings()
    fetcher = fetcher or default_fetcher
    monitored_api = source.monitored_api
    source.last_checked_at = _now()
    if monitored_api is not None:
        monitored_api.last_checked_at = source.last_checked_at

    rejection = validate_public_url(source.source_url)
    if rejection is not None:
        source.last_status = "ERROR"
        source.last_error = rejection
        if db_commit:
            db.commit()
        return "ERROR"

    try:
        status_code, body = fetcher(source.source_url, settings)
    except Exception as exc:  # noqa: BLE001 - record any fetch failure, keep checking others
        source.last_status = "ERROR"
        source.last_error = f"{type(exc).__name__}: {exc}"[:500]
        logger.warning(
            "Monitor source fetch failed",
            extra={"source_id": str(source.id), "error": type(exc).__name__},
        )
        if db_commit:
            db.commit()
        return "ERROR"

    if status_code == 404:
        source.last_status = "NOT_FOUND"
        source.last_error = "Source URL returned 404"
        if db_commit:
            db.commit()
        return "NOT_FOUND"
    if status_code >= 400:
        source.last_status = "ERROR"
        source.last_error = f"Source URL returned HTTP {status_code}"
        if db_commit:
            db.commit()
        return "ERROR"

    source.last_error = None
    content_hash = hashlib.sha256(body).hexdigest()

    spec = None
    if source.source_type == "openapi":
        spec = parse_openapi(body)
    else:
        # Docs/changelogs sometimes serve a spec at the same URL; auto-
        # detect OpenAPI JSON/YAML so a spec pasted as a custom source
        # still gets contract diffing.
        spec = parse_openapi(body)

    if spec is not None:
        fingerprint = fingerprint_contract(spec)
        baseline = source.last_contract
        source.content_hash = content_hash
        if baseline is None:
            source.last_contract = fingerprint
            source.last_status = "BASELINE_SET"
            if db_commit:
                db.commit()
            return "BASELINE_SET"
        if baseline == fingerprint:
            source.last_status = "UNCHANGED"
            if db_commit:
                db.commit()
            return "UNCHANGED"
        diff = diff_contracts(baseline, fingerprint)
        source.last_contract = fingerprint
        source.last_status = "CHANGED"
        if diff.changes:
            breaking = sum(1 for c in diff.changes if c.breaking)
            summary = (
                f"{monitored_api.service_name} API contract changed "
                f"({len(diff.changes)} change(s)"
                + (f", {breaking} breaking" if breaking else "")
                + ")"
            )
            _record_event(
                db,
                monitored_api=monitored_api,
                source=source,
                change_type="OPENAPI_CHANGED",
                severity=diff.severity,
                summary=summary,
                details=diff.to_dicts(),
            )
        if db_commit:
            db.commit()
        return "CHANGED"

    text_hash = _normalized_text_hash(body)
    if source.content_hash is None:
        source.content_hash = text_hash
        source.last_status = "BASELINE_SET"
        if db_commit:
            db.commit()
        return "BASELINE_SET"
    if source.content_hash == text_hash:
        source.last_status = "UNCHANGED"
        if db_commit:
            db.commit()
        return "UNCHANGED"
    source.content_hash = text_hash
    source.last_status = "CHANGED"
    _record_event(
        db,
        monitored_api=monitored_api,
        source=source,
        change_type="CONTENT_CHANGED",
        severity=ChangeSeverity.INFO,
        summary=(
            f"{monitored_api.service_name} {source.source_type} page changed: "
            f"{source.source_url}"
        ),
        details=[{"source_url": source.source_url, "source_type": source.source_type}],
    )
    if db_commit:
        db.commit()
    return "CHANGED"


def check_monitored_api(
    db: Session,
    monitored_api: MonitoredAPI,
    *,
    settings: Settings | None = None,
    fetcher: Fetcher | None = None,
    auto_create_pr: bool | None = None,
) -> dict:
    """Check every active source of one API; optionally open PRs."""
    settings = settings or get_settings()
    if auto_create_pr is None:
        auto_create_pr = settings.monitoring_auto_create_pr
    sources = list(
        db.scalars(
            select(MonitorSource).where(
                MonitorSource.monitored_api_id == monitored_api.id,
                MonitorSource.is_active.is_(True),
            )
        )
    )
    # Events created during this run (for auto-PR decisions).
    before_ids = {
        str(event_id)
        for event_id in db.scalars(
            select(ApiChangeEvent.id).where(
                ApiChangeEvent.monitored_api_id == monitored_api.id
            )
        )
    }
    results: dict[str, str] = {}
    for source in sources:
        results[str(source.id)] = check_source(
            db, source, settings=settings, fetcher=fetcher
        )
    db.refresh(monitored_api)

    events_created = 0
    prs_created = 0
    new_events = [
        event
        for event in db.scalars(
            select(ApiChangeEvent).where(
                ApiChangeEvent.monitored_api_id == monitored_api.id
            )
        )
        if str(event.id) not in before_ids
    ]
    events_created = len(new_events)
    if auto_create_pr and new_events:
        from app.services.pull_request_service import create_pr_for_change

        for event in new_events:
            if event.severity != ChangeSeverity.BREAKING:
                continue
            try:
                record = create_pr_for_change(db, event, settings=settings)
                if record.status == "CREATED":
                    prs_created += 1
            except Exception:  # noqa: BLE001 - PR failure must not fail the check
                db.rollback()
                logger.warning(
                    "Auto PR creation failed",
                    extra={"change_event_id": str(event.id)},
                )
    return {
        "monitored_api_id": str(monitored_api.id),
        "checked": len(sources),
        "results": results,
        "events_created": events_created,
        "prs_created": prs_created,
    }


def check_all_monitored_apis(
    db: Session,
    *,
    settings: Settings | None = None,
    fetcher: Fetcher | None = None,
) -> dict:
    """Check every approved, active monitored API (Celery beat entry)."""
    settings = settings or get_settings()
    rows = list(
        db.scalars(
            select(MonitoredAPI).where(
                MonitoredAPI.approval_status == ApprovalStatus.APPROVED,
                MonitoredAPI.monitoring_status == MonitoringStatus.ACTIVE,
            )
        )
    )
    totals = {"apis": len(rows), "sources": 0, "events_created": 0, "prs_created": 0}
    for row in rows:
        try:
            result = check_monitored_api(db, row, settings=settings, fetcher=fetcher)
        except Exception:  # noqa: BLE001 - one bad API must not block the rest
            db.rollback()
            logger.warning(
                "Monitoring check failed for API",
                extra={"monitored_api_id": str(row.id)},
            )
            continue
        totals["sources"] += int(result["checked"])
        totals["events_created"] += int(result["events_created"])
        totals["prs_created"] += int(result["prs_created"])
    logger.info("Monitoring sweep complete", extra=totals)
    return totals


def get_monitored_api_by_id(db: Session, monitored_api_id: UUID) -> MonitoredAPI | None:
    return db.get(MonitoredAPI, monitored_api_id)
