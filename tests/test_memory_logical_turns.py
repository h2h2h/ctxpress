from __future__ import annotations

from ctxpress.memory.logical_turns import (
    current_user_turn,
    is_closed_logical_turn,
    payload_starts_logical_turn,
    user_intent_text,
    user_turn_metadata,
)
from ctxpress.memory.models import CanonicalTurn
from ctxpress.proxy.server import _completed_memory_turn_count


def test_payload_starts_logical_turn_for_plain_user_request() -> None:
    body = {"messages": [{"role": "user", "content": "implement the parser"}]}

    assert payload_starts_logical_turn(body)
    assert user_turn_metadata(body["messages"])["logical_turn_key"].startswith("0:")


def test_payload_does_not_start_logical_turn_for_openai_tool_continuation() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "implement the parser"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "grep", "arguments": "{}"},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_1", "content": "Found parser.py"},
        ]
    }

    assert not payload_starts_logical_turn(body)


def test_payload_does_not_start_logical_turn_for_anthropic_tool_result_user() -> None:
    body = {
        "messages": [
            {"role": "user", "content": "read parser.py"},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}}
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": "parser.py contents",
                    }
                ],
            },
        ]
    }

    assert not payload_starts_logical_turn(body)


def test_user_intent_text_strips_system_reminder_blocks() -> None:
    content = [
        {"type": "text", "text": "介绍这个项目"},
        {
            "type": "text",
            "text": "<system-reminder>\n# Plan Mode\nDo not edit.\n</system-reminder>",
        },
    ]

    assert user_intent_text(content) == "介绍这个项目"
    turn = current_user_turn([{"role": "user", "content": content}])
    assert turn is not None
    assert turn.text == "介绍这个项目"


def test_completed_memory_turn_count_uses_closed_logical_turns_only() -> None:
    class Store:
        def list_canonical_turns(self, session_id: str):
            assert session_id == "sess"
            return [
                CanonicalTurn(
                    turn_id="provider-open",
                    session_id="sess",
                    turn_index=0,
                    timestamp=1.0,
                    request_id="provider-open",
                    user_text="task",
                    assistant_text="calling tool",
                    metadata={
                        "memory_kind": "provider_request",
                        "logical_turn_status": "open_tool_call",
                        "response_tool_call_count": 1,
                    },
                ),
                CanonicalTurn(
                    turn_id="provider-empty",
                    session_id="sess",
                    turn_index=1,
                    timestamp=2.0,
                    request_id="provider-empty",
                    user_text="task",
                    assistant_text="",
                    metadata={
                        "memory_kind": "provider_request",
                        "logical_turn_status": "empty_response",
                    },
                ),
                CanonicalTurn(
                    turn_id="aux-title",
                    session_id="sess",
                    turn_index=3,
                    timestamp=4.0,
                    request_id="aux-title",
                    user_text="Generate a title",
                    assistant_text="Title",
                    metadata={
                        "request_kind": "auxiliary",
                        "memory_kind": "observation_only",
                        "logical_turn_status": "auxiliary",
                    },
                ),
                CanonicalTurn(
                    turn_id="logical-closed",
                    session_id="sess",
                    turn_index=4,
                    timestamp=5.0,
                    request_id="logical-closed",
                    user_text="task",
                    assistant_text="done",
                    metadata={
                        "memory_kind": "logical_turn",
                        "logical_turn_status": "closed",
                        "logical_turn_key": "0:task",
                    },
                ),
            ]

    turns = Store().list_canonical_turns("sess")
    assert not is_closed_logical_turn(turns[2])
    assert is_closed_logical_turn(turns[3])
    assert _completed_memory_turn_count(Store(), "sess", "current") == 1
