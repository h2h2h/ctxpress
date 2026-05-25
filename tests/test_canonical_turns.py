from __future__ import annotations

from ctxpress.memory.canonical_turns import (
    canonical_turn_from_request,
    canonical_turn_with_response,
)


def test_anthropic_request_extracts_current_user_and_tool_outline() -> None:
    body = {
        "model": "claude-sonnet-4",
        "messages": [
            {"role": "user", "content": "old question"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "Read",
                        "input": {"path": "ctxpress/store/sqlite.py"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": "sqlite contents",
                    }
                ],
            },
            {"role": "assistant", "content": "I read sqlite."},
            {"role": "user", "content": "Implement phase 2."},
        ],
    }

    turn = canonical_turn_from_request(
        turn_id="req-1",
        session_id="sess-1",
        turn_index=0,
        timestamp=1.0,
        provider_format="anthropic",
        raw_body=body,
    )

    assert turn.user_text == "Implement phase 2."
    assert "tool_use Read (toolu_1)" in turn.tool_outline
    assert "tool_result sqlite contents (toolu_1)" in turn.tool_outline
    assert turn.source_refs
    assert turn.metadata["provider_format"] == "anthropic"
    assert turn.content_hash


def test_openai_request_extracts_last_user_text_blocks() -> None:
    body = {
        "model": "gpt-4o",
        "messages": [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "old"},
            {
                "role": "user",
                "content": [{"type": "text", "text": "Use the new memory model."}],
            },
        ],
    }

    turn = canonical_turn_from_request(
        turn_id="req-2",
        session_id="sess-1",
        turn_index=1,
        timestamp=2.0,
        provider_format="openai-chat",
        raw_body=body,
    )

    assert turn.user_text == "Use the new memory model."
    assert turn.tool_outline == ""
    assert turn.source_refs


def test_openai_request_extracts_tool_call_outline_and_skips_tool_result_user() -> None:
    body = {
        "model": "gpt-4o",
        "messages": [
            {"role": "user", "content": "Investigate the failing test."},
            {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "pytest", "arguments": "{}"},
                    }
                ],
            },
            {
                "role": "tool",
                "tool_call_id": "call_1",
                "content": "FAILED tests/test_user.py::test_flow",
            },
        ],
    }

    turn = canonical_turn_from_request(
        turn_id="req-openai-tool",
        session_id="sess-1",
        turn_index=2,
        timestamp=3.0,
        provider_format="openai-chat",
        raw_body=body,
    )

    assert turn.user_text == "Investigate the failing test."
    assert "tool_use pytest (call_1)" in turn.tool_outline
    assert "tool_result FAILED tests/test_user.py::test_flow (call_1)" in turn.tool_outline


def test_canonical_hash_updates_when_response_is_attached() -> None:
    turn = canonical_turn_from_request(
        turn_id="req-3",
        session_id="sess-1",
        turn_index=2,
        timestamp=3.0,
        provider_format="anthropic",
        raw_body={"messages": [{"role": "user", "content": "hello"}]},
    )

    updated = canonical_turn_with_response(
        turn,
        assistant_text="hi there",
        response_id="resp-3",
        response_preview="hi",
        response_text_chars=8,
        response_text_truncated=False,
    )

    assert updated.assistant_text == "hi there"
    assert updated.response_id == "resp-3"
    assert updated.metadata["assistant_preview"] == "hi"
    assert updated.metadata["assistant_full_chars"] == 8
    assert updated.metadata["assistant_truncated"] is False
    assert updated.content_hash != turn.content_hash
