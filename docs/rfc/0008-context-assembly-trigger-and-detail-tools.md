---
rfc_id: RFC-0008
title: Auto Context Assembly Trigger And Detail Retrieval Tools
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-22
last_updated: 2026-05-22
decision_date:
---

# RFC 0008: Auto Context Assembly Trigger And Detail Retrieval Tools

## 1. Overview

This RFC defines when ctxpress should enter memory-backed context assembly in
auto mode, and defines the minimal internal tools that let the upstream model
progressively retrieve detailed historical context.

The proposed auto-mode model has only two states:

```text
transport
context_assembly
```

`transport` forwards the request and response without context rewriting while
ctxpress observes, canonicalizes, and catches up memory indexes.

`context_assembly` makes ctxpress the context compiler. It preserves mandatory
content, uses greedy assembly to fill the remaining target window, and produces
a replacement payload rather than simply appending more context.

This RFC also defines three read-only internal tools:

```text
ctxpress_list_events
ctxpress_list_turns
ctxpress_full_text_retrieval
```

These tools provide progressive disclosure: initial assembly can include compact
summaries and handles, while the upstream model can request specific full turn
content only when needed.

## 2. Background And Context

Current auto memory behavior is closer to augmentation mode:

```text
raw client payload
-> retrieve memory after run_after_turns
-> insert ctxpress memory manifest
-> forward larger payload upstream
```

This does not satisfy ctxpress' context-IDE goal. Context management must be able
to remove, replace, and recompile old raw history. A system that only adds memory
can increase cost even when the raw payload already contains low-value history.

Current implementation facts:

| Area | Current behavior |
| --- | --- |
| Auto trigger | Mostly gated by `memory.run_after_turns` and index availability |
| Materialization | Inserts a manifest into the existing payload |
| Payload cost | Can increase because old history is not replaced |
| Response observation | Response passes through ctxpress, but complete response text is not currently persisted as full canonical assistant text |

Related documents:

| Document | Relationship |
| --- | --- |
| `docs/rfc/0007-layered-memory-retrieval.md` | Defines event recall plus turn-level reranking |
| `docs/memory-retrieval-assembly-architecture.md` | Existing retrieval/assembly architecture draft |
| `docs/es-mem-algorithms-for-ctxpress.md` | ES-Mem mapping |
| `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context` | Reference system for high-density context window management |

## 3. Problem Statement

The current auto memory path has two structural problems.

First, the trigger is not tied to token pressure. `run_after_turns` is a weak
proxy because turn sizes vary widely:

```text
3 turns may be 500 tokens or 80,000 tokens.
```

Second, current assembly is additive. If the raw request contains 50K tokens,
ctxpress may add memory context and forward a larger request. This contradicts
the intended cost model where ctxpress should maintain a high-density context
window that can be much smaller than the raw client payload.

There is also a catch-up issue. A user may have many conversation turns before
connecting through ctxpress. In that case ctxpress must build canonical turns,
MemoryEvents, summaries, and raw context refs from the visible payload before it
can safely compile a replacement context.

## 4. Goals

1. Replace the current "always/pre-retrieve after N turns" behavior with a
   simple auto state machine: `transport` or `context_assembly`.
2. Use token pressure, not turn count, as the primary auto trigger.
3. Require memory index catch-up before automatic replacement assembly.
4. Ensure `context_assembly` is a replacement compiler, not augmentation-only.
5. Preserve mandatory provider/user context and use greedy assembly for the
   remaining window.
6. Allow full text to enter context when greedy scoring and budget allow it.
7. Provide minimal internal tools for progressive detail retrieval.
8. Keep auto behavior deterministic and non-LLM-driven.

## 5. Non-Goals

This RFC does not define the full turn-level retrieval scoring algorithm. That
is covered by RFC-0007.

This RFC does not propose exposing arbitrary database search tools to the
upstream model.

This RFC does not require context assembly on every request.

This RFC does not require the first implementation to support internal tool
loops for streaming responses.

