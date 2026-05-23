from __future__ import annotations

from ctxpress.proxy.auto_policy import choose_auto_context_state


def test_auto_context_policy_transports_when_context_window_unknown() -> None:
    decision = choose_auto_context_state(
        raw_payload_tokens=10_000,
        context_window=0,
        assembly_threshold=0.5,
        index_state="caught_up",
    )

    assert decision.state == "transport"
    assert decision.reason == "context_window_unknown"


def test_auto_context_policy_transports_below_token_threshold_without_index() -> None:
    decision = choose_auto_context_state(
        raw_payload_tokens=9_999,
        context_window=20_000,
        assembly_threshold=0.5,
        index_state="indexing",
    )

    assert decision.state == "transport"
    assert decision.reason == "below_token_threshold"
    assert decision.threshold_tokens == 10_000


def test_auto_context_policy_transports_when_index_not_caught_up() -> None:
    decision = choose_auto_context_state(
        raw_payload_tokens=10_000,
        context_window=20_000,
        assembly_threshold=0.5,
        index_state="indexing",
    )

    assert decision.state == "transport"
    assert decision.reason == "index_indexing"


def test_auto_context_policy_assembles_when_threshold_met_and_index_caught_up() -> None:
    decision = choose_auto_context_state(
        raw_payload_tokens=10_000,
        context_window=20_000,
        assembly_threshold=0.5,
        index_state="caught_up",
    )

    assert decision.state == "context_assembly"
    assert decision.reason == "token_threshold_met"


def test_auto_context_policy_can_use_turn_threshold_for_temporary_testing() -> None:
    decision = choose_auto_context_state(
        raw_payload_tokens=10,
        context_window=20_000,
        assembly_threshold=0.5,
        index_state="caught_up",
        current_turn_count=3,
        turn_threshold=2,
    )

    assert decision.state == "context_assembly"
    assert decision.reason == "turn_threshold_met"
    assert decision.trigger == "turn_threshold"


def test_auto_context_policy_turn_threshold_waits_until_more_than_threshold() -> None:
    decision = choose_auto_context_state(
        raw_payload_tokens=20_000,
        context_window=20_000,
        assembly_threshold=0.5,
        index_state="caught_up",
        current_turn_count=2,
        turn_threshold=2,
    )

    assert decision.state == "transport"
    assert decision.reason == "below_turn_threshold"
