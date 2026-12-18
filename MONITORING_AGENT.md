# Monitoring Agent: from scan noise to monitored third-party APIs

## The problem this solves

The repository scanner is intentionally exhaustive: it reports HTTP
calls, SDK usage, configuration URLs, dependencies, assets, links, and
unresolved calls. Showing all of that as "APIs to monitor" wastes the
user's time. The pipeline now separates concerns:

```
imported repo
  -> scanner (deterministic, app/scanner/)
       findings -> classification -> consolidated integration records
  -> monitoring agent (app/agent/monitoring_agent.py)
       filters records to genuine third-party APIs,
       optionally asks Gemini to confirm, explains each verdict
  -> user approval (dashboard)
       approved integrations are frozen as snapshots
  -> monitor (app/services/api_monitor_service.py, Celery beat)
       fetches OpenAPI specs / docs / changelogs, diffs contracts
  -> change events -> GitHub pull request (app/services/pull_request_service.py)
```

## Agent verdicts

| Verdict | Meaning | UI |
|---|---|---|
| `MONITOR` | Confirmed external API/SDK usage with an established identity (hostname, base URL, or known provider). | "Recommended to monitor" |
| `REVIEW` | Plausible external API, but unresolved (unknown host, dynamic base URL, SDK operation without a known contract). | "Needs review" |
| `IGNORE` | LLM judged it not a genuine external API (only ever applied to REVIEW candidates). | Hidden by default |

Excluded automatically (never candidates): external assets, navigation
links, configuration/documentation references, internal/local routes,
and import-only/unused dependencies without an invoked operation.

### Gemini guardrails

- Deterministic rules run first and always work. Without
  `GEMINI_API_KEY` the agent is fully deterministic.
- Gemini may soften `MONITOR -> REVIEW` and `REVIEW -> IGNORE`, but can
  never upgrade `REVIEW -> MONITOR`, drop a confirmed API outright, or
  override scanner-evidenced hostnames/base URLs. Decisions referencing
  integration keys not in the prompt are discarded.
- Only redacted scanner evidence is sent (secrets are redacted by the
  scanner before persistence). The key is read from server-side
  settings and sent only to `generativelanguage.googleapis.com`.
- At most `MONITORING_AGENT_MAX_CANDIDATES` (default 25) candidates are
  sent per analysis; the rest keep deterministic verdicts.
- Monitoring sources are never invented by the LLM. They are derived
  deterministically: curated provider docs/changelog URLs
  (`app/agent/provider_sources.py`) plus OpenAPI candidates under the
  evidence base URL's origin (`/openapi.json`, `/swagger.json`,
  `/openapi.yaml`). Users can add/edit sources in the dashboard.

## Approval snapshots

Agent candidates land as `monitored_apis` rows with
`approval_status=PENDING_REVIEW`. Approving (single or bulk in the UI)
freezes `approved_snapshot` — service, hostname/base URL, operations,
source files, scan id/commit — sets `monitoring_status=ACTIVE`, and
seeds the agent's suggested sources. Re-scans refresh candidate fields
and may re-open rejected candidates, but never overwrite an approved
snapshot. Rejected candidates stay hidden until a new scan
re-evidences them. Pausing an approved API stops its scheduled checks.

## Monitoring checks

Celery beat runs `check_all_monitored_apis` every
`MONITORING_INTERVAL_HOURS` (default 24); "Check now" queues the same
work for one API.

Per source:

- **SSRF guard:** only public http(s) URLs are fetched — localhost,
  private/loopback/link-local IPs, `*.local/*.internal` hosts, and
  hostnames resolving to private addresses are rejected. Redirects are
  followed with a timeout and a hard body-size cap
  (`MONITORING_MAX_SOURCE_BYTES`).
- **OpenAPI sources** (or any URL serving a spec): a trimmed contract
  fingerprint (paths/methods/parameters/response codes/schema
  properties) is stored instead of the raw spec. The first successful
  fetch sets the baseline. Later diffs classify changes as
  **BREAKING** (endpoint/method/parameter/response/schema-property
  removals, newly-required parameters/body, removed schemas),
  **NON_BREAKING** (additions), or version-only changes.
- **Docs/changelog pages:** normalized-text hash; a changed page is an
  `INFO` event.

Events appear in the dashboard's "Detected API changes" list with a
**Create PR** action. With `MONITORING_AUTO_CREATE_PR=true` (default), a
breaking change opens the PR automatically during the check.

## Pull requests

`pull_request_service` creates branch `inifore/api-change-<provider>-<id>`
from the repo's default branch, commits `INIFORE_API_CHANGES.md`
(deterministic diff summary + affected call sites from the approved
snapshot + optional Gemini migration checklist), and opens the PR via
the GitHub Contents/Pulls APIs using the installation token. Records
track status `CREATED | FAILED | SKIPPED` with the PR URL/number.

**GitHub App permissions required:** Contents: Read and write, Pull
requests: Read and write (plus the existing Metadata read). Without the
App configured, PR records are `SKIPPED` and changes stay visible in
the dashboard. The PR deliberately does not rewrite your source code —
it documents the contract diff and call sites for your review.

## Configuration

See `backend/.env.example`: `GEMINI_API_KEY`, `GEMINI_MODEL`
(default `gemini-2.5-flash`), `GEMINI_TIMEOUT_SECONDS`,
`MONITORING_AGENT_MAX_CANDIDATES`, `MONITORING_INTERVAL_HOURS`,
`MONITORING_FETCH_TIMEOUT_SECONDS`, `MONITORING_MAX_SOURCE_BYTES`,
`MONITORING_USER_AGENT`, `MONITORING_AUTO_CREATE_PR`.

## Run it

```bash
# backend (from backend/)
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
uv run celery -A app.workers.celery_app worker --loglevel=info --pool=solo   # Windows
uv run celery -A app.workers.celery_app beat --loglevel=info                 # scheduler

# frontend (from frontend/)
npm run dev
```

Flow in the UI: import a GitHub repository → run a scan (the agent runs
automatically when the scan completes) → on the repository page, open
**Third-party API monitoring**, select the recommended APIs and
**Approve & monitor** (or re-run agent analysis manually) → use
**Check now** or wait for the schedule → breaking changes show under
**Detected API changes** with automatic/manual PR creation. The
**Monitoring** dashboard page summarizes all repositories.

## Tests

- `backend/tests/test_monitoring_agent.py` — verdicts, LLM guardrails, Gemini client.
- `backend/tests/test_openapi_diff.py` — fingerprint/diff classification.
- `backend/tests/test_api_monitor_service.py` — baseline/diff events, SSRF guard.
- `backend/tests/test_monitoring_api.py` — approve/snapshot/sources/summary API flow.
- `backend/tests/test_pull_request_service.py` — PR creation/idempotency/skip/failure with a fake GitHub client.
