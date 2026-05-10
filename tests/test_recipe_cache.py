from __future__ import annotations

from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef
from ctxpress.observe.events import TokenUsage
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.recipe.cache import (
    analyze_cache_risk,
    infer_cache_frontier,
    safe_rewrite_atom_ids,
)
from ctxpress.recipe.model import AtomId, Level
from ctxpress.recipe.model_registry import cache_price_for
from ctxpress.recipe.propose import propose_recipe


def _atom(
    atom_id: str,
    position: int,
    tokens: int,
    *,
    kind: AtomKind = AtomKind.ASSISTANT_MSG,
    protected: bool = False,
    path: str | None = None,
) -> Atom:
    json_path = path or f"/messages/{position}"
    return Atom(
        atom_id=AtomId(atom_id),
        content_hash=f"hash-{atom_id}",
        request_id="req-1",
        conversation_id=None,
        session_id="sess-1",
        position=position,
        raw_ref=RawRequestRef(request_id="req-1", json_paths=(json_path,)),
        json_paths=(json_path,),
        kind=kind,
        tokens=tokens,
        summary_l1=atom_id,
        protected=protected,
    )


def test_anthropic_system_cache_control_marks_prefix_breaking() -> None:
    raw = {
        "system": [
            {
                "type": "text",
                "text": "system",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "messages": [{"role": "user", "content": "later"}],
    }
    atoms = [
        _atom("sys", 0, 100, kind=AtomKind.SYSTEM_PROMPT, protected=True, path="/system"),
        _atom("later", 1, 200),
    ]

    report = analyze_cache_risk(
        raw,
        "anthropic",
        atoms,
        {AtomId("sys"): Level.L0_METADATA, AtomId("later"): Level.L4_STUB},
        "claude-sonnet-4",
    )

    risks = {risk.atom_id: risk for risk in report.operations}
    assert report.frontier.frontier_position == 0
    assert report.frontier.confidence == "high"
    assert risks[AtomId("sys")].risk == "breaking"
    assert risks[AtomId("sys")].invalidated_cached_tokens == 100
    assert risks[AtomId("sys")].estimated_extra_cost_usd == 100 * (3.75 - 0.30) / 1_000_000
    assert risks[AtomId("later")].risk == "safe"


def test_anthropic_message_cache_control_frontier() -> None:
    raw = {
        "messages": [
            {"role": "user", "content": "a"},
            {"role": "assistant", "content": "b", "cache_control": {"type": "ephemeral"}},
            {"role": "user", "content": "c"},
        ]
    }
    atoms = [
        _atom("a", 0, 100, path="/messages/0"),
        _atom("b", 1, 200, path="/messages/1"),
        _atom("c", 2, 300, path="/messages/2"),
    ]

    frontier = infer_cache_frontier(raw, "anthropic", atoms, "claude-sonnet-4")

    assert frontier.frontier_position == 1
    assert frontier.cached_tokens == 300
    assert safe_rewrite_atom_ids(raw, "anthropic", atoms, "claude-sonnet-4") == {AtomId("c")}


def test_anthropic_without_cache_control_is_safe_high_confidence() -> None:
    raw = {"messages": [{"role": "user", "content": "a"}]}
    atoms = [_atom("a", 0, 100, path="/messages/0")]

    report = analyze_cache_risk(
        raw,
        "anthropic",
        atoms,
        {AtomId("a"): Level.L4_STUB},
        "claude-sonnet-4",
    )

    assert report.frontier.frontier_position == -1
    assert report.operations[0].risk == "safe"
    assert report.operations[0].confidence == "high"


def test_openai_compatible_cache_hit_history_is_best_effort_medium() -> None:
    raw = {"messages": [{"role": "user", "content": "a"}]}
    atoms = [_atom("a", 0, 100), _atom("b", 1, 100), _atom("c", 2, 100)]
    usage = [TokenUsage(input_tokens=50, cache_read_input_tokens=150)]

    report = analyze_cache_risk(
        raw,
        "openai-chat",
        atoms,
        {AtomId("a"): Level.L4_STUB, AtomId("c"): Level.L4_STUB},
        "gpt-4.1-mini",
        usage,
    )

    risks = {risk.atom_id: risk for risk in report.operations}
    assert report.provider == "openai-compatible"
    assert report.frontier.frontier_position == 0
    assert report.frontier.confidence == "medium"
    assert risks[AtomId("a")].risk == "breaking"
    assert risks[AtomId("a")].confidence == "medium"
    assert risks[AtomId("c")].risk == "safe"


def test_deepseek_cache_hit_history_uses_deepseek_provider_and_price() -> None:
    raw = {"messages": [{"role": "user", "content": "a"}]}
    atoms = [_atom("a", 0, 100)]
    usage = [TokenUsage(input_tokens=50, cache_read_input_tokens=100)]

    report = analyze_cache_risk(
        raw,
        "openai-chat",
        atoms,
        {AtomId("a"): Level.L4_STUB},
        "deepseek-chat",
        usage,
    )

    assert report.provider == "deepseek"
    assert report.operations[0].risk == "breaking"
    assert report.operations[0].estimated_extra_cost_usd == 100 * (0.27 - 0.07) / 1_000_000


def test_openai_compatible_without_cache_signal_is_unknown() -> None:
    raw = {"messages": [{"role": "user", "content": "a"}]}
    atoms = [_atom("a", 0, 100)]

    report = analyze_cache_risk(
        raw,
        "openai-chat",
        atoms,
        {AtomId("a"): Level.L4_STUB},
        "gpt-4.1-mini",
        [],
    )

    assert report.frontier.confidence == "unknown"
    assert report.operations[0].risk == "unknown"
    assert report.operations[0].estimated_extra_cost_usd is None


def test_auto_proposal_respects_safe_eligible_atom_ids() -> None:
    atoms = [
        _atom("cached", 0, 10_000),
        _atom("safe", 1, 10_000),
        _atom("current", 2, 1_000, protected=True, kind=AtomKind.USER_MSG),
    ]

    levels = propose_recipe(
        atoms,
        context_window=15_000,
        counter=EstimateCounter(),
        threshold_hard=0.80,
        threshold_soft=0.50,
        protected_window=1,
        eligible_atom_ids={AtomId("safe")},
    )

    assert levels[AtomId("cached")] == Level.L3_FULL
    assert levels[AtomId("safe")] == Level.L4_STUB


def test_model_registry_returns_cache_delta_prices() -> None:
    assert cache_price_for("anthropic", "claude-sonnet-4") is not None
    assert cache_price_for("openai-compatible", "gpt-4.1-mini") is not None
    assert cache_price_for("deepseek", "deepseek-chat") is not None
