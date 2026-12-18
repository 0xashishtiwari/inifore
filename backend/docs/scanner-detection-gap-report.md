# Scanner Detection Coverage Gap Report

## Status

This report records the scanner state **before implementation changes**.
It is based on inspection of the traversal, orchestrator, adapters,
configuration/dependency analyzers, classification, models, and current
scanner tests. No repository source is executed by the scanner.

Baseline validation (existing project virtual environment):

```text
51 passed, 1 skipped
```

The existing labelled-fixture test covers eight languages and asserts
perfect scores for its current small curated expectations. It does not
exercise the missed integration cases below, so its score is not a
representative estimate of repository-wide precision or recall.

## Existing coverage

### HTTP clients and language adapters

- Dedicated adapters exist for Python, JavaScript, TypeScript, Java, Go,
  PHP, C#, and Ruby. The universal text adapter also runs as a fallback
  for detected languages without a dedicated adapter and supplements
  dedicated adapters.
- Python uses AST analysis for `requests`, `httpx`, `aiohttp`, `urllib`,
  aliases, common client instances, URL constants, selected collection
  lookups, defaults, and environment-variable expressions.
- JavaScript/TypeScript use Tree-sitter when available and a text fallback.
  Existing support includes `fetch`, axios aliases/instances, node-fetch,
  got, ky, node HTTP(S), local constants, and known SDKs.
- The Java/Go/PHP/C#/Ruby adapter shares language-specific request rules,
  constant propagation, instance tracking, and selected framework hooks.
  The universal pass adds evidence patterns such as XHR, WebSocket,
  EventSource, `sendBeacon`, jQuery AJAX, curl/wget, OkHttp, Retrofit,
  URLSession, and some generic verb methods.
- Traversal recognizes many additional source extensions and scans them
  using the universal fallback. Documentation-like files are excluded
  from that fallback. Secret env files and key/certificate suffixes are
  excluded before reading.

### Configuration and dependencies

- Traversal discovers JSON, YAML, env templates, TOML, INI/CFG/CONF,
  properties, XML, Terraform and tfvars as configuration candidates.
- The configuration analyzer currently resolves env templates, JSON, and
  YAML. Real `.env` files are skipped. Secret-looking keys are omitted;
  findings retain safe URL metadata and variable names, not secret values.
- Dependency analysis has parsers for Python, npm, Go, PHP, Ruby, Cargo,
  Java, and .NET manifests, but deliberately emits only known SDK or HTTP
  client packages. npm manifests currently emit no dependency findings.
- Classification centrally distinguishes external, internal, local,
  documentation/configuration, and unresolved destinations. Documentation
  heuristics apply to non-request findings; direct outbound request evidence
  is not discarded merely because a path resembles docs.

### Resolution, evidence, and deduplication

- URL resolution handles local literal constants, selected environment
  references as unresolved templates, and client base URLs in supported
  same-file patterns.
- The orchestrator performs conservative name-based cross-file constant
  substitution for uniquely resolvable placeholders. It preserves call
  locations and original expressions and does not read process env values.
- Findings preserve detection method, source file/line, request method,
  client library, resolution state, evidence, and SDK usage-level evidence
  where applicable.
- Adapter results define HTTP-instance and wrapper summaries, but the
  orchestrator only collects these maps; it does not currently use them to
  connect callers to definitions. Adapter-specific deduplication is by
  normalized finding identity; supplemental detection uses line and URL
  comparisons.

## Verified root causes and remaining gaps

1. **Custom wrappers are not traced.** Generic calls such as
   `apiClient.get("/users")` may be emitted from a client-name hint, but
   there is no verified connection to a wrapper definition, its underlying
   HTTP library, base URL, or original request location. A method name by
   itself is insufficient evidence, and current name hints are heuristic.
2. **Cross-file resolution is name-based, not import-aware.** Global
   constants may substitute matching placeholders, but the scanner does
   not build import/export bindings or distinguish definitions by module.
   The per-file HTTP-instance and wrapper maps are unused, so a client
   created in one module and invoked in another cannot be resolved.
3. **Unknown SDK packages are missed.** SDK import, initialization, and
   operation analysis is tied to `PROVIDERS` in `sdk_registry.py`.
   Packages absent from that registry do not receive generic SDK findings.
   npm dependency declarations are parsed by helpers but are bypassed by
   `dependencies_for_file`, so dependency-only npm evidence is absent.
4. **SDK evidence levels are not consistently available for arbitrary
   packages.** Known providers have imported/instantiated/operation
   findings in some adapters, but unknown packages have no equivalent
   package/import/client/operation chain. SDK operation names are evidence,
   not grounds for inventing a URL.
5. **Several configuration formats are discovered but not analyzed.**
   TOML, INI/properties, XML, and Terraform files enter the manifest
   pipeline, but `analyze_config_file` dispatches only env templates, JSON,
   and YAML. YAML requires a URL-hinted key, missing a URL under a neutral
   key. Framework-specific config references are not generally resolved.
6. **Cross-file imports, config indirection, and propagation are limited.**
   Resolution supports selected local variable/collection forms, not
   general import aliasing, re-exports, object properties, arbitrary
   function parameters, or safe cross-file data-flow. Dynamic expressions
   should stay unresolved rather than be guessed.
7. **Framework coverage is uneven.** Common built-in and mainstream clients
   are covered, but framework-specific clients such as Angular `HttpClient`
   and other unlisted abstractions are not comprehensively represented.
   Generic fallback detection can identify some literal calls but cannot
   establish a framework/client without supporting evidence.
8. **Current benchmark scope is too narrow.** `test_scanner_quality.py`
   measures eight language fixtures against manually selected expectations,
   but does not group scores by detection technique or cover wrapper
   definition/call pairs, unknown SDKs, config formats, internal/documentation
   exclusions, or resolution/classification edge cases.
