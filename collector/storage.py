"""Neon Postgres storage with cold-start retry and deterministic public snapshot builder."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg
from psycopg.rows import dict_row

from collector.config import ProviderConfig
from collector.models import (
    OUTCOME_TO_UI,
    HeadlineCounters,
    Outcome,
    ProbeRunRecord,
    ProviderCardSummary,
    ProviderStripPoint,
    PublicProbeRow,
    PublicSnapshot,
    RecentIncident,
)
from detector.latency import build_anomaly_incidents, detect_latency_anomalies

ProviderName = Literal["gemini", "groq", "openrouter"]

_CASSETTE_BY_INCIDENT: dict[tuple[str, Outcome], str] = {
    ("openrouter", Outcome.RATE_LIMITED_429): "openrouter_429_rate_limit.json",
    ("openrouter", Outcome.SCHEMA_INVALID): "openrouter_200_reasoning_cutoff.json",
    ("groq", Outcome.MODEL_RETIRED_404): "groq_404_model_retired.json",
    ("gemini", Outcome.SCHEMA_INVALID): "gemini_200_malformed_json.json",
    ("gemini", Outcome.MODEL_RETIRED_404): "gemini_404_model_retired.json",
}


def _resolve_cassette_proof(
    provider: str,
    outcome: Outcome,
    cassettes_dir: Path | None,
) -> str | None:
    """Return repository-relative cassette path when an incident has a committed replay tape."""
    filename = _CASSETTE_BY_INCIDENT.get((provider, outcome))
    if not filename:
        return None
    root = cassettes_dir if cassettes_dir is not None else Path("tests/cassettes")
    if (root / filename).is_file():
        return f"tests/cassettes/{filename}"
    return None


_INSERT_PROBE_SQL = """
INSERT INTO probe_runs (
    probe_run_id, scheduled_for_utc, observed_at_utc, provider, model_id,
    resolved_model_id, runner_region, outcome, http_status, retry_after_sec,
    edge_ttfb_ms, ttft_ms, total_ms, json_valid, schema_error, payload_sha256
) VALUES (
    %(probe_run_id)s, %(scheduled_for_utc)s, %(observed_at_utc)s, %(provider)s, %(model_id)s,
    %(resolved_model_id)s, %(runner_region)s, %(outcome)s, %(http_status)s, %(retry_after_sec)s,
    %(edge_ttfb_ms)s, %(ttft_ms)s, %(total_ms)s, %(json_valid)s, %(schema_error)s,
    %(payload_sha256)s
)
ON CONFLICT (probe_run_id) DO NOTHING;
"""

_INSERT_DLQ_SQL = """
INSERT INTO dlq_events (
    dlq_id, probe_run_id, provider, observed_at_utc, outcome,
    http_status, error_summary, artifact_hint
) VALUES (
    %(dlq_id)s, %(probe_run_id)s, %(provider)s, %(observed_at_utc)s, %(outcome)s,
    %(http_status)s, %(error_summary)s, %(artifact_hint)s
)
ON CONFLICT (dlq_id) DO NOTHING;
"""

_FETCH_RECENT_SQL = """
SELECT
    probe_run_id, scheduled_for_utc, observed_at_utc, provider, model_id,
    resolved_model_id, runner_region, outcome, http_status, retry_after_sec,
    edge_ttfb_ms, ttft_ms, total_ms, json_valid, schema_error, payload_sha256
FROM probe_runs
ORDER BY observed_at_utc DESC
LIMIT %(limit)s;
"""

_FETCH_COUNTERS_SQL = """
SELECT
    COUNT(*)::INT AS probes_logged,
    COALESCE((MAX(observed_at_utc)::DATE - MIN(observed_at_utc)::DATE) + 1, 0)::INT AS days_running,
    COUNT(*) FILTER (WHERE outcome <> 'OK')::INT AS problem_calls
