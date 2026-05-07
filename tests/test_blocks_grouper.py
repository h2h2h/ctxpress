"""Tests for ctxpress/blocks/grouper.py — rule-based atomization + atoms endpoint."""

from __future__ import annotations

import time

import pytest
from starlette.testclient import TestClient

from ctxpress.blocks.grouper import _content_hash, group_atoms
from ctxpress.blocks.model import AtomKind
from ctxpress.config import Config, ListenConfig, UpstreamConfig
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import CacheHint, PayloadAnalysis, RequestEnd, RequestStart, TokenUsage
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.proxy.server import create_app
from ctxpress.recipe.model import Level
from ctxpress.store.memory import MemoryStore


@pytest.fixture
def counter() -> EstimateCounter:
    return EstimateCounter()


def _anthropic_body_with_reads(n_reads: int) -> dict:
    messages = [{"role": "user", "content": "start"}]
    for i in range(n_reads):
        tu_id = f"tu_{i}"
        messages.append(
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tu_id,
                        "name": "Read",
                        "input": {"path": f"/src/file{i}.py"},
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tu_id,
                        "content": f"content of file{i}",
                    }
                ],
            }
        )
    messages.append({"role": "user", "content": "current request"})
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "system": "You are helpful.",
        "messages": messages,
    }


def _anthropic_body_with_greps(n_greps: int) -> dict:
    messages = [{"role": "user", "content": "start"}]
    for i in range(n_greps):
        tu_id = f"tu_{i}"
        messages.append(
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": tu_id,
                        "name": "Grep",
                        "input": {"pattern": f"pattern{i}"},
                    }
                ],
            }
        )
        messages.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": tu_id,
                        "content": f"match {i}",
                    }
                ],
            }
        )
    messages.append({"role": "user", "content": "current"})
    return {
        "model": "claude-sonnet-4-20250514",
        "max_tokens": 1024,
        "system": "sys",
        "messages": messages,
    }


class TestAnthropicBasic:
    def test_system_prompt_atom(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "Hello system",
            "messages": [],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        assert len(atoms) == 1
        assert atoms[0].kind == AtomKind.SYSTEM_PROMPT
        assert atoms[0].protected is True
        assert atoms[0].json_paths == ("/system",)

    def test_system_prompt_list(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": [
                {"type": "text", "text": "Part A"},
                {"type": "text", "text": "Part B"},
            ],
            "messages": [],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        assert len(atoms) == 1
        assert "Part A" in atoms[0].summary_l1
        assert "Part B" in atoms[0].summary_l1

    def test_tools_def_atom(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "tools": [{"name": "Bash", "input_schema": {"type": "object"}}],
            "messages": [{"role": "user", "content": "hi"}],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        kinds = [a.kind for a in atoms]
        assert AtomKind.TOOLS_DEF in kinds
        tools_atom = atoms[kinds.index(AtomKind.TOOLS_DEF)]
        assert tools_atom.protected is True
        assert tools_atom.json_paths == ("/tools",)

    def test_last_user_msg_protected(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "messages": [
                {"role": "user", "content": "first"},
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "last"},
            ],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        user_atoms = [a for a in atoms if a.kind == AtomKind.USER_MSG]
        assert len(user_atoms) == 2
        assert user_atoms[0].protected is False
        assert user_atoms[1].protected is True

    def test_last_user_msg_is_tool_result_protected(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "messages": [
                {"role": "user", "content": "first"},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"cmd": "ls"}}
                    ],
                },
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "tool_use_id": "tu1", "content": "file1"}],
                },
            ],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        last_user = [a for a in atoms if a.kind == AtomKind.USER_MSG and a.protected]
        assert len(last_user) >= 1
        assert "file1" in last_user[0].summary_l1

    def test_no_system_no_tools(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "messages": [
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "world"},
            ],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        assert len(atoms) == 2
        assert atoms[0].kind == AtomKind.USER_MSG
        assert atoms[1].kind == AtomKind.ASSISTANT_MSG


