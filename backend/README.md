# Inifore — Universal API Change Detection & AI-Powered Migration Platform (Backend)

FastAPI backend foundation for Inifore, a platform that will connect GitHub
repositories, monitor third-party APIs/SDKs, detect contract changes,
generate AI-assisted migration patches, validate them in isolated
environments, and open Pull Requests.

> **Current phase:** Phase 1 foundation complete — application factory,
> configuration, structured JSON logging, health/root endpoints,
> PostgreSQL (Docker Compose), SQLAlchemy 2.x models, Alembic
> migrations, Redis + Celery test tasks, email/password authentication
> (Argon2id + JWT), GitHub App JWT/installation-token utilities and the
> installation callback flow, tests.
> GitHub integration, repository scanning, API monitoring, and AI
> migration features are intentionally **not** implemented yet.

## Stack

Python 3.12+ · uv · FastAPI · Pydantic v2 / pydantic-settings ·
PostgreSQL 16 (Docker Compose) · SQLAlchemy 2.x (typed ORM, psycopg 3)
· Alembic · Redis 7 (Docker Compose) · Celery 5 (Redis broker + result
backend, JSON serialization) · Pytest · HTTPX · Ruff (dev: format + lint)

## Structure

```
backend/
├── alembic/           # Alembic env.py (uses app settings + metadata), versions/
├── alembic.ini
├── docker-compose.yml # PostgreSQL 16 + Redis 7 for local development
├── app/
│   ├── api/v1/        # Route modules (health) + v1 router aggregator
│   ├── core/          # config.py (Settings, cached), logging.py (JSON),
│   │                  # database.py (engine, SessionLocal, Base, get_db),
│   │                  # security.py (Argon2 + JWT), middleware.py (request_id)
│   ├── models/        # SQLAlchemy models: User, GitHubInstallation,
│   │                  # Repository, APIIntegration, MonitoringSource
│   ├── schemas/       # Pydantic response/request schemas
│   ├── repositories/  # Data access (later phase)
│   ├── services/      # Business logic (auth_service, github_auth_service)
│   ├── workers/       # Celery app (celery_app.py) + tasks (tasks.py)
│   ├── adapters/      # External adapters (GitHubClient: App JWT → token)
│   ├── engines/       # Detection/migration engines (later phase)
│   └── main.py        # FastAPI app, lifespan, router registration, GET /
├── tests/             # Pytest + FastAPI TestClient tests (incl. DB tests)
├── .env.example
├── pyproject.toml
└── uv.lock
```

Routes stay thin: configuration lives in `core/config.py`, response
shapes in `schemas/`, and `main.py` only wires the app together.

## Required software

