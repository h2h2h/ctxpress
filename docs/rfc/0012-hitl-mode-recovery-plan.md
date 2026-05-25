---
rfc_id: RFC-0012
title: HITL Mode Recovery Plan
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-24
last_updated: 2026-05-24
decision_date:
---

# RFC 0012: HITL Mode Recovery Plan

## 1. Overview

This RFC defines a recovery plan for the TUI HITL mode after the recent auto
memory retrieval and context assembly changes. The near-term objective is not
to redesign all HITL behavior, but to restore normal, predictable manual use.

The current HITL screen can enter a state where:

```text
HITL review exists
-> hitl_context DTO exists
-> no usable MemoryEvent is visible
-> j/k moves an empty card list
-> user sees an empty/dead interface
```

The repair should make HITL usable in every lifecycle state:

```text
no memory yet
indexing memory
ready MemoryEvents but no cards loaded
loaded memory cards
draft ready to compile/release
```

## 2. Background And Context

Recent work split memory/context behavior into several paths:

```text
Auto mode:
  memory retrieval
  compression path
  add-memory path
  materialization
  read-only TUI assembly view

Manual HITL mode:
  pending review
  optional MemoryEvent browser
  context card selection
  compile/release
```

The auto path has changed substantially, especially around retrieval thresholds,
coverage/novelty guards, compression, and replacement materialization. Manual
HITL did not fully catch up with those lifecycle and data-model changes.

Important current code locations:

| Area | File |
| --- | --- |
| TUI key dispatch and selection state | `ctxpress/tui/state.py` |
| HITL screen rendering | `ctxpress/tui/render.py` |
| TUI API client snapshot fetch | `ctxpress/tui/client.py` |
| HITL context routes | `ctxpress/web/routes.py` |
| HITL logical DTOs | `ctxpress/hitl/model.py` |
| HITL current-context cards | `ctxpress/hitl/cards.py` |
| HITL memory adapter | `ctxpress/assembly/hitl_adapter.py` |
| Replacement materializer | `ctxpress/assembly/replacement.py` |
| Visible history sync | `ctxpress/memory/history.py` |
| Canonical turn extraction | `ctxpress/memory/canonical_turns.py` |

Related documents:

| Document | Relationship |
| --- | --- |
| `docs/rfc/0009-manual-hitl-context-builder.md` | Original manual HITL context-builder design |
| `docs/rfc/0010-managed-memoryevent-compression-path.md` | Auto compression and add-memory separation |
| `docs/rfc/0011-add-memory-context-coverage-novelty-guard.md` | Add-memory duplicate suppression |
| `docs/hitl-context-ide-implementation-guide.md` | Existing implementation guide for Context IDE |
| `docs/auto_assembly_ui_example.md` | Current auto assembly UI direction |

## 3. Current Behavior

### 3.1 HITL Context API Always Returns A Context IDE DTO

`/_api/tui/hitl-context/{request_id}` calls `_ensure_hitl_memory_context(...)`,
but it returns `_hitl_context_ide_dto(...)` even when memory preparation failed
or is still indexing.

Current shape:

```text
pending review
-> ensure HITL memory context
   -> may return false
-> build HITL context DTO anyway
-> TUI sees hitl_context
-> TUI enters Context IDE mode
```

This means the presence of `hitl_context` does not imply that manual memory
browsing is actually usable.

### 3.2 `has_context_ide()` Is Too Broad

Current TUI mode detection is:

```python
def has_context_ide(self) -> bool:
    return bool(as_dict(self.snapshot_data.get("hitl_context")))
```

Any non-empty HITL context DTO switches the TUI into Context IDE mode. This
includes states with:

- zero MemoryEvents
- zero loaded memory cards
- indexing memory
- only empty card collections
- current-payload fallback cards whose provenance is not obvious to the user

### 3.3 `j/k` Targets Cards, Not MemoryEvents

In Context IDE mode:

```text
j/k  -> move selected card in current collection
J/K  -> move selected MemoryEvent
l    -> lazy-load selected MemoryEvent cards
z/n  -> move card collection
```

