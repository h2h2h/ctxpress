---
rfc_id: RFC-0010
title: Managed MemoryEvent Compression Path
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-24
last_updated: 2026-05-24
decision_date:
---

# RFC 0010: Managed MemoryEvent Compression Path

## 1. Overview

This RFC defines a new `Compression path` for ctxpress auto mode. The path is
responsible for managing the forwarded context window by replacing older full
conversation turns with stable summaries of closed `MemoryEvent`s.

The proposed model separates two responsibilities that are currently coupled:

```text
A. Compression path
   Controls the size and density of the current session context.

B. Add-memory path
   Retrieves high-relevance historical memory cards for the current request.
```

Compression must not depend on memory retrieval success. If retrieval returns no
high-confidence cards, ctxpress should still be able to compress old visible
history when the managed context window requires it.

Expected outcome:

```text
raw client payload
-> memory/index catch-up
-> compression decision
-> optional add-memory retrieval
-> combined materialization
-> provider-valid forwarded payload
```

## 2. Background And Context

Current auto assembly is a single retrieval-driven pipeline:

```text
context_assembly trigger
-> memory retrieval
-> card projection
-> greedy assembly
-> replacement materializer
-> fallback raw payload if any critical step fails
```

This behavior has several implementation consequences:

1. If retrieval returns no candidate cards, the path can fallback even when the
   raw payload should be compressed.
2. Retrieval candidates do not have a minimum relevance threshold, so low-score
   cards can still be selected if they fit the budget.
3. The replacement materializer currently treats `materialized_tokens >=
   original_tokens` as a hard fallback, even when the materialized payload is
   still inside the intended managed window.
4. The trigger currently includes a test-oriented turn threshold, while the
   desired production behavior should primarily use a ctxpress-managed token
   window that may be much smaller than the provider model's maximum window.

Related documents:

| Document | Relationship |
| --- | --- |
| `docs/rfc/0007-layered-memory-retrieval.md` | Defines retrieval and turn-level reranking for add-memory candidates |
| `docs/rfc/0008-context-assembly-trigger-and-detail-tools.md` | Defines replacement assembly and internal detail tools |
| `docs/rfc/0009-manual-hitl-context-builder.md` | Defines manual context building and replacement release |
| `docs/virtual-context-cache-protection.md` | Summarizes cache-aware flush concepts from virtual-context |

Important current code locations:

| Area | Current file |
| --- | --- |
| Auto policy | `ctxpress/proxy/auto_policy.py` |
| Auto memory orchestration | `ctxpress/proxy/server.py` |
| Replacement materializer | `ctxpress/assembly/replacement.py` |
| Greedy add-memory planner | `ctxpress/assembly/greedy.py` |
| Memory retrieval | `ctxpress/retrieval/service.py` |
| Memory models | `ctxpress/memory/models.py` |
| Materialized payload model | `ctxpress/recipe/materializer.py` |

## 3. Problem Statement

ctxpress needs to manage high-density context windows independently from
provider maximum context windows. For example, a 1M-token model may technically
accept a 600K-token request, but a ctxpress-managed 100K or 200K window with
compressed high-density history can be cheaper and more useful than a long raw
payload with cache hits.

The current retrieval-driven path does not cleanly support this objective:

```text
retrieval empty
-> no assembly cards
-> fallback raw payload
```

That is wrong for window management. Compression should answer a different
question:

```text
Does the current raw payload exceed, or approach, the ctxpress-managed window?
```

Add-memory answers:

```text
Does the current query have high-confidence relevant historical memory?
```

Treating these as one pipeline causes fallback states that are difficult to
explain in the TUI and makes materialization behavior too sensitive to retrieval
noise.

## 4. Goals

1. Introduce a compression path that can run without add-memory retrieval.
2. Use a ctxpress-managed context window as the primary compression trigger.
3. Preserve recent full turns, current user input, provider prompts, and open
   tool chains.
