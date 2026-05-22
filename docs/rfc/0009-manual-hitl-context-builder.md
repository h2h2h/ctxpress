---
rfc_id: RFC-0009
title: Manual HITL Context Builder
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-22
last_updated: 2026-05-22
decision_date:
---

# RFC 0009: Manual HITL Context Builder

## 1. Overview

This RFC defines the intended construction path for ctxpress HITL mode after
the memory retrieval and context assembly refactors described in RFC-0007 and
RFC-0008.

The proposed HITL model is:

```text
manual trigger
-> pause current request
-> browse MemoryEvents
-> lazily expand event cards
-> user manually selects logical context blocks
-> compile selected blocks into a physical replacement payload
-> release upstream
```

In this model, HITL does not primarily mean "review the automatically retrieved
memory set". It means "manually build the context that should be sent to the
upstream model".

Automatic retrieval and greedy assembly remain the responsibility of auto mode.
HITL may reuse the same memory structures, card materializers, token estimators,
and replacement compiler, but the final inclusion decision is made by the user.

## 2. Background And Context

Current ctxpress HITL has two major paths:

1. A legacy atom-level HITL compiler for editing the current raw provider
   payload.
2. A memory-HITL adapter that exposes memory assembly cards derived from the
   auto assembly plan.

Current implementation facts:

| Area | Current behavior |
| --- | --- |
| HITL trigger | Supports manual hold and threshold-based automatic hold |
| Memory HITL context | Created by query-time memory retrieval |
| Card kinds | `fact`, `segment`, `tool_cluster`, `source_span` |
| Memory HITL compile | Uses the memory assembly materializer, which currently behaves like manifest insertion |
| Auto memory | Event-level retrieval plus greedy assembly |

Relevant code locations:

| Area | File |
| --- | --- |
| HITL hold decision | `ctxpress/proxy/server.py` |
| HITL TUI routes | `ctxpress/web/routes.py` |
| HITL DTOs | `ctxpress/hitl/model.py` |
| Memory HITL adapter | `ctxpress/assembly/hitl_adapter.py` |
| Memory projection | `ctxpress/assembly/projection.py` |
| Memory materialization | `ctxpress/assembly/materializer.py` |
| Provider-safe compiler | `ctxpress/hitl/compiler.py` |

Related RFCs:

| RFC | Relationship |
| --- | --- |
| `docs/rfc/0007-layered-memory-retrieval.md` | Defines event recall plus turn-level reranking for auto mode and reusable card projection |
| `docs/rfc/0008-context-assembly-trigger-and-detail-tools.md` | Defines transport/context assembly states and replacement assembly |

## 3. Problem Statement

If HITL continues to be built around an automatic retrieval result, then the
user is only editing the output of a scoring policy. This keeps HITL coupled to
the retrieval algorithm and makes the UI inherit retrieval-specific ranking
behavior.

That coupling creates several problems:

1. HITL can interrupt the user automatically because threshold holds and manual
   holds share the same path.
2. Memory cards are shaped by the current event-level retrieval plan, not by a
   neutral browse/edit model.
3. Users cannot easily say "include one fact from event A and one turn summary
   from event B" without being constrained by what the retriever selected.
4. The memory-HITL materialization path can remain augmentation-oriented unless
   it is explicitly moved onto the replacement compiler.

The desired HITL behavior is closer to a Context IDE:

```text
the system exposes structured memory blocks
the user chooses the blocks
the compiler turns those choices into a valid provider payload
```

## 4. Goals

1. Make HITL activation manual-only for the initial construction target.
2. Present MemoryEvents as the top-level navigation unit, with event summaries
   used for browsing.
3. Lazily expand each MemoryEvent into selectable logical cards.
4. Use four primary selectable card families under each event:
   `turn_summary`, `fact`, `tool_evidence`, and `source_span`.
5. Treat user selections as hard logical additions unless the compiler reports
   that provider constraints or token budget make them impossible.
6. Compile the logical draft into a provider-valid physical payload.
7. Reuse the replacement assembly contract from RFC-0008.
8. Keep auto retrieval and HITL selection clearly separated.

## 5. Non-Goals

This RFC does not define the automatic retrieval scoring policy. That is covered
by RFC-0007.

This RFC does not require HITL to expose every historical turn at once. Large
histories should be paginated and lazily loaded.

This RFC does not require historical tool calls to be replayed as live provider
tool calls. Historical tools are rendered as context evidence unless a later
provider-safe restoration contract is defined.

This RFC does not require full assistant text to be available in the first
construction slice. Full text support depends on complete response persistence.