When the selected collection is empty, `j/k` clamps the selected card index to
0 and there is no visible movement. If MemoryEvents are also empty, `J/K` has
no target either.

The result is a TUI that appears unresponsive.

### 3.4 Default Collection Can Be Empty

The default selected collection index is `0`, which is usually `facts`.
MemoryEvent facts are often unavailable until an event is closed or cards are
loaded. Therefore the first selected collection can be empty even when other
collections have usable cards.

### 3.5 MemoryEvent Browser Has No Real Focus Model

The MemoryEvent browser is rendered inside the Available Context panel, but it
does not own focus. It is visually prominent, while key focus remains on card
collections. This creates a mismatch:

```text
what the user sees: MemoryEvents
what j/k controls: cards
```

### 3.6 Empty And Indexing States Are Underexplained

When no events are available, the UI mostly shows a short reason string such as
`memory_events_missing` or `memory_events_missing_or_not_ready`. These are
implementation states, not user-facing explanations.

The UI does not clearly distinguish:

- fresh session, no completed turns yet
- visible history exists but has not been indexed
- MemoryEvents exist but are not ready
- ready MemoryEvents exist but no cards are loaded
- wrong session or no memory data for this session

### 3.7 Event Rendering Is Not Scroll-Safe

The MemoryEvent browser currently renders only the first few events. If the
selection moves beyond the rendered rows, the selected event can become
invisible.

## 4. Problem Statement

Manual HITL is currently coupled to several implementation assumptions that no
longer hold after the auto retrieval/assembly changes:

1. `hitl_context` existence is treated as proof that the new Context IDE is
   usable.
2. MemoryEvent browsing is treated as a helper inside card selection, not as a
   first-class focus area.
3. Empty or indexing memory states do not fall back to a clearly usable manual
   editor.
4. The keymap does not match the visual hierarchy.
5. Compile/release behavior is available even when the draft is empty or the
   user does not understand what will be forwarded.

Impact:

- HITL can look blank even when a pending review exists.
- `j/k` can appear broken.
- Users cannot tell whether memory is absent, still building, or hidden by UI
  state.
- Manual assembly becomes difficult to trust.

## 5. Goals

1. HITL must always show a usable primary surface for a pending review.
2. `j/k` must always move the visually primary list in the current focus.
3. MemoryEvent absence must be explained in user-facing terms.
4. Ready MemoryEvents must be selectable and lazy-loadable without hidden key
   knowledge.
5. The UI must avoid defaulting to an empty collection when non-empty cards
   exist elsewhere.
6. The old block-depth editor must remain available as a fallback while the new
   memory-aware HITL flow stabilizes.
7. Compile/release must make it clear whether the forwarded payload is original,
   current-context edited, or memory-context edited.
8. The implementation should not depend on query-time auto retrieval for manual
   HITL browsing.
9. The first repair should be local to TUI/API/HITL adapter code, without
   changing MemoryEvent segmentation or auto assembly policy.

## 6. Non-Goals

This RFC does not redesign auto memory retrieval.

This RFC does not change MemoryEvent segmentation.

This RFC does not change the context coverage/novelty guard from RFC-0011.

This RFC does not require a full visual redesign of the auto assembly read-only
screen.

This RFC does not require replacing all legacy HITL block editor behavior.

This RFC does not require LLM-based HITL planning.

## 7. Terms

| Term | Meaning |
| --- | --- |
| HITL review | A pending request held for manual inspection/release |
| Legacy HITL editor | Existing block-depth editor based on proposed recipe and context blocks |
| Context IDE | Newer manual card-selection interface with Available Context, Draft, and Compile Preview |
| MemoryEvent browser | Manual inventory of ready MemoryEvents for a session |
| Current-context cards | Cards built from the currently visible provider payload, segments, facts, tools, and source spans |
| Memory cards | Cards projected from selected MemoryEvents |
| Focus | The TUI pane/list that receives movement and action keys |
| Empty state | UI state with no selectable items in the active surface |

## 8. Evaluation Criteria