4. Replace only closed `MemoryEvent`s with stable summaries.
5. Support partial event overlap with the recent full window.
6. Add cache-aware flush behavior for new compression work.
7. Reapply already-flushed compression in a stable shape on later requests.
8. Allow materialization inside the managed window even when the final payload
   does not save tokens versus the raw payload.
9. Keep add-memory selection gated by a retrieval score threshold.
10. Produce traces that the TUI can explain without exposing debug scores by
    default.

## 5. Non-Goals

This RFC does not redesign MemoryEvent segmentation. It consumes closed
MemoryEvents produced by the existing segmentation pipeline.

This RFC does not define the final retrieval scoring algorithm. It requires a
minimum relevance threshold for add-memory candidates, but RFC-0007 remains the
main retrieval design document.

This RFC does not require provider-native prompt cache APIs beyond existing
payload behavior. Cache protection is modeled as stable payload shape and
time-based flush gating.

This RFC does not require the first implementation to physically replace each
old turn at its original message position. A provider-safe summary block plus
omission of old raw messages is sufficient for the first implementation.

This RFC does not remove manual HITL behavior.

## 6. Terms

| Term | Meaning |
| --- | --- |
| Managed window | The maximum token budget ctxpress wants to forward, usually smaller than the provider model maximum |
| Compression | Replacing old full visible turns with closed MemoryEvent summaries |
| Add-memory | Adding query-relevant historical memory cards to the request |
| Recent full window | The last N completed turns that must remain full |
| Flushed compression | Compression that has already been applied to a previous forwarded payload and should be reapplied stably |
| Pending compression | Closed events that are ready to compress but have not yet been flushed |
| Cache cold | Enough time has passed that preserving the prior provider cache is less valuable |
| Cache warm defer | New compression is ready, but ctxpress delays applying it to avoid changing a cache-warm prefix |

## 7. Evaluation Criteria

| Criterion | Priority | Measurement |
| --- | --- | --- |
| Window control | High | Forwarded payload should fit inside the managed window after hard compression |
| Safety | High | Provider prompts, current user input, recent turns, and open tool chains are preserved |
| Independence from retrieval | High | Compression can succeed when add-memory retrieval is empty |
| Cache stability | Medium | New compression is deferred when cache is warm and hard pressure is absent |
| Traceability | High | Logs and TUI can distinguish compressed, deferred, skipped, and added memory |
| Simplicity | Medium | Initial implementation avoids complex learned policies |
| Backward compatibility | Medium | Existing replacement path can be reused and migrated in phases |

## 8. Options Analysis

### Option 1: Keep Current Retrieval-Driven Replacement

**Description**: Continue using the current pipeline where context assembly
depends on memory retrieval, projected cards, greedy assembly, and replacement
materialization.

**Advantages**:

- Lowest implementation effort.
- Existing tests and traces remain mostly applicable.
- One path is easier to reason about in code.

**Disadvantages**:

- Compression cannot run when retrieval is empty.
- Low-relevance retrieval candidates can still affect assembly.
- Materialization can fallback solely because there is no token saving versus
  the raw payload.
- The TUI cannot clearly explain compression separately from retrieval.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Window control | Low | Depends on retrieval success |
| Safety | Medium | Existing mandatory preservation helps |
| Independence from retrieval | Low | Compression is coupled to retrieval |
| Cache stability | Low | No explicit flush gate |
| Traceability | Medium | Trace exists, but semantics are mixed |
| Simplicity | High | Current implementation |
| Backward compatibility | High | No change |

**Effort Estimate**: None.

**Risk Assessment**: Main risk is continuing to treat window management as a
side effect of memory retrieval.

### Option 2: Always Compress Closed Events Immediately

**Description**: Whenever a MemoryEvent closes, immediately replace its old
turns with the event summary in every subsequent forwarded payload.

**Advantages**:

- Simple mental model.
- Maximizes early token savings.
- Does not need cache age logic.

**Disadvantages**:

- Can break provider cache on every newly closed event.
- Can compress too early when the payload is far below the managed window.
- Requires strong confidence in summary quality and detail tools from the
  beginning.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Window control | High | Aggressively reduces history |
