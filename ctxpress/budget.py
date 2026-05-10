"""Computation of (used_tokens, budget_tokens) for the BudgetBar.

Centralized so the same logic powers the TUI display and any future tests
or reports without drifting.
"""

from __future__ import annotations

from ctxpress.config import ContextWindowConfig
from ctxpress.observe.events import PayloadAnalysis, TokenUsage
from ctxpress.store.memory import TurnRecord

# Built-in defaults — used only when ContextWindowConfig.per_model_prefix
# doesn't override and no exact match exists. Order matters: the first prefix
# that matches the model id (case-insensitive) wins, so put more specific
# prefixes ahead of more generic ones.
_BUILTIN_DEFAULTS: tuple[tuple[str, int], ...] = (
    # Anthropic
    ("claude-opus-4", 200_000),
    ("claude-sonnet-4", 200_000),
    ("claude-haiku-4", 200_000),
    ("claude-3-7-sonnet", 200_000),
    ("claude-3.7-sonnet", 200_000),
    ("claude-3-5-sonnet", 200_000),
    ("claude-3.5-sonnet", 200_000),
    ("claude-3-5-haiku", 200_000),
    ("claude-3.5-haiku", 200_000),
    ("claude-3-opus", 200_000),
    ("claude-3-haiku", 200_000),
    ("claude-", 200_000),
    # OpenAI
    ("gpt-5", 400_000),
    ("gpt-4.1", 1_000_000),
    ("gpt-4o", 128_000),
    ("gpt-4-turbo", 128_000),
    ("gpt-4", 128_000),
    ("gpt-3.5", 16_385),
    ("o4-mini", 200_000),
    ("o3-mini", 200_000),
    ("o3", 200_000),
    ("o1-mini", 128_000),
    ("o1", 200_000),
    # Google
    ("gemini-2.5", 2_000_000),
    ("gemini-2.0", 1_000_000),
    ("gemini-1.5", 1_000_000),
    ("gemini-", 1_000_000),
)


def used_tokens(turn: TurnRecord | None, analysis: PayloadAnalysis | None) -> int:
    """Prefer upstream truth (input + cache_create + cache_read) over our
    tiktoken-based estimate, which can drift 5-15% from Anthropic's real
    tokenizer.
    """
    usage: TokenUsage | None = turn.usage if turn else None
    if usage is not None and (
        usage.input_tokens or usage.cache_creation_input_tokens or usage.cache_read_input_tokens
    ):
        return (
            usage.input_tokens + usage.cache_creation_input_tokens + usage.cache_read_input_tokens
        )
    if analysis is not None:
        return analysis.total_tokens
    return 0


def context_window_for_model(
    model: str,
    cfg: ContextWindowConfig | None,
) -> int:
    """Resolve the budget cap from a model string (no TurnRecord needed)."""
    return _resolve_cw(model.lower(), cfg)


def context_window(
    turn: TurnRecord | None,
    cfg: ContextWindowConfig | None,
) -> int:
    """Resolve the budget cap.

    Priority: per-model override (config) → built-in model heuristic →
    config default → 200,000.
    """
    model_l = ((turn.model if turn else "") or "").lower()
    return _resolve_cw(model_l, cfg)


def _resolve_cw(model_l: str, cfg: ContextWindowConfig | None) -> int:

    # 1. User-configured per-model prefix override.
    if cfg is not None and cfg.per_model_prefix:
        # Sort longest-first so more specific prefixes win.
        for prefix, value in sorted(cfg.per_model_prefix.items(), key=lambda kv: -len(kv[0])):
            if model_l.startswith(prefix.lower()):
                return int(value)

    # 2. Built-in heuristic.
    if model_l:
        for prefix, value in _BUILTIN_DEFAULTS:
            if model_l.startswith(prefix):
                return value

    # 3. Config default → hard fallback.
    if cfg is not None and cfg.default > 0:
        return cfg.default
    return 200_000


def context_window_source(
    turn: TurnRecord | None,
    cfg: ContextWindowConfig | None,
) -> str:
    """Return how context_window was resolved: config_override / model_heuristic / config_default."""
    model = (turn.model if turn else "") or ""
    model_l = model.lower()
    if cfg is not None and cfg.per_model_prefix:
        for prefix in sorted(cfg.per_model_prefix, key=lambda k: -len(k)):
            if model_l.startswith(prefix.lower()):
                return "config_override"
    if model_l:
        for prefix, _ in _BUILTIN_DEFAULTS:
            if model_l.startswith(prefix):
                return "model_heuristic"
    return "config_default"


def used_source(turn: TurnRecord | None) -> str:
    """Return 'provider_usage' if upstream truth is available, else 'estimate'."""
    if turn is None or turn.usage is None:
        return "estimate"
    u = turn.usage
    if u.input_tokens or u.cache_creation_input_tokens or u.cache_read_input_tokens:
        return "provider_usage"
    return "estimate"


def used_breakdown(turn: TurnRecord | None) -> tuple[int, int, int]:
    """Return (cache_read, cache_create, fresh) for a turn's input tokens.

    fresh = input_tokens reported by upstream — these are the truly new
    (uncached) input tokens that count against the user's bill at full rate.
    """
    if turn is None or turn.usage is None:
        return 0, 0, 0
    u = turn.usage
    return u.cache_read_input_tokens, u.cache_creation_input_tokens, u.input_tokens
