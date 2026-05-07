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


class ContextWindowConfig(BaseModel):
    """How many tokens to treat as the model's context window for the budget bar.

    `default` is the fallback; `per_model_prefix` lets users override per
    model id (matched by case-insensitive prefix).
    """

    default: int = 200_000
    per_model_prefix: dict[str, int] = Field(default_factory=dict)


class ModeConfig(BaseModel):
    default: Literal["transparent", "auto", "hitl"] = "transparent"


class AutoConfig(BaseModel):
    enabled: bool = False
    threshold_soft: float = 0.70
    threshold_hard: float = 0.85
    use_llm_summary: bool = False

    @field_validator("threshold_soft", "threshold_hard")
    @classmethod
    def _threshold_range(cls, v: float) -> float:
        if not (0.0 < v <= 1.0):
            raise ValueError(f"threshold must be in (0, 1], got {v}")
        return v


class HitlTriggerConfig(BaseModel):
    threshold: float = 0.70
    manual_hold_next: bool = True

    @field_validator("threshold")
    @classmethod
    def _threshold_range(cls, v: float) -> float:
        if not (0.0 < v <= 1.0):
            raise ValueError(f"threshold must be in (0, 1], got {v}")
        return v


class HitlConfig(BaseModel):
    enabled: bool = False
    trigger: HitlTriggerConfig = Field(default_factory=HitlTriggerConfig)
    hold_timeout_seconds: int = 180
    ping_interval_seconds: int = 30

    @field_validator("hold_timeout_seconds", "ping_interval_seconds")
    @classmethod
    def _positive_int(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"must be a positive integer, got {v}")
        return v


class Config(BaseModel):
    model_config = {"extra": "ignore"}

    listen: ListenConfig = Field(default_factory=ListenConfig)
    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    token_counter: TokenCounterConfig = Field(default_factory=TokenCounterConfig)
    observe: ObserveConfig = Field(default_factory=ObserveConfig)
    context_window: ContextWindowConfig = Field(default_factory=ContextWindowConfig)
    mode: ModeConfig = Field(default_factory=ModeConfig)
    auto: AutoConfig = Field(default_factory=AutoConfig)
    hitl: HitlConfig = Field(default_factory=HitlConfig)
    log_level: str = "INFO"


def validate_persistence_gate(cfg: Config) -> None:
    needs_persist = cfg.mode.default in ("auto", "hitl") or cfg.auto.enabled or cfg.hitl.enabled
    if needs_persist and not cfg.observe.persist.enabled:
        raise ValueError(
            "auto/hitl requires observe.persist.enabled=true so original "
            "Layer 0 payloads remain recoverable. "
            "Set observe.persist.enabled=true or use transparent mode."
        )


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