| Safety | Medium | Depends on recent-window and tool-chain preservation |
| Independence from retrieval | High | Does not use retrieval |
| Cache stability | Low | New closures mutate prompt quickly |
| Traceability | Medium | Easy to state, but may surprise users |
| Simplicity | High | Fewer states |
| Backward compatibility | Medium | Changes auto behavior substantially |

**Effort Estimate**: Medium.

**Risk Assessment**: Main risk is unnecessary cache churn and premature
compression of context that did not need compression.

### Option 3: Managed Compression Path With Cache-Aware Flush

**Description**: Introduce a separate compression planner. It builds a
compression plan from closed MemoryEvents, recent full turn protection, managed
window pressure, and cache state. Add-memory retrieval remains separate and is
threshold-gated.

**Advantages**:

- Compression can run without retrieval.
- New compression is applied only when the managed window or cache state
  justifies it.
- Already-flushed compression can be reapplied stably.
- TUI can show compression and add-memory as separate parts of the context
  window.

**Disadvantages**:

- Requires a new compression plan model and session compression state.
- Requires changes to materialization metadata and tests.
- More complex than immediate compression.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Window control | High | Hard threshold forces compression |
| Safety | High | Eligibility rules preserve mandatory content |
| Independence from retrieval | High | Retrieval is optional |
| Cache stability | Medium/High | New compression uses warm/cold gate |
| Traceability | High | Plan separates compression decisions |
| Simplicity | Medium | Adds one policy layer |
| Backward compatibility | Medium | Can land behind config |

**Effort Estimate**: Medium/High.

**Risk Assessment**: Main risk is incorrect mapping from MemoryEvent turns to
provider messages. Mitigation: first implementation may use the existing
replacement shape that keeps mandatory messages and inserts summaries as a
memory context block.

## 9. Recommendation

Implement Option 3.

The recommended architecture is:

```text
auto request
-> sync visible memory history
-> wait for memory catch-up when possible
-> build compression plan
-> run add-memory retrieval if enabled
-> threshold add-memory cards
-> materialize compression + selected add-memory
-> forward materialized payload
```

The first implementation should prioritize correctness and observability over a
large policy surface:

1. Use a simple managed-window soft/hard trigger.
2. Use a time-based cache-cold check.
3. Reapply already-flushed compression stably.
4. Add a card relevance threshold for add-memory.
5. Relax global no-token-savings fallback as long as the materialized payload is
   inside the managed window.

## 10. Technical Design

### 10.1 High-Level Flow

```text
Incoming request
  |
  v
Payload analysis
  |
  v
Visible memory history sync
  |
  v
Index/catch-up status
  |
  +--> Compression planner
  |       -> compressed events
  |       -> kept full turns
  |       -> deferred events
  |
  +--> Add-memory retrieval
          -> candidate cards
          -> threshold rejection
          -> greedy selected cards

Combined materializer
  -> provider-safe payload
  -> materialized payload metadata
  -> logs / inspector / TUI trace
```

Compression and add-memory should be independent inputs to the combined
materializer.

### 10.2 Proposed Configuration

Add fields under `AutoConfig` or equivalent auto-memory config:

```python
managed_context_window_tokens: int = 100_000
compression_soft_threshold: float = 0.80
compression_hard_threshold: float = 0.95
compression_cache_defer_enabled: bool = True
compression_cache_ttl_s: int = 300
compression_allow_fallback_summaries: bool = False
replacement_no_savings_policy: Literal[
    "fallback",
    "allow_within_managed_window",
] = "allow_within_managed_window"
memory_card_min_score: float = 0.0
max_memory_growth_tokens: int = 4096
```

Notes:

- `managed_context_window_tokens` is the ctxpress target window, not
  necessarily the model maximum.
- If `managed_context_window_tokens <= 0`, fallback to the existing model
  context window.
- `memory_card_min_score = 0.0` preserves current behavior; production config
  can raise it.
