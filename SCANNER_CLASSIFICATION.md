# Scanner Classification Fix: Diagnosis, Metrics, and Verification

## Data flow audited

```
Repository source
→ adapters (python AST / JS-TS tree-sitter / generic text / universal supplemental)
→ NormalizedFinding (raw evidence)
→ classification.classify_finding (endpoint classification: THIRD_PARTY/INTERNAL/LOCAL/CONFIG/UNKNOWN)
→ integration_intelligence.enrich (integration category, features, importance, integration_key)
→ orchestrator grouping (IntegrationRecord per key) → scan counters
→ persistence (scan_findings rows + legacy api_integrations rollup)
→ API (scan summary re-derives records via build_summary; findings API serves stored rows)
→ frontend (metrics tiles, sectioned inventory, findings/endpoints tables)
→ monitoring agent (downstream candidate selection; unchanged contract)
```

## Root causes found (evidence: radha-krishna-seva, scan of 2026-12-17)

Before the fix the dashboard reported **4 confirmed API integrations** for
`0xashishtiwari/radha-krishna-seva`. Two were framework noise:

| Record shown as API integration | Actual evidence |
|---|---|
| `next/navigation` | `router.push()`, `router.refresh()`, `pathname.startsWith('/admin')` |
| `next/server` | `cookies().set('session', …)` in middleware |
| `Resend` | `emails.send` — genuine |
| `Supabase` | `auth.getUser` — genuine |

1. **Universal adapter generic-SDK tracking** (`adapters/universal_adapter.py`):
   any `const x = importedFn()` was tracked as an SDK client and every
   `x.method()` emitted as an SDK *operation* — including
   `useRouter()`/`usePathname()`/`cookies()` results.
2. **`classify_finding`** promoted *any* SDK operation to
   `THIRD_PARTY_API` with no framework exclusion and no known-provider check.
3. **Enrichment** mapped SDK-operation + THIRD_PARTY → `API_INTEGRATION`
   unconditionally.
4. **Monitoring eligibility** marked records `READY_TO_MONITOR` when a
   registry `provider_id` existed — Resend/Supabase were "ready" with
   `hostname=None`.
5. **Grouping keys diverged by evidence type** (`sdk:supabase` for SDK vs
   `provider:…`/`finding:…` for HTTP), so the env-configured Supabase REST
   call (`${NEXT_PUBLIC_SUPABASE_URL}/rest/v1/…`) stayed a separate
   "unknown" instead of merging with the Supabase SDK record.
6. **Reference categorization** missed data-file evidence: Unsplash
   `…/photo-….jpg?width=1400` URLs in `.ts` data files stayed
   CONFIGURATION (query string hid the extension), WhatsApp invite links
   stayed CONFIGURATION (no `<a href>` tag context).
7. **Metrics** counted evidence rows as integrations
   (`third_party_findings` labeled "API operation findings";
   `sdk_integrations_used` included framework records; a merged
   SDK+HTTP record would double-count).
8. **Frontend** rendered every record in one mixed "Integration inventory"
   grid, and the "Third-party API endpoints" table listed SDK rows
   (no URL) as fabricated endpoints with "(no URL in source)".
9. **Legacy rollup** in `_persist_findings` created `api_integrations` rows
   for any finding with a provider name, regardless of category.

## Fixes by layer

- **Adapters:** universal adapter no longer tracks framework/utility
  packages (`next/*`, hooks `useX()`) as SDK instances. It still emits one
  import-level finding per framework package (evidence preserved, shown in
  the Framework section) but **no operation findings**.
- **Registry (`sdk_registry.py`):** `FRAMEWORK_PACKAGE_ROOTS` /
  `UTILITY_PACKAGE_ROOTS` + `package_kind()`, `framework_for_package()`,
  `provider_for_evidence_text()` (provider-named env vars).
- **Classification:** framework/utility SDK usage → never `THIRD_PARTY_API`.
- **Enrichment:** category precedence internal/local → framework/utility →
  dependency-only / SDK-without-operation (`EXTERNAL_SDK`) → confirmed API
  operation → asset/link/schema reference → unknown. Provider identity is
  resolved per finding (evidence `provider_id` → provider-name match →
  domain → SDK package → provider-named env var) and stamped on the finding.
