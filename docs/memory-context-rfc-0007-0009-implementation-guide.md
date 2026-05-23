# ctxpress Memory Context Refactor Implementation Guide

> Status: implementation guide draft, 2026-05-22.
>
> Scope: this document is the construction guide for implementing:
>
> - `docs/rfc/0007-layered-memory-retrieval.md`
> - `docs/rfc/0008-context-assembly-trigger-and-detail-tools.md`
> - `docs/rfc/0009-manual-hitl-context-builder.md`
>
> It is an implementation companion. The RFCs define design intent and
> trade-offs; this guide defines work order, module ownership, compatibility
> rules, acceptance criteria, and validation expectations.

## 1. Executive Summary

The three RFCs should land as one coherent refactor:

```text
RFC-0007: retrieval becomes layered
  MemoryEvent recall -> CanonicalTurn rerank -> turn-scoped cards

RFC-0008: auto mode becomes replacement context assembly
  transport or context_assembly, triggered by token pressure and index readiness

RFC-0009: HITL becomes a manual context builder
  manual hold -> browse MemoryEvents -> select cards -> compile replacement payload
```

The most important implementation principle is:

```text
ctxpress must stop treating memory as an additive manifest.
Memory context should be compiled into a replacement payload whenever assembly
mode is active.
```

Auto and HITL should share durable memory structures, card materialization,
token accounting, and replacement compilation. They should not share selection
policy:

| Mode | Selection policy |
| --- | --- |
| Auto | deterministic retrieval, reranking, and greedy assembly |
| HITL | hard user-selected logical cards |

## 2. Non-Negotiable Behavior

These rules are construction constraints, not preferences.

```text
Transparent/transport mode remains byte-identical on the request path.
Full raw inbound payloads remain recoverable.
Context assembly is replacement-first, not append-only.
The request hot path does not call an LLM for assembly decisions.
Auto mode has only two states: transport and context_assembly.
Automatic context assembly is gated by token pressure and index catch-up.
HITL memory builder is manual-triggered.
HITL user selections are hard; the compiler reports overflow instead of silently dropping cards.
Historical tool evidence is rendered as context, not replayed as live tool calls.
Internal detail tools are scoped to the compiled context or approved HITL draft.
Streaming internal detail tools are not required for MVP.
```

## 3. Required Reading Before Editing

Read these first:

```text
docs/rfc/0007-layered-memory-retrieval.md
docs/rfc/0008-context-assembly-trigger-and-detail-tools.md
docs/rfc/0009-manual-hitl-context-builder.md
docs/memory-retrieval-assembly-architecture.md
docs/es-mem-algorithms-for-ctxpress.md
docs/hitl-context-ide-implementation-guide.md
```

Then inspect the current code before making changes:

```text
ctxpress/config.py
ctxpress/memory/models.py
ctxpress/memory/canonical_turns.py
ctxpress/memory/segmentation.py
ctxpress/memory/scheduler.py
ctxpress/retrieval/models.py
ctxpress/retrieval/service.py
ctxpress/assembly/models.py
ctxpress/assembly/projection.py
ctxpress/assembly/greedy.py
ctxpress/assembly/materializer.py
ctxpress/assembly/hitl_adapter.py
ctxpress/proxy/server.py
ctxpress/proxy/sse.py
ctxpress/store/sqlite.py
ctxpress/web/routes.py
ctxpress/hitl/model.py
ctxpress/hitl/compiler.py
ctxpress/hitl/cards.py
ctxpress/tui/client.py
ctxpress/tui/state.py
ctxpress/tui/render.py
```

Relevant tests:

```text
tests/test_config.py
tests/test_canonical_turns.py
tests/test_memory_segmentation.py
tests/test_retrieval_service.py
tests/test_card_projection.py
tests/test_greedy_assembly.py
tests/test_memory_retrieval_assembly_models.py
tests/test_hitl_assembly_adapter.py
tests/test_hitl_context_ide.py
tests/test_hitl_context_ide_routes.py
tests/test_proxy_integration.py
tests/test_tui.py
```