- `replacement_no_savings_policy` changes the global materializer rule. It does
  not mean every compression candidate should be selected without savings.

### 10.3 Compression Decision

Use the effective managed window:

```text
effective_window =
  managed_context_window_tokens if configured
  else provider_context_window

soft_tokens = effective_window * compression_soft_threshold
hard_tokens = effective_window * compression_hard_threshold
```

Decision rules:

```text
if index_state != caught_up:
    state = transport_or_add_memory_only
    reason = index_not_ready

elif raw_tokens >= hard_tokens:
    allow_new_compression = true
    reason = hard_budget_force_flush

elif raw_tokens >= soft_tokens and cache_is_cold:
    allow_new_compression = true
    reason = cache_cold

elif raw_tokens >= soft_tokens and cache_is_warm:
    allow_new_compression = false
    reason = cache_warm_defer

else:
    allow_new_compression = false
    reason = below_soft_threshold
```

Already-flushed compression is different from new compression:

```text
always reapply already-flushed compression
only gate newly flushed events
```

This preserves stable payload shape after compression has entered the forwarded
payload once.

### 10.4 Cache State

Introduce a session-scoped compression state. The initial implementation may
persist it in SQLite or use an in-memory state with metadata replay; persistence
is preferred for TUI and restart behavior.

Suggested logical model:

```python
@dataclass(frozen=True)
class SessionCompressionState:
    session_id: str
    conversation_id: str | None
    flushed_events: tuple[FlushedEvent, ...]
    flushed_through_turn_index: int
    last_request_time: float
    updated_at: float

@dataclass(frozen=True)
class FlushedEvent:
    event_id: str
    summary_id: str
    summary_hash: str
    first_turn_index: int
    last_turn_index: int
    flushed_at_request_id: str
```

If persisted in SQLite, a compact table is sufficient:

```sql
CREATE TABLE memory_compression_states (
    session_id TEXT NOT NULL,
    conversation_id TEXT,
    state_json TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (session_id, conversation_id)
);
```

`last_request_time` should be updated after each request is processed. If no
state exists, the cache state should be treated conservatively:

```text
unknown cache age + below hard threshold -> cache warm
unknown cache age + hard threshold -> force compression
```

### 10.5 Compression Plan Model

Add a new module such as `ctxpress/assembly/compression.py`.

Suggested dataclasses:

```python
CompressionDecisionState = Literal[
    "none",
    "compress",
    "defer",
    "reapply",
    "blocked",
]

CompressionReason = Literal[
    "below_soft_threshold",
    "cache_warm_defer",
    "cache_cold",
    "hard_budget_force_flush",
    "already_flushed",
    "index_not_ready",
    "no_eligible_events",
]

@dataclass(frozen=True)
class CompressedEventSpan:
    event_id: str
    summary_id: str
    raw_context_ref_id: str
    summary_text: str
    summary_status: str
    replaced_turn_ids: tuple[str, ...]
    overlapped_recent_turn_ids: tuple[str, ...]
    skipped_turn_ids: tuple[str, ...]
    source_refs: tuple[str, ...]
    original_token_estimate: int
    summary_token_estimate: int
    estimated_tokens_saved: int
    reason: str

@dataclass(frozen=True)
class DeferredEventSpan:
    event_id: str
    summary_id: str | None
    turn_ids: tuple[str, ...]
    reason: str

@dataclass(frozen=True)
class CompressionPlan:
    plan_id: str
    request_id: str
    state: CompressionDecisionState
    reason: CompressionReason
    raw_payload_tokens: int
    managed_window_tokens: int
    soft_threshold_tokens: int
    hard_threshold_tokens: int
    cache_age_s: float | None
    cache_ttl_s: int
    recent_full_turn_ids: tuple[str, ...]
    protected_turn_ids: tuple[str, ...]
    compressed_events: tuple[CompressedEventSpan, ...]
    deferred_events: tuple[DeferredEventSpan, ...]
    kept_full_turn_ids: tuple[str, ...]
    metadata: dict[str, object]
```

