"""Format detection: Anthropic vs OpenAI Chat priority + edge cases."""

from __future__ import annotations

from ctxpress.proxy.formats import (
    AnthropicFormat,
    OpenAIChatFormat,
    detect_format,
    get_format,
)


def test_anthropic_detected_by_top_level_system(anthropic_body):
    fmt = detect_format(anthropic_body, "/v1/messages")
    assert fmt is not None and fmt.name == "anthropic"


def test_anthropic_detected_by_claude_model_without_system():
    body = {
        "model": "claude-sonnet-4-x",
        "messages": [{"role": "user", "content": "hi"}],
    }
    fmt = detect_format(body, "/v1/messages")
    assert fmt is not None and fmt.name == "anthropic"


def test_anthropic_takes_priority_over_openai_when_system_present():
    # Same body has messages list (OpenAI shape) AND system key (Anthropic).
    body = {
        "model": "claude-x",
        "system": "be brief",
        "messages": [{"role": "user", "content": "hi"}],
    }
    fmt = detect_format(body, "/v1/messages")
    assert fmt.name == "anthropic"


def test_openai_detected_by_messages_only(openai_body):
    fmt = detect_format(openai_body, "/v1/chat/completions")
    assert fmt is not None and fmt.name == "openai-chat"


def test_openai_rejects_gemini_shape():
    body = {"contents": [{"role": "user", "parts": [{"text": "hi"}]}]}
    assert detect_format(body, "/v1/chat/completions") is None


def test_openai_rejects_responses_api_shape():
    body = {"model": "gpt-4.1", "input": [{"role": "user", "content": "hi"}]}
    assert detect_format(body, "/v1/responses") is None


def test_unknown_returns_none_for_garbage():
    assert detect_format({"random": True}, "/whatever") is None


def test_detect_format_handles_non_dict_body():
    assert detect_format("not a dict", "/x") is None  # type: ignore[arg-type]


def test_get_format_by_name_roundtrip():
    assert isinstance(get_format("anthropic"), AnthropicFormat)
    assert isinstance(get_format("openai-chat"), OpenAIChatFormat)
    assert get_format("missing") is None
