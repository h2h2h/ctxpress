"""PayloadAnalyzer: token bucket assignment + cache hint detection."""

from __future__ import annotations

from ctxpress.observe.analyzer import PayloadAnalyzer
from ctxpress.proxy.formats import AnthropicFormat, OpenAIChatFormat


def test_analyzer_anthropic_breaks_down_buckets(estimate_counter, anthropic_body):
    fmt = AnthropicFormat()
    analyzer = PayloadAnalyzer(estimate_counter)
    a = analyzer.analyze(anthropic_body, fmt)

    assert a.system_tokens > 0, "system text should produce tokens"
    assert a.tool_definitions_tokens > 0, "two tool defs should produce tokens"
    assert a.tool_count == 2
    # last user message is "Now show me file1"
    assert a.current_message_tokens > 0
    # we have 5 messages total → 4 history messages around the last user.
    assert a.history_message_count == 4
    assert a.history_messages_tokens > 0
    assert (
        a.total_tokens
        == a.system_tokens
        + a.tool_definitions_tokens
        + a.history_messages_tokens
        + a.current_message_tokens
    )


def test_analyzer_anthropic_picks_up_cache_control(estimate_counter, anthropic_body):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(anthropic_body, fmt)
    assert a.cache_hint.expects_cache is True
    assert a.cache_hint.breakpoints >= 1


def test_analyzer_per_message_role_and_kinds(estimate_counter, anthropic_body):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(anthropic_body, fmt)

    roles = [m.role for m in a.per_message]
    assert roles == ["user", "assistant", "user", "assistant", "user"]

    # The 2nd assistant message has tool_use blocks, not plain text.
    assert "tool_use" in a.per_message[1].block_kinds
    # The 2nd user message is a tool_result.
    assert "tool_result" in a.per_message[2].block_kinds
    # Pure text messages report only ("text",).
    assert a.per_message[0].block_kinds == ("text",)


def test_analyzer_openai_skips_system_role_double_count(estimate_counter, openai_body):
    fmt = OpenAIChatFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(openai_body, fmt)

    # In OpenAI shape, the system message is captured in extract_system AND
    # the analyzer must skip it from per_message to avoid double counting.
    roles = [m.role for m in a.per_message]
    assert "system" not in roles
    assert roles == ["user", "assistant", "user"]
    assert a.system_tokens > 0
    assert a.history_message_count == 2  # 3 messages, 1 is current
    assert a.tool_count == 1


def test_analyzer_handles_empty_body(estimate_counter):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze({}, fmt)
    assert a.total_tokens == 0
    assert a.tool_count == 0
    assert a.history_message_count == 0
    assert a.cache_hint.expects_cache is False


def test_analyzer_cc_breakdown_system_blocks(estimate_counter, cc_like_body):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(cc_like_body, fmt)

    # Three system blocks in the multi-block `system` array.
    assert len(a.system_blocks) == 3
    # Middle block (static core) carries cache_control.
    assert [b.has_cache_control for b in a.system_blocks] == [False, True, False]
    # Tokens for the system bucket equal the sum of the per-block tokens.
    assert a.system_tokens == sum(b.tokens for b in a.system_blocks)
    # CacheHint counts every cache_control breakpoint we saw.
    assert a.cache_hint.breakpoints >= 2  # one in system, one in tools


def test_analyzer_cc_breakdown_mcp_tools(estimate_counter, cc_like_body):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(cc_like_body, fmt)

    assert a.tool_count == 3
    assert a.mcp_tool_count == 1
    assert a.mcp_tool_tokens > 0
    # Cache breakpoint sits on the last built-in tool ("Read").
    assert any(t.has_cache_control and t.name == "Read" for t in a.tools)
    assert any(t.is_mcp and t.name == "mcp__custom__search" for t in a.tools)


def test_analyzer_cc_breakdown_message_subtypes(estimate_counter, cc_like_body):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(cc_like_body, fmt)

    # The first user message body is a <system-reminder> envelope.
    assert a.system_reminder_count == 1
    assert a.system_reminder_tokens > 0
    # Per-message flag must mirror that.
    reminders = [m for m in a.per_message if m.is_system_reminder]
    assert len(reminders) == 1

    # We have 1 tool_use block (assistant turn 2) and 1 tool_result block.
    assert a.tool_use_block_count == 1
    assert a.tool_use_tokens > 0
    assert a.tool_result_block_count == 1
    assert a.tool_result_tokens > 0


def test_analyzer_cc_current_message_is_last_user(estimate_counter, cc_like_body):
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(cc_like_body, fmt)
    # Last user message is the plain "Now show me /src/auth.py" — NOT the
    # system-reminder envelope, even though that one is also role=user.
    last = a.per_message[-1]
    assert last.role == "user"
    assert "auth.py" in last.preview
    assert a.current_message_tokens == last.tokens


def test_analyzer_message_preview_strips_newlines(estimate_counter):
    body = {
        "system": "x",
        "messages": [
            {"role": "user", "content": "hello\nworld\nthird line"},
        ],
    }
    fmt = AnthropicFormat()
    a = PayloadAnalyzer(estimate_counter).analyze(body, fmt)
    assert a.per_message[0].preview == "hello world third line"