| Criterion | Priority | Measurement |
| --- | --- | --- |
| Basic usability | High | Pending HITL screen never appears dead or unresponsive |
| Navigation clarity | High | `j/k` visibly moves the active list |
| State explanation | High | Empty/indexing states use user-facing copy and counts |
| Safety | High | Release path is explicit about original/current/memory payload |
| Backward compatibility | High | Existing legacy HITL actions continue to work |
| Memory workflow | High | User can select event -> load cards -> add to draft -> compile |
| Implementation locality | Medium | Initial fix remains in TUI/API/HITL adapter |
| Testability | High | Each lifecycle state has deterministic tests |
| Design polish | Medium | Layout remains readable on TUI widths currently supported |

## 9. Options Analysis

### Option 1: Minimal Keybinding Patch

**Description**: Keep the current Context IDE surface, but change `j/k` to move
MemoryEvents when cards are empty, or default to the first non-empty collection.

**Advantages**:

- Lowest effort.
- Directly addresses the immediate `j/k` dead-state symptom.
- Low risk to backend API.

**Disadvantages**:

- Does not introduce a clear focus model.
- Empty/indexing memory states remain difficult to understand.
- Context IDE may still appear when there is no usable memory workflow.
- Compile/release ambiguity remains.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Basic usability | Medium | Some dead states fixed |
| Navigation clarity | Medium | Movement improves, but focus remains implicit |
| State explanation | Low | Reason strings remain mostly unchanged |
| Safety | Low | Release semantics unchanged |
| Backward compatibility | High | Small change |
| Memory workflow | Medium | Event/card navigation improves |
| Implementation locality | High | Mostly TUI-only |
| Testability | Medium | Narrow tests |
| Design polish | Low | Visual hierarchy still mismatched |

**Effort Estimate**: Low.

**Risk Assessment**: This can be a short-term patch, but it may preserve the
root cause: Context IDE mode activation is still too broad.

### Option 2: Explicit HITL Focus And Empty-State Recovery

**Description**: Keep the current API shape mostly intact, but add explicit TUI
focus states and robust empty-state handling. Context IDE remains available, but
the active pane and key behavior become explicit.

Proposed focus states:

```text
events
cards
draft
preview
legacy
```

Default focus selection:

```text
if ready memory events exist:
    focus = events
elif non-empty current-context card collection exists:
    focus = cards
elif legacy HITL blocks exist:
    focus = legacy
else:
    focus = empty
```

**Advantages**:

- Restores predictable navigation.
- Explains memory absence without requiring backend redesign.
- Keeps legacy editor available.
- Supports incremental implementation.

**Disadvantages**:

- Requires more TUI state and tests.
- Some API reason fields may still be too coarse unless improved.
- Manual release semantics still need a second pass.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Basic usability | High | Every pending review has a usable focus |
| Navigation clarity | High | `j/k` maps to active visible list |
| State explanation | Medium/High | TUI can translate existing states |
| Safety | Medium | Can add release labels without rewriting materializer |
| Backward compatibility | High | Legacy editor remains available |
| Memory workflow | High | Event-first flow becomes natural |
| Implementation locality | High | TUI plus small route/DTO additions |
| Testability | High | Focus/empty states are deterministic |
| Design polish | Medium | Can improve without full redesign |

**Effort Estimate**: Medium.

**Risk Assessment**: Main risk is adding another state dimension. Mitigation:
make focus state small, explicit, and covered by tests.

### Option 3: Rebuild Manual HITL Around MemoryEvent-Only Assembly

**Description**: Remove or hide legacy block-depth editing and make HITL a
pure MemoryEvent/card assembly UI.

**Advantages**:

- Clear long-term mental model if MemoryEvent inventory is always available.
- Aligns manual mode with the memory/context assembly architecture.
- Reduces duplicate editing concepts eventually.

**Disadvantages**:

- Not safe while MemoryEvent indexing can be empty or delayed.
- Fresh sessions have no useful MemoryEvent inventory.
- Larger implementation and migration effort.
- Current user problem needs a faster recovery.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Basic usability | Low/Medium | Poor for fresh or unindexed sessions |
| Navigation clarity | High | Single mental model after rebuild |
| State explanation | Medium | Still needs empty states |
| Safety | Medium | Release semantics can be cleanly rebuilt |
| Backward compatibility | Low | Removes known working path |
| Memory workflow | High | Strong when memory exists |
| Implementation locality | Low | Larger refactor |
| Testability | Medium | Many behavior changes |
| Design polish | High | If fully redesigned |

