"""Shared fixtures for the ctxpress test suite."""

from __future__ import annotations

import pytest

from ctxpress.observe.tokens import EstimateCounter


@pytest.fixture
def estimate_counter() -> EstimateCounter:
    return EstimateCounter()


@pytest.fixture
def anthropic_body() -> dict:
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "stream": True,
        "system": [
            {
                "type": "text",
                "text": "You are a helpful coding assistant.",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "tools": [
            {
                "name": "Bash",
                "description": "Run a shell command.",
                "input_schema": {
                    "type": "object",
                    "properties": {"command": {"type": "string"}},
                    "required": ["command"],
                },
            },
            {
                "name": "Read",
                "description": "Read a file from disk.",
                "input_schema": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}},
                    "required": ["path"],
                },
            },
        ],
        "messages": [
            {"role": "user", "content": "List files in /tmp"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "Bash",
                        "input": {"command": "ls /tmp"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_1",
                        "content": "file1\nfile2\n",
                    }
                ],
            },
            {"role": "assistant", "content": "There are two files in /tmp."},
            {"role": "user", "content": "Now show me file1"},
        ],
    }


@pytest.fixture
def cc_like_body() -> dict:
    """Mimics a Claude Code request shape:

    - multi-block `system` with cache_control on the static block
    - mix of built-in and MCP tools (mcp__ prefix) with cache_control on the
      last built-in tool (the cache breakpoint)
    - first user message wrapped in <system-reminder> (CLAUDE.md + date)
    - subsequent turns with tool_use / tool_result blocks
    """
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 4096,
        "stream": True,
        "system": [
            {
                "type": "text",
                "text": "Attribution header text",
            },
            {
                "type": "text",
                "text": "Static core instructions (cached globally for all CC users).",
                "cache_control": {"type": "ephemeral"},
            },
            {
                "type": "text",
                "text": "Dynamic suffix — output style, MCP instructions.",
            },
        ],
        "tools": [
            {
                "name": "Bash",
                "description": "Run shell commands.",
                "input_schema": {"type": "object"},
            },
            {
                "name": "Read",
                "description": "Read a file.",
                "input_schema": {"type": "object"},
                "cache_control": {"type": "ephemeral"},
            },
            {
                "name": "mcp__custom__search",
                "description": "Search via MCP.",
                "input_schema": {"type": "object"},
            },
        ],
        "messages": [
            {
                "role": "user",
                "content": (
                    "<system-reminder>\n"
                    "# claudeMd\nAlways write tests.\n"
                    "# currentDate\n2026-05-03\n"
                    "</system-reminder>"
                ),
            },
            {"role": "user", "content": "Fix the auth bug"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "tu_1",
                        "name": "Bash",
                        "input": {"command": "ls /repo"},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "tu_1",
                        "content": "src/main.py\nsrc/auth.py\n",
                    }
                ],
            },
            {"role": "assistant", "content": "I see the auth module."},
            {"role": "user", "content": "Now show me /src/auth.py"},
        ],
    }


@pytest.fixture
def openai_body() -> dict:
    return {
        "model": "gpt-4o-mini",
        "stream": False,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "search",
                    "description": "Search the web.",
                    "parameters": {
                        "type": "object",
                        "properties": {"q": {"type": "string"}},
                        "required": ["q"],
                    },
                },
            }
        ],
        "messages": [
            {"role": "system", "content": "You are an assistant."},
            {"role": "user", "content": "Find me something."},
            {"role": "assistant", "content": "What kind of thing?"},
            {"role": "user", "content": "Cat photos."},
        ],
    }
