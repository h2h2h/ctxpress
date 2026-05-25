---
rfc_id: RFC-0013
title: Stable MemoryEvents And Relation-Aware Fact Evolution
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-25
last_updated: 2026-05-25
decision_date:
---

# RFC 0013: Stable MemoryEvents And Relation-Aware Fact Evolution

## 1. Overview

This RFC defines a memory evolution model for ctxpress:

```text
MemoryEvent segmentation is stable after closure.
Long-term memory evolution happens through EventRelation and FactRevision.
```

The goal is to replace session-wide MemoryEvent rescanning with an incremental
event lifecycle while still addressing the limitation that closed memories can
otherwise become too static.

The proposed architecture keeps two layers separate:

```text
Event layer:
  temporal, immutable after close, retrieval anchor, raw provenance

Evolution layer:
  cross-event relation, fact update, conflict tracking, current-state resolution
```

This allows ctxpress to preserve ES-Mem's event boundary stability while
supporting real long-term workflows where the user continues a topic, revises a
decision, corrects earlier information, or changes preferences.

## 2. Background And Context

The current MemoryEvent builder processes a whole session:

```text
RequestEnd
-> MemoryEventScheduler
-> MemoryEventBuilder.process_session(session_id)
-> list all closed canonical turns
-> compute topic signals and boundary candidates
-> write active MemoryEvents
```

The implementation already preserves previously accepted boundaries as sticky
boundaries, which prevents an accepted split from silently disappearing.
However, a full session pass can still discover a new split inside an already
closed event and rewrite that event's membership, summary, facts, and raw
context references.

That behavior is useful during early development and repair, but it is a poor
runtime invariant for the TUI and HITL paths:

```text
HITL user sees MemoryEvent A
background build rewrites MemoryEvent A
selected cards / compile preview no longer describe the same memory unit
```

ES-Mem treats an event as a semantically coherent temporal memory unit and uses
its boundary as a retrieval anchor. It also notes that stored memories remain
relatively static. This RFC resolves that tension by making closed events
stable, then adding a separate relation/fact-evolution layer.

Related documents:

| Document | Relationship |
| --- | --- |
| `docs/es-mem-algorithms-for-ctxpress.md` | ES-Mem algorithm mapping for ctxpress |
| `docs/memory-dynamic-event-segmentation.md` | Current dynamic segmentation behavior and hybrid scoring |
| `docs/rfc/0007-layered-memory-retrieval.md` | Layered retrieval model |
| `docs/rfc/0009-manual-hitl-context-builder.md` | Manual HITL context builder |
| `docs/rfc/0010-managed-memoryevent-compression-path.md` | MemoryEvent compression path |
| `docs/rfc/0011-add-memory-context-coverage-novelty-guard.md` | Add-memory duplicate/coverage guard |

Important current code locations:

| Area | Current file |
| --- | --- |
| MemoryEvent builder | `ctxpress/memory/segmentation.py` |
| Memory scheduler | `ctxpress/memory/scheduler.py` |
| Memory models | `ctxpress/memory/models.py` |
| SQLite persistence | `ctxpress/store/sqlite.py` |
| Retrieval service | `ctxpress/retrieval/service.py` |
| Candidate projection | `ctxpress/assembly/projection.py` |
| HITL memory routes | `ctxpress/web/routes.py` |
| TUI rendering/state | `ctxpress/tui/render.py`, `ctxpress/tui/state.py` |

## 3. Problem Statement

Session-wide rescanning tries to solve two different problems with one tool:

```text
segmentation:
  Where are the temporal event boundaries?

memory evolution:
  What changed when a later event revisits an earlier topic?
```

Using segmentation to solve memory evolution creates several risks:

1. Closed MemoryEvents can be silently rewritten.
2. Retrieval anchors become unstable.
3. TUI/HITL selections can refer to a moving target.
4. Historical facts can be overwritten without a visible revision trail.
5. Current answers can still use stale facts if an old event is retrieved.

The desired behavior is different:

```text
Do not merge or rewrite closed events.
Detect that two closed events are related.
Use that relation to update facts and improve future retrieval.
```

## 4. Goals

