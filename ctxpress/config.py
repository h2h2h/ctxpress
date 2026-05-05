"""Configuration loading & validation.

YAML file is optional — every field has a sensible default. CLI flags can
override individual values; environment variables are not read directly here
(the CLI handles those).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator


class ListenConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 5757

    @field_validator("port")
    @classmethod
    def _port_range(cls, v: int) -> int:
        if not (1 <= v <= 65535):
            raise ValueError(f"invalid port: {v}")
        return v


class UpstreamConfig(BaseModel):
    url: str = "https://api.anthropic.com"
    timeout_s: float = 600.0

    @field_validator("url")
    @classmethod
    def _strip_trailing(cls, v: str) -> str:
        return v.rstrip("/")


class TokenCounterConfig(BaseModel):
    type: Literal["tiktoken", "estimate"] = "tiktoken"
    fallback: Literal["estimate"] = "estimate"


class PersistConfig(BaseModel):
    enabled: bool = False
    path: str = "~/.ctxpress/store.db"
    scrub_secrets: bool = True
    warmup_events: int = 1000


class ObserveConfig(BaseModel):
    max_requests_in_memory: int = 1000
    persist: PersistConfig = Field(default_factory=PersistConfig)


class TUIConfig(BaseModel):
    enabled: bool = True
    refresh_hz: int = 10


class ContextWindowConfig(BaseModel):
    """How many tokens to treat as the model's context window for the budget bar.

    `default` is the fallback; `per_model_prefix` lets users override per
    model id (matched by case-insensitive prefix).
    """

    default: int = 200_000
    per_model_prefix: dict[str, int] = Field(default_factory=dict)


class Config(BaseModel):
    listen: ListenConfig = Field(default_factory=ListenConfig)
    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    token_counter: TokenCounterConfig = Field(default_factory=TokenCounterConfig)
    observe: ObserveConfig = Field(default_factory=ObserveConfig)
    tui: TUIConfig = Field(default_factory=TUIConfig)
    context_window: ContextWindowConfig = Field(default_factory=ContextWindowConfig)
    log_level: str = "INFO"


def load_config(path: str | Path | None) -> Config:
    if path is None:
        return Config()
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"config file not found: {p}")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, dict):
        raise ValueError(f"config root must be a mapping, got {type(raw).__name__}")
    return Config(**raw)
