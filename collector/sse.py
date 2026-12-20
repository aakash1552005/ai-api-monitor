"""Normalized Server-Sent Events (SSE) parser for OpenAI-compatible and Gemini native streams.

Prevents false TTFT spikes caused by keepalive comments, empty initial deltas,
or role-only metadata chunks before the first actual generated text token arrives.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal


@dataclass(frozen=True)
class ParsedSSEDelta:
    """Normalized representation of a single SSE data payload."""

    text: str
    resolved_model_id: str | None = None
    is_done: bool = False
    error_code: int | None = None
    error_message: str | None = None


def _extract_openai_delta(payload: dict[str, Any]) -> ParsedSSEDelta:
    model = payload.get("model")
    resolved_model = model if isinstance(model, str) and model else None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    first_choice = choices[0]
    if not isinstance(first_choice, dict):
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    delta = first_choice.get("delta")
    if not isinstance(delta, dict):
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    content = delta.get("content")
    text = content if isinstance(content, str) else ""
    return ParsedSSEDelta(text=text, resolved_model_id=resolved_model)


def _extract_gemini_delta(payload: dict[str, Any]) -> ParsedSSEDelta:
    model_version = payload.get("modelVersion")
    resolved_model = model_version if isinstance(model_version, str) and model_version else None
    candidates = payload.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    first_cand = candidates[0]
    if not isinstance(first_cand, dict):
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    content = first_cand.get("content")
    if not isinstance(content, dict):
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    parts = content.get("parts")
    if not isinstance(parts, list):
        return ParsedSSEDelta(text="", resolved_model_id=resolved_model)
    texts: list[str] = []
    for part in parts:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            # Ignore thought-only parts if a reasoning fallback ever gets configured accidentally.
            if part.get("thought") is True:
                continue
            texts.append(part["text"])
    return ParsedSSEDelta(text="".join(texts), resolved_model_id=resolved_model)


_PROTOCOL_EXTRACTORS: dict[str, Callable[[dict[str, Any]], ParsedSSEDelta]] = {
    "openai_sse": _extract_openai_delta,
    "gemini_sse": _extract_gemini_delta,
}


def parse_sse_line(
    raw_line: str,
    protocol: Literal["openai_sse", "gemini_sse"],
) -> ParsedSSEDelta | None:
    """Parse one raw SSE line; returns None for comments, non-data frames, or blank lines."""
    line = raw_line.strip()
    if not line or line.startswith(":"):
        return None
    if not line.startswith("data:"):
        return None
    data_str = line[5:].strip()
    if not data_str:
        return None
    if data_str == "[DONE]":
        return ParsedSSEDelta(text="", is_done=True)
    payload = json.loads(data_str)
    if not isinstance(payload, dict):
        return None
    err_obj = payload.get("error")
    if isinstance(err_obj, dict):
        raw_code = err_obj.get("code")
        err_code = int(raw_code) if isinstance(raw_code, int) else None
        raw_msg = err_obj.get("message")
        err_msg = str(raw_msg) if raw_msg is not None else "Upstream SSE error"
        return ParsedSSEDelta(text="", error_code=err_code, error_message=err_msg)
    extractor = _PROTOCOL_EXTRACTORS[protocol]
    return extractor(payload)


class SSEStreamAccumulator:
    """Stateful accumulator tracking true non-empty TTFT across SSE lines."""

    def __init__(
        self,
        protocol: Literal["openai_sse", "gemini_sse"],
        start_time_s: float,
        clock: Callable[[], float],
    ) -> None:
        self.protocol = protocol
        self.start_time_s = start_time_s
        self.clock = clock
        self.first_token_time_s: float | None = None
        self.resolved_model_id: str | None = None
        self.chunks: list[str] = []
        self.raw_lines: list[str] = []
        self.raw_chars: int = 0
        self.stream_error_code: int | None = None
        self.stream_error_message: str | None = None
        self.sse_events_seen: int = 0
        self.parse_errors: int = 0

    def feed_line(self, raw_line: str) -> bool:
        """Consume one SSE line; returns True if [DONE] sentinel was observed."""
        if raw_line.strip() and self.raw_chars < 4096:
            snippet = raw_line[: 4096 - self.raw_chars]
            self.raw_lines.append(snippet)
            self.raw_chars += len(snippet) + 1

        try:
            delta = parse_sse_line(raw_line, self.protocol)
        except json.JSONDecodeError:
            self.parse_errors += 1
            return False

        if delta is None:
            return False

        self.sse_events_seen += 1
        if delta.error_message and self.stream_error_message is None:
            self.stream_error_code = delta.error_code
            self.stream_error_message = delta.error_message
        if delta.resolved_model_id and not self.resolved_model_id:
            self.resolved_model_id = delta.resolved_model_id
        if delta.is_done:
            return True
        if delta.text:
            # Measure TTFT strictly on first non-empty visible content token.
            if self.first_token_time_s is None:
                self.first_token_time_s = self.clock()
            self.chunks.append(delta.text)
        return False

    @property
    def raw_excerpt(self) -> str:
        """Return bounded raw SSE frames for scrubbed failure artifact debugging."""
        return "\n".join(self.raw_lines)

    @property
    def text(self) -> str:
        """Return concatenated generated content."""
        return "".join(self.chunks)

    @property
    def ttft_ms(self) -> float | None:
        """Return latency in ms until first non-empty text token, or None if none arrived."""
        if self.first_token_time_s is None:
            return None
        return round((self.first_token_time_s - self.start_time_s) * 1000.0, 2)
