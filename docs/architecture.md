# Architecture

AI API Monitor is built as a **$0 operational telemetry stack** with strict separation between **probe execution**, **relational storage**, **static snapshot publishing**, and **edge delivery**.

---

## End-to-End Topology

```text
  +-------------------------------------------------------------------------+
  |                     GITHUB ACTIONS (Hourly :11 UTC)                     |
  |   .github/workflows/probe.yml                                           |
  |   • Runs 1 streaming probe (< 120 tokens) per provider via HTTP/2       |
  |   • Measures edge_ttfb_ms (headers) vs. non-empty token ttft_ms         |
  |   • Enforces 0 retries on HTTP 429 & max 1 pre-header transport retry   |
  +-------------------+-----------------------------------+-----------------+
                      |                                   |
        [Postgres Write]                        [Snapshot Publish]
                      v                                   v
  +-------------------------------+     +-----------------------------------+
  |      NEON POSTGRES (Free)     |     |     GITHUB `data` BRANCH          |
  |  • probe_runs (SHA-256 PK)    |     |  • Commits latest.json only       |
  |  • dlq_events (failures)      |     |  • Isolated from `main` branch    |
  |  • Partial + covering indexes |     |  • 0 Cloudflare Pages builds used |
  +-------------------------------+     +-----------------+-----------------+
                                                          |
                                              [Same-Origin Fetch]
                                                          v
  +-------------------------------------------------------------------------+
  |                      CLOUDFLARE PAGES (`main` branch)                   |
  |  • Static assets: dashboard/ (0 Functions invocations via _routes.json) |
  |  • Edge Proxy: functions/api/latest.json.js (4s timeout, 1 MB cap)      |
  |  • Hardened headers: CSP default-src 'self', X-Frame-Options: DENY      |
  +-------------------------------------------------------------------------+
```

---

## Core Components

### 1. Async Collector & SSE Parser (`collector/`)
- **`config.py`**: Loads and validates [`models.yaml`](../models.yaml) using Pydantic v2 (`ProbeSettings`, `ProviderConfig`, optional per-provider `extra_body` payload overrides).
- **`probe.py`**: Executes concurrent HTTP/2 streaming `POST` requests with `httpx.AsyncClient`. Sends Gemini API keys exclusively in the `x-goog-api-key` header (never query strings). Captures `edge_ttfb_ms` upon response header arrival, delegates streaming to `SSEStreamAccumulator`, and enforces zero retries on `HTTP 429`.
- **`sse.py`**: Protocol adapters (`openai_sse`, `gemini_sse`). Filters keepalive comments, skips empty deltas and internal `thought: true` / `reasoning` fragments before stamping `ttft_ms`, and captures mid-stream SSE JSON error events with bounded `raw_excerpt` context.
- **`validator.py`**: Enforces single-line JSON strictness (`ProbePayload` with `extra="forbid"`), rejecting markdown fences or partial objects cleanly as `SCHEMA_INVALID`.
- **`sanitizer.py`**: Redacts Bearer tokens, Google/OpenAI/Groq keys, cookies, and explicit secret values before writing private GHA failure artifacts.

### 2. Neon Postgres Storage & Snapshot Builder (`migrations/`, `collector/storage.py`)
- **`probe_runs`**: Idempotent `SHA-256(scheduled_for_utc | provider | model_id)[:32]` primary key prevents duplicate rows on manual dispatch or scheduler retries.
- **`dlq_events`**: Quarantines non-`OK` incidents (`error_summary` + GHA artifact pointer `gha-artifact:<timestamp>_<provider>`).
- **Partial & Covering Indexes (`002_views_and_indexes.sql`)**:
  - `idx_probe_runs_ok_latency`: Covering index (`INCLUDE (edge_ttfb_ms, ttft_ms) WHERE outcome = 'OK'`) accelerates 168-hour rolling baseline queries.
  - `idx_probe_runs_problems`: Partial index (`WHERE outcome <> 'OK'`) isolates non-`OK` event lookups.
- **SQL Parity Views**: `v_headline_counters` and `v_provider_24h_summary` mirror UI counters and 24-hour eligible percentages 1:1.

### 3. Causal Latency Anomaly Detector (`detector/latency.py`)
- Evaluates `OK` probes chronologically against a strictly prior `[t - 168h, t)` window so ongoing spikes never contaminate baseline estimates.
- Emits precomputed `AnomalyPoint` bands and `LATENCY_SPIKE` incidents into `latest.json` so browser code never re-implements statistical logic.

### 4. Cloudflare Pages Perimeter (`dashboard/`, `functions/`, `wrangler.jsonc`)
- **Quota Isolation via `data` Branch**: Cloudflare Pages builds only on pushes to `main` (`preview_deployment_setting: "none"`). Hourly `latest.json` pushes land on `data`, keeping Pages builds to code deployments (~5/month vs. 500 free limit).
- **Asset Isolation (`_routes.json`)**: Restricts Pages Function execution strictly to `/api/latest.json`; HTML, CSS, JS, and vendored Chart.js serve directly as static CDN assets with zero Function invocations.
- **Bounded Proxy (`functions/api/latest.json.js`)**: Validates schema keys (`schema_version`, `generated_at`, `providers`), enforces a 4-second `AbortController` timeout and 1 MB size cap, sets `public, max-age=60, stale-while-revalidate=300`, and fails closed (`502 no-store`) without reflecting CORS headers.

---

## Offline Failure Replay Loop (`rerunner`)

```text
  Live Probe Failure  -->  GHA Artifact (30d, scrubbed)  -->  Review & Sanitize
                                                                      |
  CI Gates (0 network, $0)  <--  tests/cassettes/*.json (SHA-256) <---+
```

Real failures captured from production runs are downloaded from GitHub Actions artifacts, audited, and committed as signed SHA-256 hash-chained cassettes under [`tests/cassettes/`](../tests/cassettes). Every pull request replays those exact failure payloads offline via `AsyncCassetteTransport` and audits integrity/PII with `rerunner doctor` and `gitleaks`.
