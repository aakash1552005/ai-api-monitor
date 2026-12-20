-- Neon Postgres schema additions for AI API Monitor (v3.0)
-- Covering and partial indexes plus SQL parity views matching UI and FINDINGS.md.

-- Speeds up 7-day rolling Median/MAD queries without table lookups (OK rows only).
CREATE INDEX IF NOT EXISTS idx_probe_runs_ok_latency
    ON probe_runs (provider, observed_at_utc DESC)
    INCLUDE (edge_ttfb_ms, ttft_ms)
    WHERE outcome = 'OK';

-- Partial index for recent non-OK incident & dead-letter dashboards.
CREATE INDEX IF NOT EXISTS idx_probe_runs_problems
    ON probe_runs (observed_at_utc DESC)
    WHERE outcome <> 'OK';

-- Exact aggregate counter view (shared 1:1 with dashboard counters & resume metrics).
CREATE OR REPLACE VIEW v_headline_counters AS
SELECT
    COUNT(*)::INT AS probes_logged,
    COALESCE((MAX(observed_at_utc)::DATE - MIN(observed_at_utc)::DATE) + 1, 0)::INT AS days_running,
    COUNT(*) FILTER (WHERE outcome <> 'OK')::INT AS problem_calls
FROM probe_runs;

-- Exact 24h provider health view excluding MODEL_RETIRED_404 from success denominator.
CREATE OR REPLACE VIEW v_provider_24h_summary AS
SELECT
    provider,
    COUNT(*) FILTER (WHERE outcome = 'OK')::INT AS ok_24h_count,
    COUNT(*) FILTER (WHERE outcome <> 'MODEL_RETIRED_404')::INT AS total_24h_eligible,
    ROUND(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY edge_ttfb_ms) FILTER (WHERE outcome = 'OK')::NUMERIC, 2) AS median_edge_ttfb_ms,
    ROUND(PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY ttft_ms) FILTER (WHERE outcome = 'OK')::NUMERIC, 2) AS median_ttft_ms
FROM probe_runs
WHERE observed_at_utc >= NOW() - INTERVAL '24 hours'
GROUP BY provider;
