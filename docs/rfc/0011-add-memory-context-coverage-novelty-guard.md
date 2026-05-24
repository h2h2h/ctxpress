---
rfc_id: RFC-0011
title: Add-Memory Context Coverage And Novelty Guard
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-24
last_updated: 2026-05-24
decision_date:
---

# RFC 0011: Add-Memory Context Coverage And Novelty Guard

## 1. Overview

This RFC defines a guardrail for ctxpress auto add-memory assembly. The goal is
to prevent auto assembly from inserting memory cards whose content is already
visible in the current provider payload, especially recent or open-event turns
that are highly similar to the current request.

The proposed model separates three signals:

```text
retrieval relevance
  Is this card related to the current request?

context coverage
  Is this card already fully visible in the current context window?

novelty
  Does this card add information not already present in visible history?
```

Expected outcome:

```text
retrieval candidates
-> relevance threshold
-> context coverage filter
-> novelty scoring
-> depth policy
-> greedy assembly
```

## 2. Background And Context

RFC-0010 separates the auto path into:

```text
A. Compression path
   Manages window size by replacing old visible turns with MemoryEvent summaries.

B. Add-memory path
   Adds query-relevant historical memory cards to the request.
```

That separation fixes one class of problems: ctxpress should not compress or
rewrite the window merely because retrieval succeeded or failed.

However, the add-memory path still has a different failure mode: a retrieved
card can be highly relevant precisely because it is already present in the
current visible conversation. In that case, inserting it again as memory does
not improve context density.

Observed case:

```text
request_id: d495dd5c7c2f
session_id: sess:f8cba433e2bb005e
compression: none, below_soft_threshold
retrieval: ok, 8 candidate cards
assembly: selected_items=5, selected_tokens=161
materialization: late_manifest
```

The selected cards all came from `event:59a14bddde4c12684e`, backed by turn
`d3359ab96416`, whose user text was also "有哪些常见粤菜". The current request
again asked "有哪些常见粤菜". The materialized payload inserted a
`ctxpress_memory_context` block containing the previous full turn, three facts,
and one source span. This was technically valid add-memory materialization, but
the inserted content duplicated already visible recent conversation content.

Related documents:

| Document | Relationship |
| --- | --- |
| `docs/rfc/0007-layered-memory-retrieval.md` | Retrieval model and candidate projection |
| `docs/rfc/0008-context-assembly-trigger-and-detail-tools.md` | Replacement assembly and detail tools |
| `docs/rfc/0010-managed-memoryevent-compression-path.md` | Compression/add-memory separation |
| `docs/auto_assembly_ui_example.md` | TUI display model for auto assembly |

Important current code locations:

| Area | Current file |
| --- | --- |
| Auto orchestration | `ctxpress/proxy/server.py` |
| Retrieval service | `ctxpress/retrieval/service.py` |
| Candidate projection | `ctxpress/assembly/projection.py` |
| Greedy planner | `ctxpress/assembly/greedy.py` |
| Manifest materializer | `ctxpress/assembly/materializer.py` |
| Replacement materializer | `ctxpress/assembly/replacement.py` |
| TUI auto assembly view | `ctxpress/tui/state.py`, `ctxpress/tui/render.py` |

## 3. Problem Statement

Similarity-based retrieval answers:

```text
Which memory cards are related to the current request?
```

It does not answer:

```text
Is this information already in the current provider payload?
Does this card add new information?
Should this card be represented as full text, summary, fact, or omitted?
```

For repeated or near-repeated user turns, relevant cards can have very high
retrieval scores while adding little or no new information. This produces three
effects:

1. Token waste: the provider receives repeated context.
2. UI confusion: the user sees memory selected even though it mirrors the
   visible conversation.
3. Assembly drift: the model may overweight repeated recent content.

Raising the retrieval threshold does not solve this case because duplicates are
often among the highest-scoring candidates.

## 4. Goals

1. Prevent auto add-memory from inserting cards that are already fully visible
   in the current provider payload.
