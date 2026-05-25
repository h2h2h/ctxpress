from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import httpx
from rich.console import Console

from ctxpress.tui.app import _decode_escape_sequence
from ctxpress.tui.client import TuiClient
from ctxpress.tui.dto import REQUIRED_STATE_CODES
from ctxpress.tui.fixtures import demo_snapshot
from ctxpress.tui.layout import layout_mode
from ctxpress.tui.render import _pipeline_memory_tree, render_app
from ctxpress.tui.state import PIPELINE_TREE_PAGE_SIZE, DemoDataSource, LiveDataSource, TuiState


def _render_text(state: TuiState, width: int, height: int) -> str:
    console = Console(width=width, height=height, record=True, color_system=None)
    console.print(render_app(state, width=width, height=height))
    return console.export_text(styles=False)


def test_layout_modes_are_explicit() -> None:
    assert layout_mode(140, 40) == "desktop"
    assert layout_mode(100, 30) == "compact"
    assert layout_mode(70, 24) == "narrow"
    assert layout_mode(59, 24) == "too_small"
    assert layout_mode(100, 15) == "too_small"


def test_demo_render_covers_panels_and_required_states() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    desktop = _render_text(state, 140, 40)
    for label in (
        "context/cache",
        "traffic",
        "compression",
        "assembly",
        "health",
        "conversations",
        "signals",
    ):
        assert label in desktop
    for code in REQUIRED_STATE_CODES:
        assert code in desktop

    compact = _render_text(state, 100, 30)
    assert "overview" in compact
    assert "conversations" in compact

    narrow = _render_text(state, 70, 24)
    assert "overview" in narrow
    assert "context/cache" in narrow

    too_small = _render_text(state, 50, 12)
    assert "Terminal size too small" in too_small


def test_desktop_overview_keeps_metric_cards_on_first_row() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    rendered = _render_text(state, 140, 40)
    title_line = next(line for line in rendered.splitlines() if "context/cache" in line)

    assert "traffic" in title_line
    assert "compression" in title_line
    assert "assembly" in title_line
    assert "health" in title_line
    assert "request" in rendered


def test_inspector_resize_keeps_split_pane_topology() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="inspector")
    state.refresh(source)

    for width in (100, 120, 140):
        rendered = _render_text(state, width, 30)
        title_line = next(line for line in rendered.splitlines() if "conversations" in line)
        assert "turn inspector" in title_line
        assert "hitl_pending" in rendered
        assert "wire" in rendered


def test_hitl_screen_shows_read_only_assembly_without_pending_review() -> None:
    state = TuiState(screen="hitl")
    state.snapshot_data = {
        "inspector": {
            "request_id": "req_auto",
            "composition": {
                "total_tokens": 9000,
                "system_tokens": 1200,
                "tool_definitions_tokens": 1800,
                "history_messages_tokens": 3200,
                "current_message_tokens": 700,
            },
            "pipeline_trace": {
                "request_id": "req_auto",
                "memory": {
                    "events": [
                        {
                            "event_id": "event-auth",
                            "status": "closed",
                            "turn_ids": ["turn-auth-1"],
                            "summary": {
                                "text_preview": "Authentication flow debugging and login fixes."
                            },
                        }
                    ]
                },
                "retrieval": {
                    "status": "available",
                    "retrieved_event_count": 2,
                    "retrieved_turn_count": 4,
                    "candidate_card_count": 3,
                    "query_embedding_model": "bge-m3",
                    "event_recall": [
                        {
                            "event_id": "event-auth",
                            "rank": 1,
                            "event_score": 0.9,
                            "score_boundary": 0.7,
                            "score_summary": 0.8,
                        }
                    ],
                    "turn_rerank": [
                        {
                            "turn_id": "turn-auth-1",
                            "event_id": "event-auth",
                            "rank": 1,
                            "turn_score": 0.86,
                            "semantic_score": 0.7,
                            "lexical_score": 0.2,
                            "evidence_score": 0.4,
                        }
                    ],
                    "card_projection": {
                        "projection": "memory_turn_assets_v1",
                        "candidate_card_count": 3,
                        "turn_scoped_card_count": 2,
                        "event_scoped_card_count": 1,
                    },
                },
                "assembly": {
                    "status": "available",
                    "auto_context_state": {
                        "state": "context_assembly",
                        "reason": "token_pressure",
                        "index_state": "ready",
                    },
                    "plan_id": "assembly:req_auto",
                    "mode": "auto",
                    "budget": {
                        "context_window": 12000,
                        "reserved_provider_tokens": 3000,
                        "reserved_recent_context_tokens": 3200,
                        "reserved_current_user_tokens": 700,
                        "safety_margin_tokens": 1000,
                        "available_tokens": 4100,
                    },
                    "item_count": 3,
                    "selected_item_count": 2,
                    "selected_tokens": 180,
                    "items": [
                        {
                            "card_id": "event:auth",
                            "card_kind": "event",
                            "depth": "summary",
                            "placement": "manifest",
                            "token_cost": 140,
                            "reason": "selected by retrieval rank",
                            "origin_event_id": "event-auth",
                            "title": "Auth flow summary",
                            "preview_text": "The prior MemoryEvent captured login failures and session repair.",
                            "backing_turn_ids": ["turn-auth-1"],
                        },
                        {
                            "card_id": "tool:search",
                            "card_kind": "tool_cluster",
                            "depth": "stub",
                            "placement": "manifest",
                            "token_cost": 40,
                            "reason": "downgraded by budget",
                            "origin_event_id": "event-auth",
                            "title": "Search evidence",
                            "preview_text": "Search tool evidence from the auth debugging event.",
                        },
                    ],
                    "decision_trace": [
                        {
                            "card_id": "event:auth",
                            "retrieval_rank": 1,
                            "selected_depth": "summary",
                            "remaining_after": 860,
                        }
                    ],
                },
                "materialization": {
                    "status": "ok",
                    "materialized_payload_id": "mat:req_auto",
                    "token_estimate": 2048,
                    "materialization_strategy": "replacement",
                },
            },
        }
    }

    rendered = _render_text(state, 140, 32)

    assert "auto assembly context window" in rendered
    assert "Context Window" in rendered
    assert "Provider / System" in rendered
    assert "Tools" in rendered
    assert "Recent Conversation" in rendered
    assert "CtxPress Memory Context" in rendered
    assert "Selected Memory Cards" in rendered
    assert "event-auth" in rendered
    assert "Auth flow summary" in rendered
    assert "turn-auth-1" in rendered
    assert "decision trace" not in rendered
    assert "memory_turn_assets_v1" not in rendered
    assert "0.86" not in rendered

    while state.selected_auto_assembly_row().get("row_type") != "card":
        state.dispatch_key("j")
    state.dispatch_key("enter")
    detail = _render_text(state, 140, 34)

    assert "auto assembly detail" in detail
    assert "MemoryEvent: event-auth" in detail
    assert "Source turns: turn-auth-1" in detail
    assert "Debug details such as retrieval score" in detail


def test_hitl_auto_assembly_explains_already_visible_related_cards() -> None:
    state = TuiState(screen="hitl")
    state.snapshot_data = {
        "inspector": {
            "request_id": "req_visible",
            "composition": {
                "total_tokens": 8000,
                "system_tokens": 1000,
                "tool_definitions_tokens": 1000,
                "history_messages_tokens": 2500,
                "current_message_tokens": 500,
            },
            "pipeline_trace": {
                "request_id": "req_visible",
                "memory": {"events": []},
                "retrieval": {
                    "status": "available",
                    "retrieved_event_count": 1,
                    "retrieved_turn_count": 1,
                    "candidate_card_count": 3,
                },
                "add_memory": {
                    "candidate_card_count": 3,
                    "accepted_card_count": 0,
                    "rejected_context_coverage_count": 3,
                    "rejected_already_visible_count": 3,
                    "rejected_low_relevance_count": 0,
                },
                "assembly": {
                    "status": "available",
                    "mode": "auto",
                    "budget": {
                        "context_window": 8000,
                        "reserved_provider_tokens": 2000,
                        "reserved_recent_context_tokens": 2500,
                        "reserved_current_user_tokens": 500,
                        "available_tokens": 3000,
                    },
                    "items": [],
                    "selected_tokens": 0,
                },
                "materialization": {
                    "status": "ok",
                    "token_estimate": 4000,
                    "materialization_strategy": "transparent",
                },
            },
        }
    }

    rendered = _render_text(state, 140, 32)

    assert "CtxPress Memory Context" in rendered
    assert "3 related cards already visible" in rendered
    assert "no memory cards selected" not in rendered


def test_conversation_panel_separates_turn_selection() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    rendered = _render_text(state, 140, 40)
    assert "conversations" in rendered
    assert "date" in rendered
    assert ", prev  . next turn" in rendered
    assert "Generate title for migration plan" in rendered
    assert "aux" in rendered
    assert state.selected_conversation_id() == "conv_demo"
    assert state.selected_request_id() == "req_demo_hitl"
    state.screen = "inspector"
    inspector_rendered = _render_text(state, 140, 40)
    assert "Generate title for migrat" in inspector_rendered

    state.dispatch_key(".")

    assert state.selected_conversation_id() == "conv_demo"
    assert state.selected_request_id() == "req_demo_fallback"

    state.dispatch_key(".")

    assert state.selected_request_id() == "req_demo_title"

    state.dispatch_key(",")

    assert state.selected_request_id() == "req_demo_fallback"


def test_conversation_date_uses_recent_activity_not_original_start() -> None:
    state = TuiState(demo=True)
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {
            "selected_conversation_id": "conv_long",
            "conversations": [
                {
                    "conversation_id": "conv_long",
                    "summary": "Long running client session",
                    "state": "completed",
                    "started_at": 1778120488.467872,
                    "total_turns": 24,
                    "turns": [
                        {
                            "request_id": "turn_latest",
                            "summary": "recent",
                            "timestamp": 1778990579.9589472,
                            "started_at": 1778990579.9589472,
                        }
                    ],
                    "model": "mimo-v2.5-pro",
                    "tokens": 510,
                    "cache_read_ratio": 0.0,
                }
            ],
        },
    }

    rendered = _render_text(state, 140, 40)

    assert "05-17 12:02" in rendered
    assert "05-07 10:21" not in rendered


