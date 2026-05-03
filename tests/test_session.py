"""Session identification: fingerprint stability across resends."""

from __future__ import annotations

from ctxpress.proxy.formats import AnthropicFormat, OpenAIChatFormat
from ctxpress.proxy.session import identify_session


def test_anthropic_same_system_yields_same_id(anthropic_body):
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)
    b_body = dict(anthropic_body)
    # Same system, but with one extra (later) user message — id must hold.
    b_body["messages"] = anthropic_body["messages"] + [
        {"role": "user", "content": "another follow-up"}
    ]
    b = identify_session(b_body, fmt)
    assert a == b
    assert a.startswith("sys:")


def test_anthropic_different_system_yields_different_id(anthropic_body):
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)
    other = dict(anthropic_body)
    other["system"] = [{"type": "text", "text": "totally different prompt"}]
    b = identify_session(other, fmt)
    assert a != b


def test_anthropic_no_system_falls_back_to_first_message():
    fmt = AnthropicFormat()
    body = {
        "model": "claude-x",
        "messages": [
            {"role": "user", "content": "first user line"},
            {"role": "assistant", "content": "ok"},
        ],
    }
    sid = identify_session(body, fmt)
    assert sid.startswith("first:")


def test_openai_uses_inline_system_message(openai_body):
    fmt = OpenAIChatFormat()
    a = identify_session(openai_body, fmt)
    # System message present → use sys: prefix.
    assert a.startswith("sys:")

    # Removing the system message must change the prefix.
    nosys = dict(openai_body)
    nosys["messages"] = [m for m in openai_body["messages"] if m["role"] != "system"]
    b = identify_session(nosys, fmt)
    assert b.startswith("first:")


def test_anonymous_when_body_is_empty():
    fmt = AnthropicFormat()
    sid = identify_session({}, fmt)
    assert sid.startswith("anon:")
