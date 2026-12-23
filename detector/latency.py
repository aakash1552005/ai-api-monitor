"""Rolling causal Median/MAD latency anomaly detector.

Implements v3.0 statistical guards:
- Excludes non-OK outcomes (429/404/5xx/TIMEOUT/NETWORK_ERR/SCHEMA_INVALID) from baselines.
- Uses strict causal prior window [t - 168h, t) so spikes never pollute prior history.
- Requires baseline_n >= 24 valid probes (no Day 1-2 cold-start false alerts).
- Floors dispersion at effective_mad = max(raw_mad, 25.0 ms) to avoid zero-MAD explosions.
- Requires both z_mod > 3.5 and absolute delta > max(150 ms, 0.5 * median).
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Literal

from collector.config import ProviderConfig
from collector.models import AnomalyPoint, Outcome, ProbeRunRecord, RecentIncident

_MAD_NORM_SCALE = 1.4826


def compute_baseline(
    values_ms: Sequence[float],
    min_samples: int = 24,
    mad_floor_ms: float = 25.0,
) -> tuple[float, float, float] | None:
    """Compute (median_ms, raw_mad_ms, effective_mad_ms), returning None below min_samples."""
    if len(values_ms) < min_samples:
        return None
    median_ms = float(statistics.median(values_ms))
    raw_mad_ms = float(statistics.median(abs(v - median_ms) for v in values_ms))
    effective_mad_ms = max(raw_mad_ms, mad_floor_ms)
    return round(median_ms, 2), round(raw_mad_ms, 2), round(effective_mad_ms, 2)


def detect_latency_anomalies(
    records_desc: Sequence[ProbeRunRecord],
    metric: Literal["edge_ttfb_ms", "ttft_ms"] = "ttft_ms",
    window_hours: int = 168,
    min_samples: int = 24,
    mad_floor_ms: float = 25.0,
    z_threshold: float = 3.5,
) -> list[AnomalyPoint]:
    """Evaluate valid OK runs chronologically using a strictly causal rolling baseline."""
    chronological = sorted(records_desc, key=lambda r: r.observed_at_utc)
    by_provider_model: dict[tuple[str, str], list[ProbeRunRecord]] = {}
    for rec in chronological:
        if rec.outcome != Outcome.OK:
            continue
        val = getattr(rec, metric)
        if val is None:
            continue
        by_provider_model.setdefault((rec.provider, rec.model_id), []).append(rec)

    window_delta = timedelta(hours=window_hours)
    points: list[AnomalyPoint] = []

    for prov_rows in by_provider_model.values():
        for idx, rec in enumerate(prov_rows):
            observed_val = float(getattr(rec, metric))
            cutoff = rec.observed_at_utc - window_delta
            prior_vals = [
                float(getattr(prev, metric))
                for prev in prov_rows[:idx]
                if prev.observed_at_utc >= cutoff
            ]
            baseline = compute_baseline(
                prior_vals, min_samples=min_samples, mad_floor_ms=mad_floor_ms
            )
            if baseline is None:
                points.append(
                    AnomalyPoint(
                        observed_at_utc=rec.observed_at_utc,
                        provider=rec.provider,
                        metric=metric,
                        observed_ms=observed_val,
                        baseline_n=len(prior_vals),
                        is_anomaly=False,
                    )
                )
                continue

            median_ms, _raw_mad, effective_mad_ms = baseline
            z_mod = round((observed_val - median_ms) / (_MAD_NORM_SCALE * effective_mad_ms), 2)
            abs_delta = observed_val - median_ms
            min_abs_delta = max(150.0, 0.5 * median_ms)
            upper_band = round(
                median_ms + max(z_threshold * _MAD_NORM_SCALE * effective_mad_ms, min_abs_delta),
                2,
            )
            flagged = (z_mod > z_threshold) and (abs_delta > min_abs_delta)
            points.append(
                AnomalyPoint(
                    observed_at_utc=rec.observed_at_utc,
                    provider=rec.provider,
                    metric=metric,
                    observed_ms=observed_val,
                    baseline_n=len(prior_vals),
                    baseline_median_ms=median_ms,
                    effective_mad_ms=effective_mad_ms,
                    upper_band_ms=upper_band,
                    z_mod=z_mod,
                    is_anomaly=flagged,
                )
            )

    points.sort(key=lambda pt: pt.observed_at_utc)
    return points


def build_anomaly_incidents(
    points: Sequence[AnomalyPoint],
    providers_cfg: Mapping[Literal["gemini", "groq", "openrouter"], ProviderConfig],
) -> list[RecentIncident]:
    """Convert flagged latency spikes into template-driven UI incident cards."""
    incidents: list[RecentIncident] = []
    for pt in points:
        if not pt.is_anomaly or pt.baseline_median_ms is None:
            continue
        metric_name = "first-token" if pt.metric == "ttft_ms" else "network edge"
        incidents.append(
            RecentIncident(
                observed_at_utc=pt.observed_at_utc,
                provider=pt.provider,
                display_name=providers_cfg[pt.provider].display_name,
                outcome="LATENCY_SPIKE",
                badge_text=f"{round(pt.observed_ms)} ms",
                tone="amber",
                headline=(
                    f"{metric_name.capitalize()} spike: {round(pt.observed_ms)} ms "
                    f"vs {round(pt.baseline_median_ms)} ms baseline"
                ),
                system_action=(
                    f"Flagged via rolling Median/MAD (z={pt.z_mod}, MAD floored >=25 ms); "
                    "covered by numeric series tests"
                ),
                cassette_test_path="tests/test_detector.py",
                ci_replay_passing=None,
            )
        )
    incidents.sort(key=lambda item: item.observed_at_utc, reverse=True)
    return incidents
