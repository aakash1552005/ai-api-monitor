<div align="center">

# AI API Monitor

**Production-grade reliability, response-header vs. first-token latency, and structured-output drift telemetry for hosted LLM APIs — running unattended on a $0 serverless stack.**

[![CI](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/ci.yml)
[![Hourly API Probe](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/probe.yml/badge.svg)](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/probe.yml)
[![Live Dashboard](https://img.shields.io/badge/dashboard-Cloudflare%20Pages-F38020?logo=cloudflare&logoColor=white)](https://ai-api-monitor.pages.dev/)
[![Python Version](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](pyproject.toml)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Type Checked: mypy](https://img.shields.io/badge/type%20checked-mypy%20strict-blue.svg)](https://mypy-lang.org/)
[![Replay Engine: rerunner](https://img.shields.io/badge/replays-rerunner%20v0.3.15-6366f1.svg)](https://github.com/aakash1552005/rerunner)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

[**Live Dashboard**](https://ai-api-monitor.pages.dev/) · [**JSON Telemetry API**](https://ai-api-monitor.pages.dev/api/latest.json) · [**Architecture**](docs/architecture.md) · [**Methodology**](docs/methodology.md) · [**Findings Log**](FINDINGS.md)

*Scheduled HTTP/2 streaming "mystery shopper" across Google Gemini, Groq, and OpenRouter — separating time to response headers from first visible content token, rejecting silent HTTP 200 JSON corruption, and locking real failures into tamper-evident SHA-256 CI regression cassettes.*

</div>

```text
  +----------------------------------------------------------------------------+
  |  $ uv run python -m collector.cli --dry-run --out-snapshot /tmp/latest.json|
  |                                                                            |
  |  Collected 3 probes; wrote snapshot -> /tmp/latest.json                    |
  |  (outcomes: ['OK', 'OK', 'OK'])                                            |
  |                                                                            |
  |  $ uv run pytest -v tests/test_cassettes_replay.py                         |
  |  tests/test_cassettes_replay.py::test_replay_openrouter_429_rate_limit ... |
  |  tests/test_cassettes_replay.py::test_replay_gemini_200_malformed_json ... |
  |  tests/test_cassettes_replay.py::test_replay_gemini_404_model_retired .... |
  |  tests/test_cassettes_replay.py::test_replay_groq_404_model_retired ...... |
  |  tests/test_cassettes_replay.py::test_replay_openrouter_200_reasoning .... |
  |  ========================= 5 passed in 0.8s ============================== |
  +----------------------------------------------------------------------------+
```

---

## Table of Contents

- [The Problem: Why Naive LLM Uptime Monitors Lie](#the-problem-why-naive-llm-uptime-monitors-lie)
- [How AI API Monitor Solves Every Gap](#how-ai-api-monitor-solves-every-gap)
- [Comparison With Alternatives](#comparison-with-alternatives)
- [System Architecture & Dataflow](#system-architecture--dataflow)
- [Live Monitored Providers & Real Day-1 Incidents Caught](#live-monitored-providers--real-day-1-incidents-caught)
- [Core Subsystems in Depth](#core-subsystems-in-depth)
  - [Strict 7-State Outcome Classification](#1-strict-7-state-outcome-classification)
  - [Time to Headers vs. Non-Empty Token TTFT (`collector/sse.py`)](#2-time-to-headers-vs-non-empty-token-ttft-collectorssepy)
  - [Zero-Retry Quota Protection & Transport Bounds (`collector/probe.py`)](#3-zero-retry-quota-protection--transport-bounds-collectorprobepy)
  - [Causal Rolling Median / MAD Latency Detector (`detector/latency.py`)](#4-causal-rolling-median--mad-latency-detector-detectorlatencypy)
  - [Neon Postgres System of Record & SQL Parity (`migrations/`)](#5-neon-postgres-system-of-record--sql-parity-migrations)
  - [Zero-Build Cloudflare Pages Perimeter & 7-Part Dashboard](#6-zero-build-cloudflare-pages-perimeter--7-part-dashboard)
  - [Credential Hygiene, Secret Scrubbing & `rerunner` Failure Loop](#7-credential-hygiene-secret-scrubbing--rerunner-failure-loop)
- [Configuration (`models.yaml`) & CLI Reference](#configuration-modelsyaml--cli-reference)
- [Methodological Honesty & Scope Boundaries](#methodological-honesty--scope-boundaries)
- [Repository Layout](#repository-layout)
- [Local Quickstart & Verification Suite](#local-quickstart--verification-suite)
- [$0 Free-Tier Resource Budget & Deployment Setup](#0-free-tier-resource-budget--deployment-setup)
- [Contributing, Security & License](#contributing-security--license)

---

## The Problem: Why Naive LLM Uptime Monitors Lie

Official provider status pages stay green while production AI features silently break. Traditional uptime tools (`GET /models` pings, `curl` health checks, or basic HTTP 200 status checks) miss **six real-world operational failures** specific to hosted generative AI APIs:

| # | Real-World Failure | Why Traditional Monitors Miss It | Production Impact |
| :--- | :--- | :--- | :--- |
| **1** | **Silent `HTTP 200` Structured-Output Corruption** | Streaming SSE endpoints return `HTTP 200 text/event-stream`, then emit `` ```json `` markdown fences, explanatory chatter, truncated JSON, or spend all tokens inside `delta.reasoning` leaving empty content `""`. | Downstream Pydantic/JSON parsers crash in production while status dashboards report 100% uptime. |
| **2** | **Silent Model Deprecations (`HTTP 404`)** | Free and developer endpoints frequently rotate or retire model IDs (e.g., Groq retiring `llama-3.1-8b-instant` & `llama-3.3-70b-versatile` on Aug 16, 2026). | Either requests fail unexpectedly in prod, or uptime metrics treat stale config as an outage instead of a retired model. |
| **3** | **Header-Time vs. First-Token Conflation** | Total request time mixes HTTP response header arrival (`edge_ttfb_ms`) with streaming first visible token (`ttft_ms`) — and empty keepalive chunks (`data: {"delta":{"content":""}}`) trick naive first-token timers. | Teams cannot tell whether a delay occurred before headers arrived or while waiting for the first non-empty content delta. |
| **4** | **Rate-Limit (`HTTP 429`) Retry Storms & Metric Pollution** | Default SDK clients retry `429` responses blindly, burning strict free-tier daily quotas (`OpenRouter` 50 RPD, `Groq` 100 RPD) and dragging latency averages into multi-second spikes. | Monitors exhaust developer API keys and trigger false "latency outage" pages during simple quota throttling. |
| **5** | **Heavy-Tail Latency Spikes & Zero-MAD Explosions** | LLM response distributions are heavily right-skewed. Parametric `mean ± 3σ` alerts fail on skew, while naive rolling MAD (`MAD == 0` on tightly clustered fast responses) fires false alerts on tiny 10ms jitter, and non-causal windows let spikes poison baselines. | Engineers mute noisy alerts during Day 1–2 cold starts or benign micro-jitter. |
| **6** | **Hosting Quota Exhaustion & Credential Leaks in Repos** | Committing hourly snapshots to `main` burns Cloudflare Pages' 500 free monthly builds in ~3 weeks, and raw debug dumps committed directly to git leak `Authorization: Bearer`, `?key=`, or provider tokens. | Free-tier CI/CD stops deploying mid-month or exposes production API keys in public history. |

---

## How AI API Monitor Solves Every Gap

1. **Strict Streaming JSON Contract Under HTTP 200:** Every hourly probe sends a bounded `< 120`-token streaming `POST` (`temperature: 0.0`, `max_tokens: 48`) requiring an exact single-line JSON payload matching `ProbePayload` (`{"ok": true, "provider": "<name>", "ping": 1}` with `extra="forbid"`). Any markdown fence, prose, empty output, or mid-stream SSE error becomes `SCHEMA_INVALID` (`collector/validator.py`).
2. **Protocol-Aware Two-Stage Latency Timing (`collector/sse.py`):** Captures `edge_ttfb_ms` on HTTP response headers arrival, then parses OpenAI (`openai_sse`) and Gemini (`gemini_sse`) streams line by line — ignoring `:keepalive` comments, empty deltas, role-only headers, Gemini `thought: true` parts, and hidden `reasoning` text until the **first non-empty visible content character** stamps `ttft_ms`. *(Note: on Gemini and Groq, response headers typically arrive together with the first token, so `edge_ttfb_ms` reflects time-to-headers rather than pure network RTT.)*
3. **Config-Driven Catalog + Isolated `MODEL_RETIRED_404` Accounting:** Models live declaratively in [`models.yaml`](models.yaml) with per-provider `extra_body` overrides (e.g., disabling default thinking modes). `HTTP 404` classifies as `MODEL_RETIRED_404` and is cleanly **excluded from the 24-hour probe success denominator** so retired endpoints are flagged transparently without skewing uptime.
4. **Zero-Retry `HTTP 429` Quota Protection (`collector/probe.py`):** `max_429_retries: 0` guarantees rate limits abort immediately cleanly with `retry_after_sec` parsed, while `max_network_retries: 1` permits at most one retry **strictly before HTTP response headers arrive** (`if headers_arrived: never retry`).
5. **Causal Rolling Median / MAD Detector (`detector/latency.py`):** Scores valid `OK` latencies strictly against prior `[t - 168h, t)` history per `(provider, model_id)` (`baseline_n >= 24`), floors dispersion at `effective_mad = max(raw_mad, 25.0 ms)`, ignores `429`/`404`/failures, and fires only when **both** `z_mod > 3.5` and `abs_delta > max(150 ms, 0.5 * median)`.
6. **Build-Quota Isolation (`main` vs. `data`) & Private Scrubbed Cassette Loop (`rerunner`):** Hourly runs push `latest.json` exclusively to an orphan `data` branch (`0` Cloudflare Pages builds consumed on `main`), serve static UI directly with `_routes.json` (`0` Function invocations for HTML/CSS/JS), scrub failure bodies via `collector/sanitizer.py` into private 30-day GHA artifacts, and lock confirmed real failures into SHA-256 hash-chained `rerunner==0.3.15` cassettes under [`tests/cassettes/`](tests/cassettes).

---

## Comparison With Alternatives

| Capability | **AI API Monitor** | Generic Uptime (`Upptime` / `Pingdom`) | Heavy LLM APM (`Langfuse` / `Helicone`) |
| :--- | :---: | :---: | :---: |
| **Streaming SSE Non-Empty TTFT vs. Time to Headers** | **Yes** (`edge_ttfb_ms` + `ttft_ms`) | HTTP latency only | Depends on SDK proxy |
| **Rejects `HTTP 200` Reasoning Cutoffs / Fences** | **Yes** (`ProbePayload` strict JSON) | `HTTP 200` = pass | Requires eval pipelines |
| **Distinguishes `429` Throttling & `404` Retirements** | **Yes** (7-state enum, `404` excluded) | Treats both as down | Logged as generic errors |
| **Zero-Retry `429` Free-Tier Quota Guard** | **Yes** (`max_429_retries: 0`) | Retries burn quotas | User client-controlled |
| **Causal Non-Parametric Median/MAD Anomaly Bands** | **Yes** (MAD floor `>= 25 ms`) | Fixed ms thresholds | Basic moving averages |
| **Real Failure -> Signed Offline Regression Cassettes** | **Yes** (`rerunner` SHA-256 + `gitleaks`) | None | Manual dataset export |
| **Zero-DB Browser Exposure & CSP Hardened Edge** | **Yes** (Cloudflare Pages + `/api/latest.json`) | Static only | Full hosted SaaS / self-host DB |
| **Total Operating Cost** | **$0 / month (no card required)** | $0 / paid plans | Self-hosted infra / SaaS tiers |

---

## System Architecture & Dataflow

```text
  +-------------------------------------------------------------------------------+
  |                   GITHUB ACTIONS CRON (:11 UTC HOURLY)                        |
  |   .github/workflows/probe.yml (concurrency: probe-collector)                  |
  |   • Concurrent HTTP/2 streaming POST probes (< 120 tokens, temp 0.0)          |
  |   • Header auth (x-goog-api-key for Gemini; Bearer for Groq & OpenRouter)     |
  |   • 0 retries on 429; 1 retry pre-header only; scrub & upload 30d artifacts   |
  +----------------------+-----------------------------------+--------------------+
                         |                                   |
          [Idempotent Upsert]                      [Atomic Snapshot Commit]
                         v                                   v
  +-------------------------------------+   +-------------------------------------+
  |        NEON POSTGRES (Free)         |   |        GITHUB `data` BRANCH         |
  |  • probe_runs (SHA-256 PK, 7-state) |   |  • Stores latest.json only          |
  |  • dlq_events (failure quarantine)  |   |  • Never pushes to `main`           |
  |  • Covering idx (OK latency only)   |   |  • Preserves 500 Cloudflare builds  |
  |  • SQL parity views (1:1 w/ UI)     |   +------------------+------------------+
  +-------------------------------------+                      |
                                                     [Bounded 4s / 1MB Fetch]
                                                               v
  +-------------------------------------------------------------------------------+
  |               CLOUDFLARE PAGES (https://ai-api-monitor.pages.dev)             |
  |   • Static Assets (`dashboard/`): HTML, CSS, JS, vendored Chart.js (`_headers`) |
  |   • Asset Isolation (`_routes.json`): Functions invoked ONLY on /api/latest.json|
  |   • Edge Proxy (`functions/api/latest.json.js`): validates schema, strips CORS|
  +-------------------------------------------------------------------------------+

  +-------------------------------------------------------------------------------+
  |                OFFLINE FAILURE REGRESSION LOOP (rerunner v0.3.15)             |
  |                                                                               |
  |   Live Failure  ──▶  Private 30d GHA Artifact  ──▶  Audit & Mock Record       |
  |                                                              │                |
  |   CI Gate (`pytest` + `rerunner doctor` + `gitleaks`) ◀──────┘                |
  |   Replays exact Run #2 Groq 404 & OpenRouter reasoning cutoff offline in 0ms  |
  +-------------------------------------------------------------------------------+
```

See also: [`docs/architecture.md`](docs/architecture.md) · [`docs/methodology.md`](docs/methodology.md)

---

## Live Monitored Providers & Real Day-1 Incidents Caught

### Active Catalog ([`models.yaml`](models.yaml))

| Provider | Model ID | Protocol | Reasoning Setting | Published List Price (`USD / 1M`) |
| :--- | :--- | :--- | :--- | :--- |
| **Google Gemini** | `gemini-3.5-flash-lite` | `gemini_sse` | Standard output | `$0.10` in / `$0.40` out |
| **Groq** | `qwen/qwen3.8-27b` | `openai_sse` | `reasoning_effort: "none"` | `$0.80` in / `$4.00` out |
| **OpenRouter** | `nvidia/nemotron-3.5-lightning:free` | `openai_sse` | `reasoning: {enabled: false, exclude: true}` | `$0.00` in / `$0.00` out |

### Real Production Findings Observed Immediately in Runs #1–#4

Instead of synthetic mock bugs, the monitor caught **two genuine free-tier provider issues** within its first live runs (`2026-12-20`), which were diagnosed from downloaded failure artifacts (`failure-artifacts-50638359084`), resolved in configuration/collector code, and locked into [`tests/cassettes/`](tests/cassettes):

1. **Groq Model Retirements (`HTTP 404` -> [`tests/cassettes/groq_404_model_retired.json`](tests/cassettes/groq_404_model_retired.json)):**
   - Both `llama-3.1-8b-instant` (Run #1) and `llama-3.3-70b-versatile` (Run #2) returned `HTTP 404` (`"code": "model_not_found"`, decommissioned Aug 16, 2026 for free/developer tiers).
   - **System Response:** Classified both cleanly as `MODEL_RETIRED_404`, excluded them from the 24-hour probe success denominator (`ok_24h_count / total_24h_eligible = 2 / 2` once rotated), captured the exact Run #2 payload as `groq_404_model_retired.json`, and rotated Groq in [`models.yaml`](models.yaml) to active production model `qwen/qwen3.8-27b` (`85.57 ms` edge TTFB / `89.39 ms` model TTFT on Run #4).
2. **OpenRouter `HTTP 200` Reasoning-Token Cutoff (`SCHEMA_INVALID` -> [`tests/cassettes/openrouter_200_reasoning_cutoff.json`](tests/cassettes/openrouter_200_reasoning_cutoff.json)):**
   - Runs #1 & #2 against `nvidia/nemotron-3.5-lightning:free` returned `HTTP 200 text/event-stream` on an Aakash `$0.00`-limit key, yet emitted `delta.content == ""` because default chain-of-thought reasoning (`"delta": {"content": "", "reasoning": "Here's a thinking process..."}`) exhausted the entire `max_tokens: 48` budget before outputting JSON.
   - **System Response:** `SSEStreamAccumulator` refused to count reasoning chunks as `ttft_ms` (preserving `ttft_ms: null`), classified the probe as `SCHEMA_INVALID` (`"Empty response text"`), captured the live SSE chunks into `openrouter_200_reasoning_cutoff.json`, and `build_request_spec` gained per-provider `extra_body` merging to send `{"reasoning": {"enabled": false, "exclude": true}}` — immediately passing Run #3 and Run #4 (`357.99 ms` edge TTFB / `358.32 ms` model TTFT).

**Observed Snapshot (`data` branch `47b3d1b` / `2026-12-20T15:04:50Z`):**
- **Counters:** `probes_logged: 12` · `days_running: 1` · `problem_calls: 4` · `cassettes_ci_passing: 5`
- **Live Edge vs. First-Token Timings (Run #4 `50641323512`):** Gemini `1216.53 ms` / `1216.78 ms` · Groq `85.57 ms` / `89.39 ms` · OpenRouter `357.99 ms` / `358.32 ms`

---

## Core Subsystems in Depth

### 1. Strict 7-State Outcome Classification

Defined in [`collector/models.py`](collector/models.py) and mirrored identically by Postgres `CHECK` constraints in [`migrations/001_init.sql`](migrations/001_init.sql):

| Outcome | Trigger Condition | Dashboard Badge | Counted in 24h OK %? | Retry Policy |
| :--- | :--- | :--- | :---: | :--- |
| `OK` | HTTP `200`, valid single-line `ProbePayload` JSON | Green (`OK`) | Yes (numerator & denominator) | None |
| `RATE_LIMITED_429` | HTTP `429` or mid-stream `429` SSE JSON error | Amber (`Rate-limited`) | Yes (denominator only) | **0 retries** |
| `MODEL_RETIRED_404` | HTTP `404` model/endpoint not found | Grey (`Model retired`) | **Excluded** | None |
| `TIMEOUT` | `httpx.TimeoutException` pre- or post-header | Red (`Failing`) | Yes (denominator only) | 1x pre-header only |
| `PROVIDER_5XX` | HTTP `500`–`599` or mid-stream `5xx` SSE error | Red (`Failing`) | Yes (denominator only) | None |
| `NETWORK_ERR` | `httpx.TransportError` or other non-`2xx` HTTP status | Red (`Failing`) | Yes (denominator only) | 1x pre-header only |
| `SCHEMA_INVALID` | HTTP `200` returning empty string, markdown fences, or invalid JSON | Red (`Failing`) | Yes (denominator only) | None |

### 2. Time to Headers vs. Non-Empty Token TTFT (`collector/sse.py`)

Using a monotonic clock injected into `SSEStreamAccumulator`:
1. **`edge_ttfb_ms`**: Elapsed ms from `POST` start (`t_start`) until HTTP response headers arrive (`t_headers`). On providers that flush headers only when generation starts (such as Gemini and Groq), this includes upstream model prefill rather than pure network RTT.
2. **Protocol Adapters**:
   - `openai_sse`: Reads `choices[0].delta.content` and tracks runtime `payload["model"]` (`resolved_model_id`). Ignores `delta.role`, empty `""` deltas, and `delta.reasoning`.
   - `gemini_sse`: Reads `candidates[0].content.parts[*].text` while skipping parts flagged with `"thought": true`, and captures `payload["modelVersion"]`.
   - **Mid-Stream Errors:** If any SSE `data:` frame carries an `"error"` object (`{"error": {"code": 429, "message": ...}}`), `parse_sse_line` extracts `error_code` and `error_message` so `probe_provider` reclassifies mid-stream throttling accurately instead of mislabeling it as generic JSON corruption.
3. **`ttft_ms`**: Stamped **exclusively on the first non-empty visible content character**, remaining `null` if zero visible answer tokens arrive (`404`, `429`, timeout, or reasoning exhaustion).
4. **Raw Artifact Buffer**: Retains up to 4,096 chars of raw SSE frames (`acc.raw_excerpt`) when `acc.text` is empty so debugging artifacts never say only `"Empty response text"` without showing why.

### 3. Zero-Retry Quota Protection & Transport Bounds (`collector/probe.py`)

- **Strict Budget:** `max_tokens: 48`, `temperature: 0.0`, `request_timeout_sec: 20.0`, keeping total request + completion footprint well under `120` tokens per probe.
- **No `429` Retries:** `ProbeSettings` enforces `max_429_retries == 0` (`le=0` constraint in Pydantic), capturing upstream `Retry-After` seconds (`parse_retry_after`) cleanly.
- **Pre-Header-Only Transport Retries:** On `httpx.HTTPError`, `probe_provider` checks `if headers_arrived: ...` — once HTTP headers are received (meaning upstream billing or rate-limit counters may have incremented), retries are forbidden.
- **Hour-Keyed Idempotency:** Runs round `scheduled_for` to the UTC hour (`minute=0, second=0, microsecond=0`) so reruns within the same hour map deterministically to the same `probe_run_id`.

### 4. Causal Rolling Median / MAD Latency Detector (`detector/latency.py`)

Every `OK` probe is scored chronologically against prior valid `OK` observations for the **same `(provider, model_id)` pair** in `[t - 168h, t)`:

1. **Cold-Start Guard (`min_samples = 24`):** Returns `baseline_n < 24` with `is_anomaly = False` during Days 1–2 so small early sample fluctuations never fire alerts.
2. **MAD Dispersion Floor (`mad_floor_ms = 25.0`):**
   - `raw_mad = median(|x_i - median(prior)|)`
   - `effective_mad = max(raw_mad, 25.0)` — prevents zero-MAD division blowups on tight low-latency clusters.
3. **Dual Statistical + Practical Significance Gate:**
   - `z_mod = (observed_ms - median_ms) / (1.4826 * effective_mad_ms) > 3.5`
   - **AND** `observed_ms - median_ms > max(150.0, 0.5 * median_ms)`
4. **Statistical Purity:** Non-`OK` outcomes (`429`, `404`, timeouts, `5xx`, invalid JSON) never enter the baseline window, and the detector emits precomputed `AnomalyPoint` bands + template-driven `LATENCY_SPIKE` cards in Python so browser JavaScript never diverges.

### 5. Neon Postgres System of Record & SQL Parity (`migrations/`)

- **Idempotency (`probe_run_id`):** Deterministic `SHA-256(scheduled_for_utc | provider | model_id)[:32]` primary key with `ON CONFLICT DO NOTHING` guarantees safe retries or manual `workflow_dispatch` runs without duplicate rows.
- **Dead-Letter Quarantine (`dlq_events`):** Records non-`OK` failure metadata (`dlq_id`, `probe_run_id` foreign key, `error_summary`, and `artifact_hint = gha-artifact:<stamp>_<provider>`) cleanly decoupled from valid latency scans.
- **Cold-Start Resilience (`connect_neon_with_retry`):** Neon free-tier compute suspends after 5 idle minutes; `storage.py` enforces `connect_timeout=15` and retries initial `psycopg.OperationalError` connection once with backoff before failing.
- **Indexes & Parity Views ([`migrations/002_views_and_indexes.sql`](migrations/002_views_and_indexes.sql)):**
  - `idx_probe_runs_ok_latency`: Covering index (`INCLUDE (edge_ttfb_ms, ttft_ms) WHERE outcome = 'OK'`) enabling index-only scans for 7-day rolling baselines.
  - `idx_probe_runs_problems`: Partial index (`WHERE outcome <> 'OK'`) for incident queries.
  - `v_headline_counters` & `v_provider_24h_summary`: Exact SQL views matching dashboard KPIs and resume metrics 1:1.

### 6. Zero-Build Cloudflare Pages Perimeter & 7-Part Dashboard

Plain vanilla HTML, CSS, JS, and vendored Chart.js (`dashboard/vendor/chart.umd.min.js`) engineered for speed, accessibility, and zero database coupling:

1. **Header & Freshness Pill (`dashboard/app.js`):** Computes snapshot age live every 30s (`green < 2h`, `amber 2h–24h` warning of GitHub scheduler delay, `red > 24h` paused collector notice), polls `/api/latest.json` every 5 minutes, and falls back to `latest.sample.json` with a visible banner if offline.
2. **Provider Status Cards:** Displays latest state badge + explicit status word (color-blind safe), `Headers` vs `First token`, `24h probe success` (excluding `404`), and a left-to-right 24-square history strip (`[:24]` slice aligned 1:1 with `runs_24h`).
3. **Headline Counters:** Four tooltips-explained KPIs (`Probes logged`, `Days running`, `Problem calls`, `Cassettes`).
4. **Last 10 Probes Table:** Expandable rows revealing `http_status`, `retry_after_sec`, and `resolved_model_id`; stacks cleanly into touch-friendly cards (>= 44px targets) on mobile screens.
5. **What It Caught Cards:** Template-driven incident cards (zero LLM-written summaries!) displaying real error events & `cassette_test_path` links (or numeric series verification links on latency spikes).
6. **What I Found ([`FINDINGS.md`](FINDINGS.md)):** Intentionally held empty until Day 14 metrics freeze — populated by hand with exact SQL links, never autogenerated prose.
7. **For Engineers (Collapsed by Default):** Houses `24h / 7d / All` time toggles, raw snapshot/SQL/actions links, and three Chart.js plots gated until **every provider reaches `>= 12` probes**:
   - First-Token Latency by Provider (ms)
   - Rolling Median & Floored MAD Bands (single-provider tab selector, baseline warms up at `>= 24` valid `OK` probes per model)
   - Daily Outcome Mix (stacked `OK` vs `429` throttling vs failures)

**Perimeter Hardening:**
- [`dashboard/_headers`](dashboard/_headers): Enforces `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'none'; frame-ancestors 'none'`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `X-Permitted-Cross-Domain-Policies: none`, `Strict-Transport-Security`, and restricted `Permissions-Policy`.
- [`dashboard/404.html`](dashboard/404.html): Prevents Cloudflare Pages SPA fallback from serving HTTP `200` on missing paths (`/.git/HEAD`, `/.env`, etc.).
- [`dashboard/_routes.json`](dashboard/_routes.json): Scopes Functions execution strictly to `["/api/latest.json"]`.
- [`functions/api/latest.json.js`](functions/api/latest.json.js): Proxies GitHub `data/latest.json` over a 4-second `AbortController` timeout, enforces a `1 MB` payload cap (`MAX_BYTES = 1048576`), validates schema structure before parsing/returning, sets `Cache-Control: public, max-age=60, stale-while-revalidate=300`, fails closed on upstream HTML/errors with `502 no-store`, emits `X-Frame-Options: DENY` / `HSTS` / `CSP: default-src 'none'`, and sets zero CORS headers.

### 7. Credential Hygiene, Secret Scrubbing & `rerunner` Failure Loop

- **Zero Query-Param Secrets:** Gemini requests pass API keys exclusively via the `x-goog-api-key` header (verified in `tests/test_probe.py`).
- **Dual-Layer Redaction (`collector/sanitizer.py`):** Strips `Authorization`, `x-api-key`, `x-goog-api-key`, `cookie`, and `set-cookie` headers plus literal secrets and `AIza...`, `gsk_...`, `sk-or-v1-...`, and `Bearer ...` regexes before writing private failure JSONs.
- **No Raw Failure Commits:** [`probe.yml`](.github/workflows/probe.yml) uploads failure artifacts strictly as private 30-day GitHub Actions run artifacts (`failure_artifacts/` is `.gitignore`d).
- **CI Guardrails ([`.gitleaks.toml`](.gitleaks.toml), [`.gitattributes`](.gitattributes)):** `gitleaks-action@v2` scans git history on every push, `.gitattributes` preserves `-text` byte integrity on SHA-256 hash-chained cassettes across Windows and Ubuntu, and `rerunner doctor` verifies hash chains + PII cleanliness across all 5 cassettes on every CI run.

---

## Configuration (`models.yaml`) & CLI Reference

### Provider Configuration (`models.yaml`)

```yaml
probe:
  max_tokens: 48
  temperature: 0.0
  request_timeout_sec: 20.0
  max_429_retries: 0
  max_network_retries: 1
  system_prompt: "Return ONLY a valid single-line JSON object matching the schema. No markdown fences, no commentary."
  user_prompt: 'Respond with exactly {"ok": true, "provider": "<name>", "ping": 1}'

providers:
  groq:
    display_name: "Groq"
    protocol: "openai_sse"
    model_id: "qwen/qwen3.8-27b"
    endpoint_template: "https://api.groq.com/openai/v1/chat/completions"
    env_key: "GROQ_API_KEY"
    list_price_input_per_1m: 0.80
    list_price_output_per_1m: 4.00
    extra_body:
      reasoning_effort: "none"
```

### Collector CLI (`collector/cli.py`)

```bash
# Execute live hourly probes, write to Neon Postgres, emit public snapshot & private failure artifacts
uv run python -m collector.cli \
  --config models.yaml \
  --out-snapshot data/latest.json \
  --artifacts-dir failure_artifacts \
  --cassettes-dir tests/cassettes

# Run offline synthetic dry-run (0 network calls, 0 API keys, skips DB)
uv run python -m collector.cli --dry-run --out-snapshot /tmp/latest.json

# Run live probes without writing to Postgres (requires provider API keys)
uv run python -m collector.cli --skip-db --out-snapshot /tmp/latest.json
```

---

## Methodological Honesty & Scope Boundaries

AI API Monitor explicitly surfaces every limitation in both the dashboard (**Method & known limits**) and reports:

1. **Vantage Point:** Latency reflects GitHub Actions runner regions (defaulting to GitHub's hosted US runners), **not** global residential ISP performance.
2. **Sample Cadence & Detection Power:** While `probe.yml` requests hourly `schedule:` runs (`11 * * * *`), GitHub Actions free-tier cron throttling actually delivers ~3–4 runs/day (5–10h gaps, as recorded in [`FINDINGS.md`](FINDINGS.md)). Even at full hourly cadence (~72 rows/day), probes detect **outages, `404` model retirements, quota throttling windows, latency regime spikes, and gross JSON breaks** — not subtle reasoning quality drift.
3. **Synthetic Anomaly Calibration:** Median/MAD thresholds (`baseline_n >= 24`, `MAD >= 25 ms`, `z_mod > 3.5`) were calibrated and tested on synthetic fault-injection series (`tests/test_detector.py`).
4. **Throttling != Downtime:** `HTTP 429` (`Rate-limited`) records shared free-tier throttling behavior, not upstream service unavailability.
5. **Pricing Disclosure:** `list_price_input_per_1m` / `list_price_output_per_1m` values document published standard API list rates ("at list price"); actual probe traffic executes within `$0` free-tier allowances.
6. **Cassette Replay Claims:** Offline cassettes deterministically replay **captured HTTP failure bodies and SSE streams** to harden parsers and classifiers — never timing spikes or network outages.

---

## Repository Layout

```text
ai-api-monitor/
├── collector/                         # Async HTTP/2 probe collector & Neon Postgres persistence
│   ├── __init__.py
│   ├── cli.py                         # CLI runner (--dry-run, --skip-db, --out-snapshot)
│   ├── config.py                      # Pydantic v2 models.yaml validator + extra_body schema
│   ├── models.py                      # 7-state Outcome enum, UI card mappings, PublicSnapshot
│   ├── probe.py                       # 0-retry 429 guard, pre-header retry, TTFB/TTFT clock
│   ├── sanitizer.py                   # Header, cookie, secret & regex artifact scrubber
│   ├── sse.py                         # OpenAI & Gemini SSE accumulators + mid-stream error handling
│   ├── storage.py                     # Neon reconnect retry, DLQ upsert & deterministic builder
│   └── validator.py                   # Strict single-line ProbePayload validator
├── detector/                          # Statistical latency monitoring
│   ├── __init__.py
│   └── latency.py                     # Causal 168h rolling Median/MAD anomaly detector
├── migrations/                        # Idempotent Postgres DDL & views
│   ├── 001_init.sql                   # probe_runs + dlq_events tables
│   └── 002_views_and_indexes.sql      # Covering/partial indexes + SQL parity views
├── functions/api/                     # Cloudflare Pages Edge Function
│   └── latest.json.js                 # Bounded 4s / 1 MB proxy validating snapshot JSON
├── dashboard/                         # Zero-build static dashboard (system light/dark theme)
│   ├── .well-known/security.txt       # RFC 9116 security contact metadata (with Expires)
│   ├── 404.html                       # Explicit 404 boundary (disables 200 SPA fallback)
│   ├── _headers                       # Strict CSP, X-Frame-Options, HSTS, Referrer-Policy
│   ├── _routes.json                   # Restricts Functions strictly to /api/latest.json
│   ├── app.js                         # XSS-safe DOM rendering, 5m polling, Chart.js controller
│   ├── data/latest.sample.json        # Synthetic 150-probe demo snapshot (?demo=1)
│   ├── favicon.svg
│   ├── index.html                     # Semantic 7-part layout with ARIA landmarks
│   ├── robots.txt
│   ├── style.css                      # Responsive tokens, 44px mobile targets, reduced-motion
│   └── vendor/chart.umd.min.js        # Self-hosted Chart.js (0 external CDN calls)
├── tests/                             # 31 Python tests (94.24% cov) + 6 Node edge tests
│   ├── cassettes/                     # 5 signed SHA-256 rerunner==0.3.15 failure cassettes
│   │   ├── gemini_200_malformed_json.json     # Synthetic fixture
│   │   ├── gemini_404_model_retired.json      # Synthetic fixture
│   │   ├── groq_404_model_retired.json        # Real Run #2 failure capture
│   │   ├── openrouter_200_reasoning_cutoff.json # Real Run #2 failure capture
│   │   └── openrouter_429_rate_limit.json     # Synthetic fixture
│   ├── test_cassettes_replay.py
│   ├── test_detector.py
│   ├── test_edge_function.mjs
│   ├── test_probe.py
│   ├── test_probe_edge_cases.py
│   ├── test_snapshot.py
│   ├── test_sse.py
│   └── test_storage.py
├── docs/                              # Architecture & statistical methodology references
│   ├── architecture.md
│   └── methodology.md
├── .github/                           # CI, hourly cron, Dependabot, CODEOWNERS & issue forms
├── .gitattributes                     # LF enforcement + byte-exact cassette preservation
├── .gitleaks.toml                     # Secret scanning allowlist scoped to replay hashes
├── models.yaml                        # Declarative provider catalog & probe parameters
├── wrangler.jsonc                     # Cloudflare Pages build output & compatibility date
├── FINDINGS.md                        # Manual 14-day SQL-backed findings ledger
├── CHANGELOG.md
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
├── SECURITY.md
└── LICENSE                            # Apache License 2.0
```

---

## Local Quickstart & Verification Suite

Prerequisites: **Python 3.11+** with [`uv`](https://github.com/astral-sh/uv), plus **Node.js 22+**.

```bash
# 1. Clone and sync locked runtime & dev environment
git clone https://github.com/aakash1552005/ai-api-monitor.git
cd ai-api-monitor
uv sync --all-groups

# 2. Static quality, formatting & strict typing (ruff + mypy)
uv run ruff check collector detector tests
uv run ruff format --check collector detector tests
uv run mypy collector detector

# 3. Verify cryptographic SHA-256 chains & zero secret leaks in cassettes
uv run rerunner doctor tests/cassettes/*.json

# 4. Run all 31 unit & offline failure replay tests (coverage gate >= 85%)
uv run pytest -v --cov=collector --cov=detector --cov-fail-under=85

# 5. Test deterministic offline snapshot generation & Cloudflare Edge security perimeter
uv run python -m collector.cli --dry-run --out-snapshot /tmp/latest.json
node --test tests/test_edge_function.mjs

# 6. Audit dependency lockfile
uv run pip-audit
```

### Interactive Local UI Preview (`?demo=1`)

Inspect all 7 sections and unlocked Chart.js plots locally using the included 150-probe synthetic demo fixture:

```bash
uv run python -m http.server 8765 -d dashboard
# Visit http://127.0.0.1:8765/?demo=1
```

---

## $0 Free-Tier Resource Budget & Deployment Setup

| Component | Provider / Plan | Free Limits | Safeguards Built Into Design |
| :--- | :--- | :--- | :--- |
| **Hourly Runner & CI** | GitHub Actions (Public Repo) | Free CI minutes + secrets | `--no-dev` sync (~20s/run), concurrency lock, `timeout-minutes: 5` |
| **Postgres Storage** | Neon Free Plan | `100 CU-hrs/mo`, auto-suspends after `5 min` idle | Only collector connects (`connect_timeout=15` + 1 retry); dashboard never touches DB |
| **Frontend + Edge Proxy** | Cloudflare Pages Free | `500 builds/mo`, `100,000 req/day` Functions | Snapshots push to `data` branch (`0` builds); `_routes.json` isolates `/api/latest.json` |
| **Model Inference Quotas** | Gemini / Groq / OpenRouter Free | Strict RPM/RPD caps (e.g., `50 RPD` OR, `100 RPD` Groq) | `24 probes/day/provider`, `max_429_retries: 0`, `< 120` tokens per probe |

### Deploying Your Own Instance

1. **Provision Neon Postgres:** Execute [`migrations/001_init.sql`](migrations/001_init.sql) and [`migrations/002_views_and_indexes.sql`](migrations/002_views_and_indexes.sql) inside the Neon SQL Editor.
2. **Add GitHub Actions Secrets:** Under **Settings -> Secrets and variables -> Actions**, set `DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY`. *(Tip: On OpenRouter, you can bind a dedicated API key with a `$0` custom credit limit when monitoring strictly `:free` models.)*
3. **Connect Cloudflare Pages:** Create a Pages project connected to your fork with **Production branch** = `main`, **Build command** = *(empty)*, **Build output directory** = `dashboard`, and **Preview deployments** = `none` so pushes to `data` never consume builds. *(Set optional `GITHUB_REPO=owner/repo` if deploying from a fork.)*
4. **Verify Live:** Trigger **Actions -> Hourly API Probe -> Run workflow**, confirm `data/latest.json` updates, and open `https://<project>.pages.dev/` + `https://<project>.pages.dev/api/latest.json`.

---

## Contributing, Security & License

- **Contributions & Bug Reports:** Read [CONTRIBUTING.md](CONTRIBUTING.md) and open structured templates under `.github/ISSUE_TEMPLATE/` (including [Provider Drift / Model Retirement](.github/ISSUE_TEMPLATE/provider_drift.yml)).
- **Code of Conduct:** Guided by [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
- **Security Disclosures:** Report any potential credential leakage or edge vulnerability confidentially via [SECURITY.md](SECURITY.md).
- **Release History:** Tracked in [CHANGELOG.md](CHANGELOG.md).
- **License:** Licensed under the [Apache License 2.0](LICENSE).