1. Make closed MemoryEvent membership stable by default.
2. Stop using routine runtime builds to rescan and rewrite all session turns.
3. Add a relation detection flow when a new MemoryEvent closes.
4. Use summary semantic similarity and IDF-weighted keyword/tag overlap to
   find likely related prior events.
5. Use an LLM only after deterministic relation scoring passes a threshold.
6. Support fact lifecycle operations such as `supersede`, `refine`,
   `confirm`, and `contradict`.
7. Use EventRelation and FactRevision during memory retrieval.
8. Preserve raw chronological events as provenance even when facts evolve.
9. Expose relation and fact-resolution traces to Inspector/TUI.
10. Keep manual repair or backfill explicit rather than automatic.

## 5. Non-Goals

This RFC does not merge MemoryEvents.

This RFC does not delete old facts. Old facts may become superseded,
historical, or contradicted, but their provenance should remain recoverable.

This RFC does not require cross-session or cross-project relation detection in
the first implementation. Same-session closed events are sufficient for V1.

This RFC does not require a graph database. SQLite tables are sufficient.

This RFC does not replace EventSummary, BoundaryAnchor, or RawEventContextRef.

This RFC does not require query-time LLM calls. Retrieval should use persisted
relations and fact revisions.

## 6. Terms

| Term | Meaning |
| --- | --- |
| Closed MemoryEvent | A temporal event whose turn membership, raw context refs, and boundary anchor are stable |
| Open MemoryEvent | The current tail event that can still absorb new turns |
| Provisional tail | Recent turns kept mutable until enough right-side context exists to decide a boundary |
| EventRelation | A persisted relationship between two closed MemoryEvents |
| FactRevision | A persisted operation describing how a later fact affects an earlier fact |
| Current fact | The fact that should be treated as active after applying fact revisions |
| Historical fact | A fact preserved for provenance but not treated as current truth |
| Seed event | A MemoryEvent directly recalled by EventSummary or BoundaryAnchor retrieval |
| Related event | A MemoryEvent reached through a verified EventRelation |

## 7. Core Invariants

### 7.1 Closed Events Are Structurally Immutable

Once a MemoryEvent reaches `closed`, routine background work must not change:

- `start_turn_id`
- `end_turn_id`
- ordered turn membership
- `raw_context_ref_id` and referenced raw turns
- `boundary_anchor_id` as the structural transition anchor

If summary generation is improved later, create a versioned summary artifact or
explicit refresh trace. Do not imply that the event boundary changed.

### 7.2 No Automatic Event Merge

Related events remain separate time slices:

```text
Event A: user initially chose SQLite
Event B: user later changed to PostgreSQL
```

These are not merged. They are connected by relation and fact revision:

```text
EventRelation(Event B -> Event A, preference_update)
FactRevision(SQLite preference superseded by PostgreSQL preference)
```

### 7.3 Evolution Is Explicit

Every cross-event update must be represented as persisted metadata:

```text
relation candidate
-> verified relation
-> fact revision
-> retrieval-time fact resolution
```

No later event should silently rewrite the content or facts of an earlier
event.

### 7.4 Retrieval Must Distinguish Direct Hits From Related Context

If retrieval includes related events, traces must explain why:

```text
direct hit: Event A matched query
related context: Event B included via fact_refinement relation from Event A
```

This is required for TUI trust.

## 8. Incremental Event Lifecycle

The MemoryEvent builder should move from whole-session rebuild to tail-focused
incremental processing.

### 8.1 Runtime Flow

```text
RequestEnd
-> write closed CanonicalTurn
-> update current open/provisional tail
-> decide whether a boundary can be finalized
-> close older event if boundary accepted
-> create or continue open tail event
-> if an event just closed, enqueue relation detection
```

### 8.2 Lookahead Boundary Decision

ES-Mem uses local left/right windows around a candidate boundary. To preserve
that idea without full rescanning, ctxpress should support a small lookahead:

```text
segmentation.lookahead_turns = 2
```

When turn `t` arrives, the builder can finalize a candidate boundary that now
has enough right-side context:

