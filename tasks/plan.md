# AI API Monitor — Inch-by-Inch File-by-File Master Implementation Plan

## 1. Skills & Engineering Discipline Used

- **Installed from `affaan-m/ECC` (`.agents/skills/`):** `python-patterns`, `python-testing`, `postgres-patterns`, `database-migrations`, `dashboard-builder`, `canary-watch`, `frontend-a11y`, `e2e-testing`, `security-scan`, `web-perimeter-owasp-2025-audit`, `ai-regression-testing`, `latency-critical-systems`, `browser-qa`, `click-path-audit`, `deployment-patterns`, `error-handling`, `cost-aware-llm-pipeline`.
- **Installed Core Skills:** `planning-and-task-breakdown`, `test-driven-development`, `ui-ux-pro-max`, `design-style-clean`, `testing-accessibility-auditor`, `security-and-hardening`, `security-secrets-credential-engineer`, `sql-optimization-patterns`, `database-optimizer`, `modern-python`.
- **Pre-Installed Dependencies:** `uv` lock (`httpx[http2]`, `psycopg[binary]`, `pydantic`, `pyyaml`, `rerunner==0.3.15`, `pytest`, `pytest-asyncio`, `pytest-cov`, `ruff`, `mypy`, `pip-audit`) and vendored Chart.js (`dashboard/vendor/chart.umd.min.js`, 222 KB).

---

## 2. Dependency Order Graph

```text
[Done] Phase 0: Collector Foundation & Master Schemas
   ├──► Phase 1: DB Query & Index Polish + Test Coverage >= 90%
   │        └──► Phase 2: Median/MAD Anomaly Detector + Synthetic Fault Tests
   │                 └──► Phase 3: Rerunner Offline Failure Cassettes + Snapshot Bridge
   │                          └──► Phase 4: Cloudflare Edge Function + Security Headers
   │                                   └──► Phase 5: 7-Part Linear Static UI + A11y + QA
   └──► Phase 6: Security & Perimeter Audit + Live Neon/GHA/Cloudflare Wiring
```

---

## 3. Exact File-by-File Specification

### Phase 1 — Database Indexing, Collector Edge-Case & Coverage Hardening

1. **`migrations/001_init.sql` (modify before Neon creation)** & **`migrations/002_views_and_indexes.sql` (new)**
   - **Why (`postgres-patterns`, `sql-optimization-patterns`):** Add partial index `idx_probe_runs_problems` (`ON probe_runs (observed_at_utc DESC) WHERE outcome <> 'OK'`) and covering index `idx_probe_runs_ok_latency` (`ON probe_runs (provider, observed_at_utc DESC) INCLUDE (edge_ttfb_ms, ttft_ms) WHERE outcome = 'OK'`) so 7-day rolling Median/MAD queries run as index-only scans on Neon without waking extra compute pages.
   - Add read-only SQL views `v_headline_counters` and `v_provider_24h_summary` so resume/FINDINGS SQL queries match collector output 1:1.

2. **`tests/test_storage.py` & `tests/test_probe_edge_cases.py` (new)**
   - **Scope:** Close remaining coverage gaps in `collector/probe.py` (`86% -> >=93%`), `collector/storage.py` (`64% -> >=90%`), and `collector/cli.py` (`62% -> >=88%`).
   - **Exact tests:**
     - HTTP `503` classified as `PROVIDER_5XX`, `400` classified as `NETWORK_ERR`, post-header `httpx.ReadTimeout` classified as `TIMEOUT` while retaining measured `edge_ttfb_ms` and zero retry.
     - `connect_neon_with_retry` recovers cleanly after 1 `psycopg.OperationalError` (simulating Neon 5-min cold wake) and raises clear error after 2 failures.
     - `persist_records` issues idempotent `ON CONFLICT DO NOTHING` SQL and inserts `dlq_events` only when `outcome != OK`.
     - `cli.run_collection` raises explicit `RuntimeError` if an env API key is missing in non-dry-run mode.

---

### Phase 2 — Rolling Median/MAD Detector (`detector/`)

