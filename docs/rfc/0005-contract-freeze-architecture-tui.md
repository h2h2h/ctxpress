# RFC 0005: Contract Freeze for Architecture and TUI Parallel Work

| Field | Value |
|---|---|
| Status | Frozen implementation contract |
| Date | 2026-05-15 |
| Owner | contract-first agent |
| Scope | Observation / Compression / Assembly / TUI boundary contracts |
| Related | `docs/context-observation-compression-assembly-design.md`, `docs/abtop-tui-style-guide.md`, `docs/01-architecture.md`, `docs/rfc/0003-phase2-context-recipe-foundation.md`, `docs/rfc/0004-phase3-multilevel-hitl-ga.md` |

Implementation status note:

```text
The contract below describes the target boundary. The current Rich TUI has
implemented the core block-by-block AssemblyPlan editor: depth changes,
pin/unpin, omit/restore, draft preview, and edited release. Remaining editor
work is episode-level editing, semantic feedback, and staged/cache planner
workflow tracked in docs/assembly-lego-editor-design.md and extended by
[`0006-m6-semantic-feedback-staged-plans.md`](0006-m6-semantic-feedback-staged-plans.md).
```

## 1. Purpose

This RFC freezes the minimum contract set needed for architecture-agent and
TUI-agent work to proceed in parallel without guessing field names or ownership.
It is intentionally an implementation RFC, not a runtime feature patch.

The frozen contracts are:

1. `TurnContextInspector`
2. `SourceRef` / `SourceSpan`
3. `ContextBlock` / `BlockDescriptor`
4. `AssemblyPlan` / `AssemblyItem`
5. `MaterializedPayload`
6. TUI DTOs

Non-goals:

- Do not replace current `Recipe` in this goal.
- Do not require client SDK or plugin changes.
- Do not add new dependencies.
- Do not put LLM calls on the proxy request hot path.
- Do not make TUI render code perform I/O, database reads, network calls, or
  LLM calls.

## 2. Shared Rules

### 2.1 Compatibility

- Current `Recipe.block_levels` remains the compatibility layer and keeps
  `atom_id` keys.
- `AssemblyPlan` may group items above atoms, but v1 items must include
  `resolved_atom_ids` so the compatibility layer can emit a deterministic
  `Recipe`.
- Original Layer 0 raw request data is never overwritten by rewritten payloads,
  summaries, segments, plans, or materialized payloads.
- Raw-unavailable states must be explicit and machine-readable.
- Missing or stale L2 summaries must be explicit. They must not be silently
  treated as fresh summaries.
- Materialization is deterministic and never calls an LLM.

### 2.2 IDs, Time, and Enums

- IDs are stable strings. Prefixes are part of the wire contract when shown in
  examples: `req_`, `turn_`, `src_`, `span_`, `blk_`, `plan_`, `mat_`.
- Timestamps are Unix seconds as numbers.
- Token counts are estimates unless a field explicitly says provider usage.
- Unknown or unavailable risk must use explicit enum values rather than omitted
  fields.

Common status enums:

```text
raw_state:
  available | raw_request_unavailable | redacted

summary_status:
  unavailable | missing | queued | running | ready | stale | error

rewrite_state:
  none | rewritten | rewrite_unavailable | fallback_transparent

cache_risk:
  safe | breaking | unknown

cache_confidence:
  high | medium | low | unknown
```

High-risk fallback aliases are also frozen. DTO adapters and audit events must
be able to emit these exact strings, even if an existing compact field still
uses `missing`, `stale`, or `unknown` internally:

```text
raw_request_unavailable
summary_missing
summary_stale
rewrite_unavailable
fallback_transparent
cache_risk_unknown
```

## 3. Layer Ownership