```text
left_ctx  = last L turns before candidate boundary
right_ctx = first L turns after candidate boundary
```

Events inside the lookahead window remain provisional. Closed events are those
whose right context has already arrived and whose boundary decision is final.

### 8.3 Boundary Candidate Scoring

The current hybrid boundary scoring direction should remain:

```text
hybrid_boundary_score =
  w_mi * normalized_inverse_mi
+ w_keyword * keyword_boundary_score
```

However, without full rescanning, the threshold should be based on rolling or
session-local edge statistics that do not require changing old decisions:

```text
candidate if current_edge_score >= rolling_quantile(edge_scores, q)
candidate if keyword/topic shift is explicit and score exceeds hard floor
```

Rejected or accepted boundary decisions for already finalized edges should be
sticky unless an explicit repair job is requested.

### 8.4 Repair Path

Manual or offline repair may still run a full session analysis, but it must be
explicit:

```text
ctxpress memory repair --session <id>
```

Repair output should be a proposed plan:

```text
would split Event A into A1/A2
would supersede summary S1
requires user confirmation or migration mode
```

Routine RequestEnd builds must not perform this repair.

## 9. Relation Detection Flow

Relation detection is triggered when a MemoryEvent transitions to `closed`.

### 9.1 Candidate Search

Input:

```text
new_event: newly closed MemoryEvent
prior_events: active closed MemoryEvents before new_event
```

V1 scope:

```text
same session_id
same conversation_id when available
prior event_index < new event_index
active lifecycle_state only
```

Future scope may include same project, same user, or same workspace.

### 9.2 Deterministic Similarity Score

The relation candidate score should combine:

```text
summary semantic similarity
IDF-weighted keyword/tag overlap
structured overlap
```

Initial formula:

```text
relation_score =
  0.65 * summary_cosine
+ 0.25 * idf_weighted_tag_jaccard
+ 0.10 * structured_overlap
```

Where:

```text
summary_cosine:
  cosine(EventSummary(new), EventSummary(prior))

idf_weighted_tag_jaccard:
  sum(idf(tag) for tag in intersection)
  /
  sum(idf(tag) for tag in union)

structured_overlap:
  exact overlap over normalized file paths, symbols, tool names, durable entity tags
```

IDF should be computed over active closed MemoryEvents in the candidate scope.
Common tags such as `task`, `implementation`, `question`, or `ctxpress` should
contribute less than rare tags such as `run_after_turns`, `FactRevision`, or a
specific file path.

### 9.3 Thresholds

Recommended defaults:

| Range | Behavior |
| --- | --- |
| `< 0.55` | Ignore |
| `0.55 - 0.72` | Persist weak candidate only, no LLM |
| `0.72 - 0.86` | Call LLM for relation/fact judgment |
| `>= 0.86` | Call LLM; allow high-confidence non-conflict updates to auto-apply |

Candidate count should be capped:

```text
relation_candidate_top_k = 8
relation_llm_top_k = 3
```

### 9.4 LLM Relation Judgment

The LLM should decide relation and fact effects, not event merging.

Input should include:

- new event summary, keywords, boundary anchor
- prior event summary, keywords, boundary anchor
- existing event-level facts from both events
- small raw boundary snippets only when needed
- deterministic score components

The LLM must not receive unlimited raw history.

Expected JSON:

```json
{
  "relation_type": "fact_refinement",
  "confidence": 0.88,
  "direction": "newer_updates_prior",
  "rationale": "The newer event revises the earlier memory build trigger design.",
  "fact_updates": [
    {
      "old_fact_id": "fact:old-run-after-turns",
      "operation": "supersede",
      "new_fact": {
        "subject": "ctxpress memory builder",
        "verb": "uses",
        "object": "tail-focused incremental segmentation",
        "fact_type": "project_state",
        "confidence": 0.84,
        "importance": 0.78
      },
      "confidence": 0.84,
      "requires_review": false
    }
  ],
  "new_facts": [],
  "requires_review": false
}
```

### 9.5 Relation Types