## 4. Target Architecture

### 4.1 Shared Data Flow

Target memory context flow:

```text
Provider payload
-> canonical turns
-> memory index catch-up
-> MemoryEvents
-> event summaries / boundary anchors / raw refs
-> event recall
-> CanonicalTurn rerank
-> projected cards
-> selection policy
-> replacement compiler
-> provider-valid payload
```

Selection policy differs by mode:

```text
Auto:
  query -> retrieval -> rerank -> greedy plan

HITL:
  event browser -> user-selected cards -> hard logical draft
```

### 4.2 Normalized Card Model

Use one normalized assembly card model, then adapt it for auto or HITL.

Target assembly card kinds:

```text
event
turn
fact
tool_evidence
source_span
```

Compatibility card kinds may remain during migration:

```text
segment
tool_cluster
atom
```

Mapping:

| Product concept | Assembly card | HITL display |
| --- | --- | --- |
| MemoryEvent summary | `event` depth `summary` | event row / optional event summary card |
| CanonicalTurn summary | `turn` depth `summary` | `turn_summary` |
| CanonicalTurn full text | `turn` depth `full` | future full-turn card |
| Fact | `fact` | `fact` |
| Historical tool outline/result evidence | `tool_evidence` | `tool_evidence` |
| Source span | `source_span` | `source_span` |

Implementation note:

```text
Do not create separate storage models for "turn_summary card" and "turn card".
Store turn metadata once; represent summary/full/preview as depths.
```

### 4.3 Replacement Payload Compiler

The replacement compiler must preserve mandatory regions:

```text
system/developer messages
tool definitions
current user request
open live tool-use/tool-result chains
required provider metadata
configured recent protected turns
```

It may omit or rewrite old closed history:

```text
older closed turns
large low-value tool outputs
raw history already represented by selected memory cards
```

Replacement compiler output must include:

```text
payload
materialized_payload_id
token_estimate
diff_summary
selected_card_ids
compile warnings/errors
lineage from physical payload blocks back to card ids
```

## 5. Implementation Phases

The phases below are ordered to reduce rework. Later phases may be developed in
parallel only when their dependencies are already stable.

### Phase 0: Contract And Feature Flag Baseline

Purpose: create the switches and DTO space needed to land the refactor safely.

Primary files:

```text
ctxpress/config.py
ctxpress/assembly/models.py
ctxpress/retrieval/models.py
ctxpress/hitl/model.py
tests/test_config.py
tests/test_memory_retrieval_assembly_models.py
```

Add or prepare config fields:

```text
auto.assembly_threshold: float = 0.50
auto.replacement_assembly_enabled: bool = true
auto.internal_detail_tools_enabled: bool = false
auto.detail_tool_turn_list_threshold: int = 80
memory.retrieval.turn_rerank_enabled: bool = false
memory.retrieval.turn_top_k: int = 40
memory.retrieval.rrf_k: int = 60
hitl.manual_only: bool = true
hitl.memory_builder_enabled: bool = true
```

The exact nesting can be adjusted, but the rollout must have independent flags
for:

```text
turn reranking
replacement assembly
internal detail tools
manual HITL memory builder
```

Extend card enums in one pass:

```text
assembly.CardKind += "turn" | "tool_evidence"
hitl.CardKind += "turn" | "tool_evidence"
```

HITL may display `turn` cards as `turn_summary` in metadata:

```text
metadata.logical_kind = "turn_summary"
selected depth = "summary"
```

Acceptance criteria:

```text
Existing tests pass with all new flags disabled.
Unknown new card kinds do not crash serialization.
Draft validation accepts new card kinds when the memory builder flag is enabled.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_config.py tests/test_memory_retrieval_assembly_models.py
```

### Phase 1: Full Response Persistence

Purpose: make "full turn text" and detail retrieval possible.

