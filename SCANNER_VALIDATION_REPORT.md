# Universal Scanner Accuracy Validation & Cross-Language Benchmark

Date: 2026-12-17 · Scanner: current pipeline (post-classification-fix)
Harness: `backend/scripts/benchmark_scanner.py` + `backend/tests/benchmark_harness.py`
Labels: `backend/tests/fixtures/benchmark/expectations.json` (hand-labeled *before* running)

All percentages below are computed from the labeled fixtures by the harness —
none are estimated or copied from marketing claims. Reproduce with:

```bash
cd backend
uv run python scripts/benchmark_scanner.py          # deterministic
uv run python scripts/benchmark_scanner.py --ai     # + real Gemini classification
uv run pytest tests/test_scanner_benchmark.py tests/test_scanner_persistence_validation.py
```

## Supported languages and adapters

| Language | Adapter | Depth |
|---|---|---|
| Python | AST (`python_adapter`) | Imports, instantiations, SDK operations, HTTP-client instances + base URLs, cross-file constants/clients/wrappers |
| JavaScript / TypeScript | Tree-sitter (`javascript_adapter`) | ESM + CommonJS (incl. destructured `require` and `module.exports`, fixed during this benchmark), SDK operations, axios/fetch/got/ky instances, cross-file clients |
| Java | Generic spec (`generic_text_adapter`) | HttpClient / RestTemplate / WebClient / OkHttp / Retrofit direct HTTP; registry SDK import/instantiation |
| Go | Generic spec | `net/http`, resty; registry SDK import/instantiation |
| PHP | Generic spec | Guzzle, Laravel `Http::`, cURL; registry SDK import via markers |
| Ruby | Generic spec | `Net::HTTP`, Faraday, HTTParty, RestClient; registry SDK import/instantiation. Single-quoted strings supported (fixed during this benchmark) |
| C# | Generic spec | HttpClient / RestSharp (covered by pre-existing tests) |
| Everything else (Rust, Kotlin, Swift, Vue/Svelte, shell…) | Universal text fallback | URL literals + generic-SDK patterns; HTML only inside `<script>` regions by design |

Unsupported/limited patterns (documented, measured below): tier-2
(Java/Go/PHP/Ruby) generic adapters track registry SDK
**import/instantiation but not per-instance operations**, so e.g.
`Charge::create(...)` (PHP), `svc.PutObject(...)` (Go),
`client.messages.create(...)` (Ruby), `Charge.create(params)` (Java)
surface as `EXTERNAL_SDK` (identity detected, not confirmed). JS manifest
dependency findings are limited to framework/HTTP-client packages, so an
unused JS SDK dependency may produce no record at all (still cannot become
a false confirmed integration).

## Fixture repositories

`backend/tests/fixtures/benchmark/` — seven independent mini-repos, each
mixing genuine integrations with false-positive bait (framework routing,
internal/localhost calls, assets, links, schema refs, unused deps):

| Fixture | Stack | Genuine integrations labeled |
|---|---|---|
| `python-flask` | Flask + stripe + requests | Stripe SDK operation; direct POST to `api.bank.example`; env-dynamic orders URL (unknown); localhost |
| `javascript-express` | Express CJS + axios + SendGrid | SendGrid SDK; cross-file axios instance → `inventory.example.com`; direct POST `mail.provider.example`; Express routes; internal fetch |
| `typescript-next` | Next.js + Resend + Supabase | Resend SDK; Supabase SDK + env-URL REST (merge); `useRouter/usePathname/cookies` framework bait; Unsplash/WhatsApp/schema |
| `java-spring` | Spring Boot | RestTemplate + HttpClient + WebClient → one `api.bizbank.example` record; Stripe static SDK (identity-only) |
| `go-service` | net/http + gorilla/mux + aws-sdk-go | `api.weather.example` direct; env-dynamic orders (unknown); localhost; AWS S3 (identity-only) |
| `php-laravel` | Laravel + Guzzle + stripe-php | Guzzle + `Http::` facade → one `api.biz.example` record; Stripe (identity-only) |
| `ruby-rails` | Rails + Faraday/Net::HTTP + twilio-ruby | `api.weather.example` (class constant + `URI.parse`) and `api.maps.example` (Faraday base); Twilio (identity-only) |

Discovery does **not** depend on the provider registry for unknown
services: `api.bank.example`, `mail.provider.example`,
`inventory.example.com`, `api.weather.example`, `api.maps.example`,
`api.biz.example` are made-up hosts found by pattern evidence alone.
(Pre-existing `benchmark/javascript` and `benchmark/cross-file-sdk`
fixtures additionally cover an unknown custom SDK and cross-file clients.)