2. Distinguish retrieval relevance from information novelty.
3. Preserve useful add-memory behavior for older, compressed, or non-visible
   events.
4. Avoid blocking compression; this RFC affects add-memory selection only.
5. Add trace metadata so logs can explain why a card was rejected or downgraded.
6. Keep the first implementation deterministic and non-LLM.
7. Reduce automatic selection of expensive `turn:full` cards when a lower-depth
   representation is sufficient.

## 5. Non-Goals

This RFC does not redesign MemoryEvent segmentation.

This RFC does not replace semantic retrieval, reranking, or embedding models.

This RFC does not define a user-facing HITL editor change. TUI improvements are
limited to displaying new trace states in later work.

This RFC does not require an LLM call for novelty judgment.

This RFC does not prevent manual HITL from selecting a visible or repeated card
if the user explicitly chooses it.

## 6. Terms

| Term | Meaning |
| --- | --- |
| Visible history | Conversation turns present in the incoming raw provider payload before the current user message |
| Current turn | The user request currently being forwarded |
| Already visible | A candidate card whose backing turn/source content is already present in visible history and has not been replaced by compression |
| Novelty | The degree to which a candidate contains information not already present in visible history |
| Add-memory card | A projected candidate card selected for insertion into `ctxpress_memory_context` |
| Protected recent turns | Recent complete turns kept full in the provider payload |
| Compressed turn | A visible turn whose full text has been replaced by a MemoryEvent summary |

## 7. Evaluation Criteria

| Criterion | Priority | Measurement |
| --- | --- | --- |
| Duplicate suppression | High | Already-visible full turns are not inserted as add-memory |
| Recall preservation | High | Relevant non-visible cards still pass through |
| Compression compatibility | High | Cards from compressed-away turns can still be selected when useful |
| Determinism | High | First implementation does not require LLM judgment |
| Traceability | High | Logs record rejected/downgraded card counts and reasons |
| Latency | Medium | Added scoring should not materially increase request latency |
| TUI clarity | Medium | UI can explain "related but already visible" without debug noise |
| Implementation risk | Medium | Changes should be local to candidate filtering/scoring and greedy policy |

## 8. Options Analysis

### Option 1: Raise The Retrieval Threshold

**Description**: Increase `memory_card_min_score` so fewer cards enter greedy
assembly.

**Advantages**:

- Minimal implementation effort.
- Reuses existing threshold mechanism.
- Reduces some low-quality unrelated recall.

**Disadvantages**:

- Does not address highly similar duplicates.
- Can remove useful low-score but novel memories.
- Does not explain whether a card was rejected for low relevance or low novelty.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Duplicate suppression | Low | Repeated cards usually score high |
| Recall preservation | Medium/Low | Threshold may remove useful lower-score cards |
| Compression compatibility | Medium | Independent from compression |
| Determinism | High | Deterministic numeric threshold |
| Traceability | Medium | Existing low-relevance logs help but do not identify coverage |
| Latency | High | No extra latency |
| TUI clarity | Low | User cannot tell duplicate from irrelevant |
| Implementation risk | Low | Config-only |

**Effort Estimate**: Low.

**Risk Assessment**: Main risk is treating relevance as the only signal when the
problem is lack of novelty.

### Option 2: Hard Filter Already-Visible Backing Turns

**Description**: Before greedy assembly, reject any add-memory card whose
`backing_turn_ids` are fully visible in the current raw payload and not replaced
by compression.

**Advantages**:

- Directly fixes the observed case.
- Deterministic and explainable.
- Low latency and low implementation complexity.
- Works for `turn`, `fact`, `source_span`, and `event` cards that carry
  backing turn metadata.

**Disadvantages**:

- Does not catch semantic duplicates without shared backing turn ids.
- Requires careful handling of partial event overlap.
- Needs compression state/plan awareness so compressed-away turns are not
  incorrectly filtered.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Duplicate suppression | High for same-turn duplicates | Covers source-linked repetition |
