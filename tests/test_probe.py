"""Offline tests for HTTP status handling, zero-retry 429 guard, validation, and scrubbing."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from collector.config import load_config
from collector.models import Outcome, build_probe_run_id
from collector.probe import build_request_spec, probe_provider
from collector.validator import validate_probe_json


def _clock_gen(step_s: float = 0.05):
    t = 100.0

    def _now() -> float:
        nonlocal t
        val = t
        t += step_s
        return val

    return _now


def test_validator_rejects_markdown_fences_and_bad_schema() -> None:
    assert validate_probe_json('{"ok": true, "provider": "groq", "ping": 1}') == (True, None)
    ok_fence, err_fence = validate_probe_json(
        '```json\n{"ok": true, "provider": "groq", "ping": 1}\n```'
    )
    assert not ok_fence
    assert err_fence is not None

    ok_extra, _ = validate_probe_json('{"ok": true, "provider": "groq", "ping": 1, "extra": 2}')
    assert not ok_extra


@pytest.mark.asyncio
async def test_429_does_not_retry_and_scrubs_secrets_in_artifact(tmp_path: Path) -> None:
    cfg = load_config("models.yaml")
    calls = 0
    secret = "sk-or-v1-supersecretvalue1234567890"  # gitleaks:allow

    def handler(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            429,
            headers={"Retry-After": "42", "x-debug": f"Bearer {secret}"},
            text=f"rate limit hit for key {secret}",
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rec = await probe_provider(
            client=client,
            provider="openrouter",
            cfg=cfg.providers["openrouter"],
            settings=cfg.probe,
            api_key=secret,
            scheduled_for_utc=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
            artifact_dir=tmp_path,
            clock=_clock_gen(),
        )

    assert calls == 1  # Strictly ZERO retries on 429
    assert rec.outcome == Outcome.RATE_LIMITED_429
    assert rec.http_status == 429
    assert rec.retry_after_sec == 42
    assert rec.ttft_ms is None

    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1
    artifact_text = files[0].read_text(encoding="utf-8")
    assert secret not in artifact_text
    assert "REDACTED" in artifact_text


@pytest.mark.asyncio
async def test_404_classified_as_model_retired_across_all_providers(tmp_path: Path) -> None:
    cfg = load_config("models.yaml")

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text='{"error":"model not found"}')

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        for provider_name in ("gemini", "groq", "openrouter"):
            rec = await probe_provider(
                client=client,
                provider=provider_name,
                cfg=cfg.providers[provider_name],
                settings=cfg.probe,
                api_key="AIzaDummyKeyValue123456789012345",  # gitleaks:allow
                scheduled_for_utc=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
                artifact_dir=tmp_path,
                clock=_clock_gen(),
            )
            assert rec.outcome == Outcome.MODEL_RETIRED_404
            assert rec.http_status == 404


@pytest.mark.asyncio
async def test_pre_header_connect_error_retries_once() -> None:
    cfg = load_config("models.yaml")
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise httpx.ConnectError("transient reset", request=request)
        payload = json.dumps(
            {"choices": [{"delta": {"content": '{"ok":true,"provider":"groq","ping":1}'}}]}
        )
        return httpx.Response(200, text=f"data: {payload}\n\ndata: [DONE]\n")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rec = await probe_provider(
            client=client,
            provider="groq",
            cfg=cfg.providers["groq"],
            settings=cfg.probe,
            api_key="gsk_dummy12345678901234567890",  # gitleaks:allow
            scheduled_for_utc=datetime(2026, 12, 20, 13, 0, tzinfo=UTC),
            clock=_clock_gen(),
        )

    assert attempts == 2
    assert rec.outcome == Outcome.OK
    assert rec.json_valid is True


@pytest.mark.asyncio
async def test_gemini_request_uses_header_not_query_param_secret() -> None:
    cfg = load_config("models.yaml")
    captured_headers: dict[str, str] = {}
    captured_url = ""
    key = "AIzaSecretTestKey123456789012345"  # gitleaks:allow

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_url
        captured_url = str(request.url)
        captured_headers.update({k.lower(): v for k, v in request.headers.items()})
        body = json.dumps(
            {
                "modelVersion": "gemini-3.5-flash-lite",
                "candidates": [
                    {"content": {"parts": [{"text": '{"ok":true,"provider":"gemini","ping":1}'}]}}
                ],
            }
        )
        return httpx.Response(200, text=f"data: {body}\n")

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:
        rec = await probe_provider(
            client=client,
            provider="gemini",
            cfg=cfg.providers["gemini"],
            settings=cfg.probe,
            api_key=key,
            scheduled_for_utc=datetime(2026, 12, 20, 14, 0, tzinfo=UTC),
            clock=_clock_gen(),
        )

    assert rec.outcome == Outcome.OK
    assert key not in captured_url
    assert captured_headers.get("x-goog-api-key") == key


def test_probe_run_id_is_deterministic() -> None:
    ts = datetime(2026, 12, 20, 14, 0, tzinfo=UTC)
    assert build_probe_run_id(ts, "groq", "llama-3.1-8b-instant") == build_probe_run_id(
        ts, "groq", "llama-3.1-8b-instant"
    )
    assert build_probe_run_id(ts, "groq", "llama-3.1-8b-instant") != build_probe_run_id(
        ts, "gemini", "llama-3.1-8b-instant"
    )


def test_build_request_spec_merges_provider_extra_body() -> None:
    cfg = load_config("models.yaml")

    _, _, groq_body = build_request_spec("groq", cfg.providers["groq"], cfg.probe, "k-groq")
    assert groq_body["model"] == "qwen/qwen3.8-27b"
    assert groq_body["reasoning_effort"] == "none"

    _, _, or_body = build_request_spec("openrouter", cfg.providers["openrouter"], cfg.probe, "k-or")
    assert or_body["reasoning"] == {"enabled": False, "exclude": True}