class TestAnthropicClusters:
    def test_file_read_cluster_3_reads(self, counter):
        body = _anthropic_body_with_reads(3)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        clusters = [a for a in atoms if a.kind == AtomKind.FILE_READ_CLUSTER]
        assert len(clusters) >= 1

    def test_file_read_cluster_2_reads_no_cluster(self, counter):
        body = _anthropic_body_with_reads(2)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        clusters = [a for a in atoms if a.kind == AtomKind.FILE_READ_CLUSTER]
        assert len(clusters) == 0

    def test_grep_cluster_3_greps(self, counter):
        body = _anthropic_body_with_greps(3)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        clusters = [a for a in atoms if a.kind == AtomKind.GREP_CLUSTER]
        assert len(clusters) >= 1

    def test_cc_read_tool_classified(self, counter):
        body = _anthropic_body_with_reads(3)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        file_atoms = [a for a in atoms if a.kind == AtomKind.FILE_READ_CLUSTER]
        assert len(file_atoms) >= 1

    def test_cc_grep_tool_classified(self, counter):
        body = _anthropic_body_with_greps(3)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        grep_atoms = [a for a in atoms if a.kind == AtomKind.GREP_CLUSTER]
        assert len(grep_atoms) >= 1


class TestOpenAI:
    def test_basic_openai(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "system", "content": "You are helpful."},
                {"role": "user", "content": "hello"},
                {"role": "assistant", "content": "world"},
                {"role": "user", "content": "current"},
            ],
        }
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        kinds = [a.kind for a in atoms]
        assert AtomKind.SYSTEM_PROMPT in kinds
        assert AtomKind.USER_MSG in kinds
        assert AtomKind.ASSISTANT_MSG in kinds

    def test_system_protected(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "system", "content": "sys"},
                {"role": "user", "content": "hi"},
            ],
        }
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        sys_atoms = [a for a in atoms if a.kind == AtomKind.SYSTEM_PROMPT]
        assert len(sys_atoms) == 1
        assert sys_atoms[0].protected is True

    def test_last_user_protected(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "user", "content": "first"},
                {"role": "user", "content": "last"},
            ],
        }
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        user_atoms = [a for a in atoms if a.kind == AtomKind.USER_MSG]
        assert len(user_atoms) == 2
        assert user_atoms[0].protected is False
        assert user_atoms[1].protected is True

    def test_tools_def_protected(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "tools": [{"type": "function", "function": {"name": "Bash", "parameters": {}}}],
            "messages": [{"role": "user", "content": "hi"}],
        }
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        tools_atoms = [a for a in atoms if a.kind == AtomKind.TOOLS_DEF]
        assert len(tools_atoms) == 1
        assert tools_atoms[0].protected is True

    def test_tool_calls_with_tool_results(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "user", "content": "run it"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": "file content"},
                {"role": "user", "content": "now what"},
            ],
        }
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        assert len(atoms) >= 3
        tool_call_atoms = [a for a in atoms if a.kind == AtomKind.FILE_READ_CLUSTER]
        tool_result_atoms = [a for a in atoms if a.kind == AtomKind.TOOL_USE_CLUSTER]
        assert len(tool_call_atoms) + len(tool_result_atoms) >= 1

    def test_openai_tool_result_cluster_3(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "user", "content": "start"},
            ],
        }
        for i in range(3):
            body["messages"].append(
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": f"call_{i}",
                            "type": "function",
                            "function": {"name": "read_file", "arguments": "{}"},
                        },
                    ],
                }
            )
            body["messages"].append(
                {"role": "tool", "tool_call_id": f"call_{i}", "content": f"content {i}"}
            )
        body["messages"].append({"role": "user", "content": "current"})
        atoms = group_atoms(body, "openai-chat", "req1", "sess1", counter)
        file_clusters = [a for a in atoms if a.kind == AtomKind.FILE_READ_CLUSTER]
        assert len(file_clusters) >= 1