Current issue:

```text
RequestStart stores raw request JSON.
RequestEnd currently stores a short response preview in assistant_text/response_text.
```

Required behavior:

```text
Persist complete assistant text for buffered responses.
Persist complete assembled assistant text for streaming responses when feasible.
Keep bounded preview fields for UI lists.
Keep a configurable cap for very large responses.
Record truncation metadata if a full response exceeds the cap.
```

Primary files:

```text
ctxpress/proxy/sse.py
ctxpress/store/sqlite.py
ctxpress/memory/canonical_turns.py
ctxpress/memory/models.py
tests/test_sse_parser.py
tests/test_canonical_turns.py
tests/test_sqlite_store.py
```

Recommended storage contract:

```text
CanonicalTurn.assistant_text = full canonical assistant text when available
CanonicalTurn.metadata.assistant_preview = clipped preview
CanonicalTurn.metadata.assistant_truncated = bool
CanonicalTurn.metadata.assistant_full_chars = int
```

If a schema migration is needed, prefer additive columns or metadata fields.
Do not break existing rows where `assistant_text` only contains a preview.

Acceptance criteria:

```text
New turns persist full assistant text when available.
Old preview-only turns remain readable.
Streaming and buffered paths both write usable assistant text.
UI preview behavior remains compact.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_sse_parser.py tests/test_canonical_turns.py tests/test_sqlite_store.py
```

### Phase 2: Payload History Sync And Index Readiness

Purpose: support late attach and make replacement assembly safe.

Problem:

```text
A user may have many turns in the client before connecting through ctxpress.
Current canonicalization mainly writes one CanonicalTurn for the current request.
```

Required behavior:

```text
Parse visible historical messages from the inbound payload.
Create missing CanonicalTurn records for closed historical turns.
Avoid duplicating turns already indexed.
Schedule or run MemoryEvent construction for newly synced turns.
Expose per-session memory index state.
```

Primary files:

```text
ctxpress/memory/canonical_turns.py
ctxpress/memory/segmentation.py
ctxpress/memory/scheduler.py
ctxpress/store/sqlite.py
ctxpress/proxy/server.py
ctxpress/web/routes.py
tests/test_canonical_turns.py
tests/test_memory_segmentation.py
tests/test_proxy_integration.py
```

Index states:

```text
unavailable
indexing
caught_up
failed
```

Minimum caught-up condition for replacement assembly:

```text
all visible closed historical turns have CanonicalTurn records
all eligible turns have MemoryEvent assignment
each active MemoryEvent has RawEventContextRef
each active MemoryEvent has EventSummary or fallback summary
each active MemoryEvent has BoundaryAnchor or fallback anchor
```

HITL-facing memory state can use:

```text
unavailable
indexing
ready
failed
```

Acceptance criteria:

```text
Transport mode can sync history without rewriting payload.
Auto replacement does not run until index state is caught_up.
HITL manual builder reports indexing/failed state instead of silently hiding memory cards.
Late attach test creates multiple CanonicalTurns from one visible payload.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_canonical_turns.py tests/test_memory_segmentation.py tests/test_proxy_integration.py
```

### Phase 3: Turn-Level Reranking

Purpose: implement RFC-0007 without changing physical materialization yet.

Primary files:

```text
ctxpress/retrieval/models.py
ctxpress/retrieval/service.py
ctxpress/retrieval/turn_rerank.py
ctxpress/assembly/projection.py
ctxpress/store/sqlite.py
tests/test_retrieval_service.py
tests/test_card_projection.py
```

Add retrieval DTOs:

```text
RetrievedCanonicalTurn
  turn_id
  event_id
  rank
  turn_score
  parent_event_score
  semantic_score
  lexical_score
  evidence_score
  score_breakdown

CandidateSet
  retrieved_events
  retrieved_turns
  candidate_cards
  retrieval_trace
```

Scoring MVP:

