"""Session identification: stability vs distinctness.

The new fingerprint hashes (sorted tool names, hash of first user message)
to be tolerant of dynamic system-prompt content (Claude Code embeds the
current date / cwd / git status, which used to mint a new session per
request).
"""

from __future__ import annotations

from ctxpress.proxy.formats import AnthropicFormat, OpenAIChatFormat
from ctxpress.proxy.session import identify_session


def test_session_stable_across_dynamic_system_prompt(anthropic_body):
    """The exact failure mode reported by users: every CC request mints a
    new session because the system prompt embeds today's date / git state.
    With the new fingerprint, those harmless changes do NOT shift the id."""
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)

    other = dict(anthropic_body)
    other["system"] = [
        {
            "type": "text",
            "text": (
                "You are a coding assistant. Today is 2026-05-03. "
                "Working dir: /repo. Git: 3 modified files."
            ),
        }
    ]
    b = identify_session(other, fmt)
    assert a == b, "system-prompt drift must NOT change session id"


def test_session_stable_across_appended_history(anthropic_body):
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)
    later_body = dict(anthropic_body)
    later_body["messages"] = anthropic_body["messages"] + [
        {"role": "assistant", "content": "..."},
        {"role": "user", "content": "another follow-up question"},
    ]
    assert identify_session(later_body, fmt) == a


def test_session_distinct_for_different_first_user_message(anthropic_body):
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)
    other = dict(anthropic_body)
    other["messages"] = [
        {"role": "user", "content": "I'm starting a totally different task"}
    ]
    b = identify_session(other, fmt)
    assert a != b


def test_session_distinct_for_different_tool_set(anthropic_body):
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)
    other = dict(anthropic_body)
    other["tools"] = [
        {"name": "DifferentTool", "description": "x", "input_schema": {}}
    ]
    b = identify_session(other, fmt)
    assert a != b


def test_session_id_uses_sess_prefix_when_signals_present(anthropic_body):
    fmt = AnthropicFormat()
    sid = identify_session(anthropic_body, fmt)
    assert sid.startswith("sess:")


def test_openai_format_extracts_function_tool_names(openai_body):
    fmt = OpenAIChatFormat()
    a = identify_session(openai_body, fmt)
    # A different OpenAI tool set must produce a different session id.
    other = dict(openai_body)
    other["tools"] = [
        {
            "type": "function",
            "function": {"name": "renamed_tool", "parameters": {}},
        }
    ]
    b = identify_session(other, fmt)
    assert a != b


def test_session_falls_back_to_first_user_message_when_no_tools():
    fmt = AnthropicFormat()
    body = {
        "model": "claude-x",
        "messages": [
            {"role": "user", "content": "first user line"},
            {"role": "assistant", "content": "ok"},
        ],
    }
    sid = identify_session(body, fmt)
    assert sid.startswith("sess:")
    # Different first message → different id.
    other = dict(body)
    other["messages"] = [{"role": "user", "content": "different opener"}]
    assert identify_session(other, fmt) != sid


def test_session_falls_back_to_system_prefix_when_no_messages():
    fmt = AnthropicFormat()
    body = {"model": "claude-x", "system": "You are a bot."}
    sid = identify_session(body, fmt)
    assert sid.startswith("sess:")


def test_session_anonymous_when_body_empty():
    fmt = AnthropicFormat()
    sid = identify_session({}, fmt)
    assert sid.startswith("anon:")