## Results (deterministic, AI disabled)

Integration-level, computed by `tests/benchmark_harness.evaluate`:

| Fixture | Expected | Predicted | TP | FP | FN | Precision | Recall | Findings | Scan time |
|---|---|---|---|---|---|---|---|---|---|
| python-flask | 2 | 2 | 2 | 0 | 0 | 1.000 | 1.000 | 15 | 42 ms |
| javascript-express | 3 | 3 | 3 | 0 | 0 | 1.000 | 1.000 | 9 | 31 ms |
| typescript-next | 2 | 2 | 2 | 0 | 0 | 1.000 | 1.000 | 15 | 29 ms |
| java-spring | 1 | 1 | 1 | 0 | 0 | 1.000 | 1.000 | 8 | 52 ms |
| go-service | 1 | 1 | 1 | 0 | 0 | 1.000 | 1.000 | 5 | 23 ms |
| php-laravel | 1 | 1 | 1 | 0 | 0 | 1.000 | 1.000 | 5 | 21 ms |
| ruby-rails | 2 | 2 | 2 | 0 | 0 | 1.000 | 1.000 | 7 | 23 ms |
| **Total** | **12** | **12** | **12** | **0** | **0** | **1.000** | **1.000** | 64 | — |

Identity-level detection (confirmed + detected-not-confirmed): 16/16 —
the four tier-2 SDK usages (Stripe/Java, AWS/Go, Stripe/PHP, Twilio/Ruby)
were each detected as `EXTERNAL_SDK` records with the correct provider id;
they are classed as limitations (below), not silent misses.

False-positive bait verified excluded in every fixture: framework routing
definitions (Flask/Spring/mux/Laravel/Rails/Express), `useRouter` /
`usePathname` / `cookies`, internal + localhost calls, Unsplash assets,
WhatsApp/Discord links, `schema.org` references, unused dependencies
(twilio/sendgrid/lodash/faker). No framework method appears in any
confirmed record (asserted in `test_benchmark_no_framework_api_records_anywhere`).

### Bugs found *by* the benchmark and fixed

1. **Ruby single-quoted strings** were invisible to constant tracking and
   `Net::HTTP` rules (`BASE_URL = 'https://…'` unresolved → UNKNOWN).
   Fixed in `generic_text_adapter` (single-quote constant pattern + URL
   alternatives). Ruby recall went 0.5 → 1.0.
2. **CommonJS cross-file axios instances** were severed at two points:
   destructured `require` (`const {client} = require(...)`) registered no
   module import, and `module.exports = {client}` registered no export
   (the `=` token has no tree-sitter field name, so an operator-guarded
   check never fired). Fixed in `javascript_adapter`; JS recall 0.67 → 1.0.

## Grouping accuracy

- Same provider across files → one record: Supabase (middleware.ts +
  db.ts SDK import + env-URL REST fetch) = 1 record, SDK + HTTP ops.
- Same host via three clients (Java RestTemplate/HttpClient/WebClient) →
  1 confirmed record (`host:api.bizbank.example`); the WebClient base-URL
  *configuration* finding remains a separate excluded record by design.
- PHP Guzzle + Laravel facade → 1 record.
- Duplicate operations: identical SDK calls in multiple files stay as
  separate evidence rows but count once in `unique_api_operations`
  (covered by `test_duplicate_operations_count_once`).

## Monitoring eligibility accuracy

12/12 labeled expectations correct across fixtures, and the invariant
*no `READY_TO_MONITOR` record lacks hostname/base URL* holds on every
fixture (`ready_without_host == []`). Examples: Stripe SDK-only →
`NEEDS_CONTRACT_DISCOVERY`; direct HTTP with resolved host → `READY`;
env-dynamic URL → finding stays `UNKNOWN_EXTERNAL` / `NEEDS_USER_REVIEW`
at record level. Contract availability is never inferred from an SDK
method alone — `READY` requires an established host from evidence.

## AI enabled vs disabled

Real run: `benchmark_scanner.py --ai` with `gemini-3.5-flash-lite`
(2026-12-17, same fixtures/labels):

| | Disabled | Enabled (real Gemini) |
|---|---|---|
| Precision | 1.000 | 1.000 |
| Recall | 1.000 | 1.000 |
| False positives introduced | 0 | 0 |
| LLM calls | 0 | 7 (1 per fixture) |
| Token usage (measured from API `usageMetadata`) | 0 | 6,957 prompt + 2,329 output |
| Latency | — | 29.5 s total (2.2–5.2 s per fixture) vs 21–52 ms deterministic scans |
| Finding downgrades accepted | — | 15 findings |