| Field family | Observation owns | Compression owns | Assembly owns | TUI owns |
|---|---|---|---|---|
| Request identity | `request_id`, `turn_id`, `session_id`, `conversation_id`, timestamps | read-only | read-only | read-only |
| Provider wire facts | `provider_format`, `model`, `stream`, raw request, usage, cache hints | read-only | read-only | display only |
| Source references | creates `SourceRef` / `SourceSpan` from Layer 0 raw body | attaches refs to blocks | consumes refs for materialization/diff | displays refs and raw-unavailable states |
| Blocks | no semantic ownership | creates `ContextBlock`, `BlockDescriptor`, token costs, summary status, provenance | selects blocks and depth | renders descriptors; no direct dataclass dependency |
| Plans | records plan events when emitted | read-only | creates, validates, stages, applies `AssemblyPlan` | edits draft plan DTOs; submits approved plan |
| Materialized payloads | records original/rewrite/fallback facts | read-only | creates `MaterializedPayload` | displays diff/status only |
| Fallback states | records facts like missing raw/rewrite fallback | records missing/stale summary | chooses fallback policy | must display explicit state |

## 4. TurnContextInspector

### 4.1 Contract

`TurnContextInspector` is a read model for one turn. It combines the wire view,
composition view, block overlay, and rewrite view.

Required fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `turn_id` | string | Observation | Stable UI turn ID. |
| `request_id` | string | Observation | Layer 0 request identity. |
| `session_id` | string | Observation | Low-level session stream ID. |
| `conversation_id` | string or null | Observation | Product grouping when known. |
| `provider_format` | string | Observation | Example: `anthropic`, `openai-chat`. |
| `model` | string | Observation | Request model name. |
| `stream` | boolean | Observation | Wire request streaming flag. |
| `timestamp` | number | Observation | Request start time. |
| `raw_state` | enum | Observation | Must expose `raw_request_unavailable`. |
| `wire_view` | object | Observation | System, tools, messages, metadata. |
| `composition` | object | Observation | Token buckets and cache hints. |
| `block_overlay` | object | Compression | Blocks mapped onto wire sections. |
| `rewrite_view` | object | Assembly | Original vs rewritten/fallback state. |

`TurnContextInspector` must not require summaries, segments, or rewritten
payloads to exist. Missing parts are represented as states.

### 4.2 JSON Example

```json
{
  "turn_id": "turn_20260515_0001",
  "request_id": "req_8f1c",
  "session_id": "sess_main",
  "conversation_id": "conv_ctxpress",
  "provider_format": "anthropic",
  "model": "claude-sonnet-4-5",
  "stream": true,
  "timestamp": 1778811754.0,
  "raw_state": "available",
  "wire_view": {
    "system": {
      "tokens": 1840,
      "blocks": [
        {
          "index": 0,
          "tokens": 1840,
          "cache_control": true,
          "preview": "You are Codex...",
          "raw_ref": "src_req_8f1c_system_0"
        }
      ]
    },
    "tools": [
      {
        "name": "mcp__repo__read_file",
        "tokens": 640,
        "cache_control": true,
        "is_mcp": true,
        "raw_ref": "src_req_8f1c_tools_0"
      }
    ],
    "messages": [
      {
        "index": 17,
        "role": "user",
        "tokens": 220,
        "preview": "Freeze the minimal contracts...",
        "cache_control": false,
        "raw_ref": "src_req_8f1c_msg_17"
      }
    ],
    "metadata": {
      "upstream_url": "https://api.anthropic.com/v1/messages",
      "content_type": "application/json"
    }
  },
  "composition": {
    "total_tokens": 126000,
    "system_tokens": 1840,
    "tool_definitions_tokens": 640,
    "history_messages_tokens": 123300,
    "current_message_tokens": 220,
    "cache_hint": {
      "breakpoints": 2,
      "expects_cache": true
    }
  },
  "block_overlay": {
    "view_mode": "segment",
    "blocks": [
      {
        "block_id": "blk_episode_arch_contracts",
        "wire_refs": ["src_req_8f1c_msg_12", "src_req_8f1c_msg_13"],
        "selected_depth": "summary"
      }
    ]
  },
  "rewrite_view": {
    "rewrite_state": "rewritten",
    "applied_plan_id": "plan_req_8f1c_auto",
    "materialized_payload_id": "mat_req_8f1c_01",
    "original_tokens": 126000,
    "rewritten_tokens": 84000,
    "changed_blocks": ["blk_episode_arch_contracts"],
    "fallback_reason": null
  }
}
```