The plan must be serializable to JSON and embedded in materialized payload
metadata.

### 10.6 Eligibility Rules

A `MemoryEvent` is eligible for compression only if all conditions hold:

```text
event.lifecycle_state == active
event.status == closed
event.summary_id is present
event.raw_context_ref_id is present
summary.summary_status == ready
raw_ref.canonical_turn_ids intersects visible_history_turn_ids
at least one turn is outside protected_recent_turn_ids
at least one replaceable turn has full text in the raw payload region
```

Optional later behavior:

```text
summary.summary_status == fallback
```

may be allowed behind `compression_allow_fallback_summaries`.

The planner must skip:

```text
open MemoryEvents
current user turn
recent full turns
open tool chain turns/messages
events without summary
events without raw refs
events whose summary would not save tokens for the replaceable part
```

For events overlapping the recent full window:

```text
E1 contains T1, T2, T3, T4
current = T5
recent_full_turns = 2

compressed event span:
  summary = E1 summary
  replaced_turn_ids = T1, T2
  overlapped_recent_turn_ids = T3, T4

forwarded context:
  E1 summary
  T3 full
  T4 full
  T5 current
```

Recent full turns always win over compression.

### 10.7 Candidate Selection

Eligible events should be ordered by their first visible turn index. The
planner should prefer stable chronological compression:

```text
oldest closed visible event first
then newer closed visible events
never reorder summaries by retrieval score
```

Compression target:

```text
if hard_budget_force_flush:
    compress eligible events until estimated payload <= soft_tokens
    if still too large, compress all eligible events

elif cache_cold:
    compress eligible events until estimated payload <= soft_tokens

elif already_flushed:
    reapply flushed event set

else:
    do not flush new events
```

Per-event candidate selection should require positive estimated savings for the
replaceable turn subset. This is separate from the global materializer rule that
may allow no final token savings when add-memory is present.

### 10.8 Materialization Shape

The first implementation should reuse the replacement payload strategy:

```text
preserve provider prompt messages
preserve open tool chain messages
preserve recent full turns
preserve current user message
insert ctxpress memory context block before current user when provider-safe
omit old raw messages covered by compressed events
```

The inserted `ctxpress_memory_context` should have separate sections:

```text
Compressed Conversation History
Retrieved Memory
Retrieved Facts
Retrieved Tool Evidence
Retrieved Sources
```

Compression must be valid even when add-memory selected no cards:

```text
compressed_events > 0
selected_memory_cards == 0
-> materialization can still succeed
```

Add-memory must be valid even when no new compression is flushed:

```text
compressed_events == already_flushed events or empty
selected_memory_cards > 0
-> materialization can append late memory block if inside managed window
```

### 10.9 No Token Savings Policy

The current replacement materializer raises `replacement_no_token_savings` when:

```text
materialized_tokens >= original_tokens
```

This RFC changes that from a hard invariant into a policy.

Hard invariants:

```text
mandatory_tokens <= managed_window_tokens
materialized_tokens <= managed_window_tokens
provider payload is valid
open tool chains are preserved
current user message is preserved
```

Soft invariant:

```text
materialized_tokens < original_tokens
```

If `replacement_no_savings_policy == "allow_within_managed_window"`, the
materializer may succeed even when `estimated_tokens_saved <= 0`, as long as
the hard invariants hold.

Metadata should record:

```json
{
  "no_token_savings_allowed": true,
  "estimated_tokens_saved": -320,
  "managed_window_tokens": 100000,
  "reason": "within_managed_window"
}
```

This prevents a high-value add-memory payload from falling back solely because
it did not beat the raw payload token count.

### 10.10 Add-Memory Threshold

Add-memory selection must be threshold-gated before greedy filling:

```text
if card.retrieval_score < memory_card_min_score:
    reject card as low relevance
else:
    pass card to greedy assembly
```

Rejected cards should be logged and included in trace metadata, but the TUI
should not expose scores by default.