```text
event recall:
  existing BoundaryAnchor + EventSummary flow

turn candidate pool:
  all CanonicalTurns from Top-K MemoryEvents

turn score:
  final = 0.85 * normalized_rrf + 0.15 * normalized_parent_event_score

RRF signals:
  semantic
  lexical
  typed_evidence
```

Initial weights:

```text
semantic = 0.55
lexical = 0.30
typed_evidence = 0.15
```

Typed evidence rules:

```text
Tool names, file paths, and source refs do not enter raw lexical scoring by default.
They can contribute through typed_evidence only when query intent is gated.
Common tool names and generic directories are downweighted.
```

Projection changes:

```text
Project turn cards from RetrievedCanonicalTurn.
Project facts/source spans using linked turn ids.
Project tool_evidence scoped to a turn or small closed tool chain.
Keep event cards as orientation and fallback.
```

Acceptance criteria:

```text
Feature flag off: event-only retrieval behavior remains unchanged.
Feature flag on: CandidateSet includes retrieved_turns and turn-scoped cards.
High-scoring event children no longer all inherit the same event score.
Trace explains event recall and turn rerank separately.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_retrieval_service.py tests/test_card_projection.py
```

### Phase 4: Greedy Assembly Over Turn-Scoped Cards

Purpose: make auto assembly consume the new candidate cards correctly while
still using the existing manifest materializer as a temporary backend.

Primary files:

```text
ctxpress/assembly/models.py
ctxpress/assembly/greedy.py
ctxpress/assembly/projection.py
ctxpress/assembly/materializer.py
tests/test_greedy_assembly.py
tests/test_card_projection.py
tests/test_hitl_assembly_adapter.py
```

Depth order:

```text
event: full -> summary -> preview -> stub -> omit
turn: full -> summary -> preview -> stub -> omit
fact: full -> stub -> omit
tool_evidence: summary -> full -> stub -> omit
source_span: full -> preview -> stub -> omit
```

Sort key should use each card's own score:

```text
(-card.retrieval_score, retrieval_rank, kind_order, card_id)
```

Kind order:

```text
turn
fact
tool_evidence
source_span
event
```

This order can be adjusted, but it must be explicit and tested.

Acceptance criteria:

```text
Greedy assembly can select a relevant turn from a lower-ranked event ahead of unrelated cards from a higher-ranked event.
tool_evidence does not pull in all tools for the parent event.
Existing event-only cards still assemble when turn rerank is disabled.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_greedy_assembly.py tests/test_card_projection.py tests/test_hitl_assembly_adapter.py
```

### Phase 5: Replacement Materializer

Purpose: implement the central behavior required by RFC-0008 and RFC-0009.

Primary files:

```text
ctxpress/assembly/replacement.py
ctxpress/assembly/materializer.py
ctxpress/hitl/compiler.py
ctxpress/proxy/formats/base.py
ctxpress/proxy/formats/anthropic.py
ctxpress/proxy/formats/openai_chat.py
tests/test_greedy_assembly.py
tests/test_proxy_integration.py
tests/test_hitl_context_ide.py
```

Recommended new entry point:

```text
materialize_replacement_assembly_plan(
    raw_payload,
    provider_format,
    model,
    atoms,
    plan,
    cards,
    counter,
    store,
    mandatory_policy,
) -> MaterializedMemoryAssembly
```

Mandatory policy:

```text
preserve system/developer prompt
preserve tool definitions
preserve current user request
preserve open live tool chains
preserve provider-required metadata
preserve recent N complete turns if configured
```

Replacement context rendering:

```text
one provider-safe memory context message/block
clear labels for historical memory
stable card id lineage in metadata
no live tool-call reconstruction
```

Cost invariants in replacement mode:

```text
materialized_tokens <= target_context_tokens
materialized_tokens < raw_payload_tokens
```

Exception handling:

```text
If mandatory content alone exceeds target, return compile error or transport fallback.
If selected memory does not fit in auto, greedy should omit lower-priority cards.
If selected memory does not fit in HITL, return warning/error; do not silently drop hard selections.
```