## 5. SourceRef and SourceSpan

### 5.1 Contract

`SourceRef` identifies recoverable Layer 0 material. `SourceSpan` narrows that
reference to a JSON path and optional character span.

Required `SourceRef` fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `source_ref_id` | string | Observation | Stable ref ID. |
| `request_id` | string | Observation | Raw request owner. |
| `turn_id` | string or null | Observation | Known after canonical turn exists. |
| `source_kind` | enum | Observation | `raw_request`, `raw_response`, `rewritten_request`. |
| `provider_format` | string | Observation | Provider shape for JSON paths. |
| `raw_state` | enum | Observation | `available`, `raw_request_unavailable`, `redacted`. |
| `content_hash` | string or null | Observation | Hash of referenced content when available. |

Required `SourceSpan` fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `source_span_id` | string | Observation | Stable span ID. |
| `source_ref_id` | string | Observation | Parent ref. |
| `json_path` | string | Observation | JSON Pointer style path. |
| `span_start` | number or null | Observation | Character offset inside text content. |
| `span_end` | number or null | Observation | Character offset inside text content. |
| `token_estimate` | number | Observation | Estimated token cost for the span. |
| `preview` | string | Observation | Bounded preview only. |

Compression may store these refs on blocks. Assembly and TUI must treat them as
read-only pointers and must not synthesize raw data when `raw_state` is not
`available`.

### 5.2 JSON Example

```json
{
  "source_ref": {
    "source_ref_id": "src_req_8f1c_msg_12",
    "request_id": "req_8f1c",
    "turn_id": "turn_20260515_0001",
    "source_kind": "raw_request",
    "provider_format": "anthropic",
    "raw_state": "available",
    "content_hash": "sha256:5d4e9a"
  },
  "source_span": {
    "source_span_id": "span_req_8f1c_msg_12_text_0",
    "source_ref_id": "src_req_8f1c_msg_12",
    "json_path": "/messages/12/content/0/text",
    "span_start": 0,
    "span_end": 1832,
    "token_estimate": 512,
    "preview": "Read ctxpress/web/routes.py and inspect pending detail..."
  }
}
```

## 6. ContextBlock and BlockDescriptor

### 6.1 Contract

`ContextBlock` is the domain object produced by Compression. `BlockDescriptor`
is the read-optimized face consumed by the TUI. They may be serialized together,
but ownership remains separate.

Required `ContextBlock` fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `block_id` | string | Compression | Stable block ID. |
| `block_type` | enum | Compression | `atomic`, `episode`, `semantic`. |
| `atom_ids` | string[] | Compression | Required for recipe compatibility. |
| `source_refs` | string[] | Compression | Layer 0 refs. |
| `source_spans` | string[] | Compression | Optional span refs. |
| `content_hash` | string | Compression | Hash for cache/summary invalidation. |
| `created_from` | enum | Compression | `rule`, `llm`, `human`, `import`. |
| `provenance` | object | Compression | Includes provider/model/prompt version when relevant. |

