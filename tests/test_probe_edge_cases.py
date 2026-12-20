"""Edge-case coverage tests for HTTP 5xx/4xx, post-header timeout, and CLI error paths."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from collector.cli import run_collection
from collector.config import load_config
from collector.models import Outcome
from collector.probe import probe_provider


def _clock_gen(step_s: float = 0.04):
    t = 50.0

    def _now() -> float:
        nonlocal t
        val = t
        t += step_s
        return val

    return _now


@pytest.mark.asyncio
async def test_5xx_and_4xx_classified_and_written_to_artifacts(tmp_path: Path) -> None:
    cfg = load_config("models.yaml")

    for status_code, expected_outcome in [
        (503, Outcome.PROVIDER_5XX),
        (400, Outcome.NETWORK_ERR),
    ]:

        def handler(_req: httpx.Request, code: int = status_code) -> httpx.Response:
            return httpx.Response(code, text=f"upstream status {code}")

        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            rec = await probe_provider(
                client=client,
                provider="groq",
                cfg=cfg.providers["groq"],
                settings=cfg.probe,
                api_key="gsk_testsecret123456789012345678",  # gitleaks:allow
                scheduled_for_utc=datetime(2026, 12, 20, 16, 0, tzinfo=UTC),
                artifact_dir=tmp_path,
                clock=_clock_gen(),
            )
        assert rec.outcome == expected_outcome
        assert rec.http_status == status_code
        assert rec.ttft_ms is None
        assert rec.edge_ttfb_ms is not None


@pytest.mark.asyncio
async def test_post_header_timeout_does_not_retry_and_preserves_edge_ttfb() -> None:
    cfg = load_config("models.yaml")
    calls = 0

    class MidStreamTimeoutBody(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            raise httpx.ReadTimeout("stream stalled mid-response")

    def handler(_req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, stream=MidStreamTimeoutBody())

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rec = await probe_provider(
            client=client,
            provider="gemini",
            cfg=cfg.providers["gemini"],
            settings=cfg.probe,
            api_key="AIzaDummyKeyValue123456789012345",  # gitleaks:allow
            scheduled_for_utc=datetime(2026, 12, 20, 17, 0, tzinfo=UTC),
            clock=_clock_gen(),
        )

    assert calls == 1  # Strictly zero retries after response headers arrived
    assert rec.outcome == Outcome.TIMEOUT
    assert rec.edge_ttfb_ms is not None
    assert rec.ttft_ms is None


@pytest.mark.asyncio
async def test_pre_header_timeout_retries_once_then_records_timeout() -> None:
    cfg = load_config("models.yaml")
    calls = 0

    def handler(req: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectTimeout("dial timed out", request=req)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rec = await probe_provider(
            client=client,
            provider="openrouter",
            cfg=cfg.providers["openrouter"],
            settings=cfg.probe,
            api_key="sk-or-v1-dummy12345678901234567890",  # gitleaks:allow
            scheduled_for_utc=datetime(2026, 12, 20, 18, 0, tzinfo=UTC),
            clock=_clock_gen(),
        )

    assert calls == 2  # 1 initial + max_network_retries (1)
    assert rec.outcome == Outcome.TIMEOUT
    assert rec.edge_ttfb_ms is None


@pytest.mark.asyncio
async def test_cli_live_mode_requires_provider_api_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)

    with pytest.raises(RuntimeError, match="Missing required environment variable"):
        await run_collection(
            config_path=Path("models.yaml"),
            out_snapshot=tmp_path / "latest.json",
            artifacts_dir=tmp_path / "artifacts",
            cassettes_dir=tmp_path / "cassettes",
            skip_db=True,
            dry_run=False,
        )


@pytest.mark.asyncio
async def test_sse_midstream_error_writes_raw_excerpt_and_classifies_429(tmp_path: Path) -> None:
    cfg = load_config("models.yaml")

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            headers={"Content-Type": "text/event-stream"},
            text='data: {"error":{"message":"Upstream rate limit exceeded","code":429}}\n\n',
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        rec = await probe_provider(
            client=client,
            provider="openrouter",
            cfg=cfg.providers["openrouter"],
            settings=cfg.probe,
            api_key="sk-or-v1-dummy12345678901234567890",  # gitleaks:allow
            scheduled_for_utc=datetime(2026, 12, 20, 19, 0, tzinfo=UTC),
            artifact_dir=tmp_path,
            clock=_clock_gen(),
        )

    assert rec.outcome == Outcome.RATE_LIMITED_429
    assert rec.http_status == 429
    assert rec.schema_error is not None and "Upstream rate limit exceeded" in rec.schema_error
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    assert "Upstream rate limit exceeded" in files[0].read_text(encoding="utf-8")