def test_compact_request_panel_uses_extra_height_for_turns() -> None:
    state = TuiState(demo=True, screen="inspector")
    snapshot = demo_snapshot()
    base_turn = snapshot["requests"]["conversations"][0]["turns"][0]
    turns = []
    for idx in range(10):
        turn = dict(base_turn)
        turn["turn_id"] = f"req_extra_{idx}"
        turn["request_id"] = f"req_extra_{idx}"
        turn["summary"] = f"extra turn {idx}"
        turn["timestamp"] = base_turn["timestamp"] - idx
        turn["started_at"] = turn["timestamp"]
        turn["selected"] = idx == 0
        turns.append(turn)
    snapshot["requests"]["conversations"][0]["turns"] = turns
    snapshot["requests"]["conversations"][0]["total_turns"] = len(turns)
    snapshot["requests"]["turns"] = turns
    snapshot["requests"]["selected_request_id"] = "req_extra_0"
    snapshot["requests"]["selected_turn_id"] = "req_extra_0"
    state.snapshot_data = snapshot

    rendered = _render_text(state, 120, 30)

    assert "extra turn 7" in rendered
    assert "1-10/10" in rendered


def test_turn_tree_renders_subagent_children_and_collapses() -> None:
    state = TuiState(demo=True, screen="inspector")
    snapshot = demo_snapshot()
    parent = dict(snapshot["requests"]["conversations"][0]["turns"][0])
    parent["request_id"] = "parent_turn"
    parent["turn_id"] = "parent_turn"
    parent["summary"] = "main turn spawned explore"
    parent["lineage_role"] = "parent"
    parent["lineage_prompt_preview"] = "Explore the repository"
    child = dict(snapshot["requests"]["conversations"][0]["turns"][1])
    child["request_id"] = "child_turn"
    child["turn_id"] = "child_turn"
    child["summary"] = "explore child read files"
    child["lineage_role"] = "child"
    parent["children"] = [child]
    snapshot["requests"]["conversations"][0]["turn_tree"] = [parent]
    snapshot["requests"]["conversations"][0]["turns"] = [parent, child]
    snapshot["requests"]["turn_tree"] = [parent]
    snapshot["requests"]["turns"] = [parent, child]
    snapshot["requests"]["selected_request_id"] = "parent_turn"
    snapshot["requests"]["selected_turn_id"] = "parent_turn"
    state.snapshot_data = snapshot

    rendered = _render_text(state, 120, 30)

    assert "main turn spawned" in rendered
    assert "explore child" in rendered
    assert "sub" in rendered
    assert "task" in rendered

    state.dispatch_key("e")
    collapsed = _render_text(state, 120, 30)

    assert "main turn spawned" in collapsed
    assert "explore child" not in collapsed


def test_arrow_key_reader_maps_left_and_right() -> None:
    assert _decode_escape_sequence("[C") == "right"
    assert _decode_escape_sequence("[D") == "left"
    assert _decode_escape_sequence("OC") == "right"
    assert _decode_escape_sequence("OD") == "left"
    assert _decode_escape_sequence("[1;2C") == "right"
    assert _decode_escape_sequence("[1;2D") == "left"
    assert _decode_escape_sequence("[5~") == "pageup"
    assert _decode_escape_sequence("[6~") == "pagedown"


def test_inspector_views_render_wire_blocks_rewrite_payload_and_pipeline() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)
    state.screen = "inspector"

    state.dispatch_key("w")
    wire = _render_text(state, 120, 32)
    assert "turn inspector" in wire
    assert "raw_request_unavailable" in wire
    assert "bash" in wire

    state.dispatch_key("b")
    blocks = _render_text(state, 120, 32)
    assert "block map" in blocks
    assert "20,998t" in blocks
    assert "■ ■ ■" in blocks
    assert "system" in blocks
    assert "tools" in blocks
    assert "user/msg" in blocks
    assert "assistant" in blocks
    assert "result" in blocks
    assert "file/code" in blocks
    assert "other" in blocks
    assert "selected" in blocks
    assert "tokens" in blocks
    assert "2.4k" in blocks
    assert "8.9k" in blocks
    assert "j/k block" in blocks

    state.dispatch_key("j")
    assert state.selected_inspector_block_index == 1
    state.dispatch_key("enter")
    expanded_blocks = _render_text(state, 140, 40)
    assert state.confirm is None
    assert "· gist" in expanded_blocks
    assert "· atoms" in expanded_blocks
    assert "· refs" in expanded_blocks
    assert "· messages" in expanded_blocks
    assert "/messages/12" in expanded_blocks
    assert "RAW message body: Please implement the migration" in expanded_blocks

    state.dispatch_key("g")
    gist_overlay = _render_text(state, 140, 40)
    assert "full gist" in gist_overlay
    assert "· gist" in gist_overlay
    assert "Please implement the migration and keep raw states explicit." in gist_overlay
    state.dispatch_key("esc")
    assert state.overlay is None

    state.dispatch_key("m")
    messages_overlay = _render_text(state, 140, 40)
    assert "full messages" in messages_overlay
    assert "· /messages/12" in messages_overlay
    assert (
        "RAW message body: Please implement the migration and keep raw states explicit."
        in messages_overlay
    )
    state.dispatch_key("esc")

    state.dispatch_key("j")
    assert state.selected_inspector_block_index == 2
    state.dispatch_key("enter")
    tools_tree = _render_text(state, 140, 43)
    assert "· tree" in tools_tree
    assert "t full" in tools_tree
    assert "... +" in tools_tree
    assert "· messages" in tools_tree
    assert "Execute shell commands." in tools_tree
    assert "question" in tools_tree
    assert "bash" in tools_tree
    assert "summarize" not in tools_tree

    state.dispatch_key("t")
    full_tree = _render_text(state, 140, 40)
    assert "full tree" in full_tree
    assert "v more below" in full_tree
    state.dispatch_key("end")
    full_tree_end = _render_text(state, 140, 40)
    assert "summarize" in full_tree_end
    state.dispatch_key("esc")

    state.dispatch_key("r")
    rewrite = _render_text(state, 120, 32)
    assert "rewrite_unavailable" in rewrite
    assert "fallback_transparent" in rewrite

    state.dispatch_key("f")
    payload = _render_text(state, 120, 32)
    assert "payload" in payload
    assert "f:forwarded" in payload
    assert "o:original" in payload
    assert "d:diff" in payload
    assert "hash" not in payload
    assert "source" not in payload
    assert "ctxpress_memory_context" in payload

    state.dispatch_key("p")
    pipeline = _render_text(state, 140, 40)
    assert "pipeline" in pipeline
    assert "canonicalization" in pipeline
    assert "retrieval" in pipeline
    assert "assembly:req_demo_hitl" in pipeline
    assert "event recall" in pipeline
    assert "turn rerank" in pipeline
    assert "memory_turn_assets_v1" in pipeline
    assert "MemoryEvents" in pipeline
    assert "MemoryEvent 1" in pipeline
    assert "ctxpress_memory_context" not in pipeline

    state.dispatch_key("enter")
    expanded_event = _render_text(state, 160, 48)
    assert "summary" in expanded_event
    assert "summary-demo-auth" not in expanded_event
    assert "boundary" in expanded_event
    assert "raw context" in expanded_event
    assert "facts" in expanded_event
    assert "turns" in expanded_event

    summary_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:summary"
    )
    state.selected_pipeline_node_index = summary_index
    state.dispatch_key("enter")
    expanded_summary = _render_text(state, 160, 48)
    assert "Auth migration kept raw payload states explicit." in expanded_summary
    assert "summary-demo-auth" not in expanded_summary
    assert "emb-summary-demo-auth" not in expanded_summary
    assert "hash-summary-demo-auth" not in expanded_summary

    text_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:summary:text"
    )
    state.selected_pipeline_node_index = text_index
    memory = state.snapshot_data["inspector"]["pipeline_trace"]["memory"]
    tree = _pipeline_memory_tree(state, memory)
    selected_row = tree.renderables[text_index + 1]
    assert selected_row.spans[-1].style == "#eeeeee on #6a2f2f"

    facts_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:facts"
    )
    state.selected_pipeline_node_index = facts_index
    state.dispatch_key("enter")
    expanded_facts = _render_text(state, 160, 48)
    assert "demo-auth-tests" in expanded_facts

    fact_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:facts:demo-auth-tests"
    )
    state.selected_pipeline_node_index = fact_index
    state.dispatch_key("enter")
    expanded_fact = _render_text(state, 160, 48)
    assert "what" in expanded_fact
    assert "ctxpress keeps raw state transitions visible" in expanded_fact


def test_inspector_pipeline_expands_memory_event_turn_summaries() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="inspector")
    state.refresh(source)
    state.dispatch_key("p")
    state.dispatch_key("enter")

    turns_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:turns"
    )
    state.selected_pipeline_node_index = turns_index
    state.dispatch_key("enter")
    expanded_turns = _render_text(state, 160, 48)

    assert "turn 1" in expanded_turns
    assert "raw payload" in expanded_turns
    assert "state visible" in expanded_turns

    turn_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:turns:turn-demo-1"
    )
    state.selected_pipeline_node_index = turn_index
    state.dispatch_key("enter")
    turn_detail = _render_text(state, 160, 48)

    assert "topic" in turn_detail
    assert "auth migration raw state visibility" in turn_detail
    assert "summary" in turn_detail
    assert "tool: pytest tests/test_tui.py" in turn_detail

    topic_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-demo-auth:turns:turn-demo-1:topic"
    )
    state.selected_pipeline_node_index = topic_index
    state.dispatch_key("enter")
    topic_detail = _render_text(state, 160, 48)

    assert "keywords" in topic_detail
    assert "auth, migration, inspector" in topic_detail
    assert "deepseek-v4-flash" in topic_detail