Required `BlockDescriptor` fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `block_id` | string | Compression | Same as `ContextBlock.block_id`. |
| `title` | string | Compression | Short display title. |
| `gist` | string | Compression | One-line preview or summary. |
| `kind` | string | Compression | UI kind label. |
| `position` | number | Compression | Stable chronological ordering. |
| `token_cost_by_depth` | object | Compression | Keys: `metadata`, `preview`, `summary`, `full`, `stub`, `omit`. |
| `available_depths` | string[] | Compression | Missing summary means no `summary` depth or `summary_status != ready`. |
| `summary_status` | enum | Compression | Must distinguish `summary_missing`, `summary_stale`, and `summary_unavailable` in DTO/audit surfaces. |
| `confidence` | number or null | Compression | Null when not meaningful. |
| `protected` | boolean | Compression | System/tools/current-user/pinned safety. |
| `cache_risk` | enum | Assembly | Risk for current draft plan; unknown maps to `cache_risk_unknown` in DTO/audit surfaces. |
| `selected_depth` | enum | Assembly | Current plan depth. |
| `rationale` | string | Assembly | Deterministic explanation. |

### 6.2 JSON Example

```json
{
  "context_block": {
    "block_id": "blk_episode_arch_contracts",
    "block_type": "episode",
    "atom_ids": ["atom:7a91", "atom:bd22", "atom:cc09"],
    "source_refs": ["src_req_8f1c_msg_12", "src_req_8f1c_msg_13"],
    "source_spans": ["span_req_8f1c_msg_12_text_0"],
    "content_hash": "sha256:ad18c0",
    "created_from": "rule",
    "provenance": {
      "compression_version": "episode-v1",
      "summary_model": null,
      "human_confirmed": false
    }
  },
  "block_descriptor": {
    "block_id": "blk_episode_arch_contracts",
    "title": "Architecture/TUI contract discussion",
    "gist": "Defines inspector, block, plan, payload, and TUI DTO contracts.",
    "kind": "episode",
    "position": 42,
    "token_cost_by_depth": {
      "metadata": 32,
      "preview": 96,
      "summary": 180,
      "full": 6200,
      "stub": 28,
      "omit": 0
    },
    "available_depths": ["metadata", "preview", "summary", "full", "stub", "omit"],
    "summary_status": "ready",
    "confidence": 0.86,
    "protected": false,
    "cache_risk": "safe",
    "selected_depth": "summary",
    "rationale": "Included as summary because it defines the active implementation contract."
  }
}
```

## 7. AssemblyPlan and AssemblyItem

### 7.1 Contract

`AssemblyPlan` is the logical IR above current `Recipe`. It says what should be
included, at what depth, where, why, and with what cache/fallback policy.

Required `AssemblyPlan` fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `plan_id` | string | Assembly | Stable plan ID. |
| `request_id` | string | Assembly | Request being assembled. |
| `base_request_id` | string | Assembly | Raw payload snapshot. |
| `session_id` | string | Assembly | Low-level session. |
| `conversation_id` | string or null | Assembly | Product grouping. |
| `mode` | enum | Assembly | `cache_safe`, `balanced`, `freeform`. |
| `status` | enum | Assembly | `draft`, `staged`, `approved`, `applied`, `fallback`. |
| `generated_by` | enum | Assembly | `auto`, `hitl_user`, `hitl_fallback`, `dry_run`. |
| `budget` | object | Assembly | Token budget buckets. |
| `cache_policy` | object | Assembly | Frontier/risk rules. |
| `items` | `AssemblyItem[]` | Assembly | Ordered logical items. |
| `recipe_compat` | object | Assembly | Current atom-keyed compatibility view. |

Required `AssemblyItem` fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `item_id` | string | Assembly | Stable item ID within plan. |
| `block_id` | string | Assembly | Logical block selected. |
| `resolved_atom_ids` | string[] | Assembly | Required for v1 materializer and `Recipe`. |
| `source_refs` | string[] | Compression | Copied from blocks for traceability. |
| `depth` | enum | Assembly | `metadata`, `preview`, `summary`, `full`, `stub`, `omit`. |
| `placement` | enum | Assembly | `original`, `prepend`, `appendix`, `manifest`, `omit`. |
| `pinned` | boolean | Assembly | User or policy pin. |
| `protected` | boolean | Assembly | Cannot be downgraded. |
| `token_estimate` | number | Assembly | Estimated output tokens at selected depth. |
| `cache_risk` | enum | Assembly | `safe`, `breaking`, `unknown`. |
| `rationale` | string | Assembly | Deterministic explanation. |
| `fallback_depth` | enum | Assembly | Depth to use when selected depth unavailable. |

