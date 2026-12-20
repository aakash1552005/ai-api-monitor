"""Deterministic offline replay tests using signed rerunner v0.3.15 HTTP cassettes."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from rerunner import AsyncCassetteTransport

from collector.config import load_config
from collector.models import Outcome
from collector.probe import probe_provider

CASSETTES_DIR = Path(__file__).parent / "cassettes"


@pytest.mark.asyncio
async def test_replay_openrouter_429_rate_limit_cassette() -> None:
    cfg = load_config("models.yaml")
    cassette_file = CASSETTES_DIR / "openrouter_429_rate_limit.json"
    transport = AsyncCassetteTransport(cassette_file, mode="replay")

    # Match the pre-extra_body request signature recorded in the hash-chained cassette.
    openrouter_cfg = cfg.providers["openrouter"].model_copy(update={"extra_body": {}})
    async with httpx.AsyncClient(transport=transport) as client:
        rec = await probe_provider(
            client=client,
            provider="openrouter",
            cfg=openrouter_cfg,
            settings=cfg.probe,
            api_key="replay-placeholder-key",
            scheduled_for_utc=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        )

    assert rec.outcome == Outcome.RATE_LIMITED_429
    assert rec.http_status == 429
    assert rec.retry_after_sec == 60
    assert rec.ttft_ms is None


@pytest.mark.asyncio
async def test_replay_gemini_200_malformed_json_cassette() -> None:
    cfg = load_config("models.yaml")
    cassette_file = CASSETTES_DIR / "gemini_200_malformed_json.json"
    transport = AsyncCassetteTransport(cassette_file, mode="replay")

    async with httpx.AsyncClient(transport=transport) as client:
        rec = await probe_provider(
            client=client,
            provider="gemini",
            cfg=cfg.providers["gemini"],
            settings=cfg.probe,
            api_key="replay-placeholder-key",
            scheduled_for_utc=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        )

    assert rec.outcome == Outcome.SCHEMA_INVALID
    assert rec.http_status == 200
    assert rec.json_valid is False
    assert rec.ttft_ms is not None


@pytest.mark.asyncio
async def test_replay_gemini_404_model_retired_cassette() -> None:
    cfg = load_config("models.yaml")
    cassette_file = CASSETTES_DIR / "gemini_404_model_retired.json"
    transport = AsyncCassetteTransport(cassette_file, mode="replay")

    async with httpx.AsyncClient(transport=transport) as client:
        rec = await probe_provider(
            client=client,
            provider="gemini",
            cfg=cfg.providers["gemini"],
            settings=cfg.probe,
            api_key="replay-placeholder-key",
            scheduled_for_utc=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        )

    assert rec.outcome == Outcome.MODEL_RETIRED_404
    assert rec.http_status == 404
