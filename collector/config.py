"""Configuration loader and Pydantic validation for models.yaml."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field


class ProbeSettings(BaseModel):
    """Global probe constraints honoring free-tier quotas and strict retry bounds."""

    max_tokens: int = Field(ge=8, le=256)
    temperature: float = Field(ge=0.0, le=1.0)
    request_timeout_sec: float = Field(ge=2.0, le=60.0)
    max_429_retries: int = Field(default=0, ge=0, le=0)
    max_network_retries: int = Field(ge=0, le=2)
    system_prompt: str = Field(min_length=1)
    user_prompt: str = Field(min_length=1)


class ProviderConfig(BaseModel):
    """Per-provider endpoint, protocol adapter, and list-price reference metadata."""

    display_name: str
    protocol: Literal["openai_sse", "gemini_sse"]
    model_id: str
    endpoint_template: str
    env_key: str
    list_price_input_per_1m: float = Field(ge=0.0)
    list_price_output_per_1m: float = Field(ge=0.0)
    extra_body: dict[str, Any] = Field(default_factory=dict)

    def build_url(self) -> str:
        """Render the endpoint URL without embedding API keys in the query string."""
        return self.endpoint_template.format(model_id=self.model_id)


class MonitorConfig(BaseModel):
    """Validated root structure loaded from models.yaml."""

    probe: ProbeSettings
    providers: dict[Literal["gemini", "groq", "openrouter"], ProviderConfig]


def load_config(path: Path | str = "models.yaml") -> MonitorConfig:
    """Load and validate models.yaml from disk."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return MonitorConfig.model_validate(raw)