This RFC does not define provider-specific live tool execution semantics for
historical tool evidence. ctxpress detail tools return historical context, not
live client tools.

## 6. Evaluation Criteria

| Criterion | Priority | Measurement |
| --- | --- | --- |
| Cost control | High | Context assembly should not increase token cost under replacement mode |
| Simplicity | High | Auto mode should be explainable as a small deterministic state machine |
| Safety | High | Mandatory content and tool chains are preserved |
| Index correctness | High | Replacement assembly runs only when memory index is caught up |
| Retrieval usefulness | Medium | Greedy fill can include full text when it is high value |
| Tool minimality | High | Internal tool schemas contain only necessary inputs/outputs |
| Implementation path | Medium | Can land in phases without blocking transport mode |

## 7. Options Analysis

### Option 1: Keep Current Augmentation Mode

**Description**: Continue to forward raw payloads and insert memory manifests
when `run_after_turns` and index-readiness conditions are met.

**Advantages**:

- Minimal implementation effort.
- Low risk of accidentally deleting provider-required messages.
- Current tests and traces remain applicable.

**Disadvantages**:

- Token cost can only stay flat or increase.
- Does not implement ctxpress as a context compiler.
- `run_after_turns` does not reflect actual context pressure.
- No solution for large raw histories with low information density.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Cost control | Low | Additive behavior can increase payload size |
| Simplicity | High | Existing path is simple |
| Safety | High | It avoids deleting raw history |
| Index correctness | Medium | Has minimum index check, not full payload catch-up |
| Retrieval usefulness | Medium | Can inject relevant memory |
| Tool minimality | N/A | No internal detail tools |
| Implementation path | High | Already implemented |

**Effort Estimate**: None.

**Risk Assessment**: Main risk is continuing with a mode that conflicts with
ctxpress' cost-control objective.

### Option 2: Complex Auto Decision Controller

**Description**: Build a richer auto policy that decides per request whether
the query needs memory, whether old history should be replaced, which memory
types are needed, and how aggressive rewriting should be.

**Advantages**:

- Potentially more adaptive than a threshold-based state machine.
- Could reduce unnecessary assembly for small but memory-relevant requests.

**Disadvantages**:

- High rule complexity without an LLM decision-maker.
- Difficult to test and tune before collecting usage data.
- Higher risk of surprising behavior in auto mode.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Cost control | Medium/High | Depends on policy quality |
| Simplicity | Low | Many interacting rules |
| Safety | Medium | More decision branches to validate |
| Index correctness | Medium | Still needs catch-up gating |
| Retrieval usefulness | High | Potentially adaptive |
| Tool minimality | Medium | Could over-expand tool surface |
| Implementation path | Low | Large upfront design and tuning cost |

**Effort Estimate**: High.

**Risk Assessment**: Main risk is replacing a simple augmentation problem with a
hard-to-explain policy engine.

### Option 3: Two-State Auto With Replacement Assembly

**Description**: Auto mode chooses only between `transport` and
`context_assembly`. The primary trigger is token pressure:

```text
raw_payload_tokens >= max_token_window * assembly_threshold
```

`context_assembly` runs only when memory indexes are caught up. It preserves
mandatory content and lets greedy assembly fill the remaining target window.

**Advantages**:

- Simple deterministic behavior.
- Aligns assembly with cost pressure.
- Avoids augmentation-only growth.
- Keeps semantic detail selection inside retrieval and greedy assembly rather
  than in a broad decision controller.

**Disadvantages**:

- Does not automatically assemble small payloads that ask memory-heavy
  questions unless a later explicit mode/tool path handles them.
- Requires a replacement materializer.
- Requires payload history sync/catch-up indexing.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Cost control | High | Replacement mode targets a bounded context size |
| Simplicity | High | Two states and measurable thresholds |
| Safety | Medium/High | Safety depends on replacement boundaries |
| Index correctness | High | Assembly gated by caught-up index |
| Retrieval usefulness | High | Greedy fill can include summaries or full text |
| Tool minimality | High | Only three internal tools |
| Implementation path | Medium | Requires new materializer and catch-up |