- Python 3.12+
- [uv](https://docs.astral.sh/uv/)
- Docker + Docker Compose (for the local PostgreSQL database)

## Setup

```powershell
uv sync
Copy-Item .env.example .env   # local settings; defaults match .env.example
```

The same `POSTGRES_*` values in `.env` configure **both** Docker
Compose and the application/Alembic — change them in one place.

## Database (PostgreSQL via Docker Compose)

```powershell
docker compose up -d --wait   # starts PostgreSQL 16 and Redis 7 (waits for health checks)
docker compose ps             # status; data persists in named volumes
```

Stop it with `docker compose down` (volumes kept; `docker compose down -v`
deletes all local data).

## Background tasks (Redis + Celery)

Redis acts as both the Celery **broker** (task queue) and the **result
backend** (task states/results). Flow: FastAPI enqueues a task to Redis
and returns a task ID immediately → a Celery worker process consumes it,
executes it, and writes the state/result back to Redis → clients poll
`GET /api/v1/tasks/{task_id}` for `PENDING` / `STARTED` / `SUCCESS` /
`FAILURE` (+ result or error).

Start everything with **one command** — it runs the FastAPI server and
the Celery worker together in a single terminal (Ctrl+C, or either
process exiting, cleanly shuts down both). `inifore` is an alias.
Windows automatically uses Celery's `solo` pool.

```powershell
docker compose up -d --wait   # PostgreSQL + Redis (waits for health checks)

uv run backend                # API server (127.0.0.1:8000) + Celery worker
uv run backend --reload       # same, with uvicorn auto-reload
uv run backend dev --port 8000 --pool solo
```

Separate processes are still available when wanted:
`uv run backend server [--reload]`, `uv run backend worker [--pool solo]`,
or the raw tools — `uv run uvicorn app.main:app --reload` and
`uv run celery -A app.workers.celery_app worker --pool=solo` (Windows)
in two terminals.

Enqueue the test task and poll its result:

```powershell
# PowerShell
$task = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/tasks/add `
  -ContentType 'application/json' -Body '{"a": 10, "b": 20}'
$task                       # { "task_id": "..." }
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/tasks/$($task.task_id)"
# { "task_id": "...", "status": "SUCCESS", "result": 30, "error": null }
```

```bash
# curl equivalent
curl -X POST localhost:8000/api/v1/tasks/add -H 'Content-Type: application/json' -d '{"a":10,"b":20}'
curl localhost:8000/api/v1/tasks/<task_id>
```

### Migrations (Alembic)

Migrations — never hand-edit the schema. Alembic reads the database URL
from the application settings (`DATABASE_URL`, or the `POSTGRES_*`
parts) and autogenerates from the SQLAlchemy metadata.

```powershell
uv run alembic upgrade head     # apply all migrations
uv run alembic current          # show current revision
uv run alembic check            # fail if models and DB have drifted
uv run alembic downgrade base   # roll everything back
uv run alembic upgrade head     # re-apply
```

After changing a model in `app/models/`:

```powershell
uv run alembic revision --autogenerate -m "describe the change"
# review the generated file in alembic/versions/, then:
uv run alembic upgrade head
```

## Authentication

Email/password auth with Argon2id password hashing and JWT access
tokens (HS256, `ACCESS_TOKEN_EXPIRE_MINUTES`, default 30 min; no
refresh tokens or OAuth yet):

| Endpoint | Description |
|----------|-------------|
| `POST /api/v1/auth/register` | Register `{email, password}` → `201` user; `409` duplicate email; `422` invalid input |
| `POST /api/v1/auth/login` | Login `{email, password}` → `{access_token, token_type, expires_in}`; `401` bad credentials |
| `GET /api/v1/auth/me` | Current user from `Authorization: Bearer <token>`; `401` missing/invalid/expired token |

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/register `
  -ContentType 'application/json' -Body '{"email":"dev@example.com","password":"supersecret-password"}'
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/login `
  -ContentType 'application/json' -Body '{"email":"dev@example.com","password":"supersecret-password"}'
Invoke-RestMethod -Uri http://127.0.0.1:8000/api/v1/auth/me `
  -Headers @{ Authorization = "Bearer $($login.access_token)" }
```

Passwords are only ever stored as Argon2id hashes and never returned
or logged; the JWT secret comes from `AUTH_SECRET_KEY` (override the
development placeholder in any real deployment). Reuse the dependency
on new protected routes: `current_user: User = Depends(get_current_user)`.

## GitHub App authentication (utilities)

The backend authenticates to GitHub **as a GitHub App** (created in
GitHub Developer Settings): a short-lived RS256 JWT signed with the
App private key is exchanged for installation access tokens via
`POST /app/installations/{id}/access_tokens`. Implemented in
`app/services/github_auth_service.py` (`GitHubAppJWTService`) and
`app/adapters/github_client.py` (HTTPX `GitHubClient`,
`create_installation_access_token`). Webhooks, repository listing/
cloning and OAuth login are **not** implemented yet.

Setup (all secrets stay server-side — never commit `.env`, the client
secret, or the PEM file; `.env`, `secrets/` and `*.pem`/`*.key` are
git-ignored):

```powershell
Copy-Item .env.example .env
New-Item -ItemType Directory -Force secrets
# Download the App private key from GitHub and save it as:
#   secrets/github-app-private-key.pem
# Then fill in .env from GitHub Developer Settings for your App:
#   GITHUB_APP_ID, GITHUB_APP_CLIENT_ID, GITHUB_APP_CLIENT_SECRET,
#   GITHUB_APP_SLUG, GITHUB_PRIVATE_KEY_PATH=secrets/github-app-private-key.pem
```

The application runs without GitHub configured; GitHub operations fail
fast with a clear `GitHubAppConfigError` naming the missing variable
(App ID + private key are required to mint JWTs; the full five-value
configuration is reported by `Settings.github_app_configured`).
Access tokens live only in memory, are excluded from `repr`s, and are
never logged.

### Installation flow (connect a GitHub App installation)

1. A signed-in user calls `POST /api/v1/auth/login`, then
   `POST /api/v1/github/installation/initiate` with their bearer token.
   The server issues a cryptographically random, single-use `state`
   (only its SHA-256 hash is stored, bound to that user, expiring after
   `GITHUB_INSTALL_STATE_TTL_MINUTES`, default 10) and returns
   `install_url` for `https://github.com/apps/<slug>/installations/new?state=...`.
2. The browser is sent to `install_url`; the user installs/updates the
   GitHub App. GitHub redirects to the App's **Setup URL**, which must
   be configured in GitHub Developer Settings as
   `https://<your-host>/api/v1/github/callback` (this is the App
   installation callback, *not* an OAuth login callback — no
   authorization code is involved; leave "Request user authorization
   during installation" **off** for this flow).
3. `GET /api/v1/github/callback?installation_id=...&setup_action=install&state=...`
   validates and immediately consumes the state (replay-proof), derives
   the user **only** from the stored state — a `user_id` in the URL is
   never trusted — then verifies the installation with GitHub
   (`GET /app/installations/{id}` + exchanging an App JWT for an
   installation token; the token is discarded, never stored or
   returned) and persists the `GitHubInstallation` row
   (installation ID, user, account login/type, timestamps).

| Case | Response |
|------|----------|
| Connected (or idempotent re-callback) | `200 {"status":"connected", installation_id, account_login, account_type}` |
| Missing/non-positive `installation_id`, bad `setup_action`, missing/invalid/expired/replayed `state` | `400` |
| Non-numeric `installation_id` | `422` |
| Installation already connected to a different user | `409` |
| GitHub verification/token exchange failed (unknown, revoked, API down) | `502` |
| GitHub App not configured on the server | `503` |
| Initiate without a valid platform login | `401` |

Repository cloning and webhooks are **not** implemented yet;
repository listing is described next.

### Repository listing & metadata synchronization

`GET /api/v1/github/repositories` (authenticated) syncs and lists the
repositories granted to **the current user's** GitHub App
installations:

```powershell
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/login `
  -ContentType 'application/json' -Body '{"email":"dev@example.com","password":"supersecret-password"}'
Invoke-RestMethod -Uri 'http://127.0.0.1:8000/api/v1/github/repositories?page=1&per_page=20' `
  -Headers @{ Authorization = "Bearer $($login.access_token)" }
```

```json
{
  "items": [
    {
      "id": "…uuid…",
      "github_installation_id": "…uuid…",
      "github_repo_id": 424242,
      "name": "demo",
      "full_name": "octo-org/demo",
      "description": "Demo repo",
      "is_private": false,
      "default_branch": "main",
      "html_url": "https://github.com/octo-org/demo",
      "owner_login": "octo-org",
      "github_updated_at": "2026-01-02T03:04:05Z",
      "is_accessible": true
    }
  ],
  "total": 1, "page": 1, "per_page": 20, "total_pages": 1
}
```

Architecture: for each of the caller's installations the service
(`app/services/github_repository_service.py`) exchanges an App JWT for
a short-lived installation token, pages through
`GET /installation/repositories` (100/page, via the existing
`GitHubClient.list_installation_repositories_page`), and upserts
metadata into `repositories` in one transaction per installation,
keyed by `(github_installation_id, github_repo_id)`. Ownership and
installation links are preserved on updates; repositories GitHub no
longer returns are flagged `is_accessible=false` (never silently
deleted) and excluded from listings. Installation tokens are used
only in-memory for the GitHub calls and are never exposed. Errors:
`401` unauthenticated, `429` GitHub rate limited (with `Retry-After`
when known), `502` other GitHub failures (including expired/revoked
installation tokens), `503` GitHub App not configured. Users only
ever sync/see their own installations — there is no cross-user access.

**Required GitHub App permissions:** *Metadata: Read-only* (GitHub
adds this by default) plus whatever repositories the user selected
during installation ("All repositories" or specific ones). Listing
needs no Contents/code permissions; public and private repositories
appear according to that granted selection.

### Repository import & secure cloning

An authenticated user can import (clone) one of their synchronized
repositories at a pinned commit. The flow is asynchronous:

1. `POST /api/v1/github/repositories/{repository_id}/imports` with an
   optional `{"branch": "…"}` (defaults to the repository's default
   branch). The backend verifies the repository belongs to the caller
   under one of their installations, re-checks GitHub visibility with a
   fresh installation token, resolves the branch head to a commit SHA,
   deduplicates against any active import for the same
   repository+commit, persists a `PENDING` job, and queues Celery
   (`202`; a duplicate active import returns `200` with the existing
   job). Errors: `400` no branch, `401` unauthenticated, `404` unknown /
   other-user / inaccessible repository or branch, `422` invalid branch,
   `429` GitHub rate limited, `502` GitHub failure, `503` GitHub App not
   configured or broker unavailable.
2. A Celery worker (`app.workers.repository_import_tasks.import_repository`)
   claims the job (`PROCESSING`), mints a fresh installation token,
   clones at the pinned SHA into an isolated workspace under
   `REPOSITORY_IMPORTS_ROOT` (default `data/repository_imports/<uuid>`),
   verifies `HEAD` equals the SHA, removes `.git`, measures the source,
   and records `COMPLETED` (or `FAILED` with a sanitized message).
   Transient failures (clone timeouts, GitHub 5xx/rate-limit) reset the
   job to `PENDING` and retry up to `REPOSITORY_IMPORT_MAX_RETRIES`
   times with backoff.
3. Poll `GET /api/v1/github/repositories/{id}/imports/{import_id}` for
   status, or `GET /api/v1/github/repositories/{id}/imports/latest` for
   the most recent successful import. Responses expose only job id,
   repository id, status, branch, SHA, file count/size, timestamps, and
   a sanitized error — never paths, workspace ids, Celery ids, or tokens.

```powershell
$login = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/v1/auth/login `
  -ContentType 'application/json' -Body '{"email":"dev@example.com","password":"supersecret-password"}'
$h = @{ Authorization = "Bearer $($login.access_token)" }
$job = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/v1/github/repositories/<repository-uuid>/imports" `
  -Headers $h -ContentType 'application/json' -Body '{}'
Invoke-RestMethod -Uri "http://127.0.0.1:8000/api/v1/github/repositories/<repository-uuid>/imports/$($job.id)" -Headers $h
```

Security measures: tokens are supplied via Git's credential-store
helper from a short-lived file (deleted after fetch) — never in remote
URLs, argv, logs, or errors; git runs without a shell with hooks
disabled (`core.hooksPath` to an empty dir) and the `ext::` transport
blocked; submodules are never initialized; clone URLs are built only
from validated `owner/repo` segments; workspace ids are server-generated
and path-checked; per-command timeouts and post-checkout size/file
limits apply (`REPOSITORY_CLONE_TIMEOUT_SECONDS`,
`REPOSITORY_IMPORT_MAX_SIZE_BYTES`, `REPOSITORY_IMPORT_MAX_FILES`);
symlinks are never followed while measuring; failed workspaces are
removed. Known limitations: limits are enforced *after* checkout (a
hostile/oversized clone can consume disk up to the git timeout —
enforce quotas at the filesystem/container level in production);
a `PROCESSING` job whose worker dies mid-clone stays `PROCESSING`
until a future stale-job reaper handles it; workspaces are retained
after success for the future scanner (nothing prunes them yet).

Run a worker (Windows: `--pool=solo`):

```powershell
uv run celery -A app.workers.celery_app worker --pool=solo --loglevel=info
```

### Repository scanning (multi-language API discovery)

An authenticated user can scan an imported repository to discover external
API integrations. Scanning is **static analysis only** — repository code is
never executed, dependencies are never installed, and discovered URLs are
never followed.

1. `POST /api/v1/github/repositories/{repository_id}/scans` (optional body
   `{"import_id": "…"}`; defaults to the latest successful import).
   Ownership and workspace availability are verified, a `PENDING` scan job
   is persisted, and the Celery task
   `app.workers.repository_scan_tasks.scan_repository` is queued (`202`; a
   duplicate active scan returns `200`). Errors: `400` requested import not
   completed, `401` unauthenticated, `404` unknown/other-user repository or
   no successful import, `503` broker unavailable.
2. The worker claims the job (`PROCESSING` → `COMPLETED`/`FAILED`), runs
   `app/scanner/` over the imported workspace, persists normalized findings
   (provider rollups also update the legacy `api_integrations` table), and
   records counters, detected languages, duration, and progress.
3. Poll status/summary and browse findings:

| Endpoint | Description |
|---|---|
| `GET /api/v1/github/repositories/{id}/scans/{scan_id}` | Scan status + counters |
| `GET /api/v1/github/repositories/{id}/scans/{scan_id}/summary` | Languages, files scanned/skipped, integrations, HTTP requests, SDKs, unresolved count, duration |
| `GET /api/v1/github/repositories/{id}/scans/{scan_id}/findings` | Paginated findings (`limit`/`offset` or `page`/`page_size`); filters: `language`, `provider`, `provider_name`, `integration_type`/`type`, `resolution_status`/`status`, `detection_method`, `http_method`/`method` |
| `GET /api/v1/github/repositories/{id}/scans/{scan_id}/findings/{finding_id}` | One finding with source file/line, evidence, confidence |
| `GET /api/v1/github/repositories/{id}/scans/{scan_id}/report` | Structured report (summary + findings page) |
| `GET /api/v1/github/repositories/{id}/scans` / `.../scans/latest` | Scan history / most recent scan |

The same routes are mounted under `/api/v1/repositories/{id}/scans/…`, and
owned scans are also reachable as `GET /api/v1/scans/{scan_id}` (plus
`/summary`, `/findings`) and `GET /api/v1/findings/{finding_id}`.
Responses never expose workspace paths/ids, Celery ids, or secret values
(evidence is redacted before persistence).

The summary groups evidence into service-level integration records while
retaining individual calls as child operations. Records distinguish
`API_INTEGRATION`, `EXTERNAL_ASSET`, `EXTERNAL_LINK`,
`CONFIGURATION_OR_DOCUMENTATION`, and `UNKNOWN_EXTERNAL`; installed or
imported SDKs are not counted as active API integrations until an operation
is observed. Integration category, importance, and detection confidence are
separate fields. Importance stays unknown without source evidence of an
application feature, and unresolved environment-based destinations remain
unresolved rather than being inferred from variable names. Finding metadata is
persisted by migration `d1e4a6b8c2f0`; grouped records are rebuilt from its
evidence for summary/report responses.

**Scanner architecture** (`app/scanner/`): language-independent core
models (`NormalizedFinding`), safe traversal (excluded directories,
file/size/count/time limits, no symlink following, `.env` never read),
extension/manifest language detection, a shared URL-resolution engine
(string constants, concatenation, f-strings/template literals, axios
`baseURL`, env references left unresolved), a provider SDK registry
(OpenAI, Stripe, AWS, Google Cloud), configuration analysis
(`.env.example`/`*.sample`/`*.template`, JSON/YAML URL keys), and
dependency analysis for Python/JS manifests and lockfiles (plus Go, PHP,
Ruby, Java, .NET). Each finding carries integration type, provider,
language, URL/template, HTTP method/client, SDK/package/version where
known, source location, enclosing function/class, detection method,
resolution status, confidence (score + level), and redacted evidence.

**Supported languages** (parser + rules + labelled fixtures in
`tests/fixtures/`):

| Language | Parser | HTTP clients detected |
|---|---|---|
| Python | stdlib `ast` | requests, httpx, aiohttp, urllib (aliases, sessions/clients with `base_url`, from-imports) |
| JavaScript | Tree-sitter | fetch, axios (+ `axios.create` instances), node-fetch, got, ky, node http/https |
| TypeScript | Tree-sitter | same as JavaScript |
| Java | Tree-sitter + patterns | `java.net.http.HttpClient`, OkHttp, Retrofit annotations, Spring RestTemplate/WebClient |
| Go | Tree-sitter + patterns | `net/http` (`Get`/`Post`/`NewRequest…`), Resty (`SetBaseURL`) |
| PHP | Tree-sitter + patterns | cURL (`curl_init`/`CURLOPT_URL`), Guzzle, Laravel HTTP client |
| C# | Tree-sitter + patterns | `HttpClient`, `HttpRequestMessage`, RestSharp |
| Ruby | Tree-sitter + patterns | `Net::HTTP`, Faraday, HTTParty, RestClient |

Rust, Kotlin, and Swift are **detected but unsupported** — they have no
registered adapter and are never parsed with an unrelated parser.
Tree-sitter grammars are declared dependencies; if a grammar is missing
the adapter falls back to conservative text patterns and reports
`url_extraction` detection instead of `tree_sitter`.

**Endpoint classification:** every finding is classified as
`THIRD_PARTY_API`, `INTERNAL_API`, `LOCAL_OR_DEVELOPMENT`,
`CONFIGURATION_OR_DOCUMENTATION`, or `UNKNOWN_EXTERNAL` (with
hostname/endpoint path/base URL/reason persisted on the finding;
migration `c8d5f0a2b3e4` backfills history from stored evidence).
The findings API defaults to `THIRD_PARTY_API` only; other
classifications are available via `?classification=` diagnostics
filtering (plus `hostname`/`min_confidence` filters). Discovery never
requires a predefined provider registry — any custom external domain
with outbound-request evidence qualifies; operator-configured
`FIRST_PARTY_DOMAINS` (and in-repo site-URL variables) mark the app’s
own domains as internal. JS/TS manifests and lockfiles provide dependency
evidence; they do not establish an active API integration by themselves.
Source-level imports, initialization, and operations are recorded as
separate SDK usage evidence when observed.

**Integration intelligence:** SDK evidence records the detected stage
(`dependency`, `imported`, `initialized`/`instantiated`, or `operation`).
Only actual SDK operations are grouped as API integrations; calls from the
same SDK stay under one service record. Direct HTTP calls are grouped only
when client/service evidence supports the relationship, not merely because
they use the same HTTP library. Source features such as authentication,
payments, email, database, storage, and media are inferred from invoked
operation and source context, not package names. Importance is independently
assigned from those features: clear authentication/payment operations may be
high, explicit critical-dependency evidence may be critical, and insufficient
business context remains unknown. Assets are low importance; links and
configuration/documentation are informational. These heuristics do not claim
business criticality where source evidence is absent.

**Confidence/resolution semantics:** direct literal URLs passed to a
recognized HTTP call are `confirmed`/high; URLs resolved from local
constants are confirmed (slightly lower); config/base-URL inferences are
`inferred`/medium; SDK dependencies without usage are low-confidence
`sdk_detected`; dynamic expressions that cannot be resolved statically
are recorded as HTTP calls with a URL template, `unresolved` status, and
a reason — values are never guessed and SDK findings never invent an
HTTP URL. Runtime-generated, database-driven, or encrypted configuration
may therefore remain unresolved; 100% discovery is not claimed.

Run the scanner directly (no API/Celery needed):

```powershell
uv run python -c "from pathlib import Path; from app.scanner import RepositoryScanner; r = RepositoryScanner().scan(Path('tests/fixtures/python')); print(r.total_findings, r.http_requests)"
uv run pytest tests/test_scanner_python.py tests/test_scanner_javascript_typescript.py tests/test_scanner_languages.py tests/test_scanner_quality.py tests/test_repository_scans.py -v
```

`tests/test_scanner_quality.py` scores every fixture language against
labelled expectations (precision/recall/F1, URL/method/SDK/location
accuracy). Scan limits are configurable via `REPOSITORY_SCAN_*`
settings (see Configuration).

## Structured logging

Logs are single-line JSON (set `LOG_FORMAT=text` for the legacy plain
format): `timestamp`, `level`, `logger`, `message`, plus `request_id`
(per HTTP request, echoed/supplied via `X-Request-ID`), `job_id`
(Celery task id, bound by worker signals), `user_id` where relevant,
and `exception` tracebacks when present. One shared root configuration
serves FastAPI and Celery workers (no duplicated handlers); passwords,
tokens and authorization headers are never logged.

```json
{"timestamp": "2026-12-16T10:59:47+00:00", "level": "INFO", "logger": "app.core.middleware", "message": "Request completed method=POST path=/api/v1/auth/login status=200 duration_ms=123.4", "request_id": "..."}
```

## Run

One launcher command starts the API server **and** the Celery worker
(see "Background tasks" above for options):

```powershell
uv run backend --reload
```

- Root: <http://127.0.0.1:8000/>
  → `{"message": "Inifore is running", "version": "0.1.0"}`
- Health: <http://127.0.0.1:8000/api/v1/health>
  → `{"status": "healthy", "service": "inifore"}`
- Swagger UI: <http://127.0.0.1:8000/docs>

## Test

```powershell
uv run pytest -v
```

Most tests run without any service: auth/model/config tests use an
**isolated in-memory SQLite database** (per-test schema, foreign keys
enforced — the development PostgreSQL is never touched by unit tests),
and Celery unit tests run in eager mode. Auth coverage includes
registration (incl. duplicate/case-insensitive emails and stored-hash
checks), login success/failure, `/me` with valid, missing, malformed,
wrong-secret, expired and unknown-user tokens, and Argon2/JWT
primitives. The integration tests run against Docker Compose services
**after** migrations; when a service is unreachable they are skipped
(reported as skipped, never silently passed):

```powershell
docker compose up -d --wait
uv run alembic upgrade head
uv run celery -A app.workers.celery_app worker --loglevel=info  # separate terminal; Windows: --pool=solo
uv run pytest -v
```

Code quality (Ruff):

```powershell
uv run ruff format --check app tests alembic
uv run ruff check app tests alembic
```

## Configuration

| Variable       | Default                  | Description                     |
|----------------|--------------------------|---------------------------------|
| `APP_NAME`     | `Inifore`                | Application/display name        |
| `APP_VERSION`  | `0.1.0`                  | Application version             |
| `ENVIRONMENT`  | `development`            | Deployment environment          |
| `API_V1_PREFIX`| `/api/v1`                | Prefix for version-1 routes     |
| `LOG_LEVEL`    | `INFO`                   | Python logging level            |
| `LOG_FORMAT`   | `json`                   | `json` (structured) or `text`   |
| `AUTH_SECRET_KEY` | *(dev placeholder)*   | JWT signing secret — **override in production** |
| `AUTH_ALGORITHM` | `HS256`                | JWT signing algorithm           |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30`     | Access-token lifetime           |
| `DATABASE_URL` | *(empty)*                | Full SQLAlchemy URL; overrides `POSTGRES_*` when set |
| `POSTGRES_HOST`| `localhost`              | PostgreSQL host (app/Alembic)   |
| `POSTGRES_PORT`| `5432`                   | PostgreSQL port (Compose + app) |
| `POSTGRES_USER`| `app_user`               | PostgreSQL user                 |
| `POSTGRES_PASSWORD` | `app_password`      | PostgreSQL password (local dev only — override!) |
| `POSTGRES_DB`  | `universal_api`          | PostgreSQL database             |
| `REDIS_HOST`   | `localhost`              | Redis host (app/worker)         |
| `REDIS_PORT`   | `6379`                   | Redis port (Compose + app)      |
| `REDIS_DB`     | `0`                      | Redis logical database          |
| `REDIS_URL`    | *(empty)*                | Full Redis URL; overrides `REDIS_*` parts |
| `CELERY_BROKER_URL` | *(empty)*         | Celery broker URL (defaults to Redis URL) |
| `CELERY_RESULT_BACKEND` | *(empty)*     | Celery result backend URL (defaults to Redis URL) |
| `GITHUB_APP_ID` | *(empty)*               | GitHub App ID (JWT issuer)      |
| `GITHUB_APP_CLIENT_ID` | *(empty)*        | GitHub App Client ID            |
| `GITHUB_APP_CLIENT_SECRET` | *(empty)*    | GitHub App Client Secret (server-side only) |
| `GITHUB_APP_SLUG` | *(empty)*              | GitHub App slug                 |
| `GITHUB_PRIVATE_KEY_PATH` | *(empty)*     | Local path to App RSA private key (.pem) |
| `GITHUB_API_BASE_URL` | `https://api.github.com` | GitHub API base URL        |
| `GITHUB_INSTALL_STATE_TTL_MINUTES` | `10` | Lifetime of installation `state` values |
| `REPOSITORY_SCAN_MAX_FILE_SIZE_BYTES` | `1000000` | Per-file scan size limit |
| `REPOSITORY_SCAN_MAX_FILES` | `10000` | Maximum files considered per scan |
| `REPOSITORY_SCAN_MAX_TOTAL_SIZE_BYTES` | `104857600` | Maximum total scanned bytes |
| `REPOSITORY_SCAN_TIMEOUT_SECONDS` | `120` | Scan time budget |
| `REPOSITORY_SCAN_MAX_RETRIES` | `2` | Celery retries for transient scan failures |
| `REPOSITORY_SCAN_EXCLUDED_DIRS` | *(empty)* | Extra comma-separated excluded directory names |

Never commit `.env` or secrets (`.env` is git-ignored).
