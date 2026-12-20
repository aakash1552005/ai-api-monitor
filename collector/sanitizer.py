"""Secret scrubbing helpers for failure artifacts uploaded to GitHub Actions."""

from __future__ import annotations

import re

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(Bearer\s+)[A-Za-z0-9._\-]+", re.IGNORECASE), r"\1[REDACTED]"),
    (re.compile(r"AIza[0-9A-Za-z\-_]{20,}"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"gsk_[0-9A-Za-z]{20,}"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"sk-or-v1-[0-9A-Za-z]{20,}"), "[REDACTED_OPENROUTER_KEY]"),
)

_SENSITIVE_HEADER_KEYS = frozenset(
    {
        "authorization",
        "x-api-key",
        "x-goog-api-key",
        "cookie",
        "set-cookie",
    }
)


def scrub_text(text: str, explicit_secrets: list[str] | None = None, max_chars: int = 8192) -> str:
    """Scrub API keys and common credential prefixes before artifact serialization."""
    clean = text[:max_chars]
    for secret in explicit_secrets or []:
        if secret:
            clean = clean.replace(secret, "[REDACTED_ENV_SECRET]")
    for pattern, replacement in _SECRET_PATTERNS:
        clean = pattern.sub(replacement, clean)
    return clean


def scrub_headers(
    headers: dict[str, str],
    explicit_secrets: list[str] | None = None,
) -> dict[str, str]:
    """Return headers with credential values replaced by [REDACTED]."""
    redacted: dict[str, str] = {}
    for key, val in headers.items():
        if key.lower() in _SENSITIVE_HEADER_KEYS:
            redacted[key] = "[REDACTED]"
        else:
            redacted[key] = scrub_text(val, explicit_secrets, max_chars=512)
    return redacted