**Effort Estimate**: High.

**Risk Assessment**: This is not suitable as the immediate recovery path.

## 10. Recommendation

Implement Option 2 first: explicit HITL focus and empty-state recovery.

This gives a practical path to restore normal use while preserving the old
block-depth editor as a fallback. It also creates a stable foundation for later
HITL improvements without forcing manual HITL to depend on auto retrieval.

Recommended high-level behavior:

```text
Pending HITL review
  if memory browser has ready events:
      show Context IDE with focus on MemoryEvents
  elif current-context cards are usable:
      show Context IDE with focus on first non-empty card collection
      explain that MemoryEvents are not ready/available
  elif legacy blocks are usable:
      show legacy HITL editor
      explain that memory browsing is not ready
  else:
      show explicit empty/indexing state with refresh/status guidance
```

## 11. Technical Design

### 11.1 Add A Small HITL UI State Model

Add TUI state fields:

```python
hitl_focus: Literal["events", "cards", "draft", "preview", "legacy", "empty"]
hitl_context_mode: Literal[
    "memory_browse",
    "current_context",
    "legacy",
    "indexing",
    "empty",
]
```

The exact storage can be local TUI state rather than persisted backend state.

Selection rules:

```text
on refresh:
  clamp memory event index
  clamp collection index
  clamp card index
  if current collection empty and another collection has cards:
      switch to first non-empty collection
  if focus target has no rows:
      move focus to first usable surface
```

### 11.2 Make `has_context_ide()` Semantically Meaningful

Replace the current broad predicate with narrower helpers:

```python
has_hitl_context_payload()
has_memory_browser()
has_ready_memory_events()
has_context_cards()
has_usable_context_ide()
should_render_legacy_hitl()
```

The current `has_context_ide()` may remain for compatibility, but should no
longer mean "all HITL keys should be captured by Context IDE".

### 11.3 Define Primary Focus Key Behavior

Recommended key behavior:

| Focus | `j/k` | `l` | `e/Enter` | Other |
| --- | --- | --- | --- | --- |
| `events` | move MemoryEvent | load cards | load/open selected event | switch to cards after load |
| `cards` | move card | if event selected, load event | card detail | `z/n` collection |
| `draft` | move draft item | n/a | item detail/remove | remove/reorder later |
| `preview` | move preview row | n/a | detail | compile/release |
| `legacy` | move legacy block | n/a | expand block | existing legacy keys |
| `empty` | no movement, status hint | n/a | n/a | keep global navigation |

Compatibility shortcuts can remain:

```text
J/K  quick move MemoryEvent
z/n  card collection
s/f  add selected card as summary/full
o/r  remove selected card
P    compile
Enter release
```

But the footer must only advertise actions that are valid for the current
focus/state.

### 11.4 Render MemoryEvent Browser As A First-Class Pane

When MemoryEvents exist, render the browser as the primary top-left surface,
not as passive decoration.

Required rendering behavior:

- Show selected event visibly.
- Page/scroll event rows so the selected row is always rendered.
- Show per-event state: ready, indexing, lazy, loaded.
- Show counts: turns, facts, tools, source spans.
- Show action hint: `l load cards`.
- After loading, show how many cards were added to each collection.

### 11.5 Improve Empty State Copy

Translate backend reasons into user-facing messages.

Suggested mapping:

| Backend reason/state | User-facing meaning |
| --- | --- |
| `no_visible_history_turns` | No completed prior turns are visible yet. Current held request is still open. |
| `run_after_turns_not_met` | Memory starts after enough completed turns. |
| `memory_events_missing` | No ready MemoryEvents exist for this session yet. |
| `memory_events_missing_or_not_ready` | MemoryEvents are still being built for visible history. |
| `canonical_turns_missing` | Visible history was detected but has not been written to memory yet. |
| `memory_index_wait_timeout` | Memory indexing did not finish before the HITL UI timeout. |
| `store_missing_*` | Memory browsing is unavailable because the store lacks required methods. |
| `memory_disabled` | Memory is disabled in config. |
| `raw_body_missing` | The original provider payload is unavailable. |