FROM probe_runs;
"""


def connect_neon_with_retry(dsn: str, connect_timeout: int = 15) -> psycopg.Connection[Any]:
    """Open Neon Postgres connection using 15s wake timeout plus 1 reconnect on cold start."""
    last_exc: Exception | None = None
    for _attempt in range(2):
        try:
            return psycopg.connect(dsn, connect_timeout=connect_timeout)
        except psycopg.OperationalError as exc:
            last_exc = exc
    raise RuntimeError(f"Failed connecting to Neon Postgres after retry: {last_exc}") from last_exc


def persist_records(conn: psycopg.Connection[Any], records: Sequence[ProbeRunRecord]) -> None:
    """Idempotently save sanitized probe records and populate DLQ for non-OK outcomes."""
    with conn.cursor() as cur:
        for rec in records:
            cur.execute(
                _INSERT_PROBE_SQL,
                {
                    "probe_run_id": rec.probe_run_id,
                    "scheduled_for_utc": rec.scheduled_for_utc,
                    "observed_at_utc": rec.observed_at_utc,
                    "provider": rec.provider,
                    "model_id": rec.model_id,
                    "resolved_model_id": rec.resolved_model_id,
                    "runner_region": rec.runner_region,
                    "outcome": rec.outcome.value,
                    "http_status": rec.http_status,
                    "retry_after_sec": rec.retry_after_sec,
                    "edge_ttfb_ms": rec.edge_ttfb_ms,
                    "ttft_ms": rec.ttft_ms,
                    "total_ms": rec.total_ms,
                    "json_valid": rec.json_valid,
                    "schema_error": rec.schema_error,
                    "payload_sha256": rec.payload_sha256,
                },
            )
            if rec.outcome != Outcome.OK:
                dlq_seed = f"dlq|{rec.probe_run_id}|{rec.outcome.value}"
                dlq_id = hashlib.sha256(dlq_seed.encode("utf-8")).hexdigest()[:32]
                stamp = rec.observed_at_utc.strftime("%Y%m%dT%H%M%SZ")
                cur.execute(
                    _INSERT_DLQ_SQL,
                    {
                        "dlq_id": dlq_id,
                        "probe_run_id": rec.probe_run_id,
                        "provider": rec.provider,
                        "observed_at_utc": rec.observed_at_utc,
                        "outcome": rec.outcome.value,
                        "http_status": rec.http_status,
                        "error_summary": (rec.schema_error or rec.outcome.value)[:500],
                        "artifact_hint": f"gha-artifact:{stamp}_{rec.provider}",
                    },
                )
    conn.commit()


def fetch_recent_records(conn: psycopg.Connection[Any], limit: int = 720) -> list[ProbeRunRecord]:
    """Fetch recent probe runs from Postgres in descending chronological order."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_FETCH_RECENT_SQL, {"limit": limit})
        rows = cur.fetchall()
    return [ProbeRunRecord.model_validate(row) for row in rows]


