# AI API Monitor

A live reliability, network-vs-inference latency, and structured-output validity monitor across free-tier AI inference APIs (**Google Gemini**, **Groq**, and **OpenRouter**), measured hourly from GitHub Actions runners.

## Architecture (v3.0)

- **Hourly Collector (`collector/`)**: Sends 1 strict prompt-enforced JSON streaming probe (`< 120` tokens) per provider per hour, separates network time (`edge_ttfb_ms`) from first non-empty content token time (`ttft_ms`), classifies outcomes into a 7-state enum, and enforces **0 retries on HTTP `429`**.
- **System of Record (`migrations/001_init.sql`)**: Neon Postgres stores idempotent `probe_runs` (`SHA-256` primary key) and dead-letter `dlq_events`.
- **Snapshot Sync (`data` branch + Cloudflare Pages)**: Rebuilds a strictly schema-validated public `latest.json` onto an isolated `data` branch so static UI deployments on `main` never exhaust Cloudflare's 500 builds/month limit.
- **Offline Failure Replay (`rerunner` v0.3.15 + `gitleaks`)**: Raw failure payloads are captured only as 30-day GitHub Actions artifacts, manually reviewed and scrubbed, and committed as deterministic offline regression cassettes in `tests/cassettes/`.

## Local Quickstart & Verification

```bash
uv sync --all-groups
uv run pytest -v --cov=collector --cov=detector --cov-fail-under=85
uv run ruff check . && uv run ruff format --check . && uv run mypy collector detector
uv run rerunner doctor tests/cassettes/*.json
node --test tests/test_edge_function.mjs
uv run python -m http.server 8765 -d dashboard  # visit http://127.0.0.1:8765/?demo=1
```

## Production Setup (\$0 Total Stack, No Card Required)

1. **Neon Postgres:** Run [`migrations/001_init.sql`](migrations/001_init.sql) followed by [`migrations/002_views_and_indexes.sql`](migrations/002_views_and_indexes.sql) in the Neon SQL Editor.
2. **GitHub Actions Secrets:** Add `DATABASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, and `OPENROUTER_API_KEY` under **Settings -> Secrets and variables -> Actions**.
3. **Cloudflare Pages (Git Integration):**
   - **Production branch:** `main` (never `data`, keeping Pages builds ~5/mo vs. the 500-build free limit)
   - **Build command:** *(empty)*
   - **Build output directory:** `dashboard`
   - **Root `functions/` directory:** Automatically deploys `functions/api/latest.json.js` at `/api/latest.json` scoped by `dashboard/_routes.json`.
   - *(Optional Environment Variable)* `GITHUB_REPO=your-username/ai-api-monitor`.

## Methodological & Scope Notes

- Telemetry measures probe health **from GitHub Actions runner regions** at **hourly cadence** (`~72 rows/day`, `~2,200/month`).
- Postgres + optional Parquet snapshot exports represent a **system of record**, not a big-data lakehouse.
- `MODEL_RETIRED_404` probes are excluded from the 24-hour probe success percentage, and `429` throttling is tracked separately from timeouts/malformed-JSON failures.
- Offline cassettes **replay real failure responses** deterministically for CI parser/detector verification (never latency spikes or outages).
