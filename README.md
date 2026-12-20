<div align="center">

# AI API Monitor

**Production-grade reliability, edge-vs-inference latency, and structured-output drift telemetry for free-tier LLM APIs — running unattended on a $0 serverless stack.**

[![CI](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/ci.yml/badge.svg)](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/ci.yml)
[![Hourly API Probe](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/probe.yml/badge.svg)](https://github.com/aakash1552005/ai-api-monitor/actions/workflows/probe.yml)
[![Live Dashboard](https://img.shields.io/badge/dashboard-Cloudflare%20Pages-F38020?logo=cloudflare&logoColor=white)](https://ai-api-monitor.pages.dev/)
[![Python Version](https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13-blue.svg)](pyproject.toml)
[![Code style: ruff](https://img.shields.io/badge/code%20style-ruff-000000.svg)](https://github.com/astral-sh/ruff)
[![Type Checked: mypy](https://img.shields.io/badge/type%20checked-mypy%20strict-blue.svg)](https://mypy-lang.org/)
[![Replay Engine: rerunner](https://img.shields.io/badge/replays-rerunner%20v0.3.15-6366f1.svg)](https://github.com/aakash1552005/rerunner)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)

[**Live Dashboard**](https://ai-api-monitor.pages.dev/) · [**JSON Telemetry API**](https://ai-api-monitor.pages.dev/api/latest.json) · [**Architecture**](docs/architecture.md) · [**Methodology**](docs/methodology.md) · [**Findings Log**](FINDINGS.md)

*Hourly HTTP/2 streaming probes across Google Gemini, Groq, and OpenRouter — turning real production API failures into deterministic SHA-256 offline regression cassettes.*

</div>

```text
  $ uv run pytest -v tests/test_cassettes_replay.py
  ================================================================================
  tests/test_cassettes_replay.py::test_replay_openrouter_429_rate_limit_cassette      PASSED
  tests/test_cassettes_replay.py::test_replay_gemini_200_malformed_json_cassette      PASSED
  tests/test_cassettes_replay.py::test_replay_gemini_404_model_retired_cassette       PASSED
  tests/test_cassettes_replay.py::test_replay_groq_404_model_retired_cassette         PASSED
  tests/test_cassettes_replay.py::test_replay_openrouter_200_reasoning_cutoff_cassette PASSED
  ============================== 5 passed in 0.7s ==============================
```

---

## Live Monitored Providers (`models.yaml`)

| Provider | Active Model | Protocol | List Price (In / Out per 1M) | Key Reliability Finding Verified |
| :--- | :--- | :--- | :--- | :--- |
| **Google Gemini** | `gemini-3.5-flash-lite` | `gemini_sse` (`x-goog-api-key` header) | `$0.10` / `$0.40` | Direct Edge TTFB -> TTFT parity (`~696 ms`) on Run #3 |
| **Groq** | `qwen/qwen3.8-27b` (`reasoning_effort: none`) | `openai_sse` | `$0.80` / `$4.00` | Caught `llama-3.1-8b-instant` & `llama-3.3-70b-versatile` `HTTP 404` retirement; live Qwen `188.8 ms` TTFB / `192.1 ms` TTFT |
| **OpenRouter** | `nvidia/nemotron-3.5-lightning:free` (`reasoning.enabled: false`) | `openai_sse` | `$0.00` / `$0.00` | Caught `HTTP 200` empty-content cutoff inside `delta.reasoning`; disabling reasoning restored `192.3 ms` TTFB / `440.5 ms` TTFT |

---

## Why This Exists

Production LLM integrations rarely fail cleanly with obvious `HTTP 500` errors. More often, teams hit silent reliability regressions:

1. **Silent Endpoint Retirements (`HTTP 404`):** Free and developer model IDs rotate or sunset with little runtime warning (`MODEL_RETIRED_404`).
2. **`HTTP 200` Structured-Output Breaks (`SCHEMA_INVALID`):** Streaming endpoints return HTTP `200 text/event-stream`, then emit markdown-wrapped JSON, malformed deltas, or burn the entire completion token budget in `delta.reasoning` before a single content character arrives.
3. **Hidden Edge vs. Inference Latency Splits:** Mixing gateway proxy overhead (`edge_ttfb_ms`) with upstream model token latency (`ttft_ms`) masks whether slowdowns stem from networking/routing queues or model queueing.
4. **Retry Amplification on Quotas (`HTTP 429`):** Blind client retries during rate-limit windows burn daily request caps without producing usable output.

**AI API Monitor** treats LLM endpoints like critical distributed systems: probing continuously with bounded `< 120`-token streaming contracts, separating network vs. first-token latency, enforcing statistical honesty, and locking captured incidents into tamper-evident [**Rerunner**](https://github.com/aakash1552005/rerunner) CI regression tapes.

---

## Architecture

```text
  ┌─────────────────────────────────────────────────────────────────────────┐
  │                 GITHUB ACTIONS CRON (:11 UTC Hourly)                    │
  │   .github/workflows/probe.yml                                           │
  │   • Concurrent HTTP/2 SSE probes (< 120 tokens, 0 retries on HTTP 429)  │
  │   • Strict 7-state Outcome enum + single-line JSON schema validation    │
  └───────────────────┬─────────────────────────────────┬───────────────────┘
                      │                                 │
          [Postgres Write]                    [Snapshot Sync]
                      v                                 v
  ┌───────────────────────────────┐   ┌─────────────────────────────────────┐
  │     NEON POSTGRES (Free)      │   │       GITHUB `data` BRANCH          │
  │ • probe_runs (SHA-256 PK)     │   │ • Isolated latest.json commits      │
  │ • dlq_events (failures + hint)│   │ • Never commits to `main`           │
  │ • Covering & partial indexes  │   │ • Zero Cloudflare build quota burn  │
  └───────────────────────────────┘   └─────────────────┬───────────────────┘
                                                        │
                                            [Same-Origin Proxy]
                                                        v
  ┌─────────────────────────────────────────────────────────────────────────┐
  │                  CLOUDFLARE PAGES (`https://ai-api-monitor.pages.dev`)  │
  │  • Static HTML/CSS/JS + vendored Chart.js (`dashboard/`, CSP headers)   │
  │  • Edge Function `/api/latest.json` (4s timeout, 1 MB cap, JSON guard)  │
  │  • Asset isolation via `_routes.json` (0 Function calls for static UI)  │
  └─────────────────────────────────────────────────────────────────────────┘

  ┌─────────────────────────────────────────────────────────────────────────┐
  │                 OFFLINE REGRESSION LOOP (`rerunner` v0.3.15)            │
  │  GHA Private Failure Artifact (30d scrubbed)                            │
  │    ──▶ Audit & Record ──▶ tests/cassettes/*.json (SHA-256 chained)      │
  │    ──▶ Verified on every push by `pytest` + `rerunner doctor` + `gitleaks` │
  └─────────────────────────────────────────────────────────────────────────┘
```

Deep dives: [`docs/architecture.md`](docs/architecture.md) · [`docs/methodology.md`](docs/methodology.md)

---

## Real Incidents Captured & Replayed

During live integration Run #2 (`50638359084`), two real production failure modes were captured via private sanitized GHA failure artifacts, diagnosed, fixed in [`models.yaml`](models.yaml) + [`collector/probe.py`](collector/probe.py), and locked permanently into offline CI regression cassettes:

1. **Groq Model Retirement (`tests/cassettes/groq_404_model_retired.json`)**
   - Captured exact `HTTP 404` JSON payload (`code: "model_not_found"`) after Groq decommissioned `llama-3.3-70b-versatile`.
   - Verifies deterministic `MODEL_RETIRED_404` classification and exclusion from 24-hour probe success denominators.
2. **OpenRouter Reasoning-Token Truncation (`tests/cassettes/openrouter_200_reasoning_cutoff.json`)**
   - Captured real `HTTP 200 text/event-stream` chunks from `nvidia/nemotron-3.5-lightning:free` where `delta.reasoning` exhausted `max_tokens: 48`, leaving `delta.content == ""` and `ttft_ms == null`.
   - Verifies that `SSEStreamAccumulator` refuses to miscount internal reasoning tokens as `ttft_ms` and flags empty output as `SCHEMA_INVALID`.

All five signed cassettes (`gemini_200_malformed_json.json`, `gemini_404_model_retired.json`, `groq_404_model_retired.json`, `openrouter_200_reasoning_cutoff.json`, `openrouter_429_rate_limit.json`) are audited on every commit by `rerunner doctor` and `gitleaks`.

---

## Repository Layout

```text
ai-api-monitor/
├── collector/                  # Async HTTP/2 prober, SSE parsers, validator, scrubber & Neon storage
│   ├── cli.py                  # Hourly runner CLI (--dry-run, --skip-db, snapshot export)
│   ├── config.py               # Pydantic v2 models.yaml loader & per-provider extra_body schema
│   ├── models.py               # 7-state Outcome enum, UI mappings & PublicSnapshot contracts
│   ├── probe.py                # 0-retry 429 guard, pre-header retry, TTFB/TTFT clock & artifact writer
│   ├── sanitizer.py            # Header, cookie & API-key scrubbing for artifacts
│   ├── sse.py                  # OpenAI & Gemini SSE streaming accumulators + mid-stream error parsing
│   ├── storage.py              # Neon Postgres idempotent writer, DLQ & deterministic snapshot builder
│   └── validator.py            # Strict single-line JSON contract validator
├── detector/                   # Causal statistical anomaly detector
│   └── latency.py              # 168h Median/MAD rolling detector (baseline_n >= 24, MAD >= 25ms floor)
├── migrations/                 # Postgres schema, partial/covering indexes & parity views
│   ├── 001_init.sql
│   └── 002_views_and_indexes.sql
├── functions/api/              # Cloudflare Pages Function perimeter proxy
│   └── latest.json.js          # 4s timeout, 1 MB body cap, schema validation & cache headers
├── dashboard/                  # Zero-build static frontend (dark/light system theme)
│   ├── _headers                # Strict Content-Security-Policy & security headers
│   ├── _routes.json            # Isolates Edge Function strictly to /api/latest.json
│   ├── index.html, style.css, app.js
│   ├── vendor/chart.umd.min.js # Self-hosted Chart.js (zero external CDN requests)
│   └── data/latest.sample.json # Demo snapshot (?demo=1)
├── tests/                      # 29 Python unit/replay tests + 6 Node edge security tests
│   ├── cassettes/              # 5 signed SHA-256 rerunner==0.3.15 regression cassettes
│   └── test_*.{py,mjs}
├── docs/                       # Deep architectural & statistical documentation
├── .github/                    # CI, hourly cron, Dependabot, PR/Issue templates & CODEOWNERS
├── models.yaml                 # Config-driven provider catalog & probe constraints
├── wrangler.jsonc              # Cloudflare Pages project declaration
├── FINDINGS.md                 # Hand-authored SQL-backed findings ledger (unlocks Day 14)
├── CHANGELOG.md
├── CONTRIBUTING.md
├── SECURITY.md
└── LICENSE                     # Apache License 2.0
```

---

## Local Quickstart & Verification

Requires **Python 3.11+** ([`uv`](https://github.com/astral-sh/uv)) and **Node.js 22+**.

```bash
git clone https://github.com/aakash1552005/ai-api-monitor.git
cd ai-api-monitor
uv sync --all-groups

# Lint, format, strict typing, cassette audit, unit tests (94%+ cov), dry-run & edge tests
uv run ruff check collector detector tests
uv run ruff format --check collector detector tests
uv run mypy collector detector
uv run rerunner doctor tests/cassettes/*.json
uv run pytest -v --cov=collector --cov=detector --cov-fail-under=85
uv run python -m collector.cli --dry-run --out-snapshot /tmp/latest.json
node --test tests/test_edge_function.mjs

# Preview dashboard locally with 150 synthetic probes & injected latency spikes
uv run python -m http.server 8765 -d dashboard
# Open http://127.0.0.1:8765/?demo=1
```

---

## Production Stack ($0 Total, No Card Required)

| Layer | Service | Role | Free-Tier Safeguards |
| :--- | :--- | :--- | :--- |
| **Compute / Cron** | GitHub Actions | Hourly collector (`cron: "11 * * * *"`) + CI | Runs `--no-dev` sync; ~1 min/hr vs. public repo free minutes |
| **System of Record** | Neon Postgres | `probe_runs`, `dlq_events`, covering indexes, SQL views | Auto-suspends after 5 idle minutes; UI never connects directly |
| **Snapshot Sync** | GitHub `data` branch | Hosts latest validated `latest.json` | Isolated from `main` to trigger 0 Cloudflare Pages builds |
| **Dashboard & Proxy** | Cloudflare Pages | Static assets + bounded `/api/latest.json` Function | `_routes.json` restricts invocations strictly to `/api/latest.json` |

Setup steps:
1. Execute [`migrations/001_init.sql`](migrations/001_init.sql) and [`migrations/002_views_and_indexes.sql`](migrations/002_views_and_indexes.sql) in Neon SQL Editor.
2. Configure `DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY` under **GitHub Settings -> Secrets and variables -> Actions**.
3. Connect the repository to **Cloudflare Pages** with production branch `main`, empty build command, output directory `dashboard`, and preview deployments set to `none`.

---

## License & Governance

- Licensed under the [Apache License 2.0](LICENSE).
- Security disclosures: follow [SECURITY.md](SECURITY.md).
- Contributions: read [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md).