class TestAtomIdStability:
    def test_atom_id_includes_request_id(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "hi"}],
        }
        a1 = group_atoms(body, "anthropic", "req_A", "sess1", counter)
        a2 = group_atoms(body, "anthropic", "req_B", "sess1", counter)
        ids_a = {at.atom_id for at in a1}
        ids_b = {at.atom_id for at in a2}
        assert ids_a != ids_b

    def test_atom_id_stable_same_request(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "hi"}],
        }
        a1 = group_atoms(body, "anthropic", "req1", "sess1", counter)
        a2 = group_atoms(body, "anthropic", "req1", "sess1", counter)
        assert [at.atom_id for at in a1] == [at.atom_id for at in a2]

    def test_content_hash_same_across_requests(self, counter):
        chash1 = _content_hash("SYSTEM_PROMPT", "hello world")
        chash2 = _content_hash("SYSTEM_PROMPT", "hello world")
        assert chash1 == chash2

    def test_content_hash_different_content(self):
        chash1 = _content_hash("SYSTEM_PROMPT", "hello")
        chash2 = _content_hash("SYSTEM_PROMPT", "world")
        assert chash1 != chash2

    def test_content_hash_excludes_request_id(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "same system text",
            "messages": [],
        }
        a1 = group_atoms(body, "anthropic", "req_A", "sess1", counter)
        a2 = group_atoms(body, "anthropic", "req_B", "sess1", counter)
        assert len(a1) == 1 and len(a2) == 1
        assert a1[0].content_hash == a2[0].content_hash
        assert a1[0].atom_id != a2[0].atom_id


class TestLevelsAndMisc:
    def test_l2_not_in_available_levels(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "hi"}],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        for a in atoms:
            assert Level.L2_SUMMARY not in a.available_levels
            assert Level.L0_METADATA in a.available_levels
            assert Level.L1_PREVIEW in a.available_levels
            assert Level.L3_FULL in a.available_levels
            assert Level.L4_STUB in a.available_levels

    def test_unknown_format_returns_empty(self, counter):
        atoms = group_atoms({}, "unknown", "req1", "sess1", counter)
        assert atoms == []

    def test_conversation_id_passed_through(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "hi"}],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter, conversation_id="conv:123")
        for a in atoms:
            assert a.conversation_id == "conv:123"

    def test_conversation_id_defaults_none(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "hi"}],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        for a in atoms:
            assert a.conversation_id is None

    def test_positions_sequential(self, counter):
        body = _anthropic_body_with_reads(3)
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        positions = [a.position for a in atoms]
        assert positions == sorted(positions)

    def test_tokens_positive(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "A" * 100,
            "messages": [{"role": "user", "content": "B" * 100}],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        for a in atoms:
            assert a.tokens > 0

    def test_raw_ref_populated(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "hi"}],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        for a in atoms:
            assert a.raw_ref.request_id == "req1"
            assert len(a.raw_ref.json_paths) > 0

    def test_summary_l1_truncated(self, counter):
        long_text = "x" * 500
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": long_text,
            "messages": [],
        }
        atoms = group_atoms(body, "anthropic", "req1", "sess1", counter)
        assert len(atoms[0].summary_l1) <= 120


class TestCCLikeBody:
    def test_cc_like_body_atoms(self, cc_like_body, counter):
        atoms = group_atoms(cc_like_body, "anthropic", "req_cc", "sess_cc", counter)
        kinds = [a.kind for a in atoms]
        assert AtomKind.SYSTEM_PROMPT in kinds
        assert AtomKind.TOOLS_DEF in kinds
        last_user = [a for a in atoms if a.kind == AtomKind.USER_MSG and a.protected]
        assert len(last_user) >= 1

    def test_cc_like_read_tool_use(self, cc_like_body, counter):
        body = cc_like_body
        messages = body["messages"]
        messages.append(
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "tu_r1", "name": "Read", "input": {"path": "/a.py"}}
                ],
            }
        )
        messages.append(
            {
                "role": "user",
                "content": [{"type": "tool_result", "tool_use_id": "tu_r1", "content": "aaa"}],
            }
        )
        for i in range(2):
            tu_id = f"tu_r{i + 2}"
            messages.append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": tu_id,
                            "name": "Read",
                            "input": {"path": f"/b{i}.py"},
                        }
                    ],
                }
            )
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": tu_id, "content": f"bbb{i}"}
                    ],
                }
            )
        atoms = group_atoms(body, "anthropic", "req_cc", "sess_cc", counter)
        file_atoms = [a for a in atoms if a.kind == AtomKind.FILE_READ_CLUSTER]
        assert len(file_atoms) >= 1

    def test_cc_like_grep_tool_use(self, cc_like_body, counter):
        body = cc_like_body
        messages = body["messages"]
        for i in range(3):
            tu_id = f"tu_g{i}"
            messages.append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": tu_id,
                            "name": "Grep",
                            "input": {"pattern": f"p{i}"},
                        }
                    ],
                }
            )
            messages.append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": tu_id, "content": f"match{i}"}
                    ],
                }
            )
        atoms = group_atoms(body, "anthropic", "req_cc", "sess_cc", counter)
        grep_atoms = [a for a in atoms if a.kind == AtomKind.GREP_CLUSTER]
        assert len(grep_atoms) >= 1


