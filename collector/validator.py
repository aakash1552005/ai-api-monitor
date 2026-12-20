"""Strict structured-output validator for AI API Monitor probes."""

from __future__ import annotations

import json

from pydantic import ValidationError

from collector.models import ProbePayload


def validate_probe_json(raw_text: str) -> tuple[bool, str | None]:
    """Validate that the model returned pure strict JSON matching ProbePayload.

    Markdown code fences or extra prose fail validation intentionally so
    structured-output format drift under HTTP 200 is caught accurately.
    """
    stripped = raw_text.strip()
    if not stripped:
        return False, "Empty response text"
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError as exc:
        return False, f"Invalid JSON: {exc.msg}"

    try:
        ProbePayload.model_validate(parsed)
    except ValidationError as exc:
        first_err = exc.errors()[0]["msg"] if exc.errors() else "Schema mismatch"
        return False, f"Schema validation failed: {first_err}"

    return True, None