- **Aggregation:** canonical key `provider:<registry_id>` shared by SDK and
  direct-HTTP evidence (proven correlation only); uncertain relationships
  stay separate (`sdk:<package>` / `finding:<id>`).
- **AI classification (in-pipeline, opt-in):** `app/agent/finding_classifier.py`
  reviews evidence groups with Gemini and may only *downgrade* categories
  (never promote, never invent keys/hosts/URLs/operations; validated in code).
  Enabled via `SCANNER_AI_CLASSIFICATION_ENABLED=true` + key; otherwise the
  deterministic pipeline is untouched. The downstream monitoring agent
  continues to AI-review candidates after each scan.
- **Persistence:** legacy rollup only for confirmed API integrations.
- **Frontend:** sectioned inventory (below), corrected metric tiles,
  endpoints table defaults to direct-HTTP operations only.

## Categories

| Category | Meaning |
|---|---|
| `API_INTEGRATION` | External API actually invoked (SDK operation or outbound HTTP to an established external host, or correlated provider evidence). |
| `EXTERNAL_SDK` | SDK imported/initialized or declared as a dependency, no operation observed. **Not** an active integration. |
| `FRAMEWORK` / `UTILITY_LIBRARY` | Application infrastructure / generic helpers. Excluded. |
| `INTERNAL_API` / `LOCAL_OR_DEVELOPMENT` | The app's own routes / localhost / private hosts. Excluded. |
| `EXTERNAL_ASSET` | Images/media/static files hosted externally. |
| `EXTERNAL_LINK` | Navigation/social/invite links. |
| `CONFIGURATION_OR_DOCUMENTATION` | Schema/docs/config references, not invoked. |
| `UNKNOWN_EXTERNAL` | Outbound call whose destination cannot be established. |

## Monitoring eligibility

| Value | Rule |
|---|---|
| `READY_TO_MONITOR` | Hostname **or** base URL established by evidence. SDK method / known provider alone never qualifies. |
| `NEEDS_CONTRACT_DISCOVERY` | Service identity established (known provider) but no host/usable contract from evidence yet. |
| `NEEDS_HOST_RESOLUTION` | Operation invoked, service host cannot be established. |
| `NEEDS_USER_REVIEW` | Evidence ambiguous (e.g. unresolved dynamic URL). |
| `EXCLUDED` | Not an API integration (framework, utility, asset, link, config/docs, internal/local). |

## Dashboard metric definitions

All counts are computed by `integration_summary_counts` from the scan's
findings + deduplicated records (never by counting raw rows as integrations):

| Metric | Definition |
|---|---|
| Confirmed API integrations | Unique `API_INTEGRATION` records (one per service identity). |
| Active SDK integrations | Confirmed records with ≥1 SDK operation. |
| Direct HTTP integrations | Confirmed records with ≥1 direct-HTTP operation. (A merged SDK+HTTP record counts once in each.) |
| Unique API operations | Distinct `(operation, http_method, endpoint)` across confirmed records. |
| Monitorable integrations | Records with eligibility `READY_TO_MONITOR`. |
| SDK dependencies only | `EXTERNAL_SDK` records with no operations (declared/imported, unused). |
| Raw evidence records | Total finding rows for the scan (diagnostics). |
| Operation evidence rows | `third_party_findings`: finding rows in confirmed API records. |
| SDK evidence rows | `sdk_findings`: rows of type SDK. |
| External asset providers / External links | Unique records in those categories. |
| Unknown findings | Finding rows categorized `UNKNOWN_EXTERNAL`. |
| Unresolved host findings | Rows with unresolved resolution or UNKNOWN category. |
| Excluded findings | Rows in FRAMEWORK/UTILITY/ASSET/LINK/CONFIG/INTERNAL/LOCAL. |
| Framework/utility dependencies | Unique FRAMEWORK/UTILITY_LIBRARY records. |
| Unused SDK dependencies | Dependency keys with no SDK operation anywhere. |
| Critical/high integrations | Confirmed records with importance CRITICAL/HIGH. |

