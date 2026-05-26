"""Session identification: stability vs distinctness.

The new fingerprint hashes (sorted tool names, hash of first user message)
to be tolerant of dynamic system-prompt content (Claude Code embeds the
current date / cwd / git status, which used to mint a new session per
request).
"""

from __future__ import annotations

from ctxpress.proxy.formats import AnthropicFormat, OpenAIChatFormat
from ctxpress.proxy.session import classify_request, extract_task_lineage, identify_session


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
    other["messages"] = [{"role": "user", "content": "I'm starting a totally different task"}]
    b = identify_session(other, fmt)
    assert a != b


def test_session_distinct_for_different_tool_set(anthropic_body):
    fmt = AnthropicFormat()
    a = identify_session(anthropic_body, fmt)
    other = dict(anthropic_body)
    other["tools"] = [{"name": "DifferentTool", "description": "x", "input_schema": {}}]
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


def test_aux_multi_user_different_last_message_distinct_sessions():
    """Two no-tools multi-user bodies with same first-user template but
    different last-user content must NOT collapse into one session."""
    fmt = OpenAIChatFormat()
    template = "Analyze the following code and provide feedback."
    body_a = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "You are a code reviewer."},
            {"role": "user", "content": template},
            {"role": "user", "content": "def foo(): pass"},
        ],
    }
    body_b = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "You are a code reviewer."},
            {"role": "user", "content": template},
            {"role": "user", "content": "def bar(): return 42"},
        ],
    }
    a = identify_session(body_a, fmt)
    b = identify_session(body_b, fmt)
    assert a != b, "aux requests with different real content must not collide"


def test_aux_multi_user_stable_on_reidentification():
    """Same no-tools multi-user body must produce the same session id every time."""
    fmt = OpenAIChatFormat()
    body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "You are a code reviewer."},
            {"role": "user", "content": "Analyze the following code and provide feedback."},
            {"role": "user", "content": "def foo(): pass"},
        ],
    }
    results = [identify_session(body, fmt) for _ in range(5)]
    assert len(set(results)) == 1, f"session id must be stable, got {set(results)}"


def test_aux_multi_user_does_not_collide_with_single_user():
    """A no-tools single-user body must not share session id with a no-tools
    multi-user body that happens to end with the same user text."""
    fmt = OpenAIChatFormat()
    single = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "user", "content": "hello world"},
        ],
    }
    multi = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "user", "content": "template preamble"},
            {"role": "user", "content": "hello world"},
        ],
    }
    assert identify_session(single, fmt) != identify_session(multi, fmt)


def test_no_tools_normal_multiturn_chat_stable():
    """Ordinary no-tools multi-turn chat: the first user message must be used
    (not the last), so appending new turns does NOT change the session id."""
    fmt = OpenAIChatFormat()
    body_a = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "Let's talk about Python"},
            {"role": "assistant", "content": "Sure, what about Python?"},
            {"role": "user", "content": "List comprehensions"},
        ],
    }
    body_b = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "Let's talk about Python"},
            {"role": "assistant", "content": "Sure, what about Python?"},
            {"role": "user", "content": "List comprehensions"},
            {"role": "assistant", "content": "They are great for..."},
            {"role": "user", "content": "What about generators?"},
        ],
    }
    assert identify_session(body_a, fmt) == identify_session(body_b, fmt)


def test_classify_tools_present_is_main():
    fmt = OpenAIChatFormat()
    body = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Hello"},
        ],
    }
    kind, key = classify_request(body, fmt)
    assert kind == "main"
    assert key != ""


def test_classify_no_tools_multi_user_no_assistant_is_auxiliary():
    fmt = OpenAIChatFormat()
    body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "You are helpful."},
            {"role": "user", "content": "Template preamble"},
            {"role": "user", "content": "Actual content"},
        ],
    }
    kind, key = classify_request(body, fmt)
    assert kind == "auxiliary"
    assert key != ""


def test_classify_no_tools_with_assistant_is_normal():
    fmt = OpenAIChatFormat()
    body = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Hello"},
            {"role": "assistant", "content": "Hi"},
            {"role": "user", "content": "How are you?"},
        ],
    }
    kind, key = classify_request(body, fmt)
    assert kind == "normal"
    assert key != ""


def test_classify_no_tools_single_user_is_normal():
    fmt = OpenAIChatFormat()
    body = {
        "model": "gpt-4o-mini",
        "messages": [{"role": "user", "content": "Hello"}],
    }
    kind, key = classify_request(body, fmt)
    assert kind == "normal"