3. **`detector/__init__.py` (new)** & **`detector/latency.py` (new)**
   - **Why (`latency-critical-systems`, `test-driven-development`):** Pure deterministic detector written strictly TDD-first (`test_detector.py` RED -> GREEN -> REFACTOR) with zero heavy numerical binary dependencies.
   - **Exact Types & Functions:**
     - `BaselineStats(BaseModel, frozen=True)`: `provider`, `baseline_n: int`, `median_ms: float | None`, `raw_mad_ms: float | None`, `effective_mad_ms: float | None`, `upper_band_ms: float | None`.
     - `AnomalyPoint(BaseModel, frozen=True)`: `observed_at_utc`, `provider`, `metric: Literal["edge_ttfb_ms", "ttft_ms"]`, `observed_ms: float`, `baseline_median_ms: float`, `effective_mad_ms: float`, `z_mod: float`, `is_anomaly: bool`.
     - `compute_baseline(values_ms: Sequence[float], min_samples: int = 24, mad_floor_ms: float = 25.0) -> tuple[float, float, float] | None`
       - Returns `None` when `len(values_ms) < min_samples` (prevents Day 1–2 false alarms).
       - `median_ms = statistics.median(values_ms)`
       - `raw_mad_ms = statistics.median(abs(v - median_ms) for v in values_ms)`
       - `effective_mad_ms = max(raw_mad_ms, mad_floor_ms)` (fixes `MAD == 0` division-by-zero on clustered Groq telemetry).
     - `detect_latency_anomalies(records_desc: Sequence[ProbeRunRecord], metric: Literal["edge_ttfb_ms", "ttft_ms"] = "ttft_ms", window_hours: int = 168) -> list[AnomalyPoint]`
       - Uses ONLY prior valid `OK` samples strictly within `[row.observed_at_utc - 168h, row.observed_at_utc)` (zero lookahead leakage!), excluding `429`/`404`/`5xx`/`TIMEOUT`/`NETWORK_ERR`/`SCHEMA_INVALID`.
       - Flags `is_anomaly = True` iff `baseline is not None` AND `z_mod > 3.5` AND `(observed_ms - median_ms) > max(150.0, 0.5 * median_ms)`.

4. **`collector/models.py` & `collector/storage.py` (wire detector output cleanly into `PublicSnapshot`)**
   - Add `latency_anomalies: list[RecentIncident] | AnomalySeries` into `PublicSnapshot` so BOTH Python `detector/` and dashboard UI (`Part 5` + `Part 7`) read one authoritative anomaly dataset (eliminating Python-vs-JS math drift, flagged by `ai-regression-testing` skill!).

5. **`tests/test_detector.py` (new)**
   - Synthetic fault scenarios validating:
     - Tight Groq cluster (`178..182 ms`, `raw_mad == 0`): `effective_mad == 25.0`, normal `210 ms` is NOT flagged.
     - Day-1 sparse run (`baseline_n = 23 < 24`): zero anomalies raised even on spike.
     - True injected step spike (`+650 ms` on top of `~180 ms` baseline after 48h): detected with precision=1.0, recall=1.0.
     - Injected HTTP `429` or `404` spike never corrupts subsequent `OK` baseline median/MAD!

---

### Phase 3 — Deterministic Offline Failure Cassettes (`rerunner==0.3.15`)

6. **Inspect & wire `rerunner==0.3.15` API cleanly (`tests/cassettes/` + `tests/test_cassettes_replay.py`)**
   - Before coding, inspect exact `rerunner==0.3.15` Python APIs and CLI flags (`rerunner doctor`).
   - Author 3 sanitized, synthetic-key-scrubbed starter cassettes demonstrating each major AI API failure mode safely offline (replacing with real captured & scrubbed GHA artifacts after Day 1–3 live failures arrive!):
     - `tests/cassettes/openrouter_429_rate_limit.json`
     - `tests/cassettes/gemini_200_malformed_json.json`
     - `tests/cassettes/gemini_404_model_retired.json`
   - `tests/test_cassettes_replay.py`: Replays each cassette through our real `probe_provider` HTTP parser & validator cleanly offline and asserts exact `Outcome`, `0` retries on `429`, and absence of leaked secrets.
   - Update `.github/workflows/ci.yml`: run `uv run rerunner doctor tests/cassettes` alongside `gitleaks`, `ruff`, `mypy`, `pytest --cov`.

---

### Phase 4 — Cloudflare Pages Edge Function & OWASP Perimeter Security