**Effort Estimate**: Medium.

**Risk Assessment**: Main risk is implementing replacement safely. Mitigation:
preserve mandatory regions and initially replace only older closed history.

### Option 4: Upstream Agent Tool-Only Retrieval

**Description**: Do not automatically assemble memory. Expose memory retrieval
tools and let the upstream model decide when to call them.

**Advantages**:

- Minimal automatic decision logic.
- The model can ask for details only when needed.

**Disadvantages**:

- Does not solve raw payload cost if the client sends a large history.
- Requires the upstream model to discover and use tools correctly.
- Tool calls may increase latency.
- ctxpress loses its role as the default context compiler.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Cost control | Low/Medium | Does not replace raw payload by itself |
| Simplicity | Medium | Tool protocol simple, behavior delegated |
| Safety | Medium | Tool scoping required |
| Index correctness | Medium | Tools need index readiness too |
| Retrieval usefulness | Medium/High | Depends on model tool use |
| Tool minimality | Medium | Easy to add too many tools |
| Implementation path | Medium | Requires internal tool loop |

**Effort Estimate**: Medium.

**Risk Assessment**: Main risk is that ctxpress becomes passive and cannot
guarantee cost reduction.

### Recommendation

Adopt Option 3, with the minimal internal detail tools from Option 4 as a
progressive detail mechanism inside `context_assembly`.

Accepted trade-offs:

- Auto mode will initially ignore some small but memory-relevant requests unless
  token pressure triggers context assembly.
- Replacement assembly requires stricter provider-safety rules than manifest
  insertion.
- Internal detail tools add a managed tool loop, but only after the replacement
  assembly foundation exists.

## 8. Auto State Machine

### 8.1 States

```text
transport
context_assembly
```

### 8.2 Transport State

Transport means:

```text
forward request and response without context rewriting
observe raw request and response metadata
write CanonicalTurn records when possible
run or schedule memory index catch-up
do not expose ctxpress internal detail tools
```

Transport is not an idle state. It is the state where ctxpress keeps indexes
warm while avoiding premature rewriting.

### 8.3 Context Assembly State

Context assembly means:

```text
compile replacement payload
preserve mandatory content
use greedy retrieval/assembly for free window
expose internal detail tools when enabled
forward compiled payload upstream
```

Context assembly must not be implemented as "raw payload plus extra manifest" in
auto mode. It may include a manifest, but the final payload must be the result
of replacement compilation.

## 9. Trigger Policy

### 9.1 Primary Token Trigger

Use token pressure rather than turn count:

```text
assembly_threshold_tokens = max_token_window * assembly_threshold

if raw_payload_tokens < assembly_threshold_tokens:
  state = transport
else:
  continue gate checks
```

Initial default:

```text
assembly_threshold = 0.50
```

This default is intentionally conservative. A lower threshold can be tested
after replacement assembly is stable.

### 9.2 Index Catch-Up Gate

Context assembly requires:

```text
memory_index_state == caught_up
```

`caught_up` means all eligible historical conversation turns visible in the
current payload have at least the minimum memory artifacts needed by the active
assembler:

```text
CanonicalTurn
MemoryEvent assignment
RawEventContextRef
EventSummary or fallback summary
BoundaryAnchor or fallback anchor
```

If not caught up:

```text
state = transport
start_or_continue_payload_history_sync
```

### 9.3 Optional Minimum Indexed Content

`run_after_turns` may remain as a secondary maturity guard, renamed or treated
as:

```text
min_indexed_turns
```

It should not be the primary trigger.

### 9.4 State Selection

Recommended initial policy:

```text
if not memory_enabled:
  transport

elif raw_payload_tokens < max_token_window * assembly_threshold:
  transport

elif memory_index_state != caught_up:
  transport + catch_up_indexing

else:
  context_assembly
```

No LLM decision is required.

## 10. Replacement Context Assembly

### 10.1 Mandatory Content

Context assembly must preserve:

```text
system prompt
tool definitions
current user message
recent N complete turns
open tool_use/tool_result chains
provider-required metadata
safety margin
```