def test_inspector_pipeline_mounts_open_event_facts_under_turns() -> None:
    state = TuiState(demo=True, screen="inspector", inspector_view="pipeline")
    state.snapshot_data = {
        "inspector": {
            "pipeline_trace": {
                "memory": {
                    "ready_event_count": 1,
                    "event_count": 1,
                    "events": [
                        {
                            "event_id": "event-open",
                            "event_index": 1,
                            "status": "open",
                            "turn_ids": ["turn-open"],
                            "facts": [],
                            "turns": [
                                {
                                    "turn_id": "turn-open",
                                    "turn_index": 1,
                                    "status": "available",
                                    "summary": "Open event turn.",
                                    "facts": [
                                        {
                                            "fact_id": "fact-open-candidate",
                                            "fact_type": "memory",
                                            "status": "candidate",
                                            "what": "Open event facts stay on turns.",
                                            "source_turn_ids": ["turn-open"],
                                        }
                                    ],
                                }
                            ],
                        }
                    ],
                }
            }
        }
    }
    state.expanded_pipeline_nodes.update(
        {
            "memory_event:event-open",
            "memory_event:event-open:turns",
            "memory_event:event-open:turns:turn-open",
            "memory_event:event-open:turns:turn-open:facts",
        }
    )

    nodes = state.pipeline_tree_nodes()
    node_ids = {str(node.get("node_id")) for node in nodes}
    rendered = _render_text(state, 120, 30)

    assert "memory_event:event-open:facts" not in node_ids
    assert "memory_event:event-open:turns:turn-open:facts" in node_ids
    assert any(node_id.endswith(":fact-open-candidate") for node_id in node_ids)
    assert "turn_facts=1" in rendered
    assert "facts=1" in rendered
    assert "Open event facts stay" in rendered


def test_inspector_pipeline_marks_fallback_event_facts() -> None:
    state = TuiState(demo=True, screen="inspector", inspector_view="pipeline")
    state.snapshot_data = {
        "inspector": {
            "pipeline_trace": {
                "memory": {
                    "ready_event_count": 1,
                    "event_count": 1,
                    "events": [
                        {
                            "event_id": "event-fallback",
                            "event_index": 1,
                            "status": "closed",
                            "turn_ids": ["turn-fallback"],
                            "facts": [
                                {
                                    "fact_id": "fact-fallback",
                                    "fact_type": "memory",
                                    "status": "active",
                                    "what": "Fallback facts are surfaced in the TUI.",
                                    "source_turn_ids": ["turn-fallback"],
                                    "fallback": True,
                                    "consolidation": "fallback",
                                    "rationale": "Fallback event consolidation from test.",
                                }
                            ],
                            "turns": [{"turn_id": "turn-fallback", "turn_index": 1}],
                        }
                    ],
                }
            }
        }
    }
    state.expanded_pipeline_nodes.update(
        {
            "memory_event:event-fallback",
            "memory_event:event-fallback:facts",
            "memory_event:event-fallback:facts:fact-fallback",
        }
    )

    rendered = _render_text(state, 120, 30)

    assert "facts=1 fallback=1" in rendered
    assert "1 facts fallback=1" in rendered
    assert "memory active fallback" in rendered
    assert "consolidation" in rendered
    assert "fallback" in rendered


def test_inspector_pipeline_pages_expanded_memory_tree() -> None:
    state = TuiState(demo=True, screen="inspector", inspector_view="pipeline")
    facts = [
        {
            "fact_id": f"fact-{index:02d}",
            "fact_type": "memory",
            "status": "active",
            "what": f"Pipeline fact {index:02d}",
        }
        for index in range(15)
    ]
    state.snapshot_data = {
        "inspector": {
            "pipeline_trace": {
                "memory": {
                    "ready_event_count": 1,
                    "event_count": 1,
                    "events": [
                        {
                            "event_id": "event-big",
                            "event_index": 1,
                            "status": "closed",
                            "turn_ids": ["turn-big"],
                            "facts": facts,
                            "turns": [{"turn_id": "turn-big", "turn_index": 1}],
                        }
                    ],
                }
            }
        }
    }
    state.expanded_pipeline_nodes.update({"memory_event:event-big", "memory_event:event-big:facts"})
    target_index = next(
        index
        for index, node in enumerate(state.pipeline_tree_nodes())
        if node.get("node_id") == "memory_event:event-big:facts:fact-13"
    )
    state.selected_pipeline_node_index = target_index
    memory = state.snapshot_data["inspector"]["pipeline_trace"]["memory"]

    console = Console(width=140, height=30, record=True, color_system=None)
    console.print(_pipeline_memory_tree(state, memory))
    rendered = console.export_text(styles=False)

    assert "page 2/2" in rendered
    assert "13-21/21" in rendered
    assert "n/N page" in rendered
    assert "PgUp/PgDn page" not in rendered
    assert "fact-13" in rendered
    assert "fact-00" not in rendered

    state.dispatch_key("N")
    assert state.selected_pipeline_node_index == target_index - PIPELINE_TREE_PAGE_SIZE
    state.dispatch_key("n")
    assert state.selected_pipeline_node_index == target_index


def test_payload_view_switches_forwarded_original_and_diff() -> None:
    state = TuiState(screen="inspector", inspector_view="payload")
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {"requests": [{"request_id": "req_payload"}]},
        "inspector": {
            "request_id": "req_payload",
            "raw_state": "available",
            "provider_format": "openai-chat",
            "raw_request": {
                "model": "gpt-test",
                "messages": [{"role": "user", "content": "raw user text"}],
            },
            "forwarded_payload_view": {
                "state": "recorded",
                "source": "auto_memory",
                "provider_format": "openai-chat",
                "payload": {
                    "model": "gpt-test",
                    "messages": [{"role": "user", "content": "forwarded memory text"}],
                },
                "exact": True,
                "body_bytes": 88,
                "payload_hash": "sha256:test-forwarded",
                "created_at": 1.0,
                "scrubbed": True,
                "note": None,
            },
            "wire_view": {},
            "block_overlay": {},
            "rewrite_view": {"rewrite_state": "none"},
        },
    }

    forwarded = _render_text(state, 120, 34)
    assert "f:forwarded" in forwarded
    assert "o:original" in forwarded
    assert "d:diff" in forwarded
    assert "forwarded request JSON" in forwarded
    assert "forwarded memory text" in forwarded

    state.dispatch_key("o")
    original = _render_text(state, 120, 34)
    assert state.inspector_payload_view == "original"
    assert "original request JSON" in original
    assert "raw user text" in original

    state.dispatch_key("d")
    diff = _render_text(state, 120, 44)
    assert state.inspector_view == "payload_diff"
    assert "original" in diff
    assert "forwarded" in diff
    assert "payload diff" in diff
    assert "± 01 user" in diff

    state.dispatch_key("enter")
    expanded = _render_text(state, 120, 44)
    assert "original detail" in expanded
    assert "forwarded detail" in expanded
    assert "raw user text" in expanded
    assert "forwarded memory" in expanded


def test_inspector_full_messages_labels_rewritten_source() -> None:
    state = TuiState(screen="inspector", inspector_view="blocks")
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {"requests": [{"request_id": "req"}]},
        "inspector": {
            "request_id": "req",
            "raw_state": "available",
            "provider_format": "anthropic",
            "wire_view": {},
            "rewrite_view": {"rewrite_state": "rewritten"},
            "block_overlay": {
                "blocks": [
                    {
                        "block_id": "atom1",
                        "title": "History",
                        "selected_depth": "metadata",
                        "tokens": 12,
                        "summary_status": "ready",
                        "cache_risk": "safe",
                        "gist": "metadata replacement",
                        "source_span_details": [
                            {
                                "json_path": "/messages/1",
                                "token_estimate": 12,
                                "source_text_origin": "rewritten",
                                "source_text": "[ctxpress metadata: atom=atom1]",
                                "source_text_available": True,
                            }
                        ],
                    }
                ]
            },
        },
    }

    state.dispatch_key("m")
    rendered = _render_text(state, 120, 28)

    assert "full messages" in rendered
    assert "/messages/1  12  rewritten" in rendered
    assert "[ctxpress metadata: atom=atom1]" in rendered


def test_inspector_block_map_handles_many_blocks() -> None:
    state = TuiState(demo=True, screen="inspector", inspector_view="blocks")
    snapshot = demo_snapshot()
    template = dict(snapshot["inspector"]["block_overlay"]["blocks"][0])
    blocks = []
    for idx in range(80):
        row = dict(template)
        row["block_id"] = f"atom:many:{idx:03d}"
        row["title"] = f"Block {idx:03d}"
        row["kind"] = ("tools_def", "system", "current_user", "tool_result")[idx % 4]
        row["tokens"] = (idx + 1) * 137
        row["selected_depth"] = "full"
        row["summary_status"] = "ready"
        row["cache_risk"] = "safe"
        row["source_span_details"] = [
            {
                "json_path": f"/messages/{idx}",
                "token_estimate": row["tokens"],
                "preview": f"block {idx}",
                "source_text": f"block {idx}",
            }
        ]
        blocks.append(row)
    snapshot["inspector"]["block_overlay"]["blocks"] = blocks
    state.snapshot_data = snapshot
    state.selected_inspector_block_index = 40

    rendered = _render_text(state, 100, 30)

    assert "block map" in rendered
    assert "80 blocks" in rendered
    assert "selected 41/80" in rendered
    assert "5,617t" in rendered
    assert "/80" in rendered


def test_hundled_overlays_and_dangerous_action_confirmation() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    state.dispatch_key("?")
    assert state.overlay == "help"
    assert "help" in _render_text(state, 100, 30)

    state.dispatch_key("?")
    state.dispatch_key("/")
    state.dispatch_key("h")
    state.dispatch_key("i")
    assert state.filter_active is True
    assert state.filter_text == "hi"
    assert "filter: hi" in _render_text(state, 100, 30)
    state.dispatch_key("enter")
    assert state.filter_active is False

    state.dispatch_key("v")
    assert state.overlay == "view"
    assert "view menu" in _render_text(state, 100, 30)

    state.dispatch_key("c")
    assert state.overlay == "config"
    assert "config" in _render_text(state, 100, 30)

    state.dispatch_key("enter")
    assert state.confirm is not None
    assert state.overlay == "confirm"
    state.dispatch_key("y", source)
    assert state.confirm is None
    assert "release: demo" in state.status

    state.dispatch_key("x")
    assert state.confirm is not None
    assert state.confirm.action == "fallback_transparent"
    state.dispatch_key("esc")
    assert state.confirm is None