### 7.2 JSON Example

```json
{
  "plan_id": "plan_req_8f1c_balanced",
  "request_id": "req_8f1c",
  "base_request_id": "req_8f1c",
  "session_id": "sess_main",
  "conversation_id": "conv_ctxpress",
  "mode": "balanced",
  "status": "draft",
  "generated_by": "auto",
  "budget": {
    "context_window": 200000,
    "target_tokens": 128000,
    "protected_budget": 12400,
    "recent_budget": 36000,
    "active_topic_budget": 52000,
    "long_term_budget": 24000,
    "manifest_budget": 3600
  },
  "cache_policy": {
    "strategy": "cache_safe_until_hard_threshold",
    "frontier_position": 91000,
    "max_invalidated_cached_tokens": 0
  },
  "items": [
    {
      "item_id": "item_001",
      "block_id": "blk_episode_arch_contracts",
      "resolved_atom_ids": ["atom:7a91", "atom:bd22", "atom:cc09"],
      "source_refs": ["src_req_8f1c_msg_12", "src_req_8f1c_msg_13"],
      "depth": "summary",
      "placement": "original",
      "pinned": false,
      "protected": false,
      "token_estimate": 180,
      "cache_risk": "safe",
      "rationale": "Relevant to the current contract-freeze request and summary is fresh.",
      "fallback_depth": "preview"
    }
  ],
  "recipe_compat": {
    "block_levels": {
      "atom:7a91": "L2_SUMMARY",
      "atom:bd22": "L2_SUMMARY",
      "atom:cc09": "L2_SUMMARY"
    },
    "pinned_atoms": []
  }
}
```

## 8. MaterializedPayload

### 8.1 Contract

`MaterializedPayload` is the deterministic provider-specific result of compiling
`AssemblyPlan + original raw payload`. It is not the long-term human-editable
artifact; humans edit plans, not materialized payloads.

Required fields:

| Field | Type | Owner | Notes |
|---|---|---|---|
| `materialized_payload_id` | string | Assembly | Stable materialization ID. |
| `plan_id` | string | Assembly | Source plan. |
| `request_id` | string | Assembly | Request being sent upstream. |
| `provider_format` | string | Assembly | Target provider adapter. |
| `payload` | object | Assembly | Provider-valid JSON body. |
| `token_estimate` | number | Assembly | Estimated input tokens after rewrite. |
| `plan_hash` | string | Assembly | Hash of logical plan. |
| `original_payload_hash` | string | Observation | Hash of raw payload snapshot. |
| `materialized_payload_hash` | string | Assembly | Hash of rewritten payload. |
| `cache_prefix_hash` | string or null | Assembly | Stable prefix hash when known. |
| `changed_paths` | string[] | Assembly | JSON paths changed from original. |
| `changed_blocks` | string[] | Assembly | Block IDs materially changed. |
| `omitted_refs` | string[] | Assembly | Source refs recoverable but not in payload. |
| `diff_summary` | object | Assembly | Token and block deltas. |
| `validation` | object | Assembly | Provider schema validation result. |
| `fallback` | object | Assembly | Explicit fallback state. |

### 8.2 JSON Example