The UI should also show a compact status line:

```text
MemoryEvents indexing: 0 ready, 2 visible turns pending
```

or:

```text
No MemoryEvents yet. You can still edit the current context below.
```

### 11.6 Keep Legacy HITL Available

The legacy block editor should remain accessible when:

- memory is unavailable
- memory is indexing
- Context IDE has no usable cards
- user explicitly switches to legacy/original mode

Possible key:

```text
x legacy/current blocks
u auto/original proposal
```

The exact key can be adjusted to avoid conflicts, but the UI must advertise it.

### 11.7 Distinguish Current-Context Cards From Memory Cards

Current `_hitl_context_cards(...)` can build cards from the current provider
payload when no memory browse context exists. These cards are useful, but they
are not MemoryEvent cards.

The UI should label the source:

```text
Available Context: current request
Available Context: MemoryEvent browser
Available Context: mixed
```

Card rows should show a compact provenance label:

```text
current
event:<short-id>
history
```

This prevents users from interpreting current-payload cards as retrieved
memory.

### 11.8 Release Semantics

The compile/release panel must explain what will be forwarded.

Minimum labels:

```text
release original payload
release legacy block draft
release current-context card draft
release memory-context draft
```

Empty draft behavior must be explicit:

- If user is in memory/card Context IDE and the draft is empty, `Enter` should
  not silently release an unclear replacement payload.
- It should either ask for confirmation or route to "release original".
- The compile preview should show selected memory tokens = 0 and payload mode.

### 11.9 API Contract Additions

Avoid breaking current DTO consumers. Add optional fields to `hitl_context`:

```json
{
  "ui_state": {
    "mode": "memory_browse | current_context | indexing | unavailable",
    "recommended_focus": "events | cards | legacy | empty",
    "memory_ready": false,
    "has_context_cards": true,
    "has_legacy_blocks": true,
    "message": "No ready MemoryEvents yet. Current context cards are available."
  }
}
```

The TUI can compute these locally first. Backend support is useful because the
route already knows the memory readiness reason and visible turn IDs.

### 11.10 Logging

Keep debug-level state transitions out of the main UI, but log enough to
diagnose HITL mode:

```text
hitl_context mode
recommended_focus
memory_index_state
memory_event_count
available_card_count
selected_collection
selected_card_count
legacy_block_count
```

Logs should make it clear whether no MemoryEvents is a lifecycle state,
configuration issue, or indexing failure.

## 12. Implementation Plan

### Phase 1: TUI Recovery Patch

Scope:

- Add explicit HITL focus state in `ctxpress/tui/state.py`.
- Narrow Context IDE key capture.
- Make `j/k` move the active visible list.
- Auto-select the first non-empty card collection.
- Page MemoryEvent rows so selected event stays visible.
- Improve empty-state copy in `ctxpress/tui/render.py`.

Expected result:

```text
No more dead j/k state.
No MemoryEvents available is understandable.
Ready MemoryEvents are easy to select and load.
```

### Phase 2: API State Contract

Scope:

- Add optional `ui_state` to HITL context DTO.
- Include memory readiness counts and translated reason categories.
- Preserve existing DTO fields for compatibility.

Expected result:

```text
TUI no longer infers too much from hitl_context existence.
Backend and frontend agree on current HITL lifecycle state.
```

### Phase 3: Release Safety

Scope:

- Label release payload mode in compile preview.
- Guard empty draft release in Context IDE mode.
- Ensure "release original" and legacy release remain available.

Expected result:

```text
User understands what Enter will forward.
Empty memory draft cannot accidentally produce surprising replacement behavior.
```

### Phase 4: HITL Browse Polish

Scope:

- Show MemoryEvent details in a focused overlay.
- Show loaded card counts by family.
- Show provenance for current-context vs MemoryEvent cards.
- Add a lightweight refresh/status action if indexing is still running.

Expected result:

```text
Manual memory assembly feels like a coherent workflow, not a debug surface.
```

## 13. Acceptance Scenarios

