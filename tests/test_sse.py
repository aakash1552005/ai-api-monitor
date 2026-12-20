"""Tests for normalized SSE TTFT timing across OpenAI-compat and Gemini streams."""

from __future__ import annotations

import json

from collector.sse import SSEStreamAccumulator


def test_openai_sse_skips_empty_and_comment_deltas_before_first_token() -> None:
    times = iter([10.100, 10.520, 10.610])
    acc = SSEStreamAccumulator(
        protocol="openai_sse", start_time_s=10.000, clock=lambda: next(times)
    )

    # Comment keepalive and role-only metadata chunk must NOT start TTFT clock.
    assert acc.feed_line(": keepalive") is False
    assert acc.feed_line("") is False
    role_chunk = json.dumps(
        {"model": "llama-3.1-8b-instant", "choices": [{"delta": {"role": "assistant"}}]}
    )
    assert acc.feed_line(f"data: {role_chunk}") is False
    assert acc.feed_line('data: {"choices":[{"delta":{"content":""}}]}') is False
    assert acc.ttft_ms is None

    # First non-empty content delta starts TTFT (10.100 - 10.000 = 100.0 ms).
    first_chunk = json.dumps({"choices": [{"delta": {"content": '{"ok":'}}]})
    assert acc.feed_line(f"data: {first_chunk}") is False
    assert acc.ttft_ms == 100.0

    second_chunk = json.dumps(
        {"choices": [{"delta": {"content": 'true,"provider":"groq","ping":1}'}}]}
    )
    assert acc.feed_line(f"data: {second_chunk}") is False
    assert acc.feed_line("data: [DONE]") is True

    assert acc.resolved_model_id == "llama-3.1-8b-instant"
    assert acc.text == '{"ok":true,"provider":"groq","ping":1}'
    assert acc.ttft_ms == 100.0


def test_gemini_sse_ignores_thoughts_and_tracks_model_version() -> None:
    times = iter([2.450, 2.500])
    acc = SSEStreamAccumulator(protocol="gemini_sse", start_time_s=2.000, clock=lambda: next(times))

    # Thought part should not count as visible output token.
    thought_chunk = json.dumps(
        {
            "modelVersion": "gemini-3.5-flash-lite",
            "candidates": [{"content": {"parts": [{"text": "thinking...", "thought": True}]}}],
        }
    )
    assert acc.feed_line(f"data: {thought_chunk}") is False
    assert acc.ttft_ms is None

    # Real text part triggers TTFT cleanly.
    visible_chunk = json.dumps(
        {
            "modelVersion": "gemini-3.5-flash-lite",
            "candidates": [
                {"content": {"parts": [{"text": '{"ok":true,"provider":"gemini","ping":1}'}]}}
            ],
        }
    )
    assert acc.feed_line(f"data: {visible_chunk}") is False
    assert acc.ttft_ms == 450.0
    assert acc.resolved_model_id == "gemini-3.5-flash-lite"
    assert acc.text == '{"ok":true,"provider":"gemini","ping":1}'


def test_sse_accumulator_counts_malformed_json_gracefully() -> None:
    acc = SSEStreamAccumulator(protocol="openai_sse", start_time_s=0.0, clock=lambda: 0.1)
    assert acc.feed_line("data: {broken-json") is False
    assert acc.parse_errors == 1
    assert acc.ttft_ms is None


def test_openai_sse_captures_midstream_error_payload() -> None:
    acc = SSEStreamAccumulator(protocol="openai_sse", start_time_s=0.0, clock=lambda: 0.1)
    err_chunk = json.dumps({"error": {"message": "Key limit exceeded", "code": 402}})
    assert acc.feed_line(f"data: {err_chunk}") is False
    assert acc.stream_error_code == 402
    assert acc.stream_error_message == "Key limit exceeded"
    assert "Key limit exceeded" in acc.raw_excerpt
