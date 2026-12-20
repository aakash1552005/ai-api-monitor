"""Async probe runner for Gemini, Groq, and OpenRouter endpoints.

Implements zero-retry protection on HTTP 429, pre-inference-only transport
retry, edge TTFB vs non-empty SSE TTFT timing, and sanitized GHA artifacts.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import httpx

from collector.config import ProbeSettings, ProviderConfig
from collector.models import Outcome, ProbeRunRecord, build_probe_run_id
from collector.sanitizer import scrub_headers, scrub_text
from collector.sse import SSEStreamAccumulator
from collector.validator import validate_probe_json

ProviderName = Literal["gemini", "groq", "openrouter"]


def build_request_spec(
    provider: ProviderName,
    cfg: ProviderConfig,
    settings: ProbeSettings,
    api_key: str,
) -> tuple[str, dict[str, str], dict[str, Any]]:
    """Build URL, redacted-friendly headers, and request body for one provider."""
    url = cfg.build_url()
    user_prompt = settings.user_prompt.replace("<name>", provider)

    if cfg.protocol == "gemini_sse":
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        body: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": settings.system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": settings.temperature,
                "maxOutputTokens": settings.max_tokens,
            },
        }
    else:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        }
        if provider == "openrouter":
            headers["HTTP-Referer"] = "https://github.com/aakash1552005/ai-api-monitor"
            headers["X-Title"] = "AI API Monitor"

        body = {
            "model": cfg.model_id,
            "stream": True,
            "temperature": settings.temperature,
            "max_tokens": settings.max_tokens,
            "messages": [
                {"role": "system", "content": settings.system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }

    if cfg.extra_body:
        body.update(cfg.extra_body)
    return url, headers, body


def parse_retry_after(headers: httpx.Headers) -> int | None:
    """Extract non-negative integer Retry-After seconds when provided by upstream."""
    raw = headers.get("retry-after")
    if raw is None:
        return None
    raw_clean = raw.strip()
    if raw_clean.isdigit():
        return int(raw_clean)
    return None


def classify_http_status(status_code: int) -> Outcome | None:
    """Map non-2xx HTTP status codes to strict 7-state outcomes."""
    if 200 <= status_code < 300:
        return None
    if status_code == 429:
        return Outcome.RATE_LIMITED_429
    if status_code == 404:
        return Outcome.MODEL_RETIRED_404
    if 500 <= status_code < 600:
        return Outcome.PROVIDER_5XX
    return Outcome.NETWORK_ERR


def _sha256_or_none(text: str) -> str | None:
    if not text:
        return None
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _write_sanitized_artifact(
    artifact_dir: Path | None,
    record: ProbeRunRecord,
    resp_headers: dict[str, str],
    raw_body: str,
    explicit_secrets: list[str],
) -> None:
    """Persist scrubbed failure details only to a local GHA-artifact folder, never to git."""
    if artifact_dir is None or record.outcome == Outcome.OK:
        return
    artifact_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "probe_run_id": record.probe_run_id,
        "observed_at_utc": record.observed_at_utc.isoformat(),
        "provider": record.provider,
        "model_id": record.model_id,
        "outcome": record.outcome.value,
        "http_status": record.http_status,
        "retry_after_sec": record.retry_after_sec,
        "schema_error": record.schema_error,
        "response_headers": scrub_headers(resp_headers, explicit_secrets),
        "body_excerpt": scrub_text(raw_body, explicit_secrets),
    }
    stamp = record.observed_at_utc.strftime("%Y%m%dT%H%M%SZ")
    filename = f"{stamp}_{record.provider}_{record.outcome.value}.json"
    target = artifact_dir / filename
    target.write_text(json.dumps(payload, indent=2), encoding="utf-8")


async def probe_provider(
    client: httpx.AsyncClient,
    provider: ProviderName,
    cfg: ProviderConfig,
    settings: ProbeSettings,
    api_key: str,
    scheduled_for_utc: datetime,
    runner_region: str | None = None,
    artifact_dir: Path | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> ProbeRunRecord:
    """Execute one probe against a single AI provider and return a sanitized telemetry record."""
    url, headers, body = build_request_spec(provider, cfg, settings, api_key)
    secrets_to_scrub = [api_key] if api_key else []
    probe_run_id = build_probe_run_id(scheduled_for_utc, provider, cfg.model_id)
    attempts_allowed = 1 + settings.max_network_retries

    for attempt in range(attempts_allowed):
        observed_at = datetime.now(UTC)
        t_start = clock()
        headers_arrived = False
        edge_ttfb_ms: float | None = None
        acc = SSEStreamAccumulator(protocol=cfg.protocol, start_time_s=t_start, clock=clock)
        resp_headers_dict: dict[str, str] = {}
        raw_failure_body = ""

        try:
            async with client.stream(
                "POST",
                url,
                headers=headers,
                json=body,
                timeout=settings.request_timeout_sec,
            ) as response:
                t_headers = clock()
                headers_arrived = True
                edge_ttfb_ms = round((t_headers - t_start) * 1000.0, 2)
                resp_headers_dict = dict(response.headers.items())
                http_status = response.status_code
                retry_after = parse_retry_after(response.headers)

                status_outcome = classify_http_status(http_status)
                if status_outcome is not None:
                    raw_bytes = await response.aread()
                    raw_failure_body = raw_bytes.decode("utf-8", errors="replace")
                    total_ms = round((clock() - t_start) * 1000.0, 2)
                    rec = ProbeRunRecord(
                        probe_run_id=probe_run_id,
                        scheduled_for_utc=scheduled_for_utc,
                        observed_at_utc=observed_at,
                        provider=provider,
                        model_id=cfg.model_id,
                        runner_region=runner_region,
                        outcome=status_outcome,
                        http_status=http_status,
                        retry_after_sec=retry_after,
                        edge_ttfb_ms=edge_ttfb_ms,
                        ttft_ms=None,
                        total_ms=total_ms,
                        json_valid=False,
                        schema_error=f"HTTP {http_status}",
                        payload_sha256=_sha256_or_none(raw_failure_body),
                    )
                    _write_sanitized_artifact(
                        artifact_dir, rec, resp_headers_dict, raw_failure_body, secrets_to_scrub
                    )
                    return rec

                async for line in response.aiter_lines():
                    if acc.feed_line(line):
                        break

                total_ms = round((clock() - t_start) * 1000.0, 2)
                raw_text = acc.text
                json_ok, schema_err = validate_probe_json(raw_text)
                outcome = Outcome.OK if json_ok else Outcome.SCHEMA_INVALID
                reported_http_status = http_status
                if not json_ok and acc.stream_error_message:
                    stream_outcome = (
                        classify_http_status(acc.stream_error_code)
                        if acc.stream_error_code is not None
                        else None
                    )
                    if stream_outcome is not None:
                        outcome = stream_outcome
                        reported_http_status = acc.stream_error_code or http_status
                    code_part = f" {acc.stream_error_code}" if acc.stream_error_code else ""
                    schema_err = f"SSE error{code_part}: {acc.stream_error_message[:300]}"
                rec = ProbeRunRecord(
                    probe_run_id=probe_run_id,
                    scheduled_for_utc=scheduled_for_utc,
                    observed_at_utc=observed_at,
                    provider=provider,
                    model_id=cfg.model_id,
                    resolved_model_id=acc.resolved_model_id or cfg.model_id,
                    runner_region=runner_region,
                    outcome=outcome,
                    http_status=reported_http_status,
                    retry_after_sec=None,
                    edge_ttfb_ms=edge_ttfb_ms,
                    ttft_ms=acc.ttft_ms,
                    total_ms=total_ms,
                    json_valid=json_ok,
                    schema_error=schema_err,
                    payload_sha256=_sha256_or_none(raw_text or acc.raw_excerpt),
                )
                if outcome != Outcome.OK:
                    _write_sanitized_artifact(
                        artifact_dir,
                        rec,
                        resp_headers_dict,
                        raw_text or acc.raw_excerpt,
                        secrets_to_scrub,
                    )
                return rec

        except (httpx.TimeoutException, httpx.TransportError) as exc:
            is_last_attempt = attempt >= attempts_allowed - 1
            # Never retry if response headers had already arrived (request may have billed/counted).
            if headers_arrived or is_last_attempt:
                outcome = (
                    Outcome.TIMEOUT
                    if isinstance(exc, httpx.TimeoutException)
                    else Outcome.NETWORK_ERR
                )
                total_ms = round((clock() - t_start) * 1000.0, 2)
                err_msg = scrub_text(
                    f"{type(exc).__name__}: {exc}", secrets_to_scrub, max_chars=500
                )
                rec = ProbeRunRecord(
                    probe_run_id=probe_run_id,
                    scheduled_for_utc=scheduled_for_utc,
                    observed_at_utc=observed_at,
                    provider=provider,
                    model_id=cfg.model_id,
                    resolved_model_id=acc.resolved_model_id,
                    runner_region=runner_region,
                    outcome=outcome,
                    http_status=None,
                    retry_after_sec=None,
                    edge_ttfb_ms=edge_ttfb_ms,
                    ttft_ms=acc.ttft_ms,
                    total_ms=total_ms,
                    json_valid=False,
                    schema_error=err_msg,
                    payload_sha256=_sha256_or_none(acc.text),
                )
                _write_sanitized_artifact(
                    artifact_dir, rec, resp_headers_dict, acc.text or err_msg, secrets_to_scrub
                )
                return rec

    raise RuntimeError("Unreachable probe loop state")


def resolve_runner_region() -> str:
    """Return non-sensitive runner label matching the honesty disclosure."""
    explicit = os.getenv("MODELMONITOR_REGION") or os.getenv("GITHUB_RUN_ATTEMPT")
    if os.getenv("GITHUB_ACTIONS") == "true":
        return os.getenv("RUNNER_NAME", "github-hosted-runner")[:64]
    if explicit:
        return "local-dev"
    return "local-dev"
