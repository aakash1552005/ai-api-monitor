"""Tests for deterministic public latest.json snapshot assembly."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from collector.cli import run_collection
from collector.config import load_config
from collector.models import Outcome, ProbeRunRecord, PublicSnapshot, build_probe_run_id
from collector.storage import build_snapshot_from_records


def test_retired_404_excluded_from_24h_success_denominator() -> None:
    cfg = load_config("models.yaml")
    now = datetime(2026, 12, 20, 15, 0, tzinfo=UTC)

    records = [
        ProbeRunRecord(
            probe_run_id=build_probe_run_id(
                now - timedelta(hours=2), "gemini", "gemini-3.5-flash-lite"
            ),
            scheduled_for_utc=now - timedelta(hours=2),
            observed_at_utc=now - timedelta(hours=2),
            provider="gemini",
            model_id="gemini-3.5-flash-lite",
            outcome=Outcome.OK,
            http_status=200,
            edge_ttfb_ms=35.0,
            ttft_ms=310.0,
            total_ms=390.0,
            json_valid=True,
        ),
        ProbeRunRecord(
            probe_run_id=build_probe_run_id(now - timedelta(hours=1), "gemini", "gemini-old"),
            scheduled_for_utc=now - timedelta(hours=1),
            observed_at_utc=now - timedelta(hours=1),
            provider="gemini",
            model_id="gemini-old",
            outcome=Outcome.MODEL_RETIRED_404,
            http_status=404,
            edge_ttfb_ms=28.0,
            ttft_ms=None,
            total_ms=40.0,
            json_valid=False,
        ),
    ]

    snapshot = build_snapshot_from_records(
        records_desc=records,
        providers_cfg=cfg.providers,
        generated_at=now,
    )
    gemini_card = next(c for c in snapshot.providers if c.provider == "gemini")

    assert gemini_card.label == "Model retired"
    assert gemini_card.tone == "grey"
    assert gemini_card.ok_24h_count == 1
    assert gemini_card.total_24h_eligible == 1  # 404 is excluded from denominator
    assert snapshot.counters.problem_calls == 1
    assert snapshot.counters.probes_logged == 2
    assert snapshot.what_it_caught[0].cassette_test_path is None

    real_groq_404 = ProbeRunRecord(
        probe_run_id=build_probe_run_id(
            datetime(2026, 12, 20, 14, 36, tzinfo=UTC), "groq", "llama-3.3-70b-versatile"
        ),
        scheduled_for_utc=datetime(2026, 12, 20, 14, 0, tzinfo=UTC),
        observed_at_utc=datetime(2026, 12, 20, 14, 36, tzinfo=UTC),
        provider="groq",
        model_id="llama-3.3-70b-versatile",
        outcome=Outcome.MODEL_RETIRED_404,
        http_status=404,
        edge_ttfb_ms=67.0,
        ttft_ms=None,
        total_ms=70.0,
        json_valid=False,
    )
    matched = build_snapshot_from_records(
        records_desc=[real_groq_404],
        providers_cfg=cfg.providers,
        generated_at=now,
        cassettes_dir=Path("tests/cassettes"),
    )
    assert (
        matched.what_it_caught[0].cassette_test_path
        == "tests/cassettes/groq_404_model_retired.json"
    )


@pytest.mark.asyncio
async def test_cli_dry_run_creates_valid_snapshot(tmp_path: Path) -> None:
    out_file = tmp_path / "latest.json"
    exit_code = await run_collection(
        config_path=Path("models.yaml"),
        out_snapshot=out_file,
        artifacts_dir=tmp_path / "artifacts",
        cassettes_dir=tmp_path / "cassettes",
        skip_db=True,
        dry_run=True,
    )
    assert exit_code == 0
    assert out_file.exists()
    parsed = PublicSnapshot.model_validate_json(out_file.read_text(encoding="utf-8"))
    assert len(parsed.providers) == 3
    assert parsed.counters.probes_logged == 3


def test_sample_preview_snapshot_matches_public_schema() -> None:
    sample_path = Path("dashboard/data/latest.sample.json")
    assert sample_path.exists()
    parsed = PublicSnapshot.model_validate_json(sample_path.read_text(encoding="utf-8"))
    assert parsed.counters.probes_logged == 150
    assert len(parsed.latency_bands) > 0
    assert any(pt.is_anomaly for pt in parsed.latency_bands)
    for card in parsed.providers:
        assert card.total_24h_eligible <= 24
        assert len(card.strip_24h) <= 24