@pytest.fixture
def api_client():
    bus = EventBus()
    store = MemoryStore()
    cfg = Config(
        listen=ListenConfig(host="127.0.0.1", port=5757),
        upstream=UpstreamConfig(url="http://127.0.0.1:1"),
    )
    app = create_app(cfg, bus, store)
    return TestClient(app, raise_server_exceptions=False), bus, store


def _emit_with_raw(
    store, request_id, session_id, raw_body, fmt="anthropic", model="claude-sonnet-4"
):
    ts = time.time()
    store.handle(
        RequestStart(
            request_id=request_id,
            timestamp=ts,
            session_id=session_id,
            upstream_url="https://api.anthropic.com",
            format=fmt,
            model=model,
            is_streaming=True,
            payload_analysis=PayloadAnalysis(
                total_tokens=500,
                system_tokens=50,
                tool_definitions_tokens=100,
                history_messages_tokens=200,
                current_message_tokens=150,
                history_message_count=3,
                cache_hint=CacheHint(),
            ),
        )
    )
    store.handle(
        RequestEnd(
            request_id=request_id,
            timestamp=ts + 1,
            duration_ms=500.0,
            status_code=200,
            usage=TokenUsage(input_tokens=300, output_tokens=50),
            response_text_chars=200,
            response_preview="ok",
        )
    )
    store._raw_bodies[request_id] = raw_body


class TestAtomsEndpoint:
    def test_atoms_endpoint_basic(self, api_client, anthropic_body):
        c, bus, store = api_client
        _emit_with_raw(store, "req_atoms1", "sess_a1", anthropic_body)
        r = c.get("/_api/turns/req_atoms1/atoms")
        assert r.status_code == 200
        data = r.json()
        assert data["turn_id"] == "req_atoms1"
        assert data["request_id"] == "req_atoms1"
        assert data["session_id"] == "sess_a1"
        assert data["format"] == "anthropic"
        assert "model" in data
        assert isinstance(data["atoms"], list)
        assert data["totals"]["atom_count"] == len(data["atoms"])
        assert data["totals"]["total_tokens"] > 0

    def test_atoms_endpoint_atom_fields(self, api_client, anthropic_body):
        c, bus, store = api_client
        _emit_with_raw(store, "req_atoms2", "sess_a2", anthropic_body)
        r = c.get("/_api/turns/req_atoms2/atoms")
        data = r.json()
        for atom in data["atoms"]:
            assert "atom_id" in atom
            assert atom["atom_id"].startswith("atom:")
            assert "content_hash" in atom
            assert "kind" in atom
            assert "position" in atom
            assert "json_paths" in atom
            assert "tokens" in atom
            assert "available_levels" in atom
            assert "summary_l1" in atom
            assert "protected" in atom
            assert "L2_SUMMARY" not in atom["available_levels"]

    def test_atoms_endpoint_protected(self, api_client, anthropic_body):
        c, bus, store = api_client
        _emit_with_raw(store, "req_atoms3", "sess_a3", anthropic_body)
        r = c.get("/_api/turns/req_atoms3/atoms")
        data = r.json()
        protected_kinds = {a["kind"] for a in data["atoms"] if a["protected"]}
        assert "SYSTEM_PROMPT" in protected_kinds or "TOOLS_DEF" in protected_kinds
        last_user = [a for a in data["atoms"] if a["kind"] == "USER_MSG" and a["protected"]]
        assert len(last_user) >= 1

    def test_atoms_endpoint_no_raw_request(self, api_client):
        c, bus, store = api_client
        ts = time.time()
        store.handle(
            RequestStart(
                request_id="req_no_raw",
                timestamp=ts,
                session_id="sess_nr",
                upstream_url="https://api.anthropic.com",
                format="anthropic",
                model="claude-sonnet-4",
                is_streaming=True,
                payload_analysis=PayloadAnalysis(
                    total_tokens=100,
                    system_tokens=0,
                    tool_definitions_tokens=0,
                    history_messages_tokens=50,
                    current_message_tokens=50,
                    history_message_count=1,
                    cache_hint=CacheHint(),
                ),
            )
        )
        store.handle(
            RequestEnd(
                request_id="req_no_raw",
                timestamp=ts + 1,
                duration_ms=100.0,
                status_code=200,
                usage=TokenUsage(input_tokens=100, output_tokens=10),
                response_text_chars=50,
                response_preview="ok",
            )
        )
        r = c.get("/_api/turns/req_no_raw/atoms")
        assert r.status_code == 404
        assert "no_raw_request" in r.json()["code"]

    def test_atoms_endpoint_turn_not_found(self, api_client):
        c, bus, store = api_client
        r = c.get("/_api/turns/nonexistent/atoms")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    def test_atoms_endpoint_openai(self, api_client, openai_body):
        c, bus, store = api_client
        _emit_with_raw(
            store, "req_oai1", "sess_oai1", openai_body, fmt="openai-chat", model="gpt-4o-mini"
        )
        r = c.get("/_api/turns/req_oai1/atoms")
        assert r.status_code == 200
        data = r.json()
        assert data["format"] == "openai-chat"
        assert len(data["atoms"]) > 0