This RFC does not remove the existing atom-level HITL compiler immediately. It
defines the target memory-HITL path and the migration boundary.

## 6. Evaluation Criteria

| Criterion | Priority | Measurement |
| --- | --- | --- |
| User control | High | User can select cards across unrelated events without retrieval ranking constraints |
| Provider safety | High | Compiled payload preserves mandatory provider structure and open tool chains |
| Cost control | High | HITL release uses replacement payload semantics, not append-only augmentation |
| UI scalability | High | Large memories are navigable through pagination and lazy expansion |
| Implementation path | Medium | Can land in slices without breaking existing HITL release |
| Traceability | Medium | Compile preview explains what was selected, omitted, or rejected |
| Auto/HITL separation | High | Auto scoring changes do not change manual HITL semantics |

## 7. Options Analysis

### Option 1: Keep HITL As Auto-Retrieval Review

**Description**: Keep the current memory-HITL shape. When HITL opens, it uses
the memory retrieval result and assembly plan as the available card set.

**Advantages**:

- Lowest implementation effort.
- Existing memory assembly adapter can continue to be used.
- The user sees a smaller candidate set when retrieval works well.

**Disadvantages**:

- HITL remains coupled to retrieval scoring.
- Users cannot browse events outside the retrieved set.
- Event-level retrieval mistakes become UI omissions.
- It does not clearly separate auto mode from manual editing.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| User control | Low | Candidate set is constrained by retrieval |
| Provider safety | Medium | Existing compiler paths provide some validation |
| Cost control | Low/Medium | Current memory materializer is not replacement-first |
| UI scalability | Medium | Candidate set is small, but incomplete |
| Implementation path | High | Mostly current behavior |
| Traceability | Medium | Retrieval traces exist, but manual intent is secondary |
| Auto/HITL separation | Low | HITL remains downstream of auto retrieval |

**Effort Estimate**: Low.

**Risk Assessment**: The main risk is preserving a HITL mental model that does
not match the Context IDE direction.

### Option 2: Manual Trigger With Auto-Recommended Draft

**Description**: HITL is manually triggered, but the initial draft is still
pre-populated by automatic retrieval and greedy assembly. The user can then
edit the suggested draft.

**Advantages**:

- Avoids automatic interruption.
- Provides a useful starting point when retrieval is accurate.
- Can reuse the RFC-0007 scoring pipeline.

**Disadvantages**:

- The initial candidate set and defaults still reflect auto scoring.
- Users may confuse "recommended" with "complete".
- The UI must explain both recommendation scores and manual choices.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| User control | Medium | User can edit, but defaults are algorithmic |
| Provider safety | Medium/High | Depends on replacement compiler |
| Cost control | High | Can use replacement payload |
| UI scalability | Medium | Recommended subset reduces initial load |
| Implementation path | Medium | Requires manual trigger and draft changes |
| Traceability | High | Can show recommendation and compile traces |
| Auto/HITL separation | Medium | Still blends manual and auto behavior |

**Effort Estimate**: Medium.

**Risk Assessment**: The main risk is muddying the semantics of HITL. This can
be mitigated by making recommendations opt-in rather than default selection.

### Option 3: Manual Event Browser And Context Builder

**Description**: HITL is manual-only. The top-level UI shows MemoryEvents with
summaries. Expanding an event lazily loads selectable cards:
`turn_summary`, `fact`, `tool_evidence`, and `source_span`. The user manually
adds cards to a logical draft, then ctxpress compiles the draft into a physical
replacement payload.

**Advantages**:

- Clear separation between auto retrieval and human editing.
- Lets the user combine cards from any visible events.
- Aligns HITL with the Context IDE concept.
- Provides a stable UI model even as auto scoring evolves.

**Disadvantages**:

- Requires new event browsing and lazy card loading APIs.
- Requires explicit card kinds or compatibility mapping.
- The user may need search/filter controls for large histories.
- Compile errors must be surfaced clearly when hard selections exceed budget.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| User control | High | User chooses blocks directly |
| Provider safety | High | Compiler remains responsible for physical payload |
| Cost control | High | Release uses replacement semantics |
| UI scalability | Medium/High | Requires pagination and lazy loading |
| Implementation path | Medium | Several bounded slices |
| Traceability | High | Draft and compile result directly reflect user choices |
| Auto/HITL separation | High | HITL does not depend on retrieval ranking |

**Effort Estimate**: Medium.

**Risk Assessment**: The main risk is UI overload. Mitigation: event-level
navigation, per-event lazy loading, and initially minimal card families.