### 10.2 Free Window

Compute:

```text
target_context_tokens = max_token_window * target_context_fraction

reserved_tokens =
  system_tokens
+ tool_definition_tokens
+ current_user_tokens
+ recent_protected_turn_tokens
+ open_tool_chain_tokens
+ safety_margin_tokens

free_window_tokens = max(0, target_context_tokens - reserved_tokens)
```

Initial default:

```text
target_context_fraction = assembly_threshold
```

The free window is filled by the existing greedy assembly strategy:

```text
MemoryEvent summaries
CanonicalTurn full / summary / preview
facts
tool evidence
source spans
detail refs
```

### 10.3 Full Text Is Allowed

Context assembly does not mean "summary-only".

Full text should be selected when:

```text
candidate score is high
full depth fits free window
provider safety allows materialization
```

Otherwise the planner may downgrade to summary, preview, stub, or detail ref.

### 10.4 Cost Invariants

Replacement mode must satisfy:

```text
materialized_tokens <= target_context_tokens
materialized_tokens < raw_payload_tokens
```

If either invariant fails, ctxpress should fallback to transport or HITL,
depending on configuration.

## 11. Payload History Sync

When ctxpress receives a payload with historical conversation that is not yet
indexed, it should sync the visible history.

Minimum sync output:

```text
CanonicalTurn records
source refs for raw request paths
MemoryEvent grouping
EventSummary / BoundaryAnchor fallbacks if LLM artifacts are unavailable
RawEventContextRef canonical_turn_ids
indexed_through marker or payload content hash
```

The sync process should be safe to run repeatedly and should dedupe by stable
turn content hashes where possible.

Context assembly should wait for caught-up sync only after the token threshold
is crossed. Below threshold, sync may run in background while requests remain in
transport.

## 12. Internal Detail Tools

### 12.1 Tool Exposure Policy

Internal tools are exposed only in `context_assembly` mode.

Small history mode:

```text
if total_visible_turns <= turn_list_threshold:
  expose:
    ctxpress_list_turns
    ctxpress_full_text_retrieval
```

Large history mode:

```text
if total_visible_turns > turn_list_threshold:
  expose:
    ctxpress_list_events
    ctxpress_list_turns
    ctxpress_full_text_retrieval
```

Initial default:

```text
turn_list_threshold = 80
```

The threshold should be configurable.

### 12.2 Tool 1: ctxpress_list_events

Purpose: provide an event-level directory when there are too many turns to list
directly.

Exposed only in large history mode.

Input:

```json
{}
```

Output:

```json
{
  "events": [
    {
      "event_id": "event_7",
      "summary": "Implemented InspectorDrawer forwarded-original diff and verified Payload tab behavior.",
      "turn_count": 4
    }
  ],
  "truncated": false
}
```

Required fields:

| Field | Purpose |
| --- | --- |
| `event_id` | Input to `ctxpress_list_turns` |
| `summary` | Lets the model choose an event |
| `turn_count` | Indicates event size |
| `truncated` | Indicates whether the list is complete |

Do not include scores, timestamps, keywords, or source refs in MVP.

### 12.3 Tool 2: ctxpress_list_turns

Purpose: provide a turn-level directory.

Input in large history mode:

```json
{
  "event_id": "event_7"
}
```

Input in small history mode:

```json
{}
```

Output:

```json
{
  "turns": [
    {
      "turn_id": "turn_41",
      "summary": "Modified InspectorDrawer.tsx to show forwarded-original diff.",
      "has_tools": true
    },
    {
      "turn_id": "turn_42",
      "summary": "Ran tests/test_tui.py and confirmed tests passed.",
      "has_tools": true
    }
  ],
  "truncated": false
}
```

Required fields:

| Field | Purpose |
| --- | --- |
| `turn_id` | Input to `ctxpress_full_text_retrieval` |
| `summary` | Lets the model choose a turn |
| `has_tools` | Indicates whether tool evidence exists |
| `truncated` | Indicates whether the list is complete |

