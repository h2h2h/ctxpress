"""Stable demo DTOs for `ctxpress tui --demo`."""

from __future__ import annotations

import copy

from ctxpress.tui.dto import Snapshot

DEMO_TIMESTAMP = 1_700_000_000.0


def demo_snapshot() -> Snapshot:
    data: Snapshot = {
        "health": {
            "status": "ok",
            "version": "demo",
            "uptime_seconds": 1842,
            "proxy_listening": "127.0.0.1:5757",
            "upstream_default": "https://api.anthropic.com",
            "store_path": "store_unavailable",
        },
        "overview": {
            "proxy": {
                "status": "running",
                "listen": "127.0.0.1:5757",
                "upstream": "https://api.anthropic.com",
            },
            "counters": {
                "active_sessions": 3,
                "requests_per_minute": 8.5,
                "pending_hitl": 1,
                "errors_5m": 1,
            },
            "summary_workers": {
                "enabled": True,
                "queued": 2,
                "running": 1,
                "budget_state": "ok",
            },
        },
        "context_cache": {
            "window": {
                "used_tokens": 136420,
                "context_window": 200000,
                "usage_ratio": 0.6821,
                "growth_tokens_per_minute": 3100,
            },
            "cache": {
                "read_ratio": 0.47,
                "frontier_position": 12400,
                "risk": "cache_risk_unknown",
                "confidence": "unknown",
            },
            "mix": {
                "protected": 23800,
                "recent": 8900,
                "active_topic": 62000,
                "memory": 9400,
                "manifest": 12600,
            },
            "outside": {"omitted_recoverable_tokens": 12000, "staged_plan_count": 2},
            "selected_session_id": "sess_demo",
            "selected_request_id": "req_demo_hitl",
        },
        "requests": {
            "selected_request_id": "req_demo_hitl",
            "requests": [
                {
                    "request_id": "req_demo_hitl",
                    "session_id": "sess_demo",
                    "conversation_id": "conv_demo",
                    "client": "claude-code",
                    "state": "hitl_pending",
                    "model": "claude-sonnet-4",
                    "tokens": 136420,
                    "cache_read_ratio": 0.47,
                    "plan_state": "draft",
                    "summary": "Review generated migration plan",
                    "selected": True,
                },
                {
                    "request_id": "req_demo_fallback",
                    "session_id": "sess_demo",
                    "conversation_id": "conv_demo",
                    "client": "proxy",
                    "state": "completed",
                    "model": "claude-sonnet-4",
                    "tokens": 98400,
                    "cache_read_ratio": 0.12,
                    "plan_state": "fallback",
                    "summary": "fallback_transparent after validation failure",
                    "selected": False,
                },
                {
                    "request_id": "req_demo_error",
                    "session_id": "sess_ops",
                    "conversation_id": "conv_ops",
                    "client": "openai-compatible",
                    "state": "upstream_error",
                    "model": "deepseek-chat",
                    "tokens": 32000,
                    "cache_read_ratio": 0.0,
                    "plan_state": "none",
                    "summary": "Provider returned upstream_error",
                    "selected": False,
                },
            ],
        },
        "inspector": {
            "turn_id": "req_demo_hitl",
            "request_id": "req_demo_hitl",
            "session_id": "sess_demo",
            "conversation_id": "conv_demo",
            "provider_format": "anthropic",
            "model": "claude-sonnet-4",
            "stream": True,
            "timestamp": DEMO_TIMESTAMP,
            "raw_state": "raw_request_unavailable",
            "wire_view": {
                "system": {"tokens": 2400, "blocks": []},
                "tools": [
                    {
                        "name": "bash",
                        "tokens": 1800,
                        "cache_control": False,
                        "is_mcp": False,
                        "raw_ref": None,
                    }
                ],
                "messages": [
                    {
                        "index": 17,
                        "role": "user",
                        "tokens": 8900,
                        "preview": "Please implement the migration and keep raw states explicit.",
                        "cache_control": False,
                        "raw_ref": None,
                    }
                ],
                "metadata": {"upstream_url": "https://api.anthropic.com", "content_type": None},
            },
            "composition": {
                "total_tokens": 136420,
                "system_tokens": 2400,
                "tool_definitions_tokens": 1800,
                "history_messages_tokens": 123320,
                "current_message_tokens": 8900,
                "cache_hint": {"breakpoints": [12400], "expects_cache": False},
                "usage": {
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 0,
                },
            },
            "block_overlay": {
                "view_mode": "atomic",
                "state": "raw_request_unavailable",
                "blocks": [
                    {
                        "block_id": "atom:system:0",
                        "wire_refs": [],
                        "source_spans": [],
                        "selected_depth": "full",
                        "summary_status": "summary_missing",
                        "cache_risk": "cache_risk_unknown",
                    },
                    {
                        "block_id": "atom:history:12",
                        "wire_refs": [],
                        "source_spans": [],
                        "selected_depth": "preview",
                        "summary_status": "summary_stale",
                        "cache_risk": "safe",
                    },
                ],
            },
            "rewrite_view": {
                "rewrite_state": "rewrite_unavailable",
                "applied_plan_id": "plan_demo_previous",
                "materialized_payload_id": None,
                "original_tokens": 136420,
                "rewritten_tokens": None,
                "changed_blocks": ["atom:history:12"],
                "fallback_reason": "fallback_transparent",
            },
            "raw_request": None,
        },
        "hitl_review": {
            "request_id": "req_demo_hitl",
            "plan_id": "plan_req_demo_hitl",
            "mode": "balanced",
            "budget": {
                "payload_tokens": 118300,
                "context_window": 200000,
                "saved_tokens": 18120,
            },
            "cache": {
                "risk": "cache_risk_unknown",
                "invalidated_cached_tokens": 12400,
                "estimated_extra_cost_usd": 0.03,
            },
            "blocks": [
                {
                    "block_id": "atom:system:0",
                    "depth": "full",
                    "kind": "system",
                    "tokens": 2400,
                    "cache_risk": "cache_risk_unknown",
                    "status": "protected_atom",
                    "title": "System prompt",
                    "gist": "Protected provider instructions.",
                },
                {
                    "block_id": "atom:history:12",
                    "depth": "preview",
                    "kind": "message",
                    "tokens": 48100,
                    "cache_risk": "safe",
                    "status": "summary_stale",
                    "title": "Older implementation discussion",
                    "gist": "Migration notes have changed since the summary was built.",
                },
                {
                    "block_id": "atom:tool:5",
                    "depth": "full",
                    "kind": "tool_result",
                    "tokens": 6900,
                    "cache_risk": "cache_risk_unknown",
                    "status": "summary_missing",
                    "title": "Tool result",
                    "gist": "No L2 summary is available.",
                },
            ],
            "actions": {
                "can_apply": True,
                "can_stage": True,
                "can_fallback_transparent": True,
                "can_use_auto": True,
                "can_cancel": True,
            },
        },
        "block_detail": {
            "block_id": "atom:history:12",
            "kind": "message",
            "title": "Older implementation discussion",
            "selected_depth": "preview",
            "summary_status": "summary_stale",
            "cache_risk": "safe",
            "protected": False,
            "token_cost_by_depth": {
                "full": 48100,
                "summary": 900,
                "preview": 220,
                "metadata": 80,
                "omit": 0,
            },
            "available_depths": ["full", "preview", "metadata", "omit"],
            "source_refs": ["source:req_demo_hitl:/messages/12"],
            "source_ref_details": [],
            "raw_state": "available",
            "rationale": "Old discussion can be compressed while keeping traceability.",
        },
        "action_preview": {
            "request_id": "req_demo_hitl",
            "action": "set_depth",
            "target_block_id": "atom:tool:5",
            "from_depth": "full",
            "to_depth": "omit",
            "preview": {
                "status": "rejected",
                "code": "omit_schema_uncertain",
                "requested_depth": "omit",
                "effective_depth": "full",
                "tokens_before": 6900,
                "tokens_after": 6900,
                "estimated_tokens_saved": 0,
                "cache_risk": "cache_risk_unknown",
                "invalidated_cached_tokens": 0,
                "warnings": ["omit_schema_uncertain", "protected_atom"],
            },
        },
        "errors": [
            {
                "source": "live",
                "code": "upstream_error",
                "message": "Last upstream call failed; transparent fallback remains visible.",
            }
        ],
    }
    return copy.deepcopy(data)