def test_client_fetches_live_snapshot_and_actions() -> None:
    calls: list[tuple[str, str]] = []
    posted: dict[str, dict] = {}
    hold = {"status": "disarmed"}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path == "/_api/health":
            return _json({"status": "ok", "version": "test"})
        if path == "/_api/hitl/hold-next":
            if request.method == "GET":
                return _json({"status": hold["status"], "scope": "global"})
            if request.method == "POST":
                hold["status"] = "armed"
                return _json({"status": "armed", "scope": "global"})
            if request.method == "DELETE":
                hold["status"] = "disarmed"
                return _json({"status": "disarmed", "scope": "global"})
        if path == "/_api/tui/overview":
            return _json({"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}})
        if path == "/_api/tui/context-cache":
            return _json({"window": {}, "cache": {"risk": "cache_risk_unknown"}})
        if path == "/_api/tui/requests":
            return _json(
                {
                    "selected_request_id": "req1",
                    "requests": [{"request_id": "req1", "state": "hitl_pending"}],
                }
            )
        if path == "/_api/turns/req1/inspector":
            return _json({"request_id": "req1", "raw_state": "raw_request_unavailable"})
        if path == "/_api/tui/hitl-review/req1":
            return _json({"request_id": "req1", "blocks": [{"block_id": "block1"}]})
        if path == "/_api/tui/hitl-context/req1":
            return _json(
                {
                    "request_id": "req1",
                    "card_collections": [],
                    "available_cards": [],
                    "draft": {"draft_id": "draft:req1", "request_id": "req1", "selections": []},
                    "compile_result": {"status": "ok"},
                    "global_map": {},
                }
            )
        if path == "/_api/tui/hitl-context/req1/events":
            return _json(
                {
                    "request_id": "req1",
                    "index_state": {"state": "ready"},
                    "events": [
                        {
                            "event_id": "event-1",
                            "summary": "Remembered auth work",
                            "turn_count": 2,
                            "fact_count": 1,
                            "tool_count": 0,
                            "source_span_count": 1,
                            "index_state": "ready",
                        }
                    ],
                    "next_cursor": None,
                }
            )
        if path == "/_api/tui/hitl-context/req1/events/event-1/cards":
            return _json(
                {
                    "request_id": "req1",
                    "event_id": "event-1",
                    "cards": [{"card_id": "turn:event-1:turn-1", "collection_id": "summaries"}],
                    "card_collections": [],
                    "cards_by_family": {"turn_summary": ["turn:event-1:turn-1"]},
                }
            )
        if path == "/_api/tui/hitl-context/req1/draft":
            posted["context_draft"] = json_body(request)
            return _json({"status": "draft"})
        if path == "/_api/tui/hitl-context/req1/compile":
            posted["context_compile"] = json_body(request)
            return _json({"status": "ok"})
        if path == "/_api/tui/hitl-context/req1/release":
            posted["context_release"] = json_body(request)
            return _json({"status": "released"})
        if path == "/_api/tui/blocks/block1":
            return _json({"block_id": "block1", "summary_status": "summary_missing"})
        if path == "/_api/tui/action-preview":
            posted["action_preview"] = json_body(request)
            return _json({"preview": {"status": "rejected", "code": "protected_atom"}})
        if path == "/_api/hitl/req1/preview":
            posted["hitl_preview"] = json_body(request)
            return _json({"status": "ok", "estimated_tokens_saved": 22})
        if path == "/_api/hitl/req1/release":
            posted["release"] = json_body(request)
            return _json({"status": "released"})
        if path == "/_api/hitl/req1/use-auto":
            return _json({"status": "released", "action": "use_auto"})
        if path == "/_api/hitl/req1/cancel":
            return _json({"status": "cancelled", "action": "fallback_transparent"})
        if path == "/_api/tui/blocks/block1/summary":
            posted["edit_summary"] = json_body(request)
            return _json({"status": "ok"})
        if path == "/_api/tui/semantic-candidates/cand1/confirm":
            posted["confirm_candidate"] = json_body(request)
            return _json({"status": "confirmed"})
        if path == "/_api/tui/semantic-candidates/cand1/reject":
            posted["reject_candidate"] = json_body(request)
            return _json({"status": "rejected"})
        if path == "/_api/tui/recipes":
            posted["save_recipe"] = json_body(request)
            return _json({"status": "saved"})
        if path == "/_api/hitl/req1/stage":
            posted["stage_plan"] = json_body(request)
            return _json({"status": "staged"})
        if path == "/_api/tui/staged-plans/stage1/apply":
            posted["apply_staged_plan"] = json_body(request)
            return _json({"status": "released"})
        if path == "/_api/tui/staged-plans/stage1" and request.method == "DELETE":
            return _json({"status": "discarded"})
        return httpx.Response(404, json={"code": "not_found", "error": path})

    client = TuiClient(
        "http://testserver",
        transport=httpx.MockTransport(handler),
    )
    try:
        snapshot = client.fetch_snapshot(selected_request_id="req1")
        assert snapshot["health"]["status"] == "ok"
        assert snapshot["hold_next"]["status"] == "disarmed"
        assert snapshot["hitl_review"]["blocks"][0]["block_id"] == "block1"
        assert snapshot["hitl_context"]["request_id"] == "req1"
        assert snapshot["hitl_context"]["memory_events"][0]["event_id"] == "event-1"
        assert snapshot["block_detail"]["summary_status"] == "summary_missing"
        assert snapshot["action_preview"]["preview"]["code"] == "protected_atom"

        assert client.toggle_hold_next()["status"] == "armed"
        assert client.toggle_hold_next()["status"] == "disarmed"
        assert client.preview_hitl("req1", {"block_levels": {"a1": "L1_PREVIEW"}})["status"] == "ok"
        assert (
            client.hitl_context_draft("req1", {"selection": {"card_id": "c1"}})["status"] == "draft"
        )
        assert client.hitl_context_compile("req1", {"draft": {"draft_id": "d1"}})["status"] == "ok"
        assert client.hitl_context_events("req1")["events"][0]["event_id"] == "event-1"
        assert (
            client.hitl_context_event_cards("req1", "event-1")["cards"][0]["card_id"]
            == "turn:event-1:turn-1"
        )
        assert (
            client.hitl_context_release("req1", {"draft": {"draft_id": "d1"}})["status"]
            == "released"
        )
        assert client.release("req1", {"pinned_atoms": ["a1"]})["status"] == "released"
        assert client.use_auto("req1")["action"] == "use_auto"
        assert client.cancel("req1")["action"] == "fallback_transparent"
        assert client.edit_summary("block1", {"summary_text": "edited"})["status"] == "ok"
        assert (
            client.confirm_candidate("cand1", {"target_content_hash": "h"})["status"] == "confirmed"
        )
        assert (
            client.reject_candidate("cand1", {"target_content_hash": "h"})["status"] == "rejected"
        )
        assert client.save_recipe({"name": "saved"})["status"] == "saved"
        assert client.stage_plan("req1", {"block_levels": {}})["status"] == "staged"
        assert (
            client.apply_staged_plan("stage1", {"cache_impact_ack": True})["status"] == "released"
        )
        assert client.discard_staged_plan("stage1")["status"] == "discarded"
    finally:
        client.close()

    assert ("GET", "/_api/tui/overview") in calls
    assert ("GET", "/_api/hitl/hold-next") in calls
    assert ("GET", "/_api/tui/hitl-context/req1/events") in calls
    assert ("GET", "/_api/tui/hitl-context/req1/events/event-1/cards") in calls
    assert ("POST", "/_api/hitl/hold-next") in calls
    assert ("DELETE", "/_api/hitl/hold-next") in calls
    assert ("POST", "/_api/hitl/req1/cancel") in calls
    assert posted["action_preview"]["to_depth"] == "omit"
    assert posted["hitl_preview"]["block_levels"]["a1"] == "L1_PREVIEW"
    assert posted["context_draft"]["selection"]["card_id"] == "c1"
    assert posted["context_compile"]["draft"]["draft_id"] == "d1"
    assert posted["context_release"]["draft"]["draft_id"] == "d1"
    assert posted["release"]["pinned_atoms"] == ["a1"]
    assert posted["edit_summary"]["summary_text"] == "edited"
    assert posted["confirm_candidate"]["target_content_hash"] == "h"
    assert posted["save_recipe"]["name"] == "saved"
    assert posted["apply_staged_plan"]["cache_impact_ack"] is True


def test_tui_hold_next_shortcut_toggles_latch_status() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True)
    state.refresh(source)

    state.dispatch_key("h", source)

    assert state.snapshot_data["hold_next"]["status"] == "armed"
    assert state.status == "HITL hold-next armed"
    assert state.screen == "overview"
    assert "h hold:armed" in _render_text(state, 140, 40)

    state.dispatch_key("H", source)

    assert state.snapshot_data["hold_next"]["status"] == "disarmed"
    assert state.status == "HITL hold-next disarmed"


def test_client_prefers_backend_selected_pending_request() -> None:
    calls: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path == "/_api/health":
            return _json({"status": "ok", "version": "test"})
        if path == "/_api/tui/overview":
            return _json(
                {
                    "proxy": {"status": "running"},
                    "counters": {"pending_hitl": 1},
                    "summary_workers": {},
                }
            )
        if path == "/_api/tui/context-cache":
            return _json({"window": {}, "cache": {"risk": "cache_risk_unknown"}})
        if path == "/_api/tui/requests":
            return _json(
                {
                    "selected_request_id": "req_pending",
                    "requests": [
                        {"request_id": "req_pending", "state": "hitl_pending"},
                        {"request_id": "req_old", "state": "completed"},
                    ],
                }
            )
        if path == "/_api/turns/req_pending/inspector":
            return httpx.Response(404, json={"code": "not_found", "error": "pending"})
        if path == "/_api/tui/hitl-review/req_pending":
            return _json({"request_id": "req_pending", "blocks": [{"block_id": "block1"}]})
        if path == "/_api/tui/blocks/block1":
            return _json({"block_id": "block1", "summary_status": "summary_missing"})
        if path == "/_api/tui/action-preview":
            return _json({"preview": {"status": "ok", "code": None}})
        return httpx.Response(404, json={"code": "not_found", "error": path})

    client = TuiClient("http://testserver", transport=httpx.MockTransport(handler))
    try:
        snapshot = client.fetch_snapshot(selected_request_id="req_old")
    finally:
        client.close()

    assert snapshot["hitl_review"]["request_id"] == "req_pending"
    assert ("GET", "/_api/tui/hitl-review/req_pending") in calls
    assert ("GET", "/_api/tui/hitl-review/req_old") not in calls


def test_live_payload_view_fetches_full_inspector_raw_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/_api/health":
            return _json({"status": "ok", "version": "test"})
        if path == "/_api/tui/overview":
            return _json({"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}})
        if path == "/_api/tui/context-cache":
            return _json({"window": {}, "cache": {"risk": "cache_risk_unknown"}})
        if path == "/_api/tui/requests":
            return _json(
                {
                    "selected_request_id": "req_raw",
                    "requests": [{"request_id": "req_raw", "summary": "raw request"}],
                }
            )
        if path == "/_api/turns/req_raw/inspector":
            return _json(
                {
                    "request_id": "req_raw",
                    "raw_state": "available",
                    "provider_format": "anthropic",
                    "wire_view": {},
                    "block_overlay": {},
                    "rewrite_view": {"rewrite_state": "none"},
                }
            )
        if path == "/_api/turns/req_raw/messages":
            return _json(
                {
                    "turn_id": "req_raw",
                    "raw_request": {
                        "model": "claude-sonnet-4",
                        "messages": [
                            {"role": "user", "content": "show live raw payload"},
                            *[
                                {"role": "assistant", "content": f"raw line {index}"}
                                for index in range(18)
                            ],
                        ],
                        "zz_tail": "raw-tail",
                    },
                }
            )
        if path == "/_api/tui/hitl-review/req_raw":
            return httpx.Response(404, json={"code": "not_pending", "error": "not pending"})
        return httpx.Response(404, json={"code": "not_found", "error": path})

    client = TuiClient("http://testserver", transport=httpx.MockTransport(handler))
    try:
        snapshot = client.fetch_snapshot(selected_request_id="req_raw")
    finally:
        client.close()

    state = TuiState(base_url="http://testserver", screen="inspector", inspector_view="payload")
    state.snapshot_data = snapshot
    payload_view = _render_text(state, 120, 32)
    assert "payload" in payload_view
    assert "original request JSON" in payload_view
    assert '"messages": [' in payload_view
    assert "show live raw payload" in payload_view
    assert "raw_request_unavailable" not in payload_view

    state.dispatch_key("enter")
    raw_overlay = _render_text(state, 120, 32)
    assert "full raw" in raw_overlay
    assert "v more below" in raw_overlay
    state.dispatch_key("end")
    raw_overlay_end = _render_text(state, 120, 32)
    assert '"zz_tail": "raw-tail"' in raw_overlay_end
    assert "claude-sonnet-4" in raw_overlay_end


def test_long_request_list_keeps_selected_request_visible() -> None:
    state = TuiState()
    state.selected_request_index = 18
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {
            "requests": [
                {
                    "request_id": f"req-{i:02d}",
                    "summary": f"Request {i:02d}",
                    "state": "completed",
                    "model": "m",
                    "tokens": i,
                    "cache_read_ratio": 0.0,
                }
                for i in range(30)
            ]
        },
    }

    rendered = _render_text(state, 140, 40)

    assert "Request 18" in rendered
    assert "10-27/30" in rendered
    assert "Request 00" not in rendered
    assert re.search(r">\s+Request 18", rendered)

    state.filter_text = "Request 29"
    state._clamp_selection()
    assert state.selected_request_index == 0
    filtered = _render_text(state, 140, 40)
    assert "Request 29" in filtered
    assert "Request 18" not in filtered


def test_long_hitl_block_list_keeps_selected_block_visible() -> None:
    state = TuiState(screen="hitl")
    state.selected_block_index = 14
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {"requests": [{"request_id": "req", "summary": "selected"}]},
        "hitl_review": {
            "request_id": "req",
            "plan_id": "plan",
            "budget": {"payload_tokens": 100, "context_window": 200, "saved_tokens": 10},
            "cache": {"risk": "cache_risk_unknown"},
            "blocks": [
                {
                    "block_id": f"block-{i:02d}",
                    "title": f"Block {i:02d}",
                    "depth": "full",
                    "tokens": i,
                    "status": "summary_missing",
                    "cache_risk": "safe",
                }
                for i in range(20)
            ],
        },
        "block_detail": {"block_id": "block-14", "summary_status": "summary_missing"},
        "action_preview": {"preview": {"status": "ok", "estimated_tokens_saved": 0}},
    }

    rendered = _render_text(state, 160, 40)

    assert "Block 14" in rendered
    assert "page 3/4" in rendered
    assert "11-15/20" in rendered
    assert "Block 00" not in rendered
    assert re.search(r">\s+Block 14", rendered)


def test_long_hitl_block_page_keeps_detail_panels_visible() -> None:
    state = TuiState(screen="hitl")
    state.selected_block_index = 18
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {"requests": [{"request_id": "req", "summary": "selected"}]},
        "hitl_review": {
            "request_id": "req",
            "plan_id": "plan",
            "budget": {"payload_tokens": 1000, "context_window": 2000, "saved_tokens": 10},
            "cache": {"risk": "cache_risk_unknown"},
            "blocks": [
                {
                    "block_id": f"block-{i:02d}",
                    "title": f"Block {i:02d}",
                    "depth": "full",
                    "selected_depth": "full",
                    "tokens": i,
                    "status": "summary_missing",
                    "cache_risk": "safe",
                    "gist": "long context item that should stay on one rendered row",
                }
                for i in range(24)
            ],
        },
        "block_detail": {"block_id": "block-18", "summary_status": "summary_missing"},
        "action_preview": {"preview": {"status": "ok", "estimated_tokens_saved": 0}},
    }

    rendered = _render_text(state, 140, 30)

    assert "page 4/5" in rendered
    assert "Block 18" in rendered
    assert "selected block" in rendered
    assert "omit preview" in rendered


