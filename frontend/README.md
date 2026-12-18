# Inifore — Universal API Change Detection & AI-Powered Migration Platform (Frontend)

Next.js 16 (App Router) + TypeScript + Tailwind CSS + shadcn/ui (Base UI)
frontend for the FastAPI backend in `../backend`.

## Run

```powershell
# 1. Backend must be running (see backend/README.md):
#    docker compose up -d --wait ; uv run alembic upgrade head ; uv run uvicorn app.main:app --reload
#    plus a Celery worker (scanning/imports run in the background):
#    uv run celery -A app.workers.celery_app worker --pool=solo
# 2. Frontend:
Copy-Item .env.local.example .env.local   # API_BASE_URL=http://127.0.0.1:8000
npm install
npm run dev                               # http://localhost:3000
```

Production: `npm run build && npm start`. Checks: `npx tsc --noEmit`,
`npm run lint`.

## How it talks to the backend (BFF)

The backend issues a stateless JWT (`Authorization: Bearer …`, 30 min)
and supports no HttpOnly cookies and no CORS. Browser JavaScript
therefore never calls the backend directly and never sees the token:

- Browser calls same-origin Next.js route handlers (`src/app/api/v1/[...path]`).
- On login the route handler exchanges the backend JWT for an
  **HttpOnly, SameSite=Lax cookie** and returns only `{token_type, expires_in}`.
- Protected calls attach `Authorization: Bearer <cookie>` server-side and
  pass the backend status/body through (including `Retry-After` on 429).
- A backend 401 clears the cookie; the API client redirects to
  `/login?reason=expired`. `src/proxy.ts` does an optimistic cookie check
  for `/dashboard/*`; the dashboard layout re-validates with
  `GET /auth/me` on the server.
- Logout is a BFF route that deletes the cookie — the backend has no
  logout endpoint (stateless JWTs stay valid until expiry but are no
  longer presented by this browser).

`API_BASE_URL` is server-only (no `NEXT_PUBLIC_` prefix).

## Backend endpoints integrated

| Frontend use | Backend endpoint |
|---|---|
| Register | `POST /api/v1/auth/register` |
| Login | `POST /api/v1/auth/login` |
| Current user | `GET /api/v1/auth/me` |
| Start GitHub install | `POST /api/v1/github/installation/initiate` |
| Repositories (sync-on-read, paginated) | `GET /api/v1/github/repositories?page&per_page` |
| Start repository import (clone at pinned SHA) | `POST /api/v1/github/repositories/{id}/imports` |
| Import status | `GET /api/v1/github/repositories/{id}/imports/{import_id}` |
| Latest successful import | `GET /api/v1/github/repositories/{id}/imports/latest` |
| Start repository scan (static API discovery) | `POST /api/v1/github/repositories/{id}/scans` |
| Scan status / latest / history | `GET /api/v1/github/repositories/{id}/scans[/latest\|/{scan_id}]` |
| Scan summary | `GET /api/v1/github/repositories/{id}/scans/{scan_id}/summary` |
| Scan findings (filterable, paginated) | `GET /api/v1/github/repositories/{id}/scans/{scan_id}/findings` |
| Finding detail | `GET /api/v1/github/repositories/{id}/scans/{scan_id}/findings/{finding_id}` |
| Backend status (settings) | `GET /api/v1/health` |

Repository import (repository detail page → “Import repository”) starts a
background Celery clone on the backend and polls the job status until it
completes. It needs the backend **and** a Celery worker running
(`uv run celery -A app.workers.celery_app worker --pool=solo` on Windows).

Repository scanning (repository detail page → “Scan repository”, or the
“Scan APIs” chip on a repository card) statically analyzes the latest
successful import on a Celery worker — repository code is never executed.
The panel polls progress, then shows the scan summary (languages, files
scanned/skipped, HTTP requests, API integrations, SDKs detected,
unresolved count, duration), recent-scan history, and a filterable
findings table (type/resolution/language/provider filters, text filter,
pagination). Selecting a finding opens its evidence dialog (endpoint,
method/client, provider/SDK, source file:line, scope, detection method,
confidence, and redacted source evidence). Scanning requires a completed
import first; without one the panel explains this and disables the button.

GitHub must redirect back after install: configure the App's
**Setup URL** (GitHub → Settings → Developer settings → GitHub Apps → your
app) to the frontend callback route:

```
http://localhost:3000/api/github/callback
```

(use your frontend origin). `GET /api/github/callback` forwards
`installation_id`/`setup_action`/`state` server-side to the backend's
`GET /api/v1/github/callback` (which validates/consumes the state,
verifies the installation, and records it), then redirects the browser to
`/dashboard/repositories?github=connected` (or back to integrations with
`?github=error&reason=…`). If the Setup URL is empty, GitHub redirects
nowhere, no installation is recorded, and repositories stay empty — this
was the original connection bug. Leave “Request user authorization during
installation” **off**. Note the backend config keys are
`GITHUB_APP_CLIENT_ID` / `GITHUB_APP_CLIENT_SECRET` (not `GITHUB_CLIENT_*`).

## Not implemented in the backend (honest placeholders in UI)

- No endpoint to list/disconnect GitHub installations → Integrations page
  explains this instead of showing fabricated status.
- No `GET /repositories/{id}` → detail page resolves from the paginated
  list endpoint.
- No monitoring / change-detection / migration endpoints yet →
  "Not available yet" sections. (API discovery itself is implemented:
  the scan panel and findings table are live.)
- No refresh tokens, password reset/change, profile update, or logout
  endpoint → settings page only shows supported account information.
- No CORS middleware on the backend — unnecessary for this frontend
  because of the BFF proxy; direct cross-origin browser calls to the
  backend would be blocked.