Interpretation:

- On these fixtures the deterministic pipeline is already correct, so AI
  changed no integration-level outcomes; its 15 downgrades were on
  non-confirmed groups. AI therefore adds latency/cost without measurable
  gain *here* — keep it opt-in (`SCANNER_AI_CLASSIFICATION_ENABLED`), as
  shipped.
- Safety held under adversarial fake-AI unit tests (scripted promotion,
  invented integration keys, invalid categories, unavailable client):
  promotions and inventions are rejected in code; unavailable AI falls
  back to deterministic results byte-for-byte.
- **Downgrade-only assessment:** the design does leave the four tier-2
  SDK usages at `EXTERNAL_SDK` rather than confirmed. Confirming them
  would require either generic-adapter operation tracking (deterministic
  evidence we currently don't extract) or allowing AI promotion from
  pattern text (`Charge::create` looks like an invocation). We
  deliberately do **not** weaken the rule for metrics: without extracted
  operation evidence, promotion would rest on LLM inference. The correct
  next step, if wanted, is deterministic operation extraction in the
  tier-2 adapters — tracked as a limitation below, not done by weakening
  validation.
- One exploratory AI run had a transient API error on 1 of 7 calls; the
  pipeline fell back deterministically with metrics unchanged. Final
  measured run: 7/7 calls succeeded.

## Aggregation & persistence validation

`tests/test_scanner_persistence_validation.py` (real scan service, SQLite):

- **Rescan same commit:** second scan coexists with the first (history
  preserved); finding counts identical; approved monitoring snapshot
  byte-identical after agent rerun.
- **Changed commit:** removing Stripe usage + bumping the import SHA →
  new scan shows 1 confirmed integration (bank only), Stripe present only
  as dependency-only `EXTERNAL_SDK` (still declared in requirements.txt);
  historical scan still shows Stripe confirmed.
- **Deleted integration:** pending candidates for vanished services are
  retired (REJECTED/IGNORE, row preserved — also verified on the real
  radha-krishna-seva DB); approved snapshots are never retired.
- **Repeated reclassification:** first pass rewrites derived fields only;
  second pass reports `changed == 0`; evidence JSON, dedup keys, and
  locations are byte-identical before/after (asserted).
- **Duplicate findings:** per-scan dedup constraints hold across rescans
  (identical counts per scan).

Database migration safety: classification fix required **no schema
change**; `scripts/reclassify_scans.py` was run against the real database
(29 scans, 1,809 findings, monitored keys remapped) with `--dry-run`
support and no data loss; historical scans remain queryable.

## Performance

Deterministic scans of the fixtures: 21–52 ms each (5–15 findings).
AI classification (when enabled) dominates cost: ~1,000 prompt tokens per
fixture group set, 2–5 s latency, 2,329 output tokens total for the
7-fixture run. No pricing is asserted here (provider pricing changes);
token counts above are the measured `usageMetadata` values.

## Remaining limitations

1. **Tier-2 SDK operations** (Java static calls, Go AWS client methods,
   PHP `::` static calls, Ruby chained SDK clients) are detected at
   identity level (`EXTERNAL_SDK`) but not confirmed — generic adapters
   don't track per-instance operations for these languages. Identity
   recall is 16/16; confirmed-level recall for *those four patterns* is
   0/4 by design until operation extraction is added deterministically.
2. **JS manifest dependency findings** are partial (framework/HTTP-client
   packages); unused JS SDK dependencies may be unevidenced rather than
   listed as dependency-only (never promoted either way).
3. **HTML outside `<script>`** (img/link tags) is intentionally not
   scanned as API evidence; assets/links are detected in code/data files.
4. **Correlation requires proof** (registry provider, domain, or
   provider-named env var). Same-service SDK+HTTP behind an anonymous
   dynamic base URL stays separate as UNKNOWN for human review.
5. **Dynamic URLs / generated code**: template URLs without provider
   markers remain UNKNOWN by design; generated files are scanned like
   source (no generator detection) — a generated SDK client could still
   surface its host as direct-HTTP evidence.
6. **AI nondeterminism/cost**: real-AI results can vary run to run;
   metrics above are from the measured run recorded here. Downgrade-only
   validation is enforced in code unit tests, not by trusting the model.
7. Benchmark fixtures are small, hand-written representatives — they
   bound accuracy claims to these patterns. Production corpora (the
   radha-krishna-seva rerun included) are the next validation tier, and
   the harness is built to grow: add a directory + labels to
   `expectations.json` and it is measured automatically.