def test_hitl_screen_uses_plain_navigation_for_blocks() -> None:
    state = TuiState(screen="hitl")
    state.snapshot_data = {
        "hitl_review": {
            "blocks": [
                {"block_id": "block-0"},
                {"block_id": "block-1"},
                {"block_id": "block-2"},
            ]
        },
        "requests": {
            "requests": [
                {"request_id": "req-0"},
                {"request_id": "req-1"},
            ]
        },
    }

    state.dispatch_key("j")
    assert state.selected_block_index == 1
    assert state.selected_request_index == 0

    state.dispatch_key("down")
    assert state.selected_block_index == 2
    assert state.selected_request_index == 0

    state.dispatch_key("k")
    assert state.selected_block_index == 1
    state.dispatch_key("up")
    assert state.selected_block_index == 0

    for idx in range(3, 12):
        state.snapshot_data["hitl_review"]["blocks"].append({"block_id": f"block-{idx}"})

    state.dispatch_key("pagedown")
    assert state.selected_block_index == 5
    state.dispatch_key("pagedown")
    assert state.selected_block_index == 10
    state.dispatch_key("pageup")
    assert state.selected_block_index == 5


def test_hitl_review_renders_decision_and_readable_block_gists() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)
    state.snapshot_data.pop("hitl_context", None)

    rendered = _render_text(state, 140, 40)

    assert "decision" in rendered
    assert "Enter release draft" in rendered
    assert "x original" in rendered
    assert "gist" in rendered
    assert "selected block" in rendered
    assert "omit preview" in rendered
    assert ", prev  . next turn" not in rendered
    assert "Generate title for migration plan" not in rendered


def test_hitl_context_ide_renders_panels_and_demo_variants() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)

    rendered = _render_text(state, 140, 44)

    assert "hitl context ide" in rendered
    assert "Available Context" in rendered
    assert "Context Draft" in rendered
    assert "Compile Preview" in rendered
    assert "MemoryEvents" in rendered
    assert "event-demo-auth" in rendered
    assert "lazy" in rendered
    assert "scope conversation" in rendered
    assert "logical draft" in rendered
    assert "physical order" in rendered
    assert "regression" in rendered
    assert "tests." in rendered
    assert "z/n collection" in rendered
    assert "←→ collection" not in rendered
    assert "[/] collection" not in rendered
    assert ", prev  . next turn" not in rendered
    assert "Generate title for migration plan" not in rendered
    assert "selected block" not in rendered
    assert "omit preview" not in rendered
    variants = demo_snapshot()["hitl_context_variants"]
    assert set(variants) == {
        "success",
        "overflow",
        "missing_summary_fallback",
        "tool_conflict",
    }
    assert variants["overflow"]["compile_result"]["hints"][0]["code"] == "context_window_exceeded"


def test_hitl_context_actions_update_draft_compile_and_release_body() -> None:
    source = _RecordingSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)
    state.selected_context_collection_index = 2
    state.selected_block_index = 0

    assert state.add_selected_context_card(source=source) is True
    context = state.snapshot_data["hitl_context"]
    selections = context["draft"]["selections"]
    assert selections[-1]["card_id"] == "tool_cluster:demo-read"

    assert state.compile_context_draft(source) is True
    assert context["compile_result"]["status"] == "warning"

    state.request_action("release_context")
    state.dispatch_key("y", source)
    assert source.actions["release_context"]["draft"]["draft_id"] == "draft:req_demo_hitl"