9. **Runtime observation is not defined.** Scanning is static and does not
   execute repository code. There is no optional runtime observation
   contract yet; any future runtime test must remain opt-in, sandboxed,
   network-restricted, resource-limited, and independent of static results.

## Implementation priorities

1. Add labelled benchmark fixtures for current languages and detection
   techniques; record before/after precision, recall, F1, URL, method,
   source-location, and SDK accuracy.
2. Introduce conservative source summaries and module/import bindings so
   wrapper/client definitions can be linked to supported calls without
   executing source or accepting method-name-only evidence.
3. Add generic SDK evidence for unknown external packages using dependency,
   import, client-initialization, and invocation evidence. Keep these
   evidence levels distinct and never infer endpoint URLs from operations.
4. Analyze discovered configuration formats with safe metadata only,
   preserving unresolved state and existing secret-file protections.
5. Re-run scanner tests after each coherent change; add only focused
   regression coverage for new detection and false-positive boundaries.
6. Define (but do not execute) a future runtime observation interface with
   explicit permission and isolation gates.

No runtime execution of scanned source, dependency installation, or secret
value persistence is part of this work.

## Implemented follow-up and final results

The preceding sections record the diagnosis before implementation. The
following changes address those gaps while keeping the scanner static and
conservative:

- Python and JavaScript/TypeScript adapters now emit import/export,
  HTTP-instance, and simple wrapper summaries. The orchestrator follows
  bounded imports to exported instances and HTTP-backed wrapper functions.
  Findings identify the caller location and retain evidence for the
  wrapper definition and underlying request. Calls with only a suggestive
  method or variable name are not enough; unlinked relative generic calls
  are no longer treated as HTTP.
- Cross-file constants, imported client base URLs, and direct client calls
  are resolved only when source imports link them to an observed HTTP
  instance. URL templates, unresolved expressions, and source evidence are
  preserved; no repository code or environment value is evaluated.
- SDK findings support unknown external packages and distinguish
  imported, instantiated, and invoked evidence. Dependency-only evidence
  is emitted only when source also supports SDK use. SDK operations never
  generate endpoint URLs.
- Configuration analysis now includes TOML, INI/CFG/CONF, properties, XML,
  Terraform and tfvars, as well as neutral URL-valued YAML keys. Secret
  query values are redacted; real `.env` values remain excluded.
- Added an optional runtime-observation protocol. Its invocation gate
  requires explicit enablement and permission, isolation, restricted
  networking, and positive wall-time, CPU, and memory limits. No executor
  is included and static scanning does not depend on this interface.
- The benchmark now scores findings by language and detection technique.
  New labelled repositories cover cross-file client constants, wrappers,
  unknown SDK evidence, environment templates, internal/local endpoints,
  unknown external domains, and configuration URLs.

### Precision and recall

The historical pre-change controlled probe used the eight expectations in
the cross-file SDK fixture: 4 were found, with no false positives
(precision 1.00, recall 0.50, F1 0.67). After the changes, the same labelled
fixture scores 8/8 (precision, recall, and F1 all 1.00).

The existing curated suite covering all eight supported languages scores
46 true positives, 0 false positives, and 0 false negatives (precision,
recall, and F1 all 1.00). Per-language counts and scores:

| Language | True positives | False positives | False negatives | Precision / recall / F1 |
|---|---:|---:|---:|---:|
| Python | 12 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| JavaScript | 9 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| TypeScript | 4 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| Java | 5 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| Go | 4 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| PHP | 4 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| C# | 4 | 0 | 0 | 1.00 / 1.00 / 1.00 |
| Ruby | 4 | 0 | 0 | 1.00 / 1.00 / 1.00 |

Two expanded JavaScript/TypeScript benchmark repositories contain 22
labelled findings; all 22 were observed with no false positives or
negatives (precision, recall, and F1 all 1.00). Technique breakdown:

| Language | Detection technique | True positives | Precision / recall / F1 |
|---|---|---:|---:|
| Configuration | Config analysis | 2 | 1.00 / 1.00 / 1.00 |
| JavaScript | Dependency analysis | 2 | 1.00 / 1.00 / 1.00 |
| JavaScript | SDK analysis | 3 | 1.00 / 1.00 / 1.00 |
| TypeScript | Data flow | 3 | 1.00 / 1.00 / 1.00 |
| TypeScript | SDK analysis | 3 | 1.00 / 1.00 / 1.00 |
| TypeScript | Tree-sitter | 9 | 1.00 / 1.00 / 1.00 |

On the labelled cases in those expanded repositories, URL accuracy was
11/11 and URL-template accuracy was 3/3; HTTP-method accuracy was 8/8,
SDK/package-label accuracy was 8/8, source-location accuracy was 22/22,
and API classification accuracy was 22/22. These are fixture scores, not
estimates of real-world repository-wide accuracy.

### Tests and remaining limitations

Focused regressions cover imported Python and TypeScript wrappers, imported
HTTP clients with colliding cross-file constants, generic unknown SDKs,
safe configuration formats, secret redaction, documentation URLs, method-
name-only false positives, runtime gate enforcement, and technique-level
benchmark scoring. Final validation: **62 scanner tests passed, 1 skipped**;
Ruff passed on all modified scanner and test files. Pytest reported one
existing Starlette/httpx deprecation warning.

Cross-file linking remains bounded to supported import/export forms and
simple calls in Python and JavaScript/TypeScript; it is not general
whole-program data-flow analysis. Re-exports, dynamic module names,
arbitrary wrapper control flow, framework-specific configuration, and
unrecognized client abstractions may remain unresolved. Other supported
language adapters retain their existing same-file coverage; their
cross-file wrapper/data-flow capabilities were not generalized here.