| Relation type | Meaning | Retrieval behavior |
| --- | --- | --- |
| `same_topic_continuation` | Later event continues the same long-running topic | Expand for background and chronology |
| `background_context` | Prior event explains why later event matters | Expand as summary/stub |
| `fact_refinement` | Later event makes an earlier fact more precise | Resolve current fact to refined version |
| `preference_update` | User preference or chosen design changed | Prefer latest active fact |
| `fact_correction` | Earlier fact was wrong or corrected | Supersede old fact when confident |
| `conflict` | Events disagree and cannot be safely resolved | Include both sides with warning |
| `duplicate` | Events are near-duplicates | De-duplicate or downrank older duplicate |
| `unrelated` | Deterministic retrieval was a false positive | Mark candidate rejected |

### 9.6 Fact Operations

| Operation | Meaning |
| --- | --- |
| `confirm` | New event supports an existing fact |
| `refine` | New event adds precision without invalidating old fact |
| `supersede` | New fact replaces old fact as current |
| `contradict` | Facts conflict; both should be visible as unresolved |
| `deprecate` | Old fact is no longer useful but not strictly false |
| `derive` | New durable fact follows from both events |

Destructive-looking operations are logical lifecycle changes only. They must
not delete source facts or source events.

## 10. Persistence Model

### 10.1 MemoryEventRelation

Add a persisted model:

```text
MemoryEventRelation
  relation_id
  source_event_id       # usually newer event
  target_event_id       # usually prior event
  session_id
  conversation_id
  relation_type
  direction
  relation_score
  summary_similarity
  tag_overlap_score
  structured_overlap_score
  confidence
  status                # candidate | verified | rejected | requires_review
  rationale
  model
  prompt_version
  created_at
  updated_at
```

Status rules:

```text
candidate:
  deterministic score found a possible relation

verified:
  LLM or deterministic high-confidence rule accepted it

requires_review:
  relation likely matters but fact updates are conflictful or low confidence

rejected:
  LLM determined unrelated or duplicate suppressed by policy
```

### 10.2 FactRevision

Add a persisted model:

```text
FactRevision
  revision_id
  relation_id
  old_fact_id
  new_fact_id
  operation
  confidence
  status                # active | requires_review | rejected
  rationale
  created_at
  updated_at
```

When a new fact is created by relation analysis, it should be a normal
`FactRecord` with source provenance:

```text
source_event_id = newer event
source_relation_id = relation id
source_turn_ids = turns supporting the new fact
```

### 10.3 Optional MemoryThread

V1 does not require MemoryThread, but the relation model should not prevent it.

Future model:

```text
MemoryThread
  thread_id
  title
  keywords
  event_ids ordered by time
  current_fact_ids
  last_event_id
  summary_id
```

Thread is a cross-event topic view. It must not replace MemoryEvent as the raw
temporal provenance unit.

## 11. Retrieval Integration

Relation-aware retrieval should happen after direct event recall and before
final assembly.

### 11.1 Retrieval Pipeline

```text
query
-> direct seed recall
   - BoundaryAnchor top-k
   - EventSummary top-k
   - optional turn rerank
-> relation expansion
-> fact lifecycle resolution
-> event/card rerank
-> assembly
```

### 11.2 Relation Expansion

For each seed event:

```text
load verified EventRelations where seed is source or target
filter by relation type and confidence
propagate a bounded score to related events
```

Initial propagated score:

```text
related_score =
  seed_score
* relation_confidence
* relation_type_weight
* hop_decay
```

Recommended V1 limits:

```text
max_relation_hops = 1
max_related_events_per_seed = 3
max_total_related_events = 10
```

Recommended relation weights:

| Relation type | Weight |
| --- | ---: |
| `preference_update` | 1.00 |
| `fact_correction` | 1.00 |
| `fact_refinement` | 0.95 |
| `conflict` | 0.90 |
| `same_topic_continuation` | 0.85 |
| `background_context` | 0.65 |
| `duplicate` | 0.30 |

`unrelated` relations must not expand.

### 11.3 Fact Resolution

Before projecting final cards, apply FactRevision:

```text
supersede:
  old fact becomes historical
  new fact becomes current

refine:
  prefer refined fact
  preserve old fact as provenance

confirm:
  boost confidence or importance

contradict:
  include both facts with conflict marker

deprecate:
  suppress old fact from default current-fact cards
```