def test_hitl_context_lazy_loads_selected_memory_event_cards() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)
    context = state.snapshot_data["hitl_context"]

    assert all(
        card.get("card_id") != "fact:demo-replacement-tests" for card in context["available_cards"]
    )

    state.selected_memory_event_index = 1
    assert state.load_selected_memory_event_cards(source) is True

    context = state.snapshot_data["hitl_context"]
    assert state.status == "loaded 3 cards from event-demo-tests"
    assert state.active_hitl_focus() == "cards"
    assert any(
        card.get("card_id") == "fact:demo-replacement-tests" for card in context["available_cards"]
    )
    assert context["memory_events"][1]["cards_loaded"] is True
    assert context["memory_events"][1]["loaded_card_count"] == 3

    state.selected_block_index = 1
    rendered = _render_text(state, 140, 44)
    assert "event-demo-tests" in rendered
    assert "Replacement" in rendered
    assert "release needs" in rendered


def test_hitl_context_collection_navigation_uses_letter_keys() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)

    assert state.selected_context_collection()["collection_id"] == "facts"

    state.dispatch_key("n", source)
    assert state.selected_context_collection()["collection_id"] == "summaries"

    state.dispatch_key("z", source)
    assert state.selected_context_collection()["collection_id"] == "facts"


def test_hitl_context_empty_cards_jk_moves_memory_events() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)
    context = state.snapshot_data["hitl_context"]
    context["available_cards"] = []
    context["card_collections"] = [
        {**collection, "count": 0, "loaded_count": 0, "total_tokens": 0}
        for collection in context["card_collections"]
    ]
    state.selected_context_collection_index = 0
    state.selected_memory_event_index = 0
    state._clamp_selection()

    assert state.active_hitl_focus() == "events"

    state.dispatch_key("j", source)

    assert state.selected_memory_event_index == 1
    assert state.selected_block_index == 0


def test_hitl_context_defaults_to_first_non_empty_collection() -> None:
    state = TuiState(demo=True, screen="hitl")
    state.refresh(DemoDataSource())
    context = state.snapshot_data["hitl_context"]
    summary_cards = [
        card for card in context["available_cards"] if card.get("collection_id") == "summaries"
    ]
    context["available_cards"] = summary_cards
    for collection in context["card_collections"]:
        collection["count"] = 1 if collection.get("collection_id") == "summaries" else 0
        collection["loaded_count"] = 0
        collection["total_tokens"] = 96 if collection.get("collection_id") == "summaries" else 0
    state.selected_context_collection_index = 0
    state.selected_block_index = 0

    state._clamp_selection()

    assert state.selected_context_collection()["collection_id"] == "summaries"
    assert state.active_hitl_focus() == "cards"


def test_hitl_context_without_memory_or_cards_falls_back_to_legacy() -> None:
    source = DemoDataSource()
    state = TuiState(demo=True, screen="hitl")
    state.refresh(source)
    state.snapshot_data["hitl_review"]["blocks"] = [
        {"block_id": "block-0", "title": "First legacy block"},
        {"block_id": "block-1", "title": "Second legacy block"},
    ]
    context = state.snapshot_data["hitl_context"]
    context["available_cards"] = []
    context["card_collections"] = []
    context["memory_events"] = []
    context["memory_events_index_state"] = {
        "state": "indexing",
        "reason": "memory_events_missing",
    }
    state._clamp_selection()

    rendered = _render_text(state, 140, 40)

    assert state.has_usable_context_ide() is False
    assert "hitl assembly editor" in rendered
    state.dispatch_key("j", source)
    assert state.selected_block_index == 1


def test_hitl_memory_event_browser_pages_selected_event() -> None:
    state = TuiState(demo=True, screen="hitl")
    state.refresh(DemoDataSource())
    context = state.snapshot_data["hitl_context"]
    context["available_cards"] = []
    context["card_collections"] = []
    context["memory_events"] = [
        {
            "event_id": f"event-page-{index:02d}",
            "summary": f"Paged event {index}",
            "turn_count": 1,
            "fact_count": 0,
            "tool_count": 0,
            "source_span_count": 0,
            "index_state": "ready",
            "cards_loaded": False,
            "loaded_card_count": 0,
        }
        for index in range(7)
    ]
    state.selected_memory_event_index = 5
    state._clamp_selection()

    rendered = _render_text(state, 140, 44)

    assert "page 2/2" in rendered
    assert "event-page-05" in rendered
    assert "event-page-00" not in rendered


def test_hitl_fact_cards_page_by_five_and_show_full_detail() -> None:
    state = TuiState(demo=True, screen="hitl")
    state.refresh(DemoDataSource())
    context = state.snapshot_data["hitl_context"]
    fact_cards = []
    for index in range(12):
        number = index + 1
        fact_cards.append(
            {
                "card_id": f"fact:test-{number:02d}",
                "collection_id": "facts",
                "kind": "fact",
                "title": f"Fact number {number:02d}",
                "text_preview": (
                    f"Fact number {number:02d}: The user wants the Fact card interface "
                    "to show a complete durable memory sentence with enough explanatory "
                    "tail text visible below the card list."
                ),
                "source_refs": [f"source:req_demo_hitl:/messages/{number}"],
                "backing_atom_ids": [f"atom:fact:{number}"],
                "tokens_full": 32,
                "tokens_summary": None,
                "state": "available",
                "retrieval": None,
                "summary_status": None,
                "representation_options": ["add", "remove"],
                "metadata": {"fact_type": "preference", "confidence": 0.91},
            }
        )
    context["available_cards"] = fact_cards + [
        card for card in context["available_cards"] if card.get("collection_id") != "facts"
    ]
    context["card_collections"][0].update(
        {"count": 12, "loaded_count": 0, "issue_count": 0, "total_tokens": 384}
    )
    context["draft"]["selections"] = []
    state.selected_context_collection_index = 0
    state.selected_block_index = 6

    rendered = _render_text(state, 140, 44)

    assert "page 2/3" in rendered
    assert "Fact number 06" in rendered
    assert "Fact number 10" in rendered
    assert "Fact number 01" not in rendered
    assert "tail text visible" in rendered
    assert "below the card list." in rendered


def test_hitl_fact_card_expand_key_uses_context_card_not_legacy_block() -> None:
    state = TuiState(demo=True, screen="hitl")
    state.refresh(DemoDataSource())
    context = state.snapshot_data["hitl_context"]
    long_fact = {
        "card_id": "fact:test-expand",
        "collection_id": "facts",
        "kind": "fact",
        "title": "Expandable fact",
        "text_preview": (
            "Expandable fact: "
            + " ".join(f"detail-{index:02d}" for index in range(60))
            + " FINALTAIL"
        ),
        "source_refs": ["source:req_demo_hitl:/messages/99"],
        "backing_atom_ids": ["atom:fact:expand"],
        "tokens_full": 96,
        "tokens_summary": None,
        "state": "available",
        "retrieval": None,
        "summary_status": None,
        "representation_options": ["add", "remove"],
        "metadata": {"fact_type": "memory"},
    }
    context["available_cards"] = [long_fact] + [
        card for card in context["available_cards"] if card.get("collection_id") != "facts"
    ]
    context["card_collections"][0].update(
        {"count": 1, "loaded_count": 0, "issue_count": 0, "total_tokens": 96}
    )
    context["draft"]["selections"] = []
    state.selected_context_collection_index = 0
    state.selected_block_index = 0

    collapsed = _render_text(state, 140, 28)
    assert "e detail" in collapsed

    state.dispatch_key("e", DemoDataSource())
    expanded = _render_text(state, 140, 28)

    assert state.overlay == "context_card_detail"
    assert "fact:test-expand" in state.expanded_context_cards
    assert "full fact fact:test-expand" in expanded
    assert "FINALTAIL" in expanded
    assert "Esc close" in expanded


def test_hitl_non_fact_context_cards_page_and_expand_detail() -> None:
    cases = [
        (1, "summaries", "segment", "Summary", "full summary"),
        (2, "tools", "tool_cluster", "Tool", "full tool"),
        (3, "sources", "source_span", "Source", "full source"),
    ]
    for collection_index, collection_id, kind, title_prefix, overlay_title in cases:
        state = TuiState(demo=True, screen="hitl")
        state.refresh(DemoDataSource())
        context = state.snapshot_data["hitl_context"]
        cards = []
        for index in range(7):
            number = index + 1
            cards.append(
                {
                    "card_id": f"{kind}:test-{number:02d}",
                    "collection_id": collection_id,
                    "kind": kind,
                    "title": f"{title_prefix} card {number:02d}",
                    "text_preview": f"{title_prefix} preview {number:02d}",
                    "text_full": (
                        f"{title_prefix} card {number:02d} full detail body. "
                        f"FULLTAIL-{collection_id}"
                    ),
                    "source_refs": [f"source:req_demo_hitl:/messages/{number}"],
                    "backing_atom_ids": [f"atom:{collection_id}:{number}"],
                    "tokens_full": 44,
                    "tokens_summary": 12 if kind == "segment" else None,
                    "state": "available",
                    "retrieval": None,
                    "summary_status": "llm_ready" if kind == "segment" else None,
                    "representation_options": ["summary", "full", "remove"]
                    if kind == "segment"
                    else ["add", "remove"],
                    "metadata": {"json_path": f"/messages/{number}"},
                }
            )
        context["available_cards"] = cards + [
            card
            for card in context["available_cards"]
            if card.get("collection_id") != collection_id
        ]
        context["card_collections"][collection_index].update(
            {"count": 7, "loaded_count": 0, "issue_count": 0, "total_tokens": 308}
        )
        state.selected_context_collection_index = collection_index
        state.selected_block_index = 5

        rendered = _render_text(state, 140, 44)

        assert "page 2/2" in rendered
        assert f"{title_prefix} card 06" in rendered
        assert f"{title_prefix} card 01" not in rendered

        state.dispatch_key("e", DemoDataSource())
        expanded = _render_text(state, 140, 32)

        assert state.overlay == "context_card_detail"
        assert overlay_title in expanded
        assert f"FULLTAIL-{collection_id}" in expanded
        assert "Esc close" in expanded