| Recall preservation | High | Non-visible cards continue through |
| Compression compatibility | High if compression plan is consulted |
| Determinism | High | Pure metadata rule |
| Traceability | High | Simple `already_visible_in_context` reason |
| Latency | High | Set membership checks |
| TUI clarity | High | Easy to explain |
| Implementation risk | Medium/Low | Needs robust visible-turn mapping |

**Effort Estimate**: Low/Medium.

**Risk Assessment**: Main risk is over-filtering cards from events with partial
visibility. Mitigation: filter only when all backing turns are visible and full,
or downgrade depth for partial overlap.

### Option 3: Coverage Filter + Novelty Score + Depth Policy

**Description**: Combine a deterministic already-visible filter, a novelty score
against visible history, and a conservative depth policy for recent/open-event
cards.

**Advantages**:

- Addresses both exact-source duplicates and semantic duplicates.
- Keeps retrieval relevance but adds an assembly-specific information gain
  signal.
- Enables gradual migration: coverage filter first, novelty score later.
- Produces trace data useful for TUI and debugging.

**Disadvantages**:

- More moving parts than a hard filter.
- Novelty scoring introduces thresholds that require calibration.
- Embedding-based novelty may increase latency if not cached.
- Depth policy can reduce recall if too conservative.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Duplicate suppression | High | Handles same-source and semantic repetition |
| Recall preservation | Medium/High | Depends on novelty threshold and downgrade rules |
| Compression compatibility | High | Can exempt compressed-away turns |
| Determinism | High in Phase 1, Medium/High later | Lexical or cached embedding novelty is deterministic |
| Traceability | High | Can log coverage and novelty reasons |
| Latency | Medium | Novelty computation must be bounded/cached |
| TUI clarity | High | Can explain "already visible" and "low novelty" |
| Implementation risk | Medium | Requires staged rollout and tests |

**Effort Estimate**: Medium.

**Risk Assessment**: Main risks are over-filtering novel memories and adding
latency. Mitigations: start with metadata coverage filter, log novelty scores
before enforcing them, and preserve config switches.

## 9. Recommendation

Implement Option 3 in stages.

The first implementation should enforce only the metadata-based context coverage
filter. This directly addresses the observed repeated-full-turn case without
introducing a new scoring threshold. Novelty scoring should initially run in
trace-only mode before it affects selection. Depth policy changes should land
after coverage traces show stable behavior.

Recommended staged model:

```text
Phase 1: already-visible hard filter
Phase 2: novelty score in logs, then threshold-gated selection
Phase 3: depth policy for recent/open-event full cards
```

## 10. Technical Design

### 10.1 Add-Memory Selection Flow

Current simplified flow:

```text
candidate_set
-> memory_card_min_score filter
-> greedy depth selection
-> materialization
```

Proposed flow:

```text
candidate_set
-> memory_card_min_score filter
-> build ContextCoverage
-> coverage filter / downgrade
-> novelty scoring
-> depth policy
-> greedy depth selection
-> materialization
```

Compression remains independent. Coverage and novelty affect add-memory cards
only.

### 10.2 Context Coverage Model

Add an internal model such as:

```python
@dataclass(frozen=True)
class ContextCoverage:
    visible_full_turn_ids: frozenset[str]
    current_turn_id: str | None
    recent_full_turn_ids: frozenset[str]
    protected_turn_ids: frozenset[str]
    compressed_turn_ids: frozenset[str]
    visible_source_refs: frozenset[str]
    visible_history_chunks: tuple[str, ...]
```

Field ownership:

| Field | Source |
| --- | --- |
| `visible_full_turn_ids` | `visible_history_turn_ids` derived from raw provider payload |
| `recent_full_turn_ids` | existing `memory_recent_full_turns` logic |
| `protected_turn_ids` | existing expanded protected turns |
| `compressed_turn_ids` | `CompressionPlan.compressed_events[].replaced_turn_ids` |
| `visible_source_refs` | canonical turns / source refs already visible |
| `visible_history_chunks` | bounded text snippets from visible history, excluding current user |

The first phase can use only turn ids and source refs. `visible_history_chunks`
is needed for novelty scoring.