If retrieval directly hits an old event, fact resolution must still surface the
newer superseding fact when one exists.

Example:

```text
Event A says run_after_turns drives memory rebuild.
Event B says run_after_turns is compatibility metadata and closed events are stable.
Query hits Event A.
Relation expansion finds Event B.
Fact resolution marks Event B's facts as current and Event A's facts as history.
```

### 11.4 Card Projection Policy

Related events should not all be expanded at full depth.

Initial policy:

| Event role | Default projection |
| --- | --- |
| Direct seed event | normal event projection |
| Related update event | fact delta plus summary |
| Related background event | summary or stub |
| Related conflict event | paired conflicting facts plus summaries |
| Duplicate event | suppress raw context, keep provenance if needed |

Assembly should know why each card exists:

```text
direct_retrieval
relation_expansion
fact_revision_current
conflict_context
historical_provenance
```

## 12. TUI And Inspector Requirements

Inspector should expose relation-aware traces:

```text
MemoryEvent
  direct score
  relation-expanded score
  relation path
  fact revisions applied
  current vs historical facts
```

TUI/HITL should show:

- related events as explicit secondary context
- "included because it updates Event A" labels
- fact lifecycle badges: `current`, `superseded`, `refined`, `conflict`
- relation confidence and review status
- review actions for `requires_review` relation/fact updates

The primary HITL UI should not hide direct-vs-related provenance.

## 13. Configuration

Recommended config additions:

```yaml
memory:
  segmentation:
    closed_event_policy: stable
    lookahead_turns: 2
    allow_runtime_closed_event_repair: false

  relations:
    enabled: true
    candidate_top_k: 8
    llm_top_k: 3
    weak_threshold: 0.55
    llm_threshold: 0.72
    auto_apply_threshold: 0.86
    summary_similarity_weight: 0.65
    tag_overlap_weight: 0.25
    structured_overlap_weight: 0.10
    max_relation_hops: 1
    max_related_events_per_seed: 3
    max_total_related_events: 10
```

Open question: whether `memory.relations.enabled` should default to `true`
immediately. Safer rollout is:

```text
stable closed events: enabled by default after tests
relation detection: default true in ctxpress.full.yaml, guarded in generic example
auto fact supersede: default false until TUI review support exists
```

## 14. Migration Strategy

### 14.1 Schema Migration

Add tables:

```text
memory_event_relations
fact_revisions
```

Add indexes:

```text
relations by source_event_id
relations by target_event_id
relations by session_id/status
fact_revisions by old_fact_id
fact_revisions by new_fact_id
```

### 14.2 Existing MemoryEvents

Existing closed MemoryEvents should be treated as stable at migration time.

Optional backfill command:

```text
ctxpress memory backfill-relations --session <id>
```

Backfill should create relation candidates and verified relations, but must not
rewrite event membership.

### 14.3 Existing Facts

Existing facts stay active until a FactRevision changes lifecycle state.

If an old fact is superseded:

```text
status = superseded
superseded_by = new_fact_id
```

The original fact remains queryable as history/provenance.

## 15. Implementation Plan

### Phase 1: Stable Closed Event Builder

Change runtime MemoryEvent construction:

```text
process session tail, not full mutable session
keep closed events immutable
allow only open/provisional tail to change
```

Expected tests:

- closed event turn membership does not change after new turns arrive
- accepted boundary remains sticky
- rejected finalized edge remains stable unless explicit repair is requested
- open/provisional tail can still split before closure

### Phase 2: Relation And Revision Models

Add dataclasses, SQLite persistence, and store methods for:

- `MemoryEventRelation`
- `FactRevision`

Expected tests:

- write/list/get relation
- write/list revisions by old/new fact
- relation status transitions
- migrations preserve existing DBs

### Phase 3: Deterministic Relation Candidate Scorer

Implement candidate scoring:

```text
summary cosine
IDF tag overlap
structured overlap
weighted score
thresholding
```

Expected tests:

- rare shared tags outrank generic shared tags
- low score creates no candidate
- weak score persists candidate without LLM
- high score queues LLM relation judgment

