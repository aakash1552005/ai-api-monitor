-- Neon Postgres schema for AI API Monitor (v3.0)
-- Designed for idempotent hourly probe writes, dead-letter quarantine,
-- and deterministic public snapshot rebuilds (~72 rows/day, ~2.2K rows/month).

CREATE TABLE IF NOT EXISTS probe_runs (
    probe_run_id TEXT PRIMARY KEY,
    scheduled_for_utc TIMESTAMPTZ NOT NULL,
    observed_at_utc TIMESTAMPTZ NOT NULL,
    provider TEXT NOT NULL CHECK (provider IN ('gemini', 'groq', 'openrouter')),
    model_id TEXT NOT NULL,
    resolved_model_id TEXT,
    runner_region TEXT,
    outcome TEXT NOT NULL CHECK (
        outcome IN (
            'OK',
            'RATE_LIMITED_429',
            'MODEL_RETIRED_404',
            'TIMEOUT',
            'PROVIDER_5XX',
            'NETWORK_ERR',
            'SCHEMA_INVALID'
        )
    ),
    http_status INTEGER,
    retry_after_sec INTEGER,
    edge_ttfb_ms DOUBLE PRECISION,
    ttft_ms DOUBLE PRECISION,
    total_ms DOUBLE PRECISION,
    json_valid BOOLEAN NOT NULL DEFAULT FALSE,
    schema_error TEXT,
    payload_sha256 TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_probe_runs_provider_observed
    ON probe_runs (provider, observed_at_utc DESC);

CREATE INDEX IF NOT EXISTS idx_probe_runs_observed
    ON probe_runs (observed_at_utc DESC);

CREATE TABLE IF NOT EXISTS dlq_events (
    dlq_id TEXT PRIMARY KEY,
    probe_run_id TEXT REFERENCES probe_runs(probe_run_id) ON DELETE SET NULL,
    provider TEXT NOT NULL,
    observed_at_utc TIMESTAMPTZ NOT NULL,
    outcome TEXT NOT NULL,
    http_status INTEGER,
    error_summary TEXT NOT NULL,
    artifact_hint TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_dlq_events_observed
    ON dlq_events (observed_at_utc DESC);