class TestReviewFixes:
    def test_openai_tool_calls_content_none_includes_fn(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "user", "content": "run it"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": "read_file",
                                "arguments": '{"path": "/src/main.py"}',
                            },
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": "file content here"},
                {"role": "user", "content": "done"},
            ],
        }
        atoms = group_atoms(body, "openai-chat", "req_tc", "sess_tc", counter)
        tc_atoms = [
            a
            for a in atoms
            if a.kind == AtomKind.FILE_READ_CLUSTER or a.kind == AtomKind.TOOL_USE_CLUSTER
        ]
        assert len(tc_atoms) >= 1
        assert "read_file" in tc_atoms[0].summary_l1
        assert "src/main.py" in tc_atoms[0].summary_l1
        assert tc_atoms[0].tokens > 0

    def test_openai_tool_calls_content_none_hash_not_empty(self, counter):
        body = {
            "model": "gpt-4o-mini",
            "messages": [
                {"role": "user", "content": "go"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "c1",
                            "type": "function",
                            "function": {"name": "Bash", "arguments": '{"cmd": "ls"}'},
                        },
                    ],
                },
                {"role": "tool", "tool_call_id": "c1", "content": "out"},
                {"role": "user", "content": "ok"},
            ],
        }
        atoms = group_atoms(body, "openai-chat", "req_h", "sess_h", counter)
        tool_atoms = [a for a in atoms if a.kind == AtomKind.TOOL_USE_CLUSTER]
        assert len(tool_atoms) >= 1
        assert tool_atoms[0].content_hash != ""
        assert len(tool_atoms[0].atom_id) > 5

    def test_generic_tool_run_3plus_merges(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "start"}],
        }
        for i in range(4):
            tu_id = f"tu_{i}"
            body["messages"].append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": tu_id,
                            "name": "Bash",
                            "input": {"command": f"cmd{i}"},
                        }
                    ],
                }
            )
            body["messages"].append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": tu_id, "content": f"output{i}"}
                    ],
                }
            )
        body["messages"].append({"role": "user", "content": "current"})
        atoms = group_atoms(body, "anthropic", "req_gen", "sess_gen", counter)
        tool_clusters = [a for a in atoms if a.kind == AtomKind.TOOL_USE_CLUSTER]
        assert len(tool_clusters) == 1
        assert tool_clusters[0].tokens > 0
        assert len(tool_clusters[0].json_paths) >= 8

    def test_generic_tool_run_2_no_merge(self, counter):
        body = {
            "model": "claude-sonnet-4-20250514",
            "system": "sys",
            "messages": [{"role": "user", "content": "start"}],
        }
        for i in range(2):
            tu_id = f"tu_{i}"
            body["messages"].append(
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "tool_use",
                            "id": tu_id,
                            "name": "Bash",
                            "input": {"command": f"cmd{i}"},
                        }
                    ],
                }
            )
            body["messages"].append(
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": tu_id, "content": f"output{i}"}
                    ],
                }
            )
        body["messages"].append({"role": "user", "content": "current"})
        atoms = group_atoms(body, "anthropic", "req_gen2", "sess_gen2", counter)
        tool_clusters = [a for a in atoms if a.kind == AtomKind.TOOL_USE_CLUSTER]
        assert len(tool_clusters) == 4