### Phase 4: LLM Relation Judgment And FactRevision

Implement structured LLM call and coercion:

- relation type
- confidence
- fact updates
- new facts
- review status

Expected tests:

- preference update supersedes old fact
- refinement creates new fact linked to old fact
- conflict requires review and does not auto-supersede
- unrelated candidate is rejected
- invalid LLM JSON falls back safely

### Phase 5: Relation-Aware Retrieval

Integrate relation expansion and fact resolution into retrieval:

```text
seed events
-> related events
-> resolved facts
-> projected cards
```

Expected tests:

- query hitting old event surfaces newer superseding fact
- relation expansion is bounded by hop and count limits
- duplicate relation suppresses redundant raw context
- conflict relation includes both facts with trace
- retrieval trace records direct and related provenance

### Phase 6: TUI/Inspector Surfacing

Expose relation and fact lifecycle state:

- relation path in pipeline inspector
- fact badges in HITL cards
- review state for low-confidence updates

Expected tests:

- TUI DTO includes relation provenance
- render output distinguishes direct vs related context
- review-required relation does not auto-apply in draft

## 16. Acceptance Criteria

1. Routine RequestEnd memory builds never mutate closed event membership.
2. A newly closed event can create verified relations to prior closed events.
3. Related events are not merged.
4. FactRevision can mark old facts historical while preserving provenance.
5. Retrieval that directly hits an old event can surface a newer current fact.
6. Retrieval traces explain relation expansion and fact resolution.
7. TUI/HITL can display why related context was included.
8. Full-session repair remains explicit and opt-in.

## 17. Example

Event A:

```text
summary:
  ctxpress memory uses run_after_turns to trigger rebuilds and may rescan
  session turns.

facts:
  F1: run_after_turns is the primary memory build trigger.
  F2: closed MemoryEvents may be changed by later full-session rescans.
```

Event B closes later:

```text
summary:
  ctxpress should stop full rescans. Closed MemoryEvents stay stable, while
  EventRelation and FactRevision handle long-term memory evolution.

facts:
  F3: closed MemoryEvent membership must not be silently modified.
  F4: run_after_turns is compatibility/maturity metadata, not the main rebuild trigger.
```

Deterministic scoring:

```text
summary_cosine = 0.84
idf_tag_overlap = 0.71
structured_overlap = 1.00

relation_score =
  0.65 * 0.84
+ 0.25 * 0.71
+ 0.10 * 1.00
= 0.8235
```

LLM judgment:

```json
{
  "relation_type": "fact_refinement",
  "confidence": 0.88,
  "direction": "newer_updates_prior",
  "fact_updates": [
    {
      "old_fact_id": "F1",
      "operation": "supersede",
      "new_fact_id": "F4",
      "confidence": 0.86
    },
    {
      "old_fact_id": "F2",
      "operation": "supersede",
      "new_fact_id": "F3",
      "confidence": 0.87
    }
  ],
  "requires_review": false
}
```

Future query:

```text
How should ctxpress design MemoryEvent triggering and closed-event stability?
```

Retrieval behavior:

```text
direct recall may hit Event A
relation expansion finds Event B
fact resolution marks F3/F4 current and F1/F2 historical
assembly includes Event B facts plus Event A provenance stub
```

The model sees:

```text
Current facts:
- closed MemoryEvent membership must not be silently modified.
- run_after_turns is compatibility/maturity metadata, not the main rebuild trigger.

Historical context:
- an earlier design used run_after_turns and full-session rescans, but it was
  superseded by the later stable-event design.
```

## 18. Open Questions

1. Should relation detection run across conversations in the same persisted
   session, or stay conversation-scoped in V1?
2. Should high-confidence `supersede` auto-apply before TUI review exists?
3. Should EventSummary refresh create a new summary version or update the same
   `summary_id` with generation metadata?
4. How should relation detection account for subagent child sessions?
5. Should MemoryThread be introduced immediately, or only after EventRelation
   retrieval proves useful?
6. What is the right UI affordance for fact conflicts: badge, review queue, or
   explicit paired card?