def test_hitl_draft_sets_depth_and_builds_release_body() -> None:
    state = _lego_state()
    state.selected_block_index = 1

    assert state.set_selected_depth("summary") is True

    assert state.draft_dirty_count() == 1
    body = state.draft_body()
    assert body["block_levels"] == {"a_free": "L2_SUMMARY"}
    assert body["operations"] == [
        {"op": "SET_LEVEL", "atom_id": "a_free", "args": {"level": "L2_SUMMARY"}}
    ]


def test_hitl_draft_rejects_unavailable_depth_without_polluting_body() -> None:
    state = _lego_state(summary_available=False)
    state.selected_block_index = 1

    assert state.set_selected_depth("summary") is False

    assert state.draft_dirty_count() == 0
    assert state.draft_body()["block_levels"] == {}
    draft = state.active_draft()
    assert draft is not None
    assert draft.rejected_action == {
        "block_id": "a_free",
        "requested_depth": "summary",
        "code": "summary_missing",
    }


def test_hitl_draft_pin_omit_and_release_body_are_sent() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    source = _RecordingSource()

    state.dispatch_key("p")
    assert state.draft_body()["pinned_atoms"] == ["a_free"]
    state.dispatch_key("p")
    assert state.draft_body()["pinned_atoms"] == []

    state.dispatch_key("o", source)
    assert state.draft_body()["omitted_atoms"] == ["a_free"]

    state.dispatch_key("enter")
    state.dispatch_key("y", source)

    assert source.release_body["omitted_atoms"] == ["a_free"]
    assert source.release_body["pinned_atoms"] == []


def test_m6_hitl_keys_edit_summary_candidates_and_staged_plans() -> None:
    state = _lego_state()
    source = _RecordingSource()

    state.dispatch_key("E")
    assert state.summary_edit is not None
    state.dispatch_key("!")
    state.dispatch_key("enter", source)
    assert state.summary_edit is None
    assert source.actions["edit_summary"]["summary_text"].endswith("!")

    for key, action in (
        ("C", "confirm_candidate"),
        ("R", "reject_candidate"),
        ("W", "save_recipe"),
        ("S", "stage_plan"),
        ("A", "apply_staged_plan"),
        ("D", "discard_staged_plan"),
    ):
        state.dispatch_key(key)
        assert state.confirm is not None
        assert state.confirm.action == action
        state.dispatch_key("y", source)
        assert state.confirm is None

    assert source.actions["confirm_candidate"]["target_content_hash"] == "ch_free"
    assert source.actions["reject_candidate"]["target_content_hash"] == "ch_free"
    assert source.actions["save_recipe"]["request_id"] == "req1"
    assert source.actions["stage_plan"]["plan_id"] == "plan1"
    assert source.actions["apply_staged_plan"]["staged_plan_id"] == "stage1"
    assert source.actions["discard_staged_plan"]["staged_plan_id"] == "stage1"


def test_hitl_draft_rejects_unsafe_omit_and_keeps_draft_clean() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    source = _RecordingSource(omit_code="omit_schema_uncertain")

    state.dispatch_key("o", source)

    assert state.draft_dirty_count() == 0
    assert state.draft_body()["omitted_atoms"] == []
    assert "omit_schema_uncertain" in state.status


def test_hitl_draft_rejects_protected_depth_downgrade() -> None:
    state = _lego_state()
    state.selected_block_index = 0

    state.dispatch_key("v")

    assert state.draft_dirty_count() == 0
    assert state.draft_body()["block_levels"] == {}
    assert "protected_atom" in state.status


def test_hitl_preview_failure_preserves_local_draft() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    source = _RecordingSource(preview_error=RuntimeError("preview unavailable"))
    state.dispatch_key("v")
    before = state.draft_body()

    state.dispatch_key("P", source)

    assert state.draft_body() == before
    assert state.draft_dirty_count() == 1
    assert "preview unavailable" in state.last_error


def test_hitl_release_failure_preserves_local_draft() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    source = _RecordingSource(release_error=RuntimeError("release failed"))
    state.dispatch_key("v")
    before = state.draft_body()

    state.dispatch_key("enter")
    state.dispatch_key("y", source)

    assert state.draft_body() == before
    assert state.draft_dirty_count() == 1
    assert "release failed" in state.last_error


def test_hitl_render_shows_dirty_count_and_preview_status() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    state.dispatch_key("v")

    rendered = _render_text(state, 140, 40)

    assert "hitl assembly editor" in rendered
    assert "1 dirty" in rendered
    assert "preview dirty" in rendered
    assert "* " in rendered or "*-" in rendered


def test_hitl_diff_panel_shows_selected_block_before_and_after_text() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    state.snapshot_data["block_detail"]["depth_texts"] = {
        "full": "Full raw history with implementation details and noisy logs.",
        "summary": "[ctxpress summary]\nCompact migration summary.",
    }

    state.dispatch_key("s")
    rendered = _render_text(state, 160, 44)

    assert "block diff" in rendered
    assert "full -> summary" in rendered
    assert "- Full raw history with implementation details" in rendered
    assert "+ [ctxpress summary]" in rendered
    assert "+ Compact migration summary." in rendered


def test_hitl_diff_panel_is_visible_in_short_terminals() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    state.snapshot_data["block_detail"]["depth_texts"] = {
        "full": "Full raw history with implementation details.",
        "summary": "[ctxpress summary]\nCompact migration summary.",
    }

    state.dispatch_key("s")
    rendered = _render_text(state, 140, 24)

    assert "block diff" in rendered
    assert "full -> summary" in rendered


def test_hitl_full_diff_overlay_expands_and_scrolls() -> None:
    state = _lego_state()
    state.selected_block_index = 1
    state.snapshot_data["block_detail"]["depth_texts"] = {
        "full": "\n".join(f"raw line {idx:02d}" for idx in range(20)),
        "summary": "\n".join(["[ctxpress summary]", "compact line 01", "compact line 02"]),
    }

    state.dispatch_key("s")
    state.dispatch_key("d")
    rendered = _render_text(state, 150, 44)

    assert "full block diff" in rendered
    assert "original:full" in rendered
    assert "modified:summary" in rendered
    assert "1 - raw line 00" in rendered
    assert "1 + [ctxpress summary]" in rendered
    assert "j/k scroll" in rendered

    state.dispatch_key("pagedown")
    scrolled = _render_text(state, 150, 44)

    assert "^ more above" in scrolled
    assert "raw line 10" in scrolled


def test_live_source_release_uses_edited_draft_body() -> None:
    captured: dict[str, dict] = {}

    class Client:
        def release(self, request_id: str, body: dict) -> dict:
            captured["release"] = {"request_id": request_id, "body": body}
            return {"status": "released"}

        def use_auto(self, request_id: str) -> dict:
            return {"status": "released", "request_id": request_id}

        def cancel(self, request_id: str) -> dict:
            return {"status": "cancelled", "request_id": request_id}

    state = _lego_state()
    state.selected_block_index = 1
    state.dispatch_key("v")

    result = LiveDataSource(Client()).perform_action("release", state)

    assert result["status"] == "released"
    assert captured["release"]["body"]["block_levels"] == {"a_free": "L1_PREVIEW"}


def test_hitl_episode_rows_default_collapsed_and_expand_child_atoms() -> None:
    state = _episode_state()

    assert [_block["block_id"] for _block in state.hitl_blocks()] == ["cg_episode"]

    state.dispatch_key("e")

    assert [_block["block_id"] for _block in state.hitl_blocks()] == [
        "cg_episode",
        "a_one",
        "a_two",
    ]
    rendered = _render_text(state, 140, 40)
    assert "cg_episode expanded" in rendered
    assert "1-3/3" in rendered

    state.dispatch_key("e")

    assert [_block["block_id"] for _block in state.hitl_blocks()] == ["cg_episode"]


def test_hitl_episode_depth_writes_atom_level_draft_body() -> None:
    state = _episode_state()

    assert state.set_selected_depth("preview") is True

    assert state.draft_dirty_count() == 2
    body = state.draft_body()
    assert body["block_levels"] == {"a_one": "L1_PREVIEW", "a_two": "L1_PREVIEW"}
    assert body["operations"] == [
        {"op": "SET_LEVEL", "atom_id": "a_one", "args": {"level": "L1_PREVIEW"}},
        {"op": "SET_LEVEL", "atom_id": "a_two", "args": {"level": "L1_PREVIEW"}},
    ]
    assert "cg_episode" not in body["block_levels"]


def test_hitl_expanded_child_atom_edit_still_possible() -> None:
    state = _episode_state()
    state.dispatch_key("e")
    state.selected_block_index = 1

    state.dispatch_key("m")

    assert state.draft_body()["block_levels"] == {"a_one": "L0_METADATA"}
    assert state.effective_block_depth(state.hitl_blocks()[0]) == "mixed"


def test_hitl_episode_pin_omit_and_reset_apply_to_child_atoms() -> None:
    state = _episode_state()
    source = _RecordingSource()

    state.dispatch_key("p")
    assert state.draft_body()["pinned_atoms"] == ["a_one", "a_two"]

    state.dispatch_key("r")
    assert state.draft_body()["pinned_atoms"] == []

    state.dispatch_key("o", source)
    assert state.draft_body()["omitted_atoms"] == ["a_one", "a_two"]

    state.dispatch_key("r")
    assert state.draft_body()["omitted_atoms"] == []


def test_hitl_episode_rejects_unsafe_child_omit_without_polluting_draft() -> None:
    state = _episode_state()
    source = _RecordingSource(omit_code="omit_schema_uncertain")

    state.dispatch_key("o", source)

    assert state.draft_dirty_count() == 0
    assert state.draft_body()["omitted_atoms"] == []
    assert "omit_schema_uncertain" in state.status