### 10.3 Coverage Classification

Each candidate card should receive a coverage state:

```text
not_visible
already_visible_full
partially_visible
visible_but_compressed
current_turn_overlap
unknown
```

Initial rules:

```text
if backing_turn_ids is empty:
    coverage = unknown

elif all backing_turn_ids are in compressed_turn_ids:
    coverage = visible_but_compressed

elif all backing_turn_ids are in visible_full_turn_ids
     and none are in compressed_turn_ids:
    coverage = already_visible_full

elif any backing_turn_id is in visible_full_turn_ids:
    coverage = partially_visible

else:
    coverage = not_visible
```

Source-span cards can also use source refs:

```text
if card_kind == source_span
   and source_refs are non-empty
   and all source_refs are in visible_source_refs
   and backing turns are not compressed:
       coverage = already_visible_full
```

### 10.4 Phase 1 Filter Rules

Before greedy assembly:

```text
coverage == already_visible_full -> reject add-memory card
coverage == current_turn_overlap -> reject add-memory card
coverage == visible_but_compressed -> keep
coverage == not_visible -> keep
coverage == partially_visible -> keep, but mark for later depth downgrade
coverage == unknown -> keep
```

Trace row:

```json
{
  "card_id": "turn:event:...",
  "coverage_state": "already_visible_full",
  "action": "reject",
  "reason": "already_visible_in_context",
  "backing_turn_ids": ["d3359ab96416"]
}
```

The existing low-relevance filter can remain separate:

```text
low relevance rejection != coverage rejection
```

### 10.5 Novelty Score

Novelty should compare candidate content against visible history, not against
the current user query. The current query is supposed to be similar to useful
memory; comparing against it would suppress relevant memories.

Definition:

```text
novelty_score = 1 - max_similarity(card_text, visible_history_chunks)
```

Candidate text sources:

| Card kind | Text for novelty |
| --- | --- |
| `turn` | rendered turn text at selected or maximum available depth |
| `fact` | fact `what` / preview text |
| `event` | summary text |
| `source_span` | resolved source text if available, otherwise preview |
| `tool_evidence` | evidence summary |

Similarity can be implemented in increasing sophistication:

```text
Phase 2a: lexical n-gram/Jaccard or token containment
Phase 2b: cached embedding similarity when embeddings are already available
Phase 2c: hybrid lexical + embedding score
```

First enforcement rule:

```text
if novelty_guard_enabled
   and novelty_score < memory_min_novelty_score
   and coverage_state in {partially_visible, unknown}:
       reject or downgrade
```

Recommended initial behavior:

```text
novelty_trace_only = true
```

until logs show acceptable false-positive rates.

### 10.6 Assembly Score

Greedy assembly currently sorts primarily by retrieval score. After novelty is
available, add an assembly-specific score:

```text
assembly_score = retrieval_score * novelty_weight
novelty_weight = max(min_novelty_floor, novelty_score)
```

This avoids treating relevance as the only ranking signal.

Alternative strict formula:

```text
candidate if retrieval_score >= min_relevance
          and novelty_score >= min_novelty
```

The weighted approach is less brittle but requires more logging to explain.

### 10.7 Depth Policy

Auto add-memory should be conservative with `full` depth:

```text
recent/open-event turn full:
  reject if already visible
  prefer summary/fact if not visible
  allow full only when explicitly configured or when no lower-depth representation exists

closed old event:
  prefer summary/fact
  allow full when high novelty and budget permits

source_span:
  do not select if it only renders an opaque source id
  prefer source span only when it resolves to useful text
```

This does not affect manual HITL selection.

### 10.8 Config

Proposed config fields:

```yaml
auto:
  memory_context_coverage_filter_enabled: true
  memory_novelty_guard_enabled: false
  memory_novelty_trace_only: true
  memory_min_novelty_score: 0.20
  memory_recent_full_card_policy: downgrade
  memory_source_span_requires_text: true
```

Defaults should preserve safety:

| Field | Initial default | Rationale |
| --- | --- | --- |
| `memory_context_coverage_filter_enabled` | `true` | Deterministic duplicate suppression |
| `memory_novelty_guard_enabled` | `false` | Avoid premature threshold enforcement |
| `memory_novelty_trace_only` | `true` | Gather calibration data |
| `memory_min_novelty_score` | `0.20` | Placeholder; tune from logs |
| `memory_recent_full_card_policy` | `downgrade` | Avoid repeated full turns |
| `memory_source_span_requires_text` | `true` | Avoid opaque source-id-only context |

### 10.9 Trace And TUI

Logs should include:

```json
{
  "add_memory": {
    "candidate_card_count": 8,
    "accepted_card_count": 3,
    "rejected_low_relevance_count": 0,
    "rejected_already_visible_count": 5,
    "rejected_low_novelty_count": 0,
    "downgraded_recent_full_count": 1
  }
}
```

Per-card trace should include:

```json
{
  "card_id": "turn:event:...",
  "retrieval_score": 0.85,
  "coverage_state": "already_visible_full",
  "novelty_score": 0.03,
  "assembly_action": "reject",
  "assembly_reason": "already_visible_in_context"
}
```

TUI should not show raw scores by default. It can show human-facing reasons:

```text
Related but already visible
Related but low novelty
Downgraded from full to summary
Selected as new memory
```

## 11. Implementation Plan

### Phase 1: Context Coverage Filter

1. Build a `ContextCoverage` helper near auto memory assembly.
2. Add a candidate filter after relevance thresholding and before greedy
   planning.
3. Reject cards whose backing turns are already fully visible and not compressed.
4. Preserve cards whose backing turns were compressed away.
5. Persist trace metadata in `MaterializedPayload.metadata["trace"]["add_memory"]`.
6. Add integration tests based on the `d495dd5c7c2f` pattern.

Expected tests:

```text
visible full turn card -> rejected
visible fact card from same turn -> rejected
visible source span from same turn -> rejected
compressed-away turn card -> accepted
non-visible high-relevance card -> accepted
no selected cards and no compression -> transparent forward
```

### Phase 2: Novelty Score

1. Add deterministic lexical novelty scoring against visible history chunks.
2. Log novelty scores without enforcing them.
3. Add config for threshold and trace-only mode.
4. After reviewing logs, enable rejection/downgrade for low novelty.
5. Add tests for semantic duplicate text without shared backing turn ids.

### Phase 3: Depth Policy

1. Add policy for recent/open-event cards.
2. Downgrade `turn:full` to summary/preview/fact where available.
3. Require source spans to resolve to useful text before selection.
4. Add TUI labels for selected, rejected, and downgraded cards.

## 12. Rollback Strategy

Rollback can be config-based:

```yaml
auto:
  memory_context_coverage_filter_enabled: false
  memory_novelty_guard_enabled: false
  memory_recent_full_card_policy: allow
```

If a regression occurs, disable the coverage filter first. This restores the
pre-RFC add-memory candidate behavior while keeping RFC-0010 compression logic
unchanged.

## 13. Acceptance Criteria

1. Repeating the current or previous visible user query does not insert the
   previous full visible turn as add-memory.
2. A card backed only by compressed-away turns can still be selected.
3. Retrieval logs distinguish low relevance from already visible and low novelty.
4. Auto assembly UI can explain why no memory was inserted when all related
   cards were already visible.
5. Full test suite passes with coverage filtering enabled.
6. No LLM call is added to the request hot path.

## 14. Open Questions

1. Should `partially_visible` event cards be split into visible and non-visible
   child cards, or simply downgraded?
2. What should the initial `memory_min_novelty_score` be after trace-only
   logging?
3. Should source-span cards be disabled by default in auto assembly unless they
   resolve to real source text?
4. Should open MemoryEvent cards use a separate threshold from closed
   MemoryEvent cards?
5. How should the TUI display rejected cards without turning auto assembly back
   into a debug panel?

## 15. Decision Record

Status: DRAFT.

Current recommendation: implement Phase 1 first, then collect novelty traces
before enabling novelty-based rejection.