def test_classify_main_and_auxiliary_share_content_key():
    """Main and auxiliary requests from the same real conversation should
    produce matching content keys so they can be grouped together."""
    fmt = OpenAIChatFormat()
    main_body = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Fix the bug in foo.py"},
        ],
    }
    aux_body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "Generate a title."},
            {"role": "user", "content": "Analyze the following conversation and generate a title."},
            {"role": "user", "content": "Fix the bug in foo.py"},
        ],
    }
    main_kind, main_key = classify_request(main_body, fmt)
    aux_kind, aux_key = classify_request(aux_body, fmt)
    assert main_kind == "main"
    assert aux_kind == "auxiliary"
    assert main_key == aux_key, "main first-user == aux last-user for same real conversation"


def test_classify_ignores_system_reminder_when_grouping_auxiliary_title_request():
    fmt = OpenAIChatFormat()
    main_body = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "介绍这个项目"},
                    {
                        "type": "text",
                        "text": "<system-reminder>\n# Plan Mode\n</system-reminder>",
                    },
                ],
            },
        ],
    }
    aux_body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "system", "content": "You are a title generator."},
            {"role": "user", "content": "Generate a title for this conversation:"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "介绍这个项目"},
                    {
                        "type": "text",
                        "text": "<system-reminder>\n# Plan Mode\n</system-reminder>",
                    },
                ],
            },
        ],
    }

    main_kind, main_key = classify_request(main_body, fmt)
    aux_kind, aux_key = classify_request(aux_body, fmt)

    assert main_kind == "main"
    assert aux_kind == "auxiliary"
    assert main_key == aux_key


def test_classify_normal_does_not_share_key_with_main():
    fmt = OpenAIChatFormat()
    normal_body = {
        "model": "deepseek-chat",
        "messages": [
            {"role": "user", "content": "Fix the bug in foo.py"},
            {"role": "assistant", "content": "Sure!"},
            {"role": "user", "content": "What about bar.py?"},
        ],
    }
    main_body = {
        "model": "deepseek-chat",
        "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
        "messages": [
            {"role": "user", "content": "Fix the bug in foo.py"},
        ],
    }
    normal_kind, normal_key = classify_request(normal_body, fmt)
    main_kind, main_key = classify_request(main_body, fmt)
    assert normal_kind == "normal"
    assert main_kind == "main"
    assert normal_key == main_key, (
        "normal uses first-user like main — grouping logic must use session_id for normal"
    )


def test_task_lineage_openai_tool_calls():
    raw = {
        "messages": [
            {"role": "user", "content": "Research foo"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": '{"prompt": "Investigate the bar module"}',
                        }
                    }
                ],
            },
        ]
    }
    keys = extract_task_lineage(raw)
    assert len(keys) == 1
    from ctxpress.proxy.session import _content_key_for_text

    assert keys[0] == _content_key_for_text("Investigate the bar module")


def test_task_lineage_anthropic_tool_use():
    raw = {
        "messages": [
            {"role": "user", "content": "Research foo"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "name": "task",
                        "input": {"prompt": "Look into baz"},
                    }
                ],
            },
        ]
    }
    keys = extract_task_lineage(raw)
    assert len(keys) == 1
    from ctxpress.proxy.session import _content_key_for_text

    assert keys[0] == _content_key_for_text("Look into baz")


def test_task_lineage_nested():
    raw = {
        "messages": [
            {"role": "user", "content": "Go"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": '{"prompt": "child 1"}',
                        }
                    },
                ],
            },
            {"role": "assistant", "content": "done"},
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "task",
                            "arguments": '{"prompt": "child 2"}',
                        }
                    },
                ],
            },
        ]
    }
    keys = extract_task_lineage(raw)
    assert len(keys) == 2


def test_task_lineage_non_task_ignored():
    raw = {
        "messages": [
            {
                "role": "assistant",
                "tool_calls": [
                    {
                        "function": {
                            "name": "Bash",
                            "arguments": '{"prompt": "should not match"}',
                        }
                    },
                ],
            },
        ]
    }
    assert extract_task_lineage(raw) == []


def test_task_lineage_bad_arguments():
    raw = {
        "messages": [
            {
                "role": "assistant",
                "tool_calls": [
                    {"function": {"name": "task", "arguments": "not json"}},
                ],
            },
        ]
    }
    assert extract_task_lineage(raw) == []


def test_task_lineage_empty_prompt():
    raw = {
        "messages": [
            {
                "role": "assistant",
                "tool_calls": [
                    {"function": {"name": "task", "arguments": '{"prompt": ""}'}},
                ],
            },
        ]
    }
    assert extract_task_lineage(raw) == []


def test_task_lineage_none_raw():
    assert extract_task_lineage(None) == []


def test_task_lineage_no_messages():
    assert extract_task_lineage({"model": "x"}) == []