### Scenario 1: Fresh Session, First Held Request

Given:

```text
pending HITL review
no completed prior turns
no MemoryEvents
```

Expected:

- HITL screen does not look empty or broken.
- UI explains that the current held request is still open and no completed
  MemoryEvent exists yet.
- `j/k` either moves legacy blocks/current-context cards or shows a useful
  status hint.
- Release original or legacy draft remains available.

### Scenario 2: Memory Indexing In Progress

Given:

```text
visible history turns exist
memory_index_state = indexing
no ready MemoryEvents
```

Expected:

- UI shows indexing state with visible turn count.
- Legacy editor or current-context cards remain usable.
- No misleading "0 events" dead-end.

### Scenario 3: Ready MemoryEvents, No Cards Loaded

Given:

```text
memory_events = [event A, event B]
available_cards = []
```

Expected:

- Default focus is MemoryEvents.
- `j/k` moves between event A and event B.
- `l` loads selected event cards.
- Footer advertises event actions first.

### Scenario 4: First Collection Empty, Later Collection Has Cards

Given:

```text
facts count = 0
summaries count > 0
sources count > 0
```

Expected:

- TUI selects the first non-empty collection by default.
- `j/k` moves visible cards.
- Empty facts collection does not make HITL appear frozen.

### Scenario 5: More Than Three MemoryEvents

Given:

```text
memory_events count > visible event rows
selected_memory_event_index moves beyond first page
```

Expected:

- Selected MemoryEvent is always visible.
- Position hint shows page/range.

### Scenario 6: Empty Draft Release

Given:

```text
Context IDE mode
draft selections = []
```

Expected:

- Compile preview says selected memory context is 0.
- Release action clearly says original/current payload, or requires
  confirmation.
- It does not silently imply that memory was inserted.

### Scenario 7: Auto Assembly Read-Only View

Given:

```text
no pending HITL review
auto assembly view exists
```

Expected:

- Existing auto assembly read-only UI remains unchanged.
- HITL recovery changes do not regress `3 hitl` auto view.

## 14. Test Plan

Add or update tests in `tests/test_tui.py`:

- `test_hitl_empty_memory_state_keeps_usable_focus`
- `test_hitl_context_defaults_to_first_non_empty_collection`
- `test_hitl_memory_events_are_primary_focus_before_cards_loaded`
- `test_hitl_jk_moves_active_focus`
- `test_hitl_memory_event_browser_pages_selected_event`
- `test_hitl_context_footer_matches_focus`
- `test_hitl_empty_draft_release_is_explicit`

Add or update route tests in `tests/test_hitl_context_ide_routes.py`:

- `test_hitl_context_dto_reports_indexing_ui_state`
- `test_hitl_context_dto_reports_memory_browse_ready_ui_state`
- `test_hitl_context_dto_preserves_legacy_shape`

Regression tests:

- Existing auto assembly read-only TUI tests.
- Existing HITL context lazy-load tests.
- Existing legacy HITL block editor tests.

## 15. Rollback Strategy

The changes should be staged so rollback is simple:

1. Keep backend DTO additions optional.
2. Keep legacy HITL editor code path intact.
3. Avoid changing MemoryEvent builder or retrieval behavior.
4. If Context IDE focus changes regress, allow a config or local predicate to
   force legacy HITL rendering.

Minimal rollback:

```text
disable new focus routing
-> render legacy HITL when memory browser is not ready
-> keep existing auto assembly path untouched
```

## 16. Open Questions

1. Should manual HITL default to MemoryEvent browser or legacy block editor
   when both are available?
2. Should `Enter` load a selected MemoryEvent when focus is `events`, or only
   release when focus is `preview`?
3. Should Context IDE show current-context cards by default when MemoryEvents
   are unavailable, or should that require an explicit mode switch?
4. Should empty draft release mean "release original" or require confirmation?
5. Should TUI expose a manual "refresh memory index" action, or rely on normal
   polling?

## 17. Decision Record

No final decision yet.

Working recommendation:

```text
Implement Option 2:
explicit HITL focus + empty-state recovery,
with legacy editor fallback and optional backend ui_state metadata.
```

