"""Configuration loading & validation.

YAML file is optional — every field has a sensible default. CLI flags can
override individual values; environment variables are not read directly here
(the CLI handles those).
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator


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
    trust_env: bool = False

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
    response_text_max_chars: int = 200_000

    @field_validator("response_text_max_chars")
    @classmethod
    def _non_negative_response_text_max_chars(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"response_text_max_chars must be non-negative, got {v}")
        return v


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


class SummaryConfig(BaseModel):
    enabled: bool = False
    provider: Literal["static", "anthropic", "openai-compatible", "deepseek"] = "static"
    model: str = "static-summary-v1"
    api_key_env: str | None = None
    base_url: str | None = None
    eager_threshold: float = 0.50
    max_concurrent: int = 3
    protected_recent_atoms: int = 6
    cache_scope: Literal["store"] = "store"
    daily_budget_usd: float = 1.0
    timeout_s: float = 30.0
    trust_env: bool = False

    @field_validator("base_url")
    @classmethod
    def _strip_base_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.rstrip("/")
        if not stripped:
            raise ValueError("base_url must not be empty")
        return stripped

    @field_validator("eager_threshold")
    @classmethod
    def _threshold_range(cls, v: float) -> float:
        if not (0.0 < v <= 1.0):
            raise ValueError(f"threshold must be in (0, 1], got {v}")
        return v

    @field_validator("max_concurrent")
    @classmethod
    def _positive_concurrency(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"max_concurrent must be positive, got {v}")
        return v

    @field_validator("protected_recent_atoms")
    @classmethod
    def _non_negative_recent_atoms(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"protected_recent_atoms must be non-negative, got {v}")
        return v

    @field_validator("daily_budget_usd")
    @classmethod
    def _non_negative_budget(cls, v: float) -> float:
        if v < 0.0:
            raise ValueError(f"daily_budget_usd must be non-negative, got {v}")
        return v

    @field_validator("timeout_s")
    @classmethod
    def _positive_timeout(cls, v: float) -> float:
        if v <= 0.0:
            raise ValueError(f"timeout_s must be positive, got {v}")
        return v


class HumanFeedbackConfig(BaseModel):
    use_human_summaries: bool = True


class BlocksConfig(BaseModel):
    summarizer: SummaryConfig = Field(default_factory=SummaryConfig)
    human_feedback: HumanFeedbackConfig = Field(default_factory=HumanFeedbackConfig)


class MemoryEmbeddingConfig(BaseModel):
    provider: Literal["hashing", "sentence-transformers"] = "hashing"
    model: str = "hashing-embedding-v1"
    model_path: str | None = None
    device: str | None = None
    dim: int = 128
    normalize: bool = True

    @field_validator("model_path", "device")
    @classmethod
    def _strip_optional_string(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.strip()
        if not stripped:
            raise ValueError("value must not be empty")
        return stripped

    @field_validator("dim")
    @classmethod
    def _positive_dim(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"dim must be positive, got {v}")
        return v


class MemoryLLMConfig(BaseModel):
    provider: Literal["static", "openai-compatible", "deepseek"] = "static"
    model: str = "static-memory-v1"
    api_key_env: str | None = None
    base_url: str | None = None
    timeout_s: float = 30.0
    max_concurrent: int = 2
    trust_env: bool = False

    @field_validator("base_url")
    @classmethod
    def _strip_base_url(cls, v: str | None) -> str | None:
        if v is None:
            return None
        stripped = v.rstrip("/")
        if not stripped:
            raise ValueError("base_url must not be empty")
        return stripped

    @field_validator("timeout_s")
    @classmethod
    def _positive_timeout(cls, v: float) -> float:
        if v <= 0.0:
            raise ValueError(f"timeout_s must be positive, got {v}")
        return v

    @field_validator("max_concurrent")
    @classmethod
    def _positive_concurrency(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"max_concurrent must be positive, got {v}")
        return v


class MemorySegmentationConfig(BaseModel):
    mi_quantile: float = 0.35
    boundary_threshold: float = 0.75
    max_prompt_chars: int = 6000
    event_summary_refresh_turn_interval: int = 4
    hybrid_mi_weight: float = 0.70
    hybrid_keyword_weight: float = 0.30
    closed_event_policy: Literal["stable", "mutable"] = "stable"
    lookahead_turns: int = 2
    allow_runtime_closed_event_repair: bool = False

    @field_validator("mi_quantile", "boundary_threshold")
    @classmethod
    def _probability_range(cls, v: float) -> float:
        if not (0.0 < v <= 1.0):
            raise ValueError(f"value must be in (0, 1], got {v}")
        return v

    @field_validator("hybrid_mi_weight", "hybrid_keyword_weight")
    @classmethod
    def _non_negative_hybrid_weight(cls, v: float) -> float:
        if v < 0.0:
            raise ValueError(f"hybrid weights must be non-negative, got {v}")
        return v

    @model_validator(mode="after")
    def _hybrid_weights_must_have_signal(self):
        if self.hybrid_mi_weight + self.hybrid_keyword_weight <= 0.0:
            raise ValueError("at least one hybrid boundary score weight must be positive")
        return self

    @field_validator("max_prompt_chars")
    @classmethod
    def _positive_prompt_chars(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"max_prompt_chars must be positive, got {v}")
        return v

    @field_validator("event_summary_refresh_turn_interval")
    @classmethod
    def _positive_summary_refresh_interval(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(
                f"event_summary_refresh_turn_interval must be positive, got {v}"
            )
        return v

    @field_validator("lookahead_turns")
    @classmethod
    def _non_negative_lookahead_turns(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"lookahead_turns must be non-negative, got {v}")
        return v


class MemoryRelationConfig(BaseModel):
    enabled: bool = True
    candidate_top_k: int = 8
    llm_top_k: int = 3
    weak_threshold: float = 0.55
    llm_threshold: float = 0.72
    auto_apply_threshold: float = 0.86
    summary_similarity_weight: float = 0.65
    tag_overlap_weight: float = 0.25
    structured_overlap_weight: float = 0.10
    max_relation_hops: int = 1
    max_related_events_per_seed: int = 3
    max_total_related_events: int = 10

    @field_validator("candidate_top_k", "llm_top_k", "max_related_events_per_seed")
    @classmethod
    def _positive_relation_int(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"relation integer values must be positive, got {v}")
        return v

    @field_validator("max_relation_hops", "max_total_related_events")
    @classmethod
    def _non_negative_relation_int(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"relation integer values must be non-negative, got {v}")
        return v

    @field_validator("weak_threshold", "llm_threshold", "auto_apply_threshold")
    @classmethod
    def _relation_threshold_range(cls, v: float) -> float:
        if not (0.0 <= v <= 1.0):
            raise ValueError(f"relation thresholds must be in [0, 1], got {v}")
        return v

    @field_validator(
        "summary_similarity_weight",
        "tag_overlap_weight",
        "structured_overlap_weight",
    )
    @classmethod
    def _non_negative_relation_weight(cls, v: float) -> float:
        if v < 0.0:
            raise ValueError(f"relation weights must be non-negative, got {v}")
        return v

    @model_validator(mode="after")
    def _relation_weights_must_have_signal(self):
        total = (
            self.summary_similarity_weight
            + self.tag_overlap_weight
            + self.structured_overlap_weight
        )
        if total <= 0.0:
            raise ValueError("at least one relation scoring weight must be positive")
        if self.llm_threshold < self.weak_threshold:
            raise ValueError("llm_threshold must be >= weak_threshold")
        if self.auto_apply_threshold < self.llm_threshold:
            raise ValueError("auto_apply_threshold must be >= llm_threshold")
        return self


class MemoryRetrievalConfig(BaseModel):
    anchor_top_k: int = 10
    expansion_window: int = 3
    fusion_alpha: float = 0.70
    event_top_k: int = 10
    turn_rerank_enabled: bool = False
    turn_top_k: int = 40
    rrf_k: int = 60

    @field_validator("anchor_top_k", "event_top_k", "turn_top_k", "rrf_k")
    @classmethod
    def _positive_top_k(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"retrieval positive integer values must be positive, got {v}")
        return v

    @field_validator("expansion_window")
    @classmethod
    def _non_negative_window(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"expansion_window must be non-negative, got {v}")
        return v

    @field_validator("fusion_alpha")
    @classmethod
    def _alpha_range(cls, v: float) -> float:
        if not (0.0 <= v <= 1.0):
            raise ValueError(f"fusion_alpha must be in [0, 1], got {v}")
        return v


class MemoryConfig(BaseModel):
    enabled: bool = False
    run_after_turns: int = 2
    embedding: MemoryEmbeddingConfig = Field(default_factory=MemoryEmbeddingConfig)
    llm: MemoryLLMConfig = Field(default_factory=MemoryLLMConfig)
    segmentation: MemorySegmentationConfig = Field(default_factory=MemorySegmentationConfig)
    retrieval: MemoryRetrievalConfig = Field(default_factory=MemoryRetrievalConfig)
    relations: MemoryRelationConfig = Field(default_factory=MemoryRelationConfig)

    @field_validator("run_after_turns")
    @classmethod
    def _positive_run_after_turns(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"run_after_turns must be positive, got {v}")
        return v


class ModeConfig(BaseModel):
    default: Literal["transparent", "auto", "hitl"] = "transparent"


class AutoConfig(BaseModel):
    enabled: bool = False
    threshold_soft: float = 0.70
    threshold_hard: float = 0.85
    assembly_threshold: float = 0.50
    allow_l2_summary: bool = False
    l2_timeout_s: float = 3.0
    memory_retrieval_enabled: bool = True
    memory_retrieval_timeout_s: float = 3.0
    memory_assembly_max_tokens: int = 8192
    memory_assembly_safety_margin_tokens: int = 1024
    memory_recent_full_turns: int = 6
    compression_path_enabled: bool = True
    managed_context_window_tokens: int = 0
    compression_soft_threshold: float | None = None
    compression_hard_threshold: float = 0.95
    compression_cache_defer_enabled: bool = False
    compression_cache_ttl_s: int = 300
    compression_allow_fallback_summaries: bool = False
    replacement_no_savings_policy: Literal["fallback", "allow_within_managed_window"] = (
        "allow_within_managed_window"
    )
    memory_card_min_score: float = 0.0
    memory_context_coverage_filter_enabled: bool = True
    max_memory_growth_tokens: int = 4096
    replacement_assembly_enabled: bool = True
    legacy_manifest_assembly_enabled: bool = False
    internal_detail_tools_enabled: bool = False
    detail_tool_turn_list_threshold: int = 80
    # Backward-compatible spelling from early Phase 3 architecture notes.
    use_llm_summary: bool = False

    @field_validator("threshold_soft", "threshold_hard", "assembly_threshold")
    @classmethod
    def _threshold_range(cls, v: float) -> float:
        if not (0.0 < v <= 1.0):
            raise ValueError(f"threshold must be in (0, 1], got {v}")
        return v

    @field_validator("l2_timeout_s")
    @classmethod
    def _positive_l2_timeout(cls, v: float) -> float:
        if v <= 0.0:
            raise ValueError(f"l2_timeout_s must be positive, got {v}")
        return v

    @field_validator("memory_retrieval_timeout_s")
    @classmethod
    def _positive_memory_timeout(cls, v: float) -> float:
        if v <= 0.0:
            raise ValueError(f"memory_retrieval_timeout_s must be positive, got {v}")
        return v

    @field_validator("memory_assembly_max_tokens")
    @classmethod
    def _positive_memory_budget(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"memory_assembly_max_tokens must be positive, got {v}")
        return v

    @field_validator("memory_assembly_safety_margin_tokens")
    @classmethod
    def _non_negative_memory_margin(cls, v: int) -> int:
        if v < 0:
            raise ValueError(
                f"memory_assembly_safety_margin_tokens must be non-negative, got {v}"
            )
        return v

    @field_validator("memory_recent_full_turns")
    @classmethod
    def _non_negative_memory_recent_turns(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"memory_recent_full_turns must be non-negative, got {v}")
        return v

    @field_validator("managed_context_window_tokens", "compression_cache_ttl_s", "max_memory_growth_tokens")
    @classmethod
    def _non_negative_auto_integer(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"value must be non-negative, got {v}")
        return v

    @field_validator("compression_soft_threshold")
    @classmethod
    def _optional_threshold_range(cls, v: float | None) -> float | None:
        if v is None:
            return None
        if not (0.0 < v <= 1.0):
            raise ValueError(f"threshold must be in (0, 1], got {v}")
        return v

    @field_validator("compression_hard_threshold")
    @classmethod
    def _compression_hard_threshold_range(cls, v: float) -> float:
        if not (0.0 < v <= 1.0):
            raise ValueError(f"threshold must be in (0, 1], got {v}")
        return v

    @field_validator("memory_card_min_score")
    @classmethod
    def _non_negative_memory_card_min_score(cls, v: float) -> float:
        if v < 0.0:
            raise ValueError(f"memory_card_min_score must be non-negative, got {v}")
        return v

    @field_validator("detail_tool_turn_list_threshold")
    @classmethod
    def _positive_detail_tool_threshold(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"detail_tool_turn_list_threshold must be positive, got {v}")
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
    manual_only: bool = True
    memory_builder_enabled: bool = True
    hold_timeout_seconds: int = 180
    ping_interval_seconds: int = 30

    @field_validator("hold_timeout_seconds", "ping_interval_seconds")
    @classmethod
    def _positive_int(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"must be a positive integer, got {v}")
        return v


class LoggingConfig(BaseModel):
    file_enabled: bool = True
    file_path: str = "~/.ctxpress/logs/ctxpress.log"
    file_max_bytes: int = 5_000_000
    file_backup_count: int = 3

    @field_validator("file_path")
    @classmethod
    def _non_empty_file_path(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("file_path must not be empty")
        return v

    @field_validator("file_max_bytes")
    @classmethod
    def _positive_file_max_bytes(cls, v: int) -> int:
        if v <= 0:
            raise ValueError(f"file_max_bytes must be positive, got {v}")
        return v

    @field_validator("file_backup_count")
    @classmethod
    def _non_negative_backup_count(cls, v: int) -> int:
        if v < 0:
            raise ValueError(f"file_backup_count must be non-negative, got {v}")
        return v


class Config(BaseModel):
    model_config = {"extra": "ignore"}

    listen: ListenConfig = Field(default_factory=ListenConfig)
    upstream: UpstreamConfig = Field(default_factory=UpstreamConfig)
    token_counter: TokenCounterConfig = Field(default_factory=TokenCounterConfig)
    observe: ObserveConfig = Field(default_factory=ObserveConfig)
    context_window: ContextWindowConfig = Field(default_factory=ContextWindowConfig)
    blocks: BlocksConfig = Field(default_factory=BlocksConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    mode: ModeConfig = Field(default_factory=ModeConfig)
    auto: AutoConfig = Field(default_factory=AutoConfig)
    hitl: HitlConfig = Field(default_factory=HitlConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    log_level: str = "INFO"


def validate_persistence_gate(cfg: Config) -> None:
    needs_persist = (
        cfg.mode.default in ("auto", "hitl")
        or cfg.auto.enabled
        or cfg.hitl.enabled
        or cfg.memory.enabled
    )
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
