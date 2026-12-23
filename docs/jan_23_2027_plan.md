# AI API Monitor — Jan 23, 2027 (30-Day Review & v2 Plan)

**Target Review Date:** `2027-01-23` (34 days from Dec 20, 2026 launch)  
**Rule Until Jan 23, 2027:** Do not churn core infrastructure. Let the collector accumulate real longitudinal data (`probe_runs` + `dlq_events`).

---

## Phase 1: Pull & Verify 30-Day Ground Truth (Jan 23, 2027)

Run these read-only queries in the **Neon SQL Editor** (`neondb`) to verify exact numbers before writing `FINDINGS.md` or resume bullets:

```sql
-- 1. Headline counters (must match dashboard & resume 1:1)
SELECT * FROM v_headline_counters;

-- 2. Per-(provider, model_id) outcome & latency summary
SELECT
    provider,
    model_id,
    COUNT(*) AS total_probes,
    COUNT(*) FILTER (WHERE outcome = 'OK') AS ok_count,
    COUNT(*) FILTER (WHERE outcome = 'RATE_LIMITED_429') AS throttled_429,
    COUNT(*) FILTER (WHERE outcome = 'SCHEMA_INVALID') AS schema_invalid,
    COUNT(*) FILTER (WHERE outcome = 'MODEL_RETIRED_404') AS retired_404,
    ROUND(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY ttft_ms)
          FILTER (WHERE outcome = 'OK')::NUMERIC, 2) AS p50_ttft_ms,
    ROUND(PERCENTILE_CONT(0.95) WITHIN GROUP (ORDER BY ttft_ms)
          FILTER (WHERE outcome = 'OK')::NUMERIC, 2) AS p95_ttft_ms
FROM probe_runs
GROUP BY provider, model_id
ORDER BY provider, total_probes DESC;

-- 3. UTC hour-of-day throttling windows (429s)
SELECT
    provider,
    EXTRACT(HOUR FROM observed_at_utc)::INT AS utc_hour,
    COUNT(*) AS count_429
FROM probe_runs
WHERE outcome = 'RATE_LIMITED_429'
GROUP BY provider, utc_hour
ORDER BY count_429 DESC;
```

---

## Phase 2: Freeze Featured Report & Publish Findings

1. **Freeze `dashboard/data/featured.json`:**
   - Save the verified 30-day `latest.json` snapshot to `dashboard/data/featured.json` (and set `"featured_ready": true`).
   - Update the **Featured** tab label in `dashboard/index.html` with exact start/end/freeze dates (`2026-12-20` to `2027-01-23`).
2. **Update `FINDINGS.md` & `dashboard/index.html` (Part 6 — "What I found"):**
   - Write 3 concrete, query-backed findings (no LLM-generated prose):
     1. Free-tier `429` throttling rate & UTC window breakdown per provider.
     2. `HTTP 200` structured-output validity failures & real model retirements caught.
     3. Header-arrival vs. first-token distribution (`p50` / `p95`) and real GitHub Actions cron cadence (`~X runs/day`).
3. **Turn Any New Real Failures Into `rerunner` Cassettes:**
   - Download any non-`OK` artifacts from GitHub Actions runs (`gh run download`), scrub/verify via `rerunner doctor`, and add replay tests in `tests/test_cassettes_replay.py`.

---

## Phase 3: v2 Engineering Upgrades (Post-Freeze)

Once the 30-day baseline is frozen, tackle these in priority order:

1. **True Hourly Trigger (Cloudflare Worker Cron -> `workflow_dispatch`):**
   - Deploy a tiny `$0` Cloudflare Worker Cron (`11 * * * *`) triggering GitHub Actions `workflow_dispatch` and remove `schedule:` from `.github/workflows/probe.yml` so runs execute reliably 24x/day instead of ~3–4x/day.
2. **Heavier 6-Hour Probe Tier (Catch Real Queueing & Schema Drift):**
   - Add a second probe tier every 6 hours (~1K-token context + nested JSON schema + unique cache-busting nonce/timestamp in the user prompt) to detect long-context prefill saturation and prompt-cache bypass without exceeding free daily RPD caps.
3. **`CLIENT_ERR` Outcome Migration (`400` / `401` / `403`):**
   - Separate expired/invalid API keys (`400`/`401`/`403`) from `NETWORK_ERR` in `collector/models.py`, `collector/probe.py`, and a new `migrations/003_client_err.sql` `CHECK` constraint update.
4. **Failure Alerting:**
   - Auto-open (or comment on) a GitHub Issue when any provider fails two consecutive runs.

---

## Phase 4: Resume & Portfolio Lock

Add verified metrics to resume/LinkedIn/portfolio only after `featured.json` is frozen:
- Total probes logged, date span (`Dec 20, 2026 – Jan 23, 2027`), exact real incidents caught & locked into `rerunner` SHA-256 cassettes, and `94%+` tested collector/detector coverage.