Suggested trace:

```json
{
  "card_id": "turn:event:turn",
  "origin_event_id": "event:abc",
  "retrieval_score": 0.21,
  "threshold": 0.45,
  "decision": "rejected_low_relevance"
}
```

This threshold affects add-memory only. It must not block compression.

### 10.11 Combined Trace Contract

Auto assembly traces should split compression and add-memory:

```json
{
  "compression": {
    "state": "compress",
    "reason": "hard_budget_force_flush",
    "compressed_event_count": 3,
    "deferred_event_count": 0,
    "recent_full_turn_ids": ["turn:4", "turn:5"]
  },
  "retrieval": {
    "status": "ok",
    "candidate_card_count": 12,
    "rejected_low_relevance_count": 7
  },
  "add_memory": {
    "selected_card_count": 3,
    "selected_tokens": 420
  },
  "materialization": {
    "strategy": "compression_replacement",
    "managed_window_tokens": 100000,
    "materialized_tokens": 74320,
    "estimated_tokens_saved": 28450
  }
}
```

TUI should render this as user-facing context structure:

```text
Context window
  compressed conversation: 3 MemoryEvents
  kept full: last 2 turns
  added memory: 3 cards
  deferred: 1 event because cache is warm
```

Debug details such as raw scores, hashes, and decision traces should remain in
logs or expandable developer views.

### 10.12 Failure And Fallback Rules

Compression failures should not automatically erase add-memory results, and
retrieval failures should not automatically block compression.

Rules:

| Failure | Behavior |
| --- | --- |
| Retrieval empty | Continue with compression-only materialization if compression plan has events |
| Retrieval error | Continue with compression-only materialization if safe; log retrieval error |
| Compression no eligible events | Continue with add-memory-only materialization if selected cards exist |
| Index not ready | Do not compress; add-memory may run only if retrieval index is safe |
| Mandatory context exceeds managed window | Fallback raw or provider error state; cannot safely compress enough |
| Materialized payload exceeds managed window | Try dropping add-memory cards, then fallback if still too large |
| Provider-safe insertion missing | Fallback raw with explicit materialization error |

The materializer should prefer dropping add-memory before dropping compression,
because compression is the window-management mechanism.

### 10.13 Detail Tool Compatibility

Every compressed event section must carry enough provenance for detail tools:

```text
event_id
summary_id
raw_context_ref_id
replaced_turn_ids
overlapped_recent_turn_ids
source_refs
```

The existing progressive detail tools should be able to open:

```text
event full
turn full
turn list inside event
```

If detail tools are disabled, compression should still be possible, but the
trace should mark:

```text
detail_recovery = unavailable
```

Production defaults may require detail tools before enabling aggressive hard
compression.

## 11. Implementation Plan

### Phase 1: Models, Config, And Dry-Run Planner

1. Add config fields for managed window, soft/hard ratios, cache TTL, no-savings
   policy, and memory card threshold.
2. Add `ctxpress/assembly/compression.py`.
3. Implement `CompressionPlan` construction without changing forwarded payload.
4. Add logs and inspector trace fields.
5. Add unit tests for eligibility, recent-window overlap, and cache gate.

Exit criteria:

```text
compression plan is deterministic
retrieval empty does not prevent plan creation
TUI/inspector can read compression trace
no payload behavior changes yet
```

### Phase 2: Compression-Only Materialization

1. Extend replacement materializer or add a new combined materializer that
   accepts `CompressionPlan`.
2. Render `Compressed Conversation History` sections.
3. Preserve provider prompts, current user, recent full turns, and open tool
   chains.
4. Allow compression-only success when add-memory is empty.
5. Persist `MaterializedPayload.metadata["compression_plan"]`.

Exit criteria:

```text
raw payload over hard threshold can be compressed without retrieval cards
materialized payload fits managed window
diff/inspector shows changed messages
detail provenance is present
```

### Phase 3: Add-Memory Threshold And No-Savings Policy