def fetch_aggregate_counters(
    conn: psycopg.Connection[Any],
    cassettes_ci_passing: int = 0,
) -> HeadlineCounters:
    """Compute exact SQL aggregate counters so dashboard and resume never disagree."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(_FETCH_COUNTERS_SQL)
        row = cur.fetchone()
    if row is None:
        return HeadlineCounters(
            probes_logged=0,
            days_running=0,
            problem_calls=0,
            cassettes_ci_passing=cassettes_ci_passing,
        )
    return HeadlineCounters(
        probes_logged=int(row["probes_logged"]),
        days_running=int(row["days_running"]),
        problem_calls=int(row["problem_calls"]),
        cassettes_ci_passing=cassettes_ci_passing,
    )


def _to_public_probe_row(
    rec: ProbeRunRecord,
    providers_cfg: dict[ProviderName, ProviderConfig],
) -> PublicProbeRow:
    ui = OUTCOME_TO_UI[rec.outcome]
    lag_sec = round(max(0.0, (rec.observed_at_utc - rec.scheduled_for_utc).total_seconds()), 1)
    return PublicProbeRow(
        observed_at_utc=rec.observed_at_utc,
        provider=rec.provider,
        display_name=providers_cfg[rec.provider].display_name,
        outcome=rec.outcome,
        label=ui.label,
        tone=ui.tone,
        edge_ttfb_ms=rec.edge_ttfb_ms,
        ttft_ms=rec.ttft_ms,
        http_status=rec.http_status,
        retry_after_sec=rec.retry_after_sec,
        model_id=rec.resolved_model_id or rec.model_id,
        cron_lag_sec=lag_sec,
    )


def build_snapshot_from_records(
    records_desc: Sequence[ProbeRunRecord],
    providers_cfg: dict[ProviderName, ProviderConfig],
    generated_at: datetime | None = None,
    counters_override: HeadlineCounters | None = None,
    cassettes_ci_passing: int = 0,
    featured_ready: bool = False,
    vantage_point: str = "GitHub Actions runner",
    cassettes_dir: Path | None = None,
) -> PublicSnapshot:
    """Build deterministic schema-validated public latest.json payload from records."""
    now_utc = generated_at or datetime.now(UTC)
    ordered_desc = sorted(records_desc, key=lambda r: r.observed_at_utc, reverse=True)
    cutoff_24h = now_utc - timedelta(hours=24)

    if counters_override is not None:
        counters = counters_override
    else:
        total = len(ordered_desc)
        problems = sum(1 for r in ordered_desc if r.outcome != Outcome.OK)
        if total:
            min_day = min(r.observed_at_utc.date() for r in ordered_desc)
            max_day = max(r.observed_at_utc.date() for r in ordered_desc)
            days_running = (max_day - min_day).days + 1
        else:
            days_running = 0
        counters = HeadlineCounters(
            probes_logged=total,
            days_running=days_running,
            problem_calls=problems,
            cassettes_ci_passing=cassettes_ci_passing,
        )

    cards: list[ProviderCardSummary] = []
    for prov_key, prov_cfg in providers_cfg.items():
        prov_runs = [r for r in ordered_desc if r.provider == prov_key]
        latest = prov_runs[0] if prov_runs else None
        # Cap to last 24 hourly probes inside the 24h window so the 24h ratio
        # aligns 1:1 with the 24-square status strip even under cron jitter.
        runs_24h = [r for r in prov_runs if r.observed_at_utc > cutoff_24h][:24]
        eligible_24h = [r for r in runs_24h if OUTCOME_TO_UI[r.outcome].counts_in_24h_denominator]
        ok_24h = sum(1 for r in eligible_24h if r.outcome == Outcome.OK)

        # Oldest -> newest for left-to-right 24-hour strip squares.
        strip_points = [
            ProviderStripPoint(
                observed_at_utc=r.observed_at_utc,
                outcome=r.outcome,
                label=OUTCOME_TO_UI[r.outcome].label,
                tone=OUTCOME_TO_UI[r.outcome].tone,
            )
            for r in reversed(runs_24h[:24])
        ]

        if latest is None:
            cards.append(
                ProviderCardSummary(
                    provider=prov_key,
                    display_name=prov_cfg.display_name,
                    model_id=prov_cfg.model_id,
                    last_probe_utc=None,
                    label="No data",
                    tone="grey",
                    edge_ttfb_ms=None,
                    ttft_ms=None,
                    ok_24h_count=0,
                    total_24h_eligible=0,
                    strip_24h=[],
                )
            )
        else:
            latest_ui = OUTCOME_TO_UI[latest.outcome]
            cards.append(
                ProviderCardSummary(
                    provider=prov_key,
                    display_name=prov_cfg.display_name,
                    model_id=latest.resolved_model_id or latest.model_id,
                    last_probe_utc=latest.observed_at_utc,
                    label=latest_ui.label,
                    tone=latest_ui.tone,
                    edge_ttfb_ms=latest.edge_ttfb_ms,
                    ttft_ms=latest.ttft_ms,
                    ok_24h_count=ok_24h,
                    total_24h_eligible=len(eligible_24h),
                    strip_24h=strip_points,
                )
            )

    last_10 = [_to_public_probe_row(r, providers_cfg) for r in ordered_desc[:10]]
    latency_bands = detect_latency_anomalies(ordered_desc, metric="ttft_ms")
    anomaly_incidents = build_anomaly_incidents(latency_bands, providers_cfg)
    failure_incidents = [
        RecentIncident(
            observed_at_utc=r.observed_at_utc,
            provider=r.provider,
            display_name=providers_cfg[r.provider].display_name,
            outcome=r.outcome,
            badge_text=str(r.http_status) if r.http_status else r.outcome.value,
            tone="amber"
            if r.outcome == Outcome.RATE_LIMITED_429
            else ("grey" if r.outcome == Outcome.MODEL_RETIRED_404 else "red"),
            headline=OUTCOME_TO_UI[r.outcome].headline,
            system_action=OUTCOME_TO_UI[r.outcome].system_action,
            cassette_test_path=_resolve_cassette_proof(r.provider, r.outcome, cassettes_dir),
            ci_replay_passing=None,
        )
        for r in ordered_desc
        if r.outcome != Outcome.OK
    ]
    incidents = sorted(
        [*failure_incidents, *anomaly_incidents],
        key=lambda item: item.observed_at_utc,
        reverse=True,
    )[:5]

    series_rows = [_to_public_probe_row(r, providers_cfg) for r in reversed(ordered_desc)]

    return PublicSnapshot(
        generated_at=now_utc,
        vantage_point=vantage_point,
        featured_ready=featured_ready,
        counters=counters,
        providers=cards,
        last_10_probes=last_10,
        what_it_caught=incidents,
        series_rows=series_rows,
        latency_bands=latency_bands,
    )