Frontend sections: **Confirmed API integrations** · **Integrations requiring
review** (UNKNOWN_EXTERNAL + EXTERNAL_SDK) · **External assets** ·
**External links** · **Framework & utility dependencies** ·
**Documentation & configuration references** · raw evidence in the findings
tables below (diagnostics variant).

## Existing data (backward compatibility)

- Summaries **re-derive** categories on read, so dashboards are correct
  immediately for old scans.
- `scripts/reclassify_scans.py` (service: `reclassify_all_findings`) rewrites
  stored derived fields from preserved raw evidence — no rows deleted, scan
  history and evidence untouched; scan rollup counters recomputed.
  Run with `--dry-run` first. It also remaps monitored-API keys
  `sdk:<provider>` → `provider:<id>` (merging sources on collision).
- Agent re-runs retire stale pending candidates (→ REJECTED/IGNORE, history
  preserved) when current rules no longer evidence them; approved snapshots
  are never touched.
- API compatibility: all previous response fields kept; new metric fields
  are additive with defaults. New category values (`EXTERNAL_SDK`,
  `FRAMEWORK`, `UTILITY_LIBRARY`) and eligibility `EXCLUDED` are additive
  enum values. **No database schema change** (no migration): `provider_id`
  on findings is recomputed on read.

## Before / after — radha-krishna-seva (actual rerun verified)

Latest pre-fix scan (125 findings) vs fresh post-fix scan (94 findings;
31 framework-operation rows are no longer emitted at scan time but remain
in historical scans):

| Metric | Before | After |
|---|---|---|
| Confirmed API integrations | 4 (2 genuine + `next/navigation`, `next/server`) | **2** (Resend, Supabase) |
| Active SDK integrations | 4 | 2 |
| Direct HTTP integrations | 0 | 1 (Supabase record incl. env-URL REST call) |
| Unique API operations | — (rows=6 shown as "API operation findings") | 3 |
| Monitorable integrations | 2 claimed ready (host=None!) | 0 (`NEEDS_CONTRACT_DISCOVERY`) |
| SDK evidence rows | 63 | 32 |
| External asset providers | 1 | 2 |
| External links | 0 | 2 |
| Unknown findings | 1 (separate record) | 1 row, merged into Supabase record |
| Excluded findings | — | 82 |
| Framework/utility dependencies | shown as APIs/config | 7 records in own section |

Post-fix Supabase record: one `provider:supabase` integration with SDK op
`auth.getUser` + HTTP op `GET ${NEXT_PUBLIC_SUPABASE_URL}/rest/v1/{table}`,
eligibility `NEEDS_CONTRACT_DISCOVERY`. Agent candidates after rerun:
Resend + Supabase as `REVIEW`/`NEEDS_CONTRACT_DISCOVERY` (Gemini-refined);
previous `next/navigation`, `next/server`, and unknown-finding candidates
retired to REJECTED/IGNORE.

## Tests

- `tests/test_classification_regression.py` (14 tests): package kinds,
  framework navigation/cookie methods, genuine SDK coexistence,
  dependency-only/import-only, direct HTTP vs internal, data-file
  assets/links/docs, SDK+HTTP merge, env-var correlation, duplicate
  operations, eligibility table, dynamic URL, AI validation
  (promotion/invented-key/invalid-category rejected, downgrade accepted,
  unavailable = deterministic), and a full-workspace scanner fixture.
- Full suite: **345 passed** (backend), `ruff` clean; frontend
  `tsc`/`eslint`/`next build` clean.

## Remaining limitations

- Framework detection is a curated package-root list; an unlisted
  framework's hook results can still be tracked as generic SDK instances
  by the universal adapter (mitigated by the opt-in AI classifier).
- Correlation requires proof (registry provider, domain, provider-named
  env var); same-service SDK+HTTP with an anonymous dynamic base URL
  remains separate as UNKNOWN until a human verifies it.
- `EXTERNAL_SDK` import-only records for *known* providers rely on the
  registry (name/package/domain); brand-new SDKs are seen only via
  generic instance tracking.
- Fresh scans emit fewer framework *operation* rows than historical scans
  (by design — import-level evidence retained); totals differ between old
  and new scans for the same commit.
- Gemini model default is `gemini-3.5-flash-lite` (2.5-flash returned 404
  for this key's project); set `GEMINI_MODEL` to override.