### Recommendation

Adopt Option 3.

Option 3 best matches the desired ctxpress positioning: HITL is a manual
Context IDE, while auto mode remains responsible for deterministic retrieval
and assembly.

Accepted trade-offs:

- Initial HITL construction requires more API and UI work than reviewing an
  auto-generated candidate set.
- Search and recommendation can be added later, but should not be required for
  the first manual builder.
- Compile failures must be explicit. The compiler should not silently drop
  hard user-selected cards to make the payload fit.

## 8. Proposed User Flow

### 8.1 Manual Hold

HITL opens only when the user explicitly requests it:

```text
user enables hold-next or opens the Context IDE for the pending request
-> ctxpress pauses the request
-> ctxpress builds or loads the HITL memory browse context
```

Threshold-based automatic HITL hold should be disabled for this construction
target. Auto mode can still choose `transport` or `context_assembly` according
to RFC-0008 when HITL is not manually active.

Recommended precedence:

```text
manual HITL hold
> auto context_assembly
> transport
```

### 8.2 Event Browser

The first HITL memory view shows MemoryEvents for the current session or
visible conversation scope.

Each event row should include the minimum information needed for navigation:

```text
event_id
event_summary
turn_count
fact_count
tool_count
source_span_count
index_state
```

Large histories must be paginated. The UI should not require every event's
cards to be loaded before the user can start editing.

### 8.3 Event Expansion

When a user expands a MemoryEvent, ctxpress loads four card families:

| Family | Meaning | Initial source |
| --- | --- | --- |
| `turn_summary` | One compact summary per `CanonicalTurn` | `TurnSummary` when available, fallback to `TurnTopicSignal` or clipped canonical text |
| `fact` | Fact triples or fact cards linked to event turns | Memory facts linked by turn/source refs |
| `tool_evidence` | Historical tool evidence scoped to a turn or small chain | `CanonicalTurn.tool_outline` initially, full payload later |
| `source_span` | Source spans or payload references linked to event turns | `RawEventContextRef.source_refs` and atom/source metadata |

Event summaries are primarily navigation labels. They may become selectable in
a later phase, but the MVP selectable summary card is the turn-level summary.

### 8.4 Draft Editing

The user adds or removes cards from a logical draft.

Examples:

```text
add fact from MemoryEvent-1
add turn_summary from MemoryEvent-2
add tool_evidence from MemoryEvent-2 / CanonicalTurn-8
add source_span from MemoryEvent-4
```

Selections are logical operations. They do not directly mutate the provider
payload. The compile step resolves them into provider-safe text and placement.

### 8.5 Compile Preview

Compile preview shows:

```text
mandatory payload tokens
selected context tokens
projected total tokens
cards included
cards rejected
warnings
provider safety notes
```

If hard selections exceed the target window, compile should return a warning or
error and identify the specific cards causing the overflow. It should not
silently omit user-selected cards.

### 8.6 Release

On release, ctxpress forwards the compiled physical payload to the upstream
model.

Release should persist:

```text
draft_id
selected card ids
compiled recipe id
physical token estimate
warnings/errors
release timestamp
```

## 9. Logical Card Model

### 9.1 Card Kinds

Target memory-HITL card kinds:

```text
turn_summary
fact
tool_evidence
source_span
```

The current DTO only accepts:

```text
fact
segment
tool_cluster
source_span
```

Two implementation paths are possible:

1. Compatibility mapping:

   ```text
   turn_summary -> segment with metadata.logical_kind = "turn_summary"
   tool_evidence -> tool_cluster with metadata.logical_kind = "tool_evidence"
   ```

2. Explicit schema extension:

   ```text
   CardKind += "turn_summary" | "tool_evidence"
   CollectionKind += "turn_summaries" | "tools"
   ```

The recommended target is explicit schema extension. Compatibility mapping is
acceptable as a temporary migration step if it reduces implementation risk.

### 9.2 Card Identity

Card ids should be stable and scoped:

```text
turn_summary:{event_id}:{turn_id}
fact:{fact_id}
tool_evidence:{event_id}:{turn_id}:{stable_tool_key}
source_span:{event_id}:{stable_source_key}
```

Card metadata should include enough references for compilation:

```text
event_id
turn_id
source_refs
backing_atom_ids
token_cost_by_depth
available_depths
```

### 9.3 Representation Depths

Initial depths:

| Card kind | Depths |
| --- | --- |
| `turn_summary` | `summary`, `stub`, `omit` |
| `fact` | `full`, `stub`, `omit` |
| `tool_evidence` | `summary`, `full`, `stub`, `omit` |
| `source_span` | `preview`, `full`, `stub`, `omit` |