1. Filter add-memory cards below `memory_card_min_score`.
2. Log rejected low-relevance cards.
3. Relax `replacement_no_token_savings` under
   `allow_within_managed_window`.
4. Prefer dropping add-memory cards if combined materialization exceeds the
   managed window.

Exit criteria:

```text
low-score cards are not selected
retrieval success with no selected cards is not reported as compression failure
no-savings materialization can succeed inside managed window
```

### Phase 4: Session Compression State

1. Add session compression state persistence or equivalent session-scoped state.
2. Reapply already-flushed compression when cache is warm.
3. Defer only newly eligible compression when cache is warm.
4. Update state after successful materialization.

Exit criteria:

```text
first cold/hard flush creates stable compressed shape
next warm request reuses same compressed event set
new closed events can be deferred until cold/hard
```

### Phase 5: TUI Presentation

1. Update auto assembly UI to show context composition:
   compressed history, recent full turns, added memory, deferred events.
2. Add detail overlay for compressed event provenance.
3. Keep scores and low-level hashes out of the main user view.

Exit criteria:

```text
user can see what was compressed
user can see what stayed full
user can see what memory was added
user can see when compression was deferred for cache
```

## 12. Testing Strategy

### Unit Tests

Compression planner:

```text
closed event outside recent window -> compressed
open event -> skipped
summary missing -> skipped
recent overlap -> only older turns replaced
cache warm + soft threshold -> deferred
cache cold + soft threshold -> compressed
hard threshold -> compressed regardless of cache
already flushed -> reapplied regardless of cache
```

Materializer:

```text
compression-only payload succeeds
add-memory-only payload succeeds
combined compression + add-memory succeeds
mandatory context is preserved
current user message is preserved
open tool chains are preserved
payload exceeding managed window drops add-memory first
```

No-savings policy:

```text
fallback policy rejects non-saving payload
allow_within_managed_window accepts non-saving payload inside window
payload over managed window is rejected even if no-savings policy allows growth
```

Retrieval threshold:

```text
cards below threshold are rejected
cards equal to threshold are accepted
protected recent cards remain omitted even if above threshold
```

### Integration Tests

Scenarios:

```text
retrieval_empty + hard compression -> materialized compressed payload
retrieval_ok + low relevance cards -> compression-only or transport
retrieval_ok + high relevance cards + below soft -> late add-memory only
cache warm + soft threshold -> no new compression
cache cold + soft threshold -> compression
```

### TUI / Inspector Tests

Assertions:

```text
pipeline separates compression from retrieval
fallback reason does not label successful retrieval as compression fallback
auto assembly view shows compressed event count
detail overlay includes event_id and replaced turn ids
```

## 13. Rollback Strategy

The feature should be controlled by config:

```python
auto.compression_path_enabled = false
```

Rollback behavior:

```text
compression path disabled
-> current replacement materializer behavior remains available
-> add-memory threshold can remain enabled independently
-> no-savings policy can be set back to fallback
```

If session compression state persistence is introduced, disabling the feature
should leave stored state unused but not delete it.

## 14. Open Questions

1. Should fallback summaries be eligible for compression by default, or only
   when hard budget pressure exists?
2. Should `managed_context_window_tokens` default to a fixed value such as
   100K, or default to provider context window until explicitly configured?
3. Should compression state be persisted in SQLite in the first implementation,
   or kept session-local until behavior stabilizes?
4. Should event summaries be rendered as whole-event summaries even when part
   of the event remains full in the recent window, or should ctxpress annotate
   the overlap in the summary block?
5. Should add-memory be inserted in the same `ctxpress_memory_context` wrapper
   as compressed history, or in a separate wrapper/section?
6. What should the first production `memory_card_min_score` be for hashing
   embeddings versus sentence-transformer embeddings?

## 15. Decision Record

Status: DRAFT.

No final decision has been approved yet. Current working recommendation is to
implement a managed compression path with cache-aware flush, add-memory
thresholding, and relaxed no-token-savings materialization inside the managed
window.