Acceptance criteria:

```text
Replacement output can be sent to upstream provider format validators.
Old closed history can be omitted while mandatory context remains.
Manifest insertion path remains available behind fallback/legacy flag.
Token diff reports savings or explicit no-savings fallback reason.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_proxy_integration.py tests/test_hitl_context_ide.py tests/test_hitl_assembly_adapter.py
```

### Phase 6: Auto Two-State Trigger

Purpose: replace `run_after_turns` as the primary auto trigger.

Primary files:

```text
ctxpress/config.py
ctxpress/proxy/server.py
ctxpress/inspector/pipeline.py
ctxpress/tui/render.py
tests/test_config.py
tests/test_proxy_integration.py
tests/test_tui.py
```

Decision function:

```text
def choose_auto_context_state(raw_payload_tokens, context_window, assembly_threshold, index_state):
    if context_window <= 0:
        return "transport", "context_window_unknown"
    if raw_payload_tokens < context_window * assembly_threshold:
        return "transport", "below_token_threshold"
    if index_state != "caught_up":
        return "transport", f"index_{index_state}"
    return "context_assembly", "token_threshold_met"
```

Request path:

```text
manual HITL hold
-> auto choose transport/context_assembly
-> legacy auto summary/rewrite fallback only if still enabled
-> transparent forward
```

`memory.run_after_turns` should become a secondary compatibility knob, not the
primary assembly trigger. If retained, rename or reinterpret it as:

```text
memory.min_indexed_turns
```

Acceptance criteria:

```text
Below threshold: request is transported and indexing can still run.
Above threshold + caught_up: replacement assembly runs.
Above threshold + indexing: request is transported, with trace reason.
No request path enters augmentation memory mode unless legacy flag is enabled.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_config.py tests/test_proxy_integration.py tests/test_tui.py
```

### Phase 7: Internal Detail Tools

Purpose: implement progressive detail retrieval for auto context assembly.

Primary files:

```text
ctxpress/tools/memory_detail.py
ctxpress/proxy/server.py
ctxpress/proxy/formats/base.py
ctxpress/proxy/formats/anthropic.py
ctxpress/proxy/formats/openai_chat.py
tests/test_proxy_integration.py
```

MVP tools:

```text
ctxpress_list_events
ctxpress_list_turns
ctxpress_full_text_retrieval
```

Minimal schemas:

```json
{
  "ctxpress_list_events": {
    "input": {},
    "output": {
      "events": [{"event_id": "string", "summary": "string", "turn_count": 0}],
      "truncated": false
    }
  },
  "ctxpress_list_turns": {
    "input": {"event_id": "string"},
    "output": {
      "turns": [{"turn_id": "string", "summary": "string", "has_tools": false}],
      "truncated": false
    }
  },
  "ctxpress_full_text_retrieval": {
    "input": {"turn_id": "string"},
    "output": {
      "turn_id": "string",
      "content": "string",
      "truncated": false
    }
  }
}
```

Tool exposure policy:

```text
Small history:
  expose list_turns + full_text_retrieval

Large history:
  expose list_events + list_turns + full_text_retrieval
```

Execution policy:

```text
non-streaming first
server-capped output size
max internal tool rounds
tool calls are intercepted by ctxpress
client does not receive internal ctxpress tool calls
client/user tools are never swallowed
```

Security policy:

```text
Tools are read-only.
Tools are scoped to current compiled context scope.
In HITL, tools are disabled initially or scoped to the approved draft only.
No arbitrary DB search.
```

Acceptance criteria:

```text
Internal tools are not exposed in transport mode.
Tool output can retrieve full persisted assistant text for a selected turn.
Removed or out-of-scope turns are not retrievable.
Streaming requests bypass tools or buffer safely according to config.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_proxy_integration.py
```

### Phase 8: Manual HITL Memory Builder Backend