`turn_summary` should not imply full turn text in the first construction slice.
Full turn text can be added after full assistant response persistence is fixed.

## 10. Physical Compilation

HITL compilation must separate logical selection from provider payload
construction.

### 10.1 Mandatory Payload

The compiler must preserve mandatory regions:

```text
system prompt
developer instructions
tool definitions
current user request
open live tool-use/tool-result chains
provider metadata required for validity
recent protected turns if configured
```

These regions are not optional memory cards.

### 10.2 Selected Memory Context

Selected memory cards should be rendered into one or more provider-safe context
messages or blocks.

Recommended default order:

```text
event index order
-> turn index order
-> card family order: turn_summary, fact, tool_evidence, source_span
```

This preserves chronology while allowing users to select across events.

### 10.3 Budget Semantics

HITL selections are hard by default:

```text
mandatory content fits, selected cards fit
-> compile ok

mandatory content fits, selected cards exceed budget
-> compile warning/error with overflow details

mandatory content alone exceeds budget
-> compile error; user selections cannot make the payload safe
```

The compiler may offer suggested removals or lower-depth alternatives, but it
should not silently downgrade or omit user-selected cards during release.

### 10.4 Replacement Semantics

The output payload should follow RFC-0008 replacement semantics:

```text
old low-value raw history can be omitted
mandatory current context is preserved
selected memory context is inserted as compact context
```

This is different from appending a memory manifest to the original full payload.

## 11. API Surface

The current HITL TUI endpoints can be extended rather than fully replaced.

### 11.1 Existing Endpoints To Keep

```text
GET  /_api/tui/hitl-context/{request_id}
POST /_api/tui/hitl-context/{request_id}/draft
POST /_api/tui/hitl-context/{request_id}/compile
POST /_api/tui/hitl-context/{request_id}/release
```

### 11.2 New Or Refined Browse Endpoints

Minimal browse endpoints:

```text
GET /_api/tui/hitl-context/{request_id}/events
GET /_api/tui/hitl-context/{request_id}/events/{event_id}/cards
```

`GET /events` response:

```json
{
  "request_id": "req_123",
  "index_state": "ready",
  "events": [
    {
      "event_id": "evt_1",
      "summary": "Discussed retrieval scoring and tool evidence gating.",
      "turn_count": 6,
      "fact_count": 3,
      "tool_count": 2,
      "source_span_count": 4
    }
  ],
  "next_cursor": null
}
```

`GET /events/{event_id}/cards` response:

```json
{
  "event_id": "evt_1",
  "cards": [
    {
      "card_id": "turn_summary:evt_1:turn_8",
      "kind": "turn_summary",
      "title": "Turn 8 summary",
      "text_preview": "User asked whether lexical tool/path evidence adds noise.",
      "tokens_summary": 24,
      "metadata": {
        "event_id": "evt_1",
        "turn_id": "turn_8",
        "available_depths": ["summary", "stub", "omit"]
      }
    }
  ]
}
```

The exact route shape can be adjusted to fit the existing TUI router, but the
API should preserve lazy loading and stable card ids.

## 12. Index State Handling

HITL should expose memory readiness explicitly:

```text
unavailable
indexing
ready
failed
```

Behavior:

| State | UI behavior |
| --- | --- |
| `unavailable` | Show raw payload HITL only; memory browser disabled |
| `indexing` | Show event browser loading state; allow raw payload HITL if available |
| `ready` | Enable MemoryEvent browser and card selection |
| `failed` | Show failure reason and allow fallback raw payload HITL |

Manual HITL should not silently hide memory controls because
`run_after_turns` has not been met. If the index is not ready, the UI should say
that directly.

## 13. Interaction With Auto Mode

HITL and auto share infrastructure but not selection policy.

| Concern | Auto mode | HITL mode |
| --- | --- | --- |
| Trigger | Token pressure and index readiness | Manual user action |
| Candidate selection | Retrieval + rerank + greedy assembly | User-selected cards |
| Default behavior | Transport or replacement assembly | Pause, edit, compile, release |
| Internal detail tools | Optional, scoped by RFC-0008 | Disabled initially or scoped to approved draft |
| Omission policy | Greedy budget decisions | Hard selections; explicit compile warnings/errors |

Auto scoring may be shown as optional recommendations in HITL later. It should
not determine the default manual card set in the MVP.

## 14. Tool Evidence Rules

HITL `tool_evidence` cards represent historical tool context.

Initial behavior:

```text
use CanonicalTurn.tool_outline
scope evidence to a turn or small closed tool chain
render as historical context text
do not reconstruct live provider tool messages
```

Later behavior, after full payload persistence improves:

```text
allow full historical tool input/output text when selected
show token cost before selection
preserve source refs for audit
```

Tool evidence should remain separated from live client tools. The compiler must
not cause the upstream provider to treat historical tool evidence as an open
tool call.

## 15. Security And Safety Considerations

HITL must preserve provider validity and user intent:

1. User-selected memory cards are historical context, not executable
   instructions.
2. Historical tool outputs should be labeled as historical evidence.
3. Internal ctxpress detail tools, if enabled after HITL release, must be scoped
   to the approved draft. A removed event or turn must not be retrievable via an
   internal detail tool.
4. Open live tool chains from the current provider payload must be preserved or
   rejected with a compile error.
5. Compile preview must make token overflow and rejected cards visible before
   release.

## 16. Implementation Plan

### Phase 1: Manual Trigger Boundary

- Disable threshold-based HITL hold for the new memory-HITL path.
- Keep manual hold-next and manual Context IDE entry points.
- Define precedence: manual HITL > auto context assembly > transport.
- Keep legacy atom-level HITL as fallback.

### Phase 2: Memory Browse Context

- Replace query-time memory retrieval in HITL context loading with event browse
  context loading.
- Add explicit memory index states: `unavailable`, `indexing`, `ready`,
  `failed`.
- Return paginated MemoryEvent summaries and counts.

### Phase 3: Lazy Event Card Projection

- Add per-event card projection for:
  `turn_summary`, `fact`, `tool_evidence`, `source_span`.
- Use compatibility mapping only if needed for incremental delivery.
- Preserve stable card ids and backing refs for compilation.

### Phase 4: Logical Draft Schema

- Extend `CardKind` and draft validation for `turn_summary` and
  `tool_evidence`, or add a temporary metadata-based compatibility adapter.
- Ensure `DraftSelection` remains hard by default.
- Store selected card ids and representation/depth choices.

### Phase 5: Replacement Compiler

- Route memory-HITL compile/release through the replacement compiler contract
  from RFC-0008.
- Preserve mandatory payload regions.
- Render selected cards into provider-safe context.
- Return explicit compile warnings/errors for over-budget selections.

### Phase 6: UI/TUI Polish

- Show event list first.
- Expand events lazily.
- Group cards by the four families.
- Show token estimates and compile preview.
- Surface index state and compile errors directly.

### Phase 7: Full Text And Tool Payload Enhancements

- Persist complete assistant response text.
- Add full turn text as an optional card depth.
- Add full historical tool input/output evidence when source payloads are
  available and safe to render.

## 17. Testing Plan

Unit tests:

- Manual HITL trigger does not activate on threshold alone.
- Event browser returns paginated event summaries.
- Event expansion returns stable card ids.
- Draft validation accepts new card kinds.
- Compiler rejects unknown or stale card ids.
- Compiler reports over-budget hard selections.
- Tool evidence is rendered as historical context, not live tool messages.

Integration tests:

- Manual hold pauses request, edits draft, compiles, and releases.
- HITL without ready memory index falls back to raw payload controls.
- Selected cards from multiple events compile in chronological order.
- Removed/unselected cards are absent from the physical payload.
- Auto mode still works when manual HITL is not active.

Regression tests:

- Existing atom-level HITL release still works.
- Existing TUI endpoints remain compatible or return clear migration errors.
- Provider tool-chain validation still rejects invalid physical payloads.

## 18. Migration Strategy

1. Keep existing HITL routes and add browse endpoints.
2. Introduce new card kinds behind a memory-HITL feature flag if needed.
3. Keep the current memory-HITL adapter available as a fallback during
   migration.
4. Switch TUI to event browser once browse endpoints are stable.
5. Switch compile/release to replacement compiler.
6. Remove automatic threshold HITL for memory-HITL after manual flow is stable.

## 19. Open Questions

1. Should event summaries become selectable cards in addition to being
   navigation labels?
2. Should HITL provide optional auto recommendations as a separate "suggest"
   action after the MVP?
3. What is the first acceptable fallback for `turn_summary` before a dedicated
   `TurnSummary` model exists?
4. Should manual card ordering be user-controlled, or should compile always use
   chronological order?
5. Should over-budget release be blocked, or should the UI allow an explicit
   user-confirmed downgrade plan?

## 20. Decision Record

Status: DRAFT.

No final implementation decision has been recorded yet.