Do not include full user/assistant text, tool names, token estimates, scores, or
source refs in MVP.

### 12.4 Tool 3: ctxpress_full_text_retrieval

Purpose: retrieve the concrete content for a selected turn.

Input:

```json
{
  "turn_id": "turn_41"
}
```

Output:

```json
{
  "turn_id": "turn_41",
  "content": "Turn 41\nUser: ...\nAssistant: ...\nTools:\n- Edit frontend/src/components/InspectorDrawer.tsx ...",
  "truncated": false
}
```

Required fields:

| Field | Purpose |
| --- | --- |
| `turn_id` | Echo selected turn |
| `content` | Full or truncated canonical turn content |
| `truncated` | Indicates whether ctxpress capped output |

MVP does not split turn full text and tool result retrieval into separate tools.
The full turn content should include relevant tool evidence attached to that
turn, subject to server-side caps.

### 12.5 Error Outputs

Errors should remain small:

```json
{
  "error": "not_found"
}
```

```json
{
  "error": "not_available"
}
```

Avoid returning stack traces or debug metadata to the upstream model.

## 13. Managed Internal Tool Loop

Internal tools require ctxpress to intercept upstream responses before returning
them to the client.

Flow:

```text
client -> ctxpress
ctxpress compiles context and injects internal tool definitions
ctxpress -> upstream

upstream -> ctxpress:
  tool_use ctxpress_list_events

ctxpress executes tool locally
ctxpress appends internal tool_result
ctxpress -> upstream again

upstream final answer -> ctxpress -> client
```

Client-visible behavior:

```text
client receives only the final upstream answer
internal ctxpress tool calls are not exposed as client tool calls
```

Hard limits:

```text
max_internal_tool_rounds = 2 or 3
max_internal_tool_result_tokens
max_total_internal_tool_tokens
session scoped reads only
only currently exposed event_id/turn_id values are readable
```

Initial recommendation:

```text
support internal tool loop for non-streaming first
for streaming, disable internal tools or buffer until final support is designed
```

## 14. Persistence Requirements

`ctxpress_full_text_retrieval` requires full recoverable turn content.

Current implementation stores complete inbound request payloads, but
`CanonicalTurn.assistant_text` is populated from response preview rather than
full assistant text. Before enabling full turn retrieval, ctxpress should add at
least:

```text
full assistant text capture
full assistant text persistence
response source refs or raw response storage
tool evidence recovery from raw request/response material
```

Minimum acceptable MVP:

```text
capture full assistant text from non-streaming response
capture reconstructed full assistant text from streaming deltas
persist assistant_text_full or equivalent
keep response_preview for UI display only
```

If full text is not available for a turn, `ctxpress_full_text_retrieval` should
return:

```json
{
  "error": "not_available"
}
```

## 15. Security And Scope

Internal tools must be:

```text
read-only
session-scoped
conversation-scoped when conversation_id is available
limited to the current compiled context scope
server-budgeted
non-search by default
```

The upstream model must not be able to enumerate arbitrary database contents
outside the current session/context scope.

Internal tool results should be treated as historical context, not as live tool
execution results from the user's environment.

## 16. Configuration

Proposed config shape:

```yaml
auto:
  context_assembly:
    enabled: true
    assembly_threshold: 0.50
    target_context_fraction: 0.50
    recent_full_turns: 6
    safety_margin_tokens: 1024
    turn_list_threshold: 80
    max_internal_tool_rounds: 2
    max_internal_tool_result_tokens: 12000
    max_total_internal_tool_tokens: 24000
```

Names are provisional. The implementation may flatten these under existing
`auto` and `memory` config sections if that better matches current structure.

## 17. Implementation Plan

### Phase 1: State Machine And Telemetry

Implement:

```text
transport/context_assembly state selection
token threshold trigger
index catch-up gate
telemetry for raw tokens, threshold, state, and reasons
```

No replacement materialization yet. `context_assembly` can initially log
`would_assemble` and fallback to transport.

Tests:

```text
below threshold -> transport
above threshold but index missing -> transport + catch-up requested
above threshold and caught up -> context_assembly selected
run_after_turns is not primary trigger
```

### Phase 2: Payload History Sync

Implement:

```text
extract historical CanonicalTurns from visible payload
dedupe by content hash
build/update MemoryEvents
write minimum fallback summaries/anchors when LLM artifacts unavailable
track caught_up state
```

Tests:

```text
late ctxpress attachment indexes existing payload history
sync is idempotent
changed payload invalidates caught_up marker
```

### Phase 3: Replacement Materializer

Implement:

```text
preserve mandatory content
replace older closed history region
greedy fill free window with memory candidates
enforce materialized_tokens <= target_context_tokens
```

Tests:

```text
system/tools/current user preserved
recent N full turns preserved
open tool chains preserved
large old history replaced
materialized payload is smaller than raw payload
```

### Phase 4: Full Assistant Persistence

Implement:

```text
capture full assistant text
persist recoverable assistant text
separate UI preview from canonical full content
```

Tests:

```text
non-streaming full assistant text persisted
streaming full assistant text reconstructed
preview remains capped
CanonicalTurn full uses full assistant text
```

### Phase 5: Internal Tool Schemas

Implement:

```text
ctxpress_list_events
ctxpress_list_turns
ctxpress_full_text_retrieval
tool exposure based on turn_list_threshold
server-side truncation and error outputs
```

Tests:

```text
small history exposes list_turns + full_text_retrieval
large history exposes list_events first
list_turns(event_id) scopes turns to event
full_text_retrieval returns not_available when full text missing
```

### Phase 6: Managed Internal Tool Loop

Implement:

```text
non-streaming internal tool interception
tool result append and second upstream request
max rounds and token caps
client receives final answer only
```

Tests:

```text
internal tool call is executed locally
client does not receive internal tool_use
round cap stops loops
unknown tool is not swallowed
```

## 18. Rollback Strategy

Feature flags:

```text
auto.context_assembly.enabled
auto.context_assembly.replacement_enabled
auto.context_assembly.internal_tools_enabled
```

Rollback behavior:

```text
if state selection fails -> transport
if catch-up fails -> transport
if replacement validation fails -> transport or HITL
if internal tool loop fails -> return upstream error or fallback final answer according to provider semantics
```

Transport must remain the safe baseline.

## 19. Acceptance Criteria

This RFC is implemented when:

1. Auto mode has only `transport` and `context_assembly` states.
2. Token threshold, not turn count, is the primary context assembly trigger.
3. Context assembly is gated by caught-up memory indexes.
4. Context assembly produces replacement payloads, not augmentation-only
   payloads.
5. Mandatory content is preserved in replacement payloads.
6. Greedy assembly fills the free window and may select full text when justified.
7. Small-history mode exposes only `ctxpress_list_turns` and
   `ctxpress_full_text_retrieval`.
8. Large-history mode also exposes `ctxpress_list_events`.
9. Tool schemas match the minimal input/output contracts in this RFC.
10. Full-text retrieval does not return preview-only assistant text.

## 20. Open Questions

1. What default `assembly_threshold` should be used for 200K, 1M, and other
   model context windows?
2. Should small memory-relevant requests below threshold ever trigger context
   assembly, or should they remain transport in MVP?
3. How should replacement interact with provider prompt-cache frontiers?
4. What is the first safe definition of "open tool chain" across Anthropic and
   OpenAI-compatible payloads?
5. Should internal tools be disabled for all streaming requests in MVP?
6. Should `ctxpress_full_text_retrieval` later accept a more general `ref`
   instead of only `turn_id`?
7. How should ctxpress expose that a returned full text was truncated without
   adding extra noisy metadata?

## 21. Decision Record

Status: DRAFT.

Recommended decision for review:

```text
Approve the two-state auto model.
Approve token-pressure-based triggering.
Approve replacement assembly as the only context_assembly behavior in auto mode.
Approve the three minimal internal detail tools.
Implement state selection and telemetry before replacement materialization.
```