```json
{
  "materialized_payload_id": "mat_req_8f1c_01",
  "plan_id": "plan_req_8f1c_balanced",
  "request_id": "req_8f1c",
  "provider_format": "anthropic",
  "payload": {
    "model": "claude-sonnet-4-5",
    "system": [
      {
        "type": "text",
        "text": "You are Codex...",
        "cache_control": {"type": "ephemeral"}
      }
    ],
    "messages": [
      {
        "role": "user",
        "content": [
          {
            "type": "text",
            "text": "[ctxpress summary: atom=atom:7a91, tokens=6200, hash=ad18c0]\nDefines the frozen contracts..."
          }
        ]
      }
    ]
  },
  "token_estimate": 84000,
  "plan_hash": "sha256:plan:aa41",
  "original_payload_hash": "sha256:raw:5d4e",
  "materialized_payload_hash": "sha256:mat:9b72",
  "cache_prefix_hash": "sha256:prefix:31ce",
  "changed_paths": ["/messages/12/content/0/text"],
  "changed_blocks": ["blk_episode_arch_contracts"],
  "omitted_refs": ["src_req_8f1c_msg_02"],
  "diff_summary": {
    "original_tokens": 126000,
    "materialized_tokens": 84000,
    "estimated_tokens_saved": 42000
  },
  "validation": {
    "status": "ok",
    "errors": []
  },
  "fallback": {
    "state": "none",
    "reason": null,
    "fallback_payload_hash": null
  }
}
```

Fallback example:

```json
{
  "validation": {
    "status": "fallback",
    "errors": ["missing_summary: atom:7a91"]
  },
  "fallback": {
    "state": "fallback_transparent",
    "reason": "Selected summary depth was unavailable during materialization.",
    "fallback_payload_hash": "sha256:raw:5d4e"
  }
}
```

## 9. TUI DTOs

TUI DTOs are read-optimized API shapes. The TUI must not import or depend on
internal Python dataclasses. DTOs may be served by Web API endpoints, a future
local IPC layer, or tests using fixture JSON.

### 9.1 `TuiOverviewDto`

Owned by TUI as a presentation shape; source fields come from all layers.

```json
{
  "proxy": {
    "status": "running",
    "listen": "127.0.0.1:5757",
    "upstream": "anthropic"
  },
  "counters": {
    "active_sessions": 4,
    "requests_per_minute": 2.4,
    "pending_hitl": 1,
    "errors_5m": 0
  },
  "summary_workers": {
    "enabled": true,
    "queued": 9,
    "running": 2,
    "budget_state": "ok"
  }
}
```

### 9.2 `TuiContextCacheDto`

```json
{
  "window": {
    "used_tokens": 126000,
    "context_window": 200000,
    "usage_ratio": 0.63,
    "growth_tokens_per_minute": 1800
  },
  "cache": {
    "read_ratio": 0.78,
    "frontier_position": 91000,
    "risk": "safe",
    "confidence": "high"
  },
  "mix": {
    "protected": 34000,
    "recent": 18000,
    "active_topic": 42000,
    "memory": 9000,
    "manifest": 1000
  },
  "outside": {
    "omitted_recoverable_tokens": 31000,
    "staged_plan_count": 0
  }
}
```

### 9.3 `TuiRequestListDto`

```json
{
  "requests": [
    {
      "request_id": "req_8f1c",
      "session_id": "sess_main",
      "conversation_id": "conv_ctxpress",
      "client": "cc",
      "state": "hitl_pending",
      "model": "claude-sonnet-4-5",
      "tokens": 126000,
      "cache_read_ratio": 0.78,
      "plan_state": "draft",
      "summary": "Freeze architecture/TUI contract",
      "selected": true
    }
  ],
  "selected_request_id": "req_8f1c"
}
```

### 9.4 `TuiHitlReviewDto`

```json
{
  "request_id": "req_8f1c",
  "plan_id": "plan_req_8f1c_balanced",
  "mode": "balanced",
  "budget": {
    "payload_tokens": 128000,
    "context_window": 200000,
    "saved_tokens": 72000
  },
  "cache": {
    "risk": "safe",
    "invalidated_cached_tokens": 0,
    "estimated_extra_cost_usd": 0.0
  },
  "blocks": [
    {
      "block_id": "blk_episode_arch_contracts",
      "depth": "summary",
      "kind": "episode",
      "tokens": 180,
      "cache_risk": "safe",
      "status": "ready",
      "title": "Architecture/TUI contract discussion",
      "gist": "Defines the implementation boundary."
    }
  ],
  "actions": {
    "can_apply": true,
    "can_stage": true,
    "can_fallback_transparent": true
  }
}
```

