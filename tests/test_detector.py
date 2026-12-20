"""TDD tests for rolling causal Median/MAD latency anomaly detector."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from collector.models import Outcome, ProbeRunRecord, build_probe_run_id
from detector.latency import compute_baseline, detect_latency_anomalies


def _make_record(
    ts: datetime,
    provider: str = "groq",
    outcome: Outcome = Outcome.OK,
    ttft_ms: float | None = 180.0,
    edge_ttfb_ms: float | None = 25.0,
) -> ProbeRunRecord:
    return ProbeRunRecord(
        probe_run_id=build_probe_run_id(ts, provider, "llama-3.1-8b-instant"),
        scheduled_for_utc=ts,
        observed_at_utc=ts,
        provider=provider,  # type: ignore[arg-type]
        model_id="llama-3.1-8b-instant",
        outcome=outcome,
        http_status=200 if outcome == Outcome.OK else 429,
        edge_ttfb_ms=edge_ttfb_ms,
        ttft_ms=ttft_ms,
        total_ms=(ttft_ms or 40.0) + 20.0,
        json_valid=(outcome == Outcome.OK),
    )


def test_compute_baseline_requires_min_24_samples() -> None:
    assert compute_baseline([180.0] * 23, min_samples=24) is None
    res = compute_baseline([180.0] * 24, min_samples=24)
    assert res is not None
    median_ms, raw_mad, eff_mad = res
    assert median_ms == 180.0
    assert raw_mad == 0.0
    assert eff_mad == 25.0  # Floored MAD avoids division-by-zero on tight clusters


def test_tight_groq_cluster_with_minor_jitter_raises_zero_false_alerts() -> None:
    base = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    records = [_make_record(base + timedelta(hours=i), ttft_ms=180.0 + (i % 3)) for i in range(30)]
    # Add small non-extreme 260ms jitter (< max(150, 0.5*181) and within z_mod <= 3.5)
    records.append(_make_record(base + timedelta(hours=30), ttft_ms=260.0))

    points = detect_latency_anomalies(list(reversed(records)), metric="ttft_ms")
    assert all(not pt.is_anomaly for pt in points)


def test_synthetic_fault_injection_detects_only_true_spike_and_excludes_non_ok() -> None:
    base = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    records: list[ProbeRunRecord] = []

    # 30 hours of clean ~180ms baseline
    for i in range(30):
        records.append(_make_record(base + timedelta(hours=i), ttft_ms=180.0 + (i % 5) * 2.0))

    # Inject huge non-OK failure latency (must be EXCLUDED from baseline math & anomaly strip)
    records.append(
        _make_record(
            base + timedelta(hours=30),
            outcome=Outcome.RATE_LIMITED_429,
            ttft_ms=None,
            edge_ttfb_ms=4200.0,
        )
    )
    # Inject real OK latency spike (920 ms vs ~184 ms baseline -> z_mod >> 3.5 and delta > 150ms)
    spike_ts = base + timedelta(hours=31)
    records.append(_make_record(spike_ts, outcome=Outcome.OK, ttft_ms=920.0, edge_ttfb_ms=30.0))
    # Normal recovery afterward
    records.append(_make_record(base + timedelta(hours=32), outcome=Outcome.OK, ttft_ms=184.0))

    points = detect_latency_anomalies(list(reversed(records)), metric="ttft_ms")
    anomalies = [pt for pt in points if pt.is_anomaly]

    assert len(anomalies) == 1
    assert anomalies[0].observed_at_utc == spike_ts
    assert anomalies[0].observed_ms == 920.0
    assert anomalies[0].z_mod > 3.5

    # Verify excluded 429 row never poisoned OK baseline nor triggered OK anomaly
    edge_points = detect_latency_anomalies(list(reversed(records)), metric="edge_ttfb_ms")
    assert all(not pt.is_anomaly for pt in edge_points)

    # Verify snapshot integration emits LATENCY_SPIKE card alongside 429 event cleanly
    from collector.config import load_config
    from collector.storage import build_snapshot_from_records

    cfg = load_config("models.yaml")
    snap = build_snapshot_from_records(
        records_desc=records,
        providers_cfg=cfg.providers,
        generated_at=base + timedelta(hours=33),
    )
    outcomes_in_cards = {c.outcome for c in snap.what_it_caught}
    assert "LATENCY_SPIKE" in outcomes_in_cards
    assert Outcome.RATE_LIMITED_429 in outcomes_in_cards
    assert len(snap.latency_bands) > 0