Purpose: implement RFC-0009 backend behavior.

Primary files:

```text
ctxpress/web/routes.py
ctxpress/hitl/model.py
ctxpress/assembly/hitl_adapter.py
ctxpress/assembly/projection.py
ctxpress/store/sqlite.py
tests/test_hitl_context_ide.py
tests/test_hitl_context_ide_routes.py
```

Trigger behavior:

```text
manual HITL hold only
threshold HITL hold disabled for memory builder path
```

New or refined endpoints:

```text
GET /_api/tui/hitl-context/{request_id}/events
GET /_api/tui/hitl-context/{request_id}/events/{event_id}/cards
POST /_api/tui/hitl-context/{request_id}/draft
POST /_api/tui/hitl-context/{request_id}/compile
POST /_api/tui/hitl-context/{request_id}/release
```

Event row fields:

```text
event_id
summary
turn_count
fact_count
tool_count
source_span_count
index_state
```

Per-event card families:

```text
turn_summary
fact
tool_evidence
source_span
```

Backend compatibility:

```text
The event browser should not run query-time memory retrieval.
It should load memory browse context from indexed MemoryEvents.
```

Compile behavior:

```text
logical draft -> selected assembly cards -> replacement compiler
```

Acceptance criteria:

```text
Manual HITL can open before auto retrieval has selected anything.
Events are paginated or lazily loaded.
Cards from multiple MemoryEvents can be selected into one draft.
Over-budget hard selections produce visible compile warnings/errors.
Release forwards replacement payload, not appended manifest payload.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py
```

### Phase 9: TUI And Inspector Integration

Purpose: make the new behavior visible and debuggable.

Primary files:

```text
ctxpress/tui/client.py
ctxpress/tui/state.py
ctxpress/tui/render.py
ctxpress/inspector/pipeline.py
frontend/src/api/types.ts
frontend/src/components/InspectorDrawer.tsx
tests/test_tui.py
```

TUI requirements:

```text
Show auto state: transport or context_assembly.
Show index state: unavailable, indexing, caught_up/ready, failed.
Show event recall and turn rerank trace when auto uses retrieval.
Show manual HITL event browser first, then lazy event cards.
Show compile token summary and rejected/overflow cards.
```

Inspector requirements:

```text
event recall trace
turn rerank trace
card projection trace
assembly decision trace
replacement materialization trace
detail tool trace when enabled
HITL draft and release lineage
```

Acceptance criteria:

```text
The user can explain why auto assembled or transported a request.
The user can see why a card was selected, omitted, downgraded, or rejected.
HITL manual selections are visible in release lineage.
```

Suggested tests:

```text
.venv/bin/pytest tests/test_tui.py tests/test_web_routes.py
```

### Phase 10: Legacy Cleanup

Purpose: remove confusing old paths only after the new path is stable.

Candidates for cleanup:

```text
run_after_turns as primary auto memory gate
auto memory manifest insertion as default behavior
query-time retrieval inside HITL context loading
event-scoped tool_cluster as the primary tool evidence unit
silent omission of HITL-selected cards
```

Do not delete compatibility code until:

```text
replacement assembly passes integration tests
manual HITL memory builder can release payloads
auto transport/context_assembly traces are stable
```

## 6. PR Slice Plan

Recommended PR order:

| PR | Scope | Depends on |
| --- | --- | --- |
| 1 | Config flags, card enum expansion, DTO compatibility | none |
| 2 | Full response persistence | PR 1 |
| 3 | Payload history sync and index state | PR 1 |
| 4 | Turn reranker DTOs and service path behind flag | PR 1, PR 3 |
| 5 | Turn-scoped projection and greedy assembly | PR 4 |
| 6 | Replacement materializer | PR 1, PR 2, PR 3 |
| 7 | Auto two-state trigger and replacement path | PR 5, PR 6 |
| 8 | Internal detail tools, non-streaming MVP | PR 2, PR 6, PR 7 |
| 9 | Manual HITL event browser backend | PR 3, PR 6 |
| 10 | Manual HITL compile/release replacement path | PR 9 |
| 11 | TUI/Inspector integration | PR 7, PR 10 |
| 12 | Legacy cleanup and defaults migration | after soak |