### 9.5 `TuiBlockDetailDto`

```json
{
  "block_id": "blk_episode_arch_contracts",
  "kind": "episode",
  "depth": "summary",
  "title": "Architecture/TUI contract discussion",
  "gist": "Defines the implementation boundary.",
  "source_refs": ["src_req_8f1c_msg_12"],
  "token_cost_by_depth": {
    "metadata": 32,
    "preview": 96,
    "summary": 180,
    "full": 6200,
    "stub": 28,
    "omit": 0
  },
  "summary_status": "ready",
  "provenance": {
    "created_from": "rule",
    "human_confirmed": false
  },
  "rationale": "Included because the current user request is a contract-freeze goal."
}
```

### 9.6 `TuiActionPreviewDto`

```json
{
  "request_id": "req_8f1c",
  "action": "set_depth",
  "target_block_id": "blk_episode_arch_contracts",
  "from_depth": "full",
  "to_depth": "summary",
  "preview": {
    "tokens_before": 126000,
    "tokens_after": 120000,
    "estimated_tokens_saved": 6000,
    "cache_risk": "safe",
    "invalidated_cached_tokens": 0,
    "warnings": []
  }
}
```

## 10. API Compatibility Notes

Current Web UI/API fields can map into this RFC without breaking existing
callers:

- `TurnMessagesResponse` is the current predecessor of `TurnContextInspector`.
- `AtomEntry`, `SegmentEntry`, `CompactGroupEntry`, and summary/cache status
  fields are predecessors of `BlockDescriptor`.
- `ProposalResponse`, `PreviewResponse`, `PendingDetailResponse`, and release
  routes are predecessors of `AssemblyPlan` and `MaterializedPayload`.
- The RFC adds names and explicit fallback states; it does not require deleting
  current fields.

Implementation agents should prefer additive DTOs or adapters over replacing
existing API shapes in one step.

## 11. Migration Order

1. Add shared schema/test fixtures for `SourceRef`, `BlockDescriptor`, and TUI
   DTOs. No runtime behavior change.
2. Add `TurnContextInspector` adapter above current turn messages API.
3. Add `AssemblyPlan` domain model above current `Recipe` and emit
   `recipe_compat`.
4. Add deterministic materializer wrapper returning `MaterializedPayload`.
5. Update TUI to read only DTOs and fixture JSON, then switch to live endpoints.

## 12. Acceptance Tests For Implementation Agents

Architecture agent should add:

- Unit tests that every `ContextBlock` has at least one `SourceRef` or an
  explicit `raw_request_unavailable` state.
- Round-trip tests from `AssemblyPlan` to `Recipe` compatibility mapping with
  only `atom_id` keys.
- Materializer tests for Anthropic and OpenAI-compatible payload validity,
  changed paths, omitted refs, and fallback transparent behavior.
- Tests proving missing summary produces explicit `summary_missing` or
  validation error rather than silent downgrade.

TUI agent should add:

- Fixture tests that each TUI panel renders from DTO JSON only.
- Snapshot or golden tests for `raw_request_unavailable`, `summary_missing`,
  `summary_stale`, `rewrite_unavailable`, `fallback_transparent`, and
  `cache_risk_unknown`.
- Interaction tests that HITL review edits produce an `AssemblyPlan` patch, not
  direct payload mutation.
- Tests that draw/render code does not call network, database, or LLM code.

Contract verification for this RFC:

- `rg -n "TurnContextInspector|SourceRef|ContextBlock|AssemblyPlan|MaterializedPayload|Tui" docs/rfc/0005-contract-freeze-architecture-tui.md`
- `git diff --stat` must show docs/ledger changes only for this goal.
- `git diff --check` must pass.
