"""Domain models, strict 7-state outcome enum, and public snapshot schemas."""

from __future__ import annotations

import hashlib
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Outcome(StrEnum):
    """Canonical probe classification across all monitored providers."""

    OK = "OK"
    RATE_LIMITED_429 = "RATE_LIMITED_429"
    MODEL_RETIRED_404 = "MODEL_RETIRED_404"
    TIMEOUT = "TIMEOUT"
    PROVIDER_5XX = "PROVIDER_5XX"
    NETWORK_ERR = "NETWORK_ERR"
    SCHEMA_INVALID = "SCHEMA_INVALID"


class UICardStatus(BaseModel):
    """Deterministic mapping from Outcome enum to dashboard badge and 24h KPI rules."""

    model_config = ConfigDict(frozen=True)

    label: Literal["OK", "Rate-limited", "Model retired", "Failing"]
    tone: Literal["green", "amber", "grey", "red"]
    counts_in_24h_denominator: bool
    headline: str
    system_action: str


OUTCOME_TO_UI: dict[Outcome, UICardStatus] = {
    Outcome.OK: UICardStatus(
        label="OK",
        tone="green",
        counts_in_24h_denominator=True,
        headline="Valid JSON returned",
        system_action="Counted in baseline latency & 24h success rate",
    ),
    Outcome.RATE_LIMITED_429: UICardStatus(
        label="Rate-limited",
        tone="amber",
        counts_in_24h_denominator=True,
        headline="Free-tier rate cap reached",
        system_action="Stopped with 0 retries and excluded from latency drift math",
    ),
    Outcome.MODEL_RETIRED_404: UICardStatus(
        label="Model retired",
        tone="grey",
        counts_in_24h_denominator=False,
        headline="Endpoint returned HTTP 404",
        system_action="Excluded from 24h success %, awaiting models.yaml update",
    ),
    Outcome.TIMEOUT: UICardStatus(
        label="Failing",
        tone="red",
        counts_in_24h_denominator=True,
        headline="Request timed out before completion",
        system_action="Quarantined to dead-letter log and excluded from valid latency baseline",
    ),
    Outcome.PROVIDER_5XX: UICardStatus(
        label="Failing",
        tone="red",
        counts_in_24h_denominator=True,
        headline="Upstream provider 5xx error",
        system_action="Logged to DLQ and exported for sanitized cassette inspection",
    ),
    Outcome.NETWORK_ERR: UICardStatus(
        label="Failing",
        tone="red",
        counts_in_24h_denominator=True,
        headline="Transport or HTTP client error",
        system_action="Logged to DLQ without fabricating token timing",
    ),
    Outcome.SCHEMA_INVALID: UICardStatus(
        label="Failing",
        tone="red",
        counts_in_24h_denominator=True,
        headline="HTTP 200 returned malformed JSON",
        system_action="Counted as structured-output validity failure and saved to artifact",
    ),
}


def build_probe_run_id(scheduled_for_utc: datetime, provider: str, model_id: str) -> str:
    """Create a deterministic primary key so overlapping or retried writes stay idempotent."""
    canonical = f"{scheduled_for_utc.isoformat()}|{provider}|{model_id}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


class ProbePayload(BaseModel):
    """Strict structured JSON contract expected from every monitored model."""

    model_config = ConfigDict(extra="forbid")

    ok: Literal[True]
    provider: str = Field(min_length=1, max_length=32)
    ping: Literal[1]


class ProbeRunRecord(BaseModel):
    """Sanitized telemetry row persisted to Neon Postgres (zero secrets/raw bodies)."""

    model_config = ConfigDict(frozen=True)

    probe_run_id: str
    scheduled_for_utc: datetime
    observed_at_utc: datetime
    provider: Literal["gemini", "groq", "openrouter"]
    model_id: str
    resolved_model_id: str | None = None
    runner_region: str | None = None
    outcome: Outcome
    http_status: int | None = None
    retry_after_sec: int | None = None
    edge_ttfb_ms: float | None = None
    ttft_ms: float | None = None
    total_ms: float | None = None
    json_valid: bool = False
    schema_error: str | None = None
    payload_sha256: str | None = None


class ProviderStripPoint(BaseModel):
    """Single square in a provider's 24-hour status strip."""

    observed_at_utc: datetime
    outcome: Outcome
    label: str
    tone: Literal["green", "amber", "grey", "red"]


class ProviderCardSummary(BaseModel):
    """Public UI card state for a single provider."""

    provider: Literal["gemini", "groq", "openrouter"]
    display_name: str
    model_id: str
    last_probe_utc: datetime | None
    label: Literal["OK", "Rate-limited", "Model retired", "Failing", "No data"]
    tone: Literal["green", "amber", "grey", "red"]
    edge_ttfb_ms: float | None
    ttft_ms: float | None
    ok_24h_count: int
    total_24h_eligible: int
    strip_24h: list[ProviderStripPoint]


class HeadlineCounters(BaseModel):
    """Headline counters shared identically between SQL/UI/resume."""

    probes_logged: int
    days_running: int
    problem_calls: int
    cassettes_ci_passing: int


class PublicProbeRow(BaseModel):
    """Minimal sanitized row for the 'Last 10 probes' live table."""

    observed_at_utc: datetime
    provider: Literal["gemini", "groq", "openrouter"]
    display_name: str
    outcome: Outcome
    label: Literal["OK", "Rate-limited", "Model retired", "Failing"]
    tone: Literal["green", "amber", "grey", "red"]
    edge_ttfb_ms: float | None
    ttft_ms: float | None
    http_status: int | None
    retry_after_sec: int | None
    model_id: str
    cron_lag_sec: float | None = None


class RecentIncident(BaseModel):
    """Deterministic card entry for 'What it caught' (template-driven, no AI prose)."""

    observed_at_utc: datetime
    provider: Literal["gemini", "groq", "openrouter"]
    display_name: str
    outcome: Outcome | Literal["LATENCY_SPIKE"]
    badge_text: str
    tone: Literal["amber", "grey", "red"]
    headline: str
    system_action: str
    cassette_test_path: str | None = None
    ci_replay_passing: bool | None = None


class AnomalyPoint(BaseModel):
    """Rolling causal Median/MAD latency telemetry point for Part 7 anomaly charts."""

    observed_at_utc: datetime
    provider: Literal["gemini", "groq", "openrouter"]
    metric: Literal["edge_ttfb_ms", "ttft_ms"]
    observed_ms: float
    baseline_n: int
    baseline_median_ms: float | None = None
    effective_mad_ms: float | None = None
    upper_band_ms: float | None = None
    z_mod: float | None = None
    is_anomaly: bool = False


class PublicSnapshot(BaseModel):
    """Public static snapshot served at /api/latest.json with zero private fields."""

    schema_version: str = "3.0"
    generated_at: datetime
    vantage_point: str
    featured_ready: bool = False
    counters: HeadlineCounters
    providers: list[ProviderCardSummary]
    last_10_probes: list[PublicProbeRow]
    what_it_caught: list[RecentIncident]
    series_rows: list[PublicProbeRow]
    latency_bands: list[AnomalyPoint] = Field(default_factory=list)