Each PR should include:

```text
tests for new behavior
trace or DTO compatibility check
feature flag default preserving existing behavior unless explicitly part of the PR
short migration note when schema/config changes
```

## 7. Store And Repository Contract

The implementation can start by extending `ctxpress/store/sqlite.py`, but should
avoid adding more complex business logic directly into the store. Prefer thin
methods that can later move behind repository classes.

Minimum new or refined store methods:

```text
get_canonical_turn(turn_id)
get_canonical_turns_by_ids(turn_ids)
upsert_canonical_turn_from_history(...)
list_memory_events_page(session_id, conversation_id=None, cursor=None, limit=50)
get_memory_event_counts(event_id)
list_event_cards(event_id)
list_turn_facts(turn_ids)
list_turn_source_refs(turn_ids)
get_memory_index_state(session_id, visible_turn_ids)
```

If `list_event_cards(event_id)` is too high-level for store, implement it as an
assembly projection helper backed by smaller store methods.

Persistence rules:

```text
Use stable ids derived from request/session/turn order or persisted primary keys.
Do not duplicate late-attached historical turns on repeated requests.
Keep metadata JSON backward-compatible.
Keep old preview-only rows readable.
```

## 8. Provider Format Rules

Replacement payloads must be built through provider format adapters, not by
ad-hoc JSON string manipulation.

Each provider format should answer:

```text
How do we identify mandatory system/developer/tool definition regions?
How do we identify current user message?
How do we identify open live tool-use/tool-result chains?
Where can ctxpress insert a historical memory context block?
What provider metadata must be preserved?
```

Do not reconstruct historical tool calls as live provider tool messages in MVP.
Render them as labeled historical text:

```text
[Historical tool evidence]
Turn: turn_8
Tool: read_file
Input/Result summary: ...
```

## 9. Auto Mode Acceptance Matrix

| Raw token pressure | Index state | Expected behavior |
| --- | --- | --- |
| below threshold | any | transport, run/schedule sync |
| above threshold | unavailable | transport with trace reason |
| above threshold | indexing | transport with trace reason |
| above threshold | failed | transport or explicit fallback with trace reason |
| above threshold | caught_up | context_assembly |

Auto context assembly success requires:

```text
replacement payload is provider-valid
mandatory content is preserved
selected memory cards fit target budget
compiled payload token estimate is below target
compiled payload is smaller than raw payload unless configured fallback says otherwise
```

## 10. HITL Acceptance Matrix

| Memory state | Expected HITL behavior |
| --- | --- |
| unavailable | raw payload HITL available, memory builder disabled with reason |
| indexing | memory browser loading/indexing state, raw payload HITL still available |
| ready | MemoryEvent browser and per-event cards available |
| failed | memory builder shows failure reason, raw payload HITL still available |

HITL compile rules:

```text
No selected cards:
  compile mandatory payload only or return empty-selection warning.

Selected cards fit:
  compile ok.

Selected cards exceed budget:
  compile warning/error with overflow card ids.

Mandatory payload exceeds budget:
  compile error independent of selected cards.
```

## 11. Testing Strategy

Run focused tests per PR, then broader suites before merging a phase group.

Focused test examples:

```text
.venv/bin/pytest tests/test_config.py
.venv/bin/pytest tests/test_canonical_turns.py tests/test_sqlite_store.py
.venv/bin/pytest tests/test_retrieval_service.py tests/test_card_projection.py
.venv/bin/pytest tests/test_greedy_assembly.py tests/test_hitl_assembly_adapter.py
.venv/bin/pytest tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py
.venv/bin/pytest tests/test_proxy_integration.py tests/test_tui.py
```