def test_hitl_selected_block_shows_summary_error_detail() -> None:
    state = TuiState(screen="hitl")
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {"requests": [{"request_id": "req", "summary": "selected"}]},
        "hitl_review": {
            "request_id": "req",
            "plan_id": "plan",
            "budget": {"payload_tokens": 100, "context_window": 200, "saved_tokens": 10},
            "cache": {"risk": "cache_risk_unknown"},
            "blocks": [
                {
                    "block_id": "block-0",
                    "title": "Tools Def",
                    "depth": "full",
                    "tokens": 9000,
                    "status": "summary_error",
                    "summary_error": "HTTP 429: rate limited",
                    "cache_risk": "cache_risk_unknown",
                    "gist": "large tool schema",
                }
            ],
        },
        "block_detail": {
            "block_id": "block-0",
            "summary_status": "summary_error",
            "cache_risk": "cache_risk_unknown",
        },
        "action_preview": {"preview": {"status": "ok"}},
    }

    rendered = _render_text(state, 140, 40)

    assert "HTTP 429: rate limited" in rendered


def test_render_modules_have_no_io_or_backend_domain_imports() -> None:
    forbidden_import_roots = {
        "ctxpress.store",
        "ctxpress.blocks",
        "ctxpress.recipe",
        "ctxpress.proxy",
        "ctxpress.observe",
        "httpx",
        "urllib",
        "requests",
        "sqlite3",
        "asyncio",
    }
    forbidden_calls = {"open", "sleep"}
    for relative in (
        "ctxpress/tui/render.py",
        "ctxpress/tui/widgets.py",
        "ctxpress/tui/layout.py",
    ):
        tree = ast.parse(Path(relative).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name not in forbidden_import_roots
            elif isinstance(node, ast.ImportFrom) and node.module:
                assert not any(
                    node.module == root or node.module.startswith(f"{root}.")
                    for root in forbidden_import_roots
                )
            elif isinstance(node, ast.Call):
                func = node.func
                if isinstance(func, ast.Name):
                    assert func.id not in forbidden_calls
                elif isinstance(func, ast.Attribute):
                    assert func.attr not in forbidden_calls


def test_demo_fixture_is_stable_copy() -> None:
    first = demo_snapshot()
    first["health"]["status"] = "changed"
    second = demo_snapshot()
    assert second["health"]["status"] == "ok"


def _json(data: dict) -> httpx.Response:
    return httpx.Response(200, json=data)


def json_body(request: httpx.Request) -> dict:
    return json.loads(request.content.decode() or "{}")


def _lego_state(*, summary_available: bool = True) -> TuiState:
    available = ["full", "preview", "metadata", "stub", "omit"]
    summary_status = "summary_missing"
    if summary_available:
        available = ["full", "summary", "preview", "metadata", "stub", "omit"]
        summary_status = "ready"
    state = TuiState(screen="hitl")
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {"selected_request_id": "req1", "requests": [{"request_id": "req1"}]},
        "hitl_review": {
            "request_id": "req1",
            "plan_id": "plan1",
            "budget": {"payload_tokens": 200, "context_window": 1000, "saved_tokens": 0},
            "cache": {"risk": "cache_risk_unknown"},
            "staged_plans": [
                {
                    "staged_plan_id": "stage1",
                    "status": "staged",
                    "recipe_compat": {"block_levels": {"a_free": "L1_PREVIEW"}},
                }
            ],
            "blocks": [
                {
                    "block_id": "a_prot",
                    "resolved_atom_ids": ["a_prot"],
                    "title": "System",
                    "depth": "full",
                    "selected_depth": "full",
                    "tokens": 100,
                    "summary_status": "summary_missing",
                    "protected": True,
                    "available_depths": ["full"],
                    "token_cost_by_depth": {"full": 100, "preview": 10, "omit": 0},
                },
                {
                    "block_id": "a_free",
                    "resolved_atom_ids": ["a_free"],
                    "title": "History",
                    "depth": "full",
                    "selected_depth": "full",
                    "tokens": 100,
                    "summary_status": summary_status,
                    "protected": False,
                    "available_depths": available,
                    "token_cost_by_depth": {
                        "full": 100,
                        "summary": 30,
                        "preview": 12,
                        "metadata": 8,
                        "stub": 4,
                        "omit": 0,
                    },
                    "gist": "editable history",
                },
            ],
        },
        "block_detail": {
            "block_id": "a_free",
            "summary_status": summary_status,
            "content_hash": "ch_free",
            "resolved_atom_ids": ["a_free"],
            "gist": "editable history",
            "summary_artifacts": [
                {
                    "summary_id": "sum1",
                    "summary_text": "editable history",
                    "status": "active",
                    "content_hash": "ch_free",
                }
            ],
            "semantic_candidates": [
                {
                    "candidate_id": "cand1",
                    "kind": "constraint",
                    "text": "keep raw",
                    "state": "candidate",
                    "content_hash": "ch_free",
                    "resolved_atom_ids": ["a_free"],
                }
            ],
            "confirmed_semantic_blocks": [],
            "token_cost_by_depth": {
                "full": 100,
                "summary": 30,
                "preview": 12,
                "metadata": 8,
                "stub": 4,
                "omit": 0,
            },
        },
        "action_preview": {"preview": {"status": "ok"}},
    }
    return state


def _episode_state() -> TuiState:
    atom_rows = [
        {
            "block_id": "a_one",
            "resolved_atom_ids": ["a_one"],
            "title": "First atom",
            "depth": "full",
            "selected_depth": "full",
            "kind": "message",
            "tokens": 120,
            "summary_status": "ready",
            "protected": False,
            "available_depths": ["full", "summary", "preview", "metadata", "stub", "omit"],
            "token_cost_by_depth": {
                "full": 120,
                "summary": 34,
                "preview": 16,
                "metadata": 8,
                "stub": 4,
                "omit": 0,
            },
            "gist": "first child atom",
            "block_type": "atomic",
            "row_type": "atom",
        },
        {
            "block_id": "a_two",
            "resolved_atom_ids": ["a_two"],
            "title": "Second atom",
            "depth": "full",
            "selected_depth": "full",
            "kind": "message",
            "tokens": 80,
            "summary_status": "ready",
            "protected": False,
            "available_depths": ["full", "summary", "preview", "metadata", "stub", "omit"],
            "token_cost_by_depth": {
                "full": 80,
                "summary": 20,
                "preview": 12,
                "metadata": 8,
                "stub": 4,
                "omit": 0,
            },
            "gist": "second child atom",
            "block_type": "atomic",
            "row_type": "atom",
        },
    ]
    state = TuiState(screen="hitl")
    state.snapshot_data = {
        "overview": {"proxy": {"status": "running"}, "counters": {}, "summary_workers": {}},
        "context_cache": {"window": {}, "cache": {}, "mix": {}, "outside": {}},
        "health": {"status": "ok"},
        "requests": {
            "selected_request_id": "req_episode",
            "requests": [{"request_id": "req_episode"}],
        },
        "hitl_review": {
            "request_id": "req_episode",
            "plan_id": "plan_episode",
            "budget": {"payload_tokens": 200, "context_window": 1000, "saved_tokens": 0},
            "cache": {"risk": "cache_risk_unknown"},
            "blocks": [
                {
                    "block_id": "cg_episode",
                    "resolved_atom_ids": ["a_one", "a_two"],
                    "title": "Episode",
                    "depth": "full",
                    "selected_depth": "full",
                    "kind": "episode",
                    "episode_kind": "message",
                    "tokens": 200,
                    "summary_status": "ready",
                    "protected": False,
                    "available_depths": [
                        "full",
                        "summary",
                        "preview",
                        "metadata",
                        "stub",
                        "omit",
                    ],
                    "token_cost_by_depth": {
                        "full": 200,
                        "summary": 54,
                        "preview": 28,
                        "metadata": 16,
                        "stub": 8,
                        "omit": 0,
                    },
                    "gist": "editable grouped episode",
                    "child_count": 2,
                    "children": atom_rows,
                    "block_type": "episode",
                    "row_type": "episode",
                }
            ],
            "atom_blocks": atom_rows,
        },
        "block_detail": {
            "block_id": "cg_episode",
            "summary_status": "ready",
            "token_cost_by_depth": {
                "full": 200,
                "summary": 54,
                "preview": 28,
                "metadata": 16,
                "stub": 8,
                "omit": 0,
            },
        },
        "action_preview": {"preview": {"status": "ok"}},
    }
    return state


class _RecordingSource(DemoDataSource):
    def __init__(
        self,
        *,
        omit_code: str | None = None,
        preview_error: Exception | None = None,
        release_error: Exception | None = None,
    ) -> None:
        self.omit_code = omit_code
        self.preview_error = preview_error
        self.release_error = release_error
        self.release_body: dict = {}
        self.actions: dict[str, dict] = {}

    def preview_block_depth(
        self,
        request_id: str,
        block_id: str,
        *,
        from_depth: str,
        to_depth: str,
    ) -> dict:
        if self.omit_code:
            return {
                "preview": {
                    "status": "rejected",
                    "code": self.omit_code,
                    "effective_depth": from_depth,
                }
            }
        return {"preview": {"status": "ok", "code": None, "effective_depth": to_depth}}

    def preview_draft(self, request_id: str, body: dict) -> dict:
        if self.preview_error is not None:
            raise self.preview_error
        return {"status": "ok", "estimated_tokens_saved": 88, "changed_atoms": ["a_free"]}

    def perform_action(self, action: str, state: TuiState) -> dict:
        if action == "release":
            if self.release_error is not None:
                raise self.release_error
            self.release_body = state.draft_body()
            return {"status": "released"}
        if action == "release_context":
            self.actions[action] = state.context_draft_body()
            return {"status": "released"}
        if action == "edit_summary":
            self.actions[action] = state.summary_edit.body() if state.summary_edit else {}
            return {"status": "ok"}
        if action in {"confirm_candidate", "reject_candidate"}:
            candidate = state.selected_candidate()
            self.actions[action] = {"target_content_hash": candidate.get("content_hash")}
            return {"status": "confirmed" if action == "confirm_candidate" else "rejected"}
        if action in {"save_recipe", "stage_plan"}:
            from ctxpress.tui.state import _action_body_for_state

            self.actions[action] = _action_body_for_state(action, state)
            return {"status": "saved" if action == "save_recipe" else "staged"}
        if action in {"apply_staged_plan", "discard_staged_plan"}:
            self.actions[action] = state.selected_staged_plan()
            return {"status": "released" if action == "apply_staged_plan" else "discarded"}
        return super().perform_action(action, state)