class TestWorkspaceEndpoint:
    def _make_raw_with_tools(self, first_user: str) -> dict:
        return {
            "model": "claude-sonnet-4-20250514",
            "max_tokens": 1024,
            "stream": True,
            "system": [{"type": "text", "text": "You are helpful."}],
            "tools": [
                {
                    "name": "Bash",
                    "input_schema": {"type": "object"},
                },
                {
                    "name": "Read",
                    "input_schema": {"type": "object"},
                },
            ],
            "messages": [
                {"role": "user", "content": first_user},
                {"role": "assistant", "content": "done"},
                {"role": "user", "content": "next"},
            ],
        }

    def _setup_session(
        self,
        store,
        session_id,
        request_id,
        raw_body,
        fmt="anthropic",
        model="claude-sonnet-4-20250514",
    ):
        _emit_with_raw(store, request_id, session_id, raw_body, fmt=fmt, model=model)

    def test_workspace_basic(self, api_client):
        c, bus, store = api_client
        raw = self._make_raw_with_tools("shared first user message")
        self._setup_session(store, "sess_ws1", "req_ws1", raw)

        convs = c.get("/_api/conversations").json()["conversations"]
        assert len(convs) >= 1
        conv_id = convs[0]["conversation_id"]

        r = c.get(f"/_api/conversations/{conv_id}/workspace")
        assert r.status_code == 200
        data = r.json()
        assert data["conversation_id"] == conv_id
        assert data["session_id"] == "sess_ws1"
        assert data["turn_id"] == "req_ws1"
        assert data["request_id"] == "req_ws1"
        assert data["format"] == "anthropic"
        assert "model" in data
        assert isinstance(data["atoms"], list)
        assert len(data["atoms"]) > 0
        assert isinstance(data["compact_groups"], list)
        assert len(data["compact_groups"]) > 0
        assert data["totals"]["atom_count"] == len(data["atoms"])
        assert data["totals"]["group_count"] == len(data["compact_groups"])
        assert data["totals"]["total_tokens"] > 0

    def test_workspace_compact_group_fields(self, api_client):
        c, bus, store = api_client
        raw = self._make_raw_with_tools("shared first user message")
        self._setup_session(store, "sess_wsf", "req_wsf", raw)

        convs = c.get("/_api/conversations").json()["conversations"]
        conv_id = convs[0]["conversation_id"]

        r = c.get(f"/_api/conversations/{conv_id}/workspace")
        data = r.json()
        for g in data["compact_groups"]:
            assert "group_id" in g
            assert g["group_id"].startswith("cg:")
            assert "kind" in g
            assert "position" in g
            assert isinstance(g["atom_ids"], list)
            assert len(g["atom_ids"]) >= 1
            assert "tokens" in g
            assert "summary_l1" in g
            assert "protected" in g

    def test_workspace_conversation_not_found(self, api_client):
        c, bus, store = api_client
        r = c.get("/_api/conversations/conv:nonexistent/workspace")
        assert r.status_code == 404
        assert r.json()["code"] == "not_found"

    def test_workspace_no_raw_request(self, api_client):
        c, bus, store = api_client
        ts = time.time()
        store.handle(
            RequestStart(
                request_id="req_ws_nr",
                timestamp=ts,
                session_id="sess_ws_nr",
                upstream_url="https://api.anthropic.com",
                format="anthropic",
                model="claude-sonnet-4-20250514",
                is_streaming=True,
                payload_analysis=PayloadAnalysis(
                    total_tokens=100,
                    system_tokens=0,
                    tool_definitions_tokens=0,
                    history_messages_tokens=50,
                    current_message_tokens=50,
                    history_message_count=1,
                    cache_hint=CacheHint(),
                ),
            )
        )
        store.handle(
            RequestEnd(
                request_id="req_ws_nr",
                timestamp=ts + 1,
                duration_ms=100.0,
                status_code=200,
                usage=TokenUsage(input_tokens=100, output_tokens=10),
                response_text_chars=50,
                response_preview="ok",
            )
        )

        convs = c.get("/_api/conversations").json()["conversations"]
        for conv in convs:
            if "sess_ws_nr" in conv["session_ids"]:
                r = c.get(f"/_api/conversations/{conv['conversation_id']}/workspace")
                assert r.status_code == 404
                assert r.json()["code"] == "no_raw_request"
                return
        pytest.skip("session not found in conversations")

    def test_workspace_default_primary_session(self, api_client):
        c, bus, store = api_client
        raw = self._make_raw_with_tools("shared first user message for primary")
        self._setup_session(store, "sess_primary", "req_primary", raw)

        convs = c.get("/_api/conversations").json()["conversations"]
        conv = convs[0]
        conv_id = conv["conversation_id"]

        r = c.get(f"/_api/conversations/{conv_id}/workspace")
        assert r.status_code == 200
        assert r.json()["session_id"] == conv["primary_session_id"]

    def test_workspace_session_id_query(self, api_client):
        c, bus, store = api_client
        raw = self._make_raw_with_tools("shared first user message for multi")
        self._setup_session(store, "sess_m1", "req_m1", raw)
        self._setup_session(store, "sess_m2", "req_m2", raw)

        convs = c.get("/_api/conversations").json()["conversations"]
        found = None
        for conv in convs:
            if set(conv["session_ids"]) == {"sess_m1", "sess_m2"}:
                found = conv
                break
        if found is None:
            pytest.skip("multi-session conversation not formed")

        conv_id = found["conversation_id"]
        secondary = "sess_m2" if found["primary_session_id"] != "sess_m2" else "sess_m1"

        r = c.get(f"/_api/conversations/{conv_id}/workspace?session_id={secondary}")
        assert r.status_code == 200
        assert r.json()["session_id"] == secondary

    def test_workspace_invalid_session_id(self, api_client):
        c, bus, store = api_client
        raw = self._make_raw_with_tools("shared first user message for invalid")
        self._setup_session(store, "sess_inv", "req_inv", raw)

        convs = c.get("/_api/conversations").json()["conversations"]
        conv_id = convs[0]["conversation_id"]

        r = c.get(f"/_api/conversations/{conv_id}/workspace?session_id=sess_wrong")
        assert r.status_code == 400
        assert r.json()["code"] == "invalid_session"

    def test_workspace_no_turns(self, api_client):
        c, bus, store = api_client
        ts = time.time()
        store.handle(
            RequestStart(
                request_id="req_nt",
                timestamp=ts,
                session_id="sess_nt",
                upstream_url="https://api.anthropic.com",
                format="anthropic",
                model="claude-sonnet-4-20250514",
                is_streaming=True,
                payload_analysis=PayloadAnalysis(
                    total_tokens=100,
                    system_tokens=0,
                    tool_definitions_tokens=0,
                    history_messages_tokens=50,
                    current_message_tokens=50,
                    history_message_count=1,
                    cache_hint=CacheHint(),
                ),
            )
        )

        convs = c.get("/_api/conversations").json()["conversations"]
        for conv in convs:
            if "sess_nt" in conv["session_ids"]:
                r = c.get(
                    f"/_api/conversations/{conv['conversation_id']}/workspace?session_id=sess_nt"
                )
                assert r.status_code == 404
                assert r.json()["code"] == "no_turns"
                return
        pytest.skip("pending session not found in conversations")