Before enabling replacement assembly by default:

```text
.venv/bin/pytest
```

Manual validation scenarios:

```text
Small payload below threshold: verify transport and index sync.
Large payload above threshold but no index: verify transport with reason.
Large payload above threshold with index: verify replacement payload and token savings.
Query requiring one turn inside a large MemoryEvent: verify turn-level rerank.
Tool-heavy history: verify only gated tool evidence enters context.
Manual HITL: select fact from event A and turn summary from event B; compile and release.
Manual HITL over budget: verify explicit overflow warning/error.
Internal detail tool: retrieve a full turn and confirm scope limits.
```

## 12. Rollout And Default Strategy

Phase 10 defaults after the replacement path and manual HITL memory builder are
available:

```text
turn_rerank_enabled = false
replacement_assembly_enabled = true
internal_detail_tools_enabled = false
hitl.memory_builder_enabled = true
hitl.manual_only = true
```

Suggested rollout:

```text
1. Land flags and persistence with no request behavior change.
2. Enable turn rerank in tests/fixtures only.
3. Enable replacement assembly in tests/fixtures only.
4. Enable auto two-state behavior in local config.
5. Enable manual HITL memory builder in local config.
6. Enable internal detail tools after full response persistence is verified.
7. Change defaults only after integration and manual validation. Phase 10 is
   that defaults migration point for replacement assembly and manual HITL memory
   browsing.
```

Rollback strategy:

```text
Disable replacement_assembly_enabled to return auto mode to transport behavior,
unless legacy_manifest_assembly_enabled is explicitly enabled.
Disable turn_rerank_enabled to return to event-only retrieval.
Disable internal_detail_tools_enabled to remove managed tool loop.
Disable hitl.memory_builder_enabled to return to existing HITL Context IDE behavior.
Enable legacy_manifest_assembly_enabled only for the old manifest insertion
path; it takes precedence over replacement assembly when both are set.
```

## 13. Known Risks And Mitigations

| Risk | Mitigation |
| --- | --- |
| Replacement payload accidentally drops provider-required content | Mandatory-region tests per provider format |
| Full response persistence stores too much data | Configurable cap, truncation metadata, scrub secret policy |
| Turn rerank scoring overfits before usage data | Feature flag, configurable weights, trace output |
| Tool/path evidence adds noise | Typed evidence gating; keep out of raw lexical signal |
| HITL UI overloads large histories | Event pagination and lazy event card loading |
| Internal tools leak removed HITL context | Scope tools to compiled context or approved draft |
| Old preview-only rows produce weak full-text retrieval | Return `truncated=true` or `full_unavailable` metadata |

## 14. Definition Of Done

The three-RFC implementation is complete when:

```text
Auto mode chooses only transport or context_assembly.
Auto context_assembly uses replacement payload semantics.
Memory retrieval performs event recall plus optional turn-level rerank.
Projected cards are turn-scoped where appropriate.
Greedy assembly can choose full/summary/preview cards under budget.
Internal detail tools are available only in context assembly and are scoped.
HITL memory builder is manual-triggered.
HITL shows MemoryEvents first and lazily exposes per-event cards.
HITL release compiles selected logical cards into a replacement payload.
Inspector/TUI can explain index state, retrieval, assembly, and materialization.
Legacy augmentation behavior is no longer the default memory path.
```

## 15. Open Implementation Questions

1. Should `CanonicalTurn.assistant_text` be redefined as full text, or should a
   new explicit full-text field be added?
2. Should event summaries be selectable in HITL MVP, or remain navigation-only?
3. What is the first production fallback for `turn` summary: `TurnTopicSignal`,
   clipped canonical text, or a new `TurnSummary` table?
4. Should HITL over-budget release be blocked, or allow an explicit
   user-confirmed downgrade plan?
5. Should provider format adapters expose a common replacement insertion API,
   or should replacement remain centralized in `ctxpress/assembly/replacement.py`
   with provider-specific helpers?