7. **`functions/api/latest.json.js` (new)**
   - **Why (`latency-critical-systems`, `web-perimeter-owasp-2025-audit`, `error-handling`):**
     - Fetches `https://raw.githubusercontent.com/${env.GITHUB_REPO || "aakash1552005/ai-api-monitor"}/data/latest.json` with a `4000ms` `AbortController` timeout and strict `Accept: application/json` header.
     - Validates JSON parses cleanly and contains required top-level keys (`schema_version`, `generated_at`, `providers`) before returning — preventing corrupt upstream CDN/error HTML from reaching browser state.
     - Never reflects `Origin`, never forwards client auth headers, never reads `X-Forwarded-Host` (eliminating unkeyed cache-poisoning vector!).
     - Sets explicit response headers: `Content-Type: application/json; charset=utf-8`, `Cache-Control: public, max-age=60, stale-while-revalidate=300`, `X-Content-Type-Options: nosniff`, `X-Robots-Tag: noindex`.
     - On upstream error/timeout, returns structured HTTP `502` JSON (`{"error":"upstream_unavailable"}`) with `Cache-Control: no-store` so frontend cleanly shows offline fallback banner + `/data/featured.json`.

8. **`dashboard/_headers`, `dashboard/_routes.json`, `dashboard/robots.txt`, `dashboard/.well-known/security.txt` (new)**
   - `dashboard/_routes.json`: `{"version": 1, "include": ["/api/latest.json"], "exclude": []}` (guarantees static HTML/CSS/JS/Chart.js never burn 100K/day Function quota).
   - `dashboard/_headers`: Enforces `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `Strict-Transport-Security: max-age=31536000; includeSubDomains`, and strict CSP `default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'`.
   - `tests/test_edge_function.mjs` (new Node native test runner `node --test`, zero extra npm test deps!): Mocks `fetch`, verifies `200` valid snapshot passthrough, `502` fail-closed on non-JSON/HTML error, `4s` abort timeout, and checks security headers & `_routes.json` syntax.

---

### Phase 5 — Linear-Style Static 7-Part Dashboard (`dashboard/`)

9. **`dashboard/data/latest.sample.json` & placeholder offline state (new)**
   - Sample bootstrap payload generated directly via `collector.cli --dry-run` (plus realistic optional demo preview mode? No — real fallback only shows sample notice ONLY on local preview; production `/api/latest.json` serves real live `data` branch JSON, and if missing/offline falls back cleanly to `/data/featured.json` with honest banner!).
10. **`dashboard/index.html` (new)**
    - Clean semantic HTML5 with Parts 1–7, dark/light auto theme meta `<meta name="color-scheme" content="light dark">`, vendored `<script defer src="/vendor/chart.umd.min.js"></script>`, `<script defer src="/app.js"></script>`, zero inline styles/scripts, ARIA `role="tablist"`, `aria-expanded`, inline SVG status marks (`aria-hidden="true"`), and collapsed `<details id="engineers-panel">` for Part 7.
11. **`dashboard/style.css` (new)**
    - Implements `design-system/ai-api-monitor/MASTER.md` and `pages/dashboard.md`: semantic custom properties, `prefers-color-scheme: light / dark`, `tabular-nums`, `min-height: 44px` tap targets, mobile `max-width: 680px` table-to-card responsive stack, `:focus-visible` outline, and `@media (prefers-reduced-motion: reduce)`.
12. **`dashboard/app.js` (new)**
    - Pure ES module/IIFE using **only `document.createElement` + `textContent`** (zero `innerHTML` XSS vector!).
    - Computes freshness state every 30s (`<2h` green, `2–24h` amber lag note, `>24h` red paused warning), polls `/api/latest.json` every 5m (`cache: "no-store"`), disables *Featured* tab until `featured_ready === true`, manages keyboard-accessible expandable Last 10 rows, renders deterministic template `What it caught` cards, and lazily renders 4 Chart.js canvases inside Part 7 ONLY when `min_provider_probes >= 48` (supporting `24h / 7d / all` time window buttons + `Method & Limits` disclosure box).

---

### Phase 6 — End-to-End Verification, A11y Audit & Live Launch Readiness

- Update `ci.yml` with `node --test tests/test_edge_function.mjs`, `pip-audit`, and `rerunner doctor`.
- Serve `dashboard/` locally (with mock `/api/latest.json`) and test visually in Chrome across desktop (`1440px`) + mobile (`375px`), keyboard navigation, console errors (`0`), strict CSP check, and 48-probe gate toggle!
- Provide Aakash with exact 10-minute launch checklist for Neon SQL Editor + 4 GitHub Secrets + Cloudflare Pages Git connection (`Build output directory: dashboard`, zero build command!).
