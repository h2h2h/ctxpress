"""Budget computation: used (upstream-truth preferred) and budget cap."""

from __future__ import annotations

from ctxpress import budget as budget_calc
from ctxpress.config import ContextWindowConfig
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    TokenUsage,
)
from ctxpress.store.memory import TurnRecord


def _analysis(total: int = 12000) -> PayloadAnalysis:
    return PayloadAnalysis(
        total_tokens=total,
        system_tokens=4000,
        tool_definitions_tokens=2000,
        history_messages_tokens=5000,
        current_message_tokens=1000,
        history_message_count=3,
        cache_hint=CacheHint(),
        tool_count=2,
    )


def _turn(
    *,
    model: str = "claude-sonnet-4-20250514",
    usage: TokenUsage | None = None,
) -> TurnRecord:
    return TurnRecord(
        request_id="r1",
        timestamp=1.0,
        duration_ms=10.0,
        model=model,
        format="anthropic",
        upstream_url="x",
        is_streaming=True,
        analysis=_analysis(),
        usage=usage,
        status_code=200,
        response_chars=0,
        response_preview="",
        error=None,
    )


# ----------------------------------------------------------------- used_tokens


def test_used_tokens_falls_back_to_estimate_without_usage():
    turn = _turn(usage=None)
    assert budget_calc.used_tokens(turn, turn.analysis) == 12000


def test_used_tokens_prefers_upstream_truth_when_available():
    """Tiktoken estimate (12k) is replaced by upstream's reported sum
    (input + cache_creation + cache_read)."""
    usage = TokenUsage(
        input_tokens=5000,
        output_tokens=80,
        cache_creation_input_tokens=500,
        cache_read_input_tokens=80000,
    )
    turn = _turn(usage=usage)
    assert budget_calc.used_tokens(turn, turn.analysis) == 85_500


def test_used_tokens_treats_all_zero_usage_as_unavailable():
    """If upstream usage was reported but every counter is zero, treat as
    'unavailable' and fall back to the estimate."""
    usage = TokenUsage()  # all zeros
    turn = _turn(usage=usage)
    assert budget_calc.used_tokens(turn, turn.analysis) == 12000


def test_used_tokens_zero_when_no_data():
    assert budget_calc.used_tokens(None, None) == 0


# --------------------------------------------------------------- context_window


def test_context_window_built_in_claude_default():
    turn = _turn(model="claude-sonnet-4-20250514")
    assert budget_calc.context_window(turn, ContextWindowConfig()) == 200_000


def test_context_window_built_in_gpt5_default():
    turn = _turn(model="gpt-5")
    assert budget_calc.context_window(turn, ContextWindowConfig()) == 400_000


def test_context_window_built_in_gpt41_default():
    turn = _turn(model="gpt-4.1-mini")
    assert budget_calc.context_window(turn, ContextWindowConfig()) == 1_000_000


def test_context_window_built_in_gemini_default():
    turn = _turn(model="gemini-2.5-pro")
    assert budget_calc.context_window(turn, ContextWindowConfig()) == 2_000_000


def test_context_window_user_override_wins():
    cfg = ContextWindowConfig(per_model_prefix={"claude-sonnet-4": 1_000_000})
    turn = _turn(model="claude-sonnet-4-5-20251101")
    assert budget_calc.context_window(turn, cfg) == 1_000_000


def test_context_window_more_specific_prefix_wins():
    cfg = ContextWindowConfig(
        per_model_prefix={
            "claude-": 100_000,
            "claude-sonnet-4-5": 500_000,
        }
    )
    turn = _turn(model="claude-sonnet-4-5-20251101")
    assert budget_calc.context_window(turn, cfg) == 500_000


def test_context_window_falls_back_to_config_default_for_unknown_model():
    turn = _turn(model="some-unknown-model")
    cfg = ContextWindowConfig(default=42_000)
    assert budget_calc.context_window(turn, cfg) == 42_000


def test_context_window_returns_default_when_turn_is_none():
    cfg = ContextWindowConfig(default=128_000)
    assert budget_calc.context_window(None, cfg) == 128_000


def test_context_window_source_config_override():
    cfg = ContextWindowConfig(per_model_prefix={"claude-": 300_000})
    turn = _turn(model="claude-sonnet-4")
    assert budget_calc.context_window_source(turn, cfg) == "config_override"


def test_context_window_source_model_heuristic():
    turn = _turn(model="claude-sonnet-4")
    assert budget_calc.context_window_source(turn, ContextWindowConfig()) == "model_heuristic"


def test_context_window_source_config_default():
    turn = _turn(model="some-unknown-model")
    assert budget_calc.context_window_source(turn, ContextWindowConfig()) == "config_default"


def test_used_source_provider_usage():
    usage = TokenUsage(input_tokens=100)
    turn = _turn(usage=usage)
    assert budget_calc.used_source(turn) == "provider_usage"


def test_used_source_estimate():
    turn = _turn(usage=None)
    assert budget_calc.used_source(turn) == "estimate"


def test_used_source_estimate_when_all_zero():
    turn = _turn(usage=TokenUsage())
    assert budget_calc.used_source(turn) == "estimate"


def test_token_usage_cache_hit_ratio_includes_fresh_input():
    usage = TokenUsage(
        input_tokens=30,
        cache_creation_input_tokens=10,
        cache_read_input_tokens=60,
    )
    assert abs(usage.cache_hit_ratio - 60 / 100) < 1e-9


def test_token_usage_cache_hit_ratio_zero_total():
    assert TokenUsage().cache_hit_ratio == 0.0
