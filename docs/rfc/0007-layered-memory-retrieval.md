---
rfc_id: RFC-0007
title: Layered Memory Retrieval With Turn-Level Reranking
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-22
last_updated: 2026-05-22
decision_date:
---

# RFC 0007: Layered Memory Retrieval With Turn-Level Reranking

## 1. Overview

This RFC proposes a refactor of ctxpress memory retrieval from an event-only
retrieval and assembly pipeline into a layered retrieval pipeline:

```text
MemoryEvent coarse recall
-> MemoryEvent rerank
-> CanonicalTurn rerank inside Top-K events
-> turn/fact/tool/source card projection
-> budget-aware assembly
```

The goal is to preserve the ES-Mem-inspired strengths already present in
ctxpress while avoiding the current coarse-granularity behavior where every
asset derived from a high-scoring `MemoryEvent` inherits the same score and can
crowd out more relevant turns from lower-ranked events.

Expected outcome: retrieval still uses `MemoryEvent` as the semantic episode
boundary, but assembly operates primarily over scored `CanonicalTurn` and
turn-attached evidence candidates.

## 2. Background And Context

Current ctxpress memory retrieval follows the ES-Mem pattern:

```text
query embedding
-> scan BoundaryAnchor embeddings
-> expand around hit event indexes
-> rerank candidate MemoryEvents by EventSummary similarity
-> return Top-K MemoryEvents
-> project each event into cards
-> greedy assembly
```

Important current code locations:

| Area | Current file |
| --- | --- |
| Memory models | `ctxpress/memory/models.py` |
| Event construction | `ctxpress/memory/segmentation.py` |
| Event retrieval | `ctxpress/retrieval/service.py` |
| Card projection | `ctxpress/assembly/projection.py` |
| Greedy assembly | `ctxpress/assembly/greedy.py` |
| Materialization | `ctxpress/assembly/materializer.py` |

Current `MemoryEvent` storage is already layered:

```text
MemoryEvent
  summary_id
  boundary_anchor_id
  raw_context_ref_id

RawEventContextRef
  canonical_turn_ids
  source_refs
  atom_ids
  payload_refs
```

`CanonicalTurn` currently stores normalized fields:

```text
user_text
assistant_text
tool_outline
source_refs
content_hash
metadata
```

The full canonical event text currently materialized from a `MemoryEvent` is a
concatenation of its canonical turns with `User`, `Assistant`, and compact
`Tools` lines. It is not the complete original provider payload.

Related references:

| Reference | Notes |
| --- | --- |
| `docs/es-mem-algorithms-for-ctxpress.md` | Existing mapping of ES-Mem algorithms to ctxpress |
| `docs/memory-retrieval-assembly-architecture.md` | Existing retrieval/assembly architecture draft |
| `/Users/huangzhenghao/Documents/论文/ES-Mem.pdf` | ES-Mem source paper |
| `/Users/huangzhenghao/repo-analyses/virtual-context-20260430/VC_CORE_MECHANISMS_WALKTHROUGH.md` | virtual-context walkthrough |
| `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context` | Reference implementation for tag/segment retrieval and budgeted assembly |

## 3. Problem Statement

The current retrieval unit is `MemoryEvent`. A `MemoryEvent` may contain many
`CanonicalTurn`s. After event-level retrieval, projected cards inherit the same
event score:

```text
event:{event_id}
fact:{fact_id}
tool_cluster:{event_id}
source_span:{event_id}:{source_ref}
```

This creates three observable issues:

1. A high-scoring event can promote low-relevance turns, facts, tool outlines,
   and source spans merely because they belong to that event.
2. A lower-scoring event can contain one highly relevant turn that is omitted or
   downgraded because all children of the higher-scoring event are processed
   first.
3. Event-level tool clusters are too broad after turn-level intent has been
   identified. A selected turn usually needs its own compact tool evidence, not
   all tool evidence from the containing event.

Impact of not solving:

```text
larger context injections
lower precision under tight budgets
less explainable retrieval traces
more accidental tool/source noise in assembly
weaker HITL controls because cards are too coarse
```

## 4. Goals

1. Preserve ES-Mem-style `MemoryEvent` recall as the coarse search layer.
2. Add a fine-grained rerank layer over `CanonicalTurn`s inside Top-K events.
3. Make assembly score turn/fact/tool/source candidates by their own relevance,
   not only by inherited parent event score.
4. Treat tool and file-path evidence as typed, gated boosts instead of raw
   lexical noise.
5. Keep request-path assembly deterministic. No LLM calls during assembly.
6. Expose retrieval trace in a form the Inspector and TUI can explain.

## 5. Non-Goals

This RFC does not propose replacing dynamic event segmentation.

This RFC does not propose a fully flat turn index across all history as the
primary retrieval path.

This RFC does not require tool outputs to be restored as executable provider
tool messages. Historical tool evidence should be injected as context unless a
later provider-safe restoration contract explicitly allows otherwise.

This RFC does not define final production weights for every scoring signal.
Initial weights are specified to guide implementation and tests; they should be
treated as configurable.

This RFC does not redesign HITL UX. It defines the retrieval and candidate
contract that HITL can render.

## 6. Evaluation Criteria

| Criterion | Priority | Measurement |
| --- | --- | --- |
| Retrieval precision | High | Selected turns should match the user query more closely than whole-event selection in targeted queries |
| Budget efficiency | High | Fewer irrelevant turns/tool outlines included under the same token budget |
| Traceability | High | Inspector can show event recall, turn rerank, and assembly decisions |
| Latency | High | Request path remains bounded; no LLM calls in retrieval/assembly hot path |
| Data-model stability | Medium | Existing `MemoryEvent` records remain valid |
| Tool evidence safety | High | Historical tool data is not over-expanded or injected as live tool calls |
| Implementation effort | Medium | Can land in phases with existing tests passing |

## 7. Options Analysis

### Option 1: Keep Event-Only Retrieval

**Description**: Keep current ES-Mem-like retrieval and assembly. Top-K
`MemoryEvent`s are projected into event/fact/tool/source cards, and all cards
inherit parent event score.

**Advantages**:

- Lowest implementation effort.
- Existing tests and TUI flows remain mostly unchanged.
- Event-level trace is simple to explain.

**Disadvantages**:

- Retrieval granularity remains too coarse for large events.
- Low-relevance child assets inherit high event scores.
- Tool clusters remain event-scoped and can include unrelated tool evidence.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Retrieval precision | Low | Precision depends on event boundary quality and event size |
| Budget efficiency | Low | Full event text can include many irrelevant turns |
| Traceability | Medium | Event trace is clear, but child selection is not well justified |
| Latency | High | No additional scoring layer |
| Data-model stability | High | No schema change |
| Tool evidence safety | Medium | Tool evidence is compact but too broad |
| Implementation effort | High | No work |

**Effort Estimate**: None.

**Risk Assessment**: Main risk is continuing to build downstream assembly logic
around a coarse retrieval unit.

### Option 2: Layered Event Recall Plus Turn-Level Reranking

**Description**: Preserve event-level recall, then expand Top-K events into
`CanonicalTurn` candidates. Rerank turns using a 3-signal RRF score and a weak
parent-event prior. Project turn-attached facts, tools, and source evidence for
assembly.

**Advantages**:

- Keeps existing ES-Mem dynamic segmentation and event indexes.
- Improves precision for targeted queries within large events.
- Provides a natural bridge to HITL cards and Inspector trace.
- Can be implemented in phases using existing `TurnTopicSignal` embeddings.

**Disadvantages**:

- Adds scoring complexity and more traces to maintain.
- Requires new card kinds or projection conventions.
- Requires careful gating for tool/path evidence to avoid noise.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Retrieval precision | High | Turns receive independent scores inside recalled events |
| Budget efficiency | High | Assembly can include only the most relevant turns/evidence |
| Traceability | High | Event and turn layers can be shown separately |
| Latency | Medium | Adds local scoring over Top-K event turns |
| Data-model stability | Medium | Can start with current models, but benefits from `TurnSummary` later |
| Tool evidence safety | High | Tool evidence can be gated and turn-scoped |
| Implementation effort | Medium | Requires retriever, projection, planner, materializer, and tests |

**Effort Estimate**: Medium. Can land as a series of compatible slices.

**Risk Assessment**: Main risk is over-tuning scoring before enough retrieval
examples exist. Mitigation: make weights configurable and emit trace data.

### Option 3: Flat Turn Retrieval Across All History

**Description**: Build a global index over all `CanonicalTurn`s and retrieve
turns directly, without using `MemoryEvent` recall as the first stage.

**Advantages**:

- Simplest scoring unit for assembly.
- Avoids event-level over-inclusion.
- Can catch relevant turns even when event recall fails.

**Disadvantages**:

- Discards useful event-boundary structure.
- Larger search space on long histories.
- More likely to retrieve isolated turns without enough surrounding context.
- Requires a more complete global turn index before it works well.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Retrieval precision | Medium | Good for exact targeted queries, weaker for episodic context |
| Budget efficiency | High | Selects small units |
| Traceability | Medium | Simpler unit, weaker episodic explanation |
| Latency | Medium/Low | Depends on index size |
| Data-model stability | Medium | Requires durable turn indexes |
| Tool evidence safety | Medium | Still needs evidence gating |
| Implementation effort | Medium/High | Requires new global retrieval path |

**Effort Estimate**: Medium to high.

**Risk Assessment**: Main risk is losing ES-Mem's boundary-anchor advantage and
making retrieval brittle for questions about an episode rather than a phrase.

### Option 4: Tag-First Retrieval Like virtual-context

**Description**: Introduce a durable tag layer and retrieve tags/segments using
IDF overlap, BM25, and embedding RRF, then assemble retrieved segments.

**Advantages**:

- Proven pattern in virtual-context.
- RRF across heterogeneous signals is robust.
- Active-topic skipping and greedy budget fill are well understood.

**Disadvantages**:

- Requires adding or migrating to a tag vocabulary system.
- Tags are not equivalent to ES-Mem event boundaries.
- Larger conceptual shift than necessary for current ctxpress memory model.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Retrieval precision | Medium/High | Strong when tag vocabulary is mature |
| Budget efficiency | Medium | Depends on segment granularity |
| Traceability | High | Tag-level traces are explainable |
| Latency | Medium | Depends on tagger/index implementation |
| Data-model stability | Low/Medium | Requires new indexing layer |
| Tool evidence safety | Medium | Still needs typed evidence handling |
| Implementation effort | High | Larger architectural shift |

**Effort Estimate**: High.

**Risk Assessment**: Main risk is building a parallel retrieval abstraction when
`MemoryEvent` already provides the coarse layer.

### Recommendation

Adopt Option 2: layered event recall plus turn-level reranking.

This option preserves the current ES-Mem-inspired architecture while adding the
missing fine-grained selection layer needed for ctxpress assembly. It also lets
ctxpress borrow virtual-context's useful retrieval pattern, especially
multi-signal RRF and budget-aware fill, without replacing the memory model with
a tag-first design.

Accepted trade-offs:

- More scoring complexity in exchange for higher precision.
- Additional trace data in exchange for explainability.
- Initial use of approximate turn signals until `TurnSummary` and chunk
  embeddings are added.

## 8. Proposed Architecture

### 8.1 Retrieval Flow

```mermaid
flowchart TD
  Query["Current canonical user query"] --> EventRetrieval["Event retrieval<br/>BoundaryAnchor scan<br/>interval expansion<br/>EventSummary fusion"]

  EventRetrieval --> TopEvents["Top-K MemoryEvents"]
  TopEvents --> ExpandTurns["Expand RawEventContextRef.canonical_turn_ids"]
  ExpandTurns --> TurnPool["CanonicalTurn candidate pool"]

  TurnPool --> Semantic["Signal 1: semantic"]
  TurnPool --> Lexical["Signal 2: lexical"]
  TurnPool --> Evidence["Signal 3: typed evidence"]

  Semantic --> RRF["RRF fusion<br/>weak parent-event prior"]
  Lexical --> RRF
  Evidence --> RRF

  RRF --> Project["Project turn/fact/tool/source cards"]
  Project --> Assembly["Budget-aware assembly"]
```

### 8.2 Candidate Pool

The fine rerank candidate pool is:

```text
all CanonicalTurns whose turn_id appears in RawEventContextRef.canonical_turn_ids
for the Top-K retrieved MemoryEvents
```

Initial filters:

```text
exclude turns already present in protected recent raw context
exclude turns whose content_hash/index artifacts are stale
dedupe turns shared by multiple event versions
respect conversation_id filter when provided
```

Each candidate should carry:

```text
turn_id
event_id
turn_index
timestamp
user_text
assistant_text
tool_outline
source_refs
parent_event_score
parent_event_rank
event_summary_id
boundary_anchor_ids
token_cost_by_depth
```

## 9. Turn-Level Scoring

### 9.1 Signals

Turn scoring should use three ranking signals and RRF fusion.

```text
semantic signal
lexical signal
typed evidence signal
```

The parent `MemoryEvent` score is a weak prior, not a full signal. The event
score narrows the candidate pool and mildly influences final ordering, but it
must not cause every child of one event to outrank every child of another event.

### 9.2 Semantic Signal

Purpose: answer "is this turn about the same thing as the query?"

Initial available inputs:

```text
TurnTopicSignal.topic_text
TurnTopicSignal.embedding_ref
CanonicalTurn user_text / assistant_text / tool_outline fallback text
```

Future inputs:

```text
TurnSummary.text
TurnSummary.embedding_ref
CanonicalTurnChunkEmbedding rows
```

Scoring rule:

```text
semantic_score(turn) =
  max(
    cos(query_embedding, turn_summary_embedding),
    cos(query_embedding, turn_topic_signal_embedding),
    max_cos(query_embedding, turn_chunk_embeddings)
  )
```

Missing inputs are ignored. If all semantic inputs are missing, the turn does
not participate in the semantic ranking.

### 9.3 Lexical Signal

Purpose: catch exact terms, error strings, API names, class names, and phrases
that embeddings may blur.

Default lexical corpus:

```text
turn_summary
TurnTopicSignal.topic_text
CanonicalTurn.user_text
CanonicalTurn.assistant_text
short fact text linked to this turn
short error/result snippets linked to this turn, when already extracted
```

Lexical should not blindly include raw tool names or full file paths as ordinary
text. Common coding-session tokens such as `Read`, `Edit`, `Bash`, `src`,
`test`, `pytest`, and `components` can dominate BM25 if untreated.

Recommended BM25 field weights:

| Field | Relative weight |
| --- | --- |
| user_text | 1.2 |
| assistant_text | 1.0 |
| turn_summary | 1.4 |
| topic_text | 1.0 |
| linked fact text | 1.3 |
| extracted error/result snippet | 1.2 |

Tool names and file paths should be handled by the typed evidence signal unless
they also appear naturally in user/assistant text.

### 9.4 Typed Evidence Signal

Purpose: answer "does this turn contain the specific evidence type the query is
asking for?"

Evidence is gated by query intent. It should be inactive or very low weight for
general conceptual queries.

Evidence intent examples:

| Query cue | Evidence enabled |
| --- | --- |
| mentions exact path or filename | path evidence |
| asks about diff, implementation, file change | path/source evidence |
| asks about command, test, error, logs, tool output | tool evidence |
| asks about decision, constraint, preference | fact evidence |
| asks broad conceptual question | evidence disabled or low weight |

Evidence sub-scores:

```text
fact_score(turn)
tool_score(turn)
path_score(turn)
source_score(turn)
```

Fact evidence:

```text
match query terms/entities against FactRecord.what/subject/object
only facts linked by source_turn_ids or source_refs contribute to that turn
confidence and importance are tie-breakers or small boosts
```

Tool evidence:

```text
tool name match alone is weak
command/executable match is medium
tool result error line / exit code / failing test / stack frame is strong
generic tool names are stoplisted or heavily downweighted
```

Path evidence:

```text
exact path match > basename match > suffix match > directory token match
common directory tokens receive little or no boost
path evidence activates only when query contains path-like or symbol-like cues
```

Example:

```text
Query:
  "InspectorDrawer 里 forwarded-original diff 当时怎么实现的？"

turn-11:
  user/assistant mention forwarded-original diff
  tool evidence includes frontend/src/components/InspectorDrawer.tsx
  result: semantic high, lexical high, path evidence high

turn-12:
  only ran pytest tests/test_tui.py
  result: tool name/test token alone should not outrank turn-11

turn-13:
  discusses retrieval strategy and ran rg MemoryEvent
  result: relevant only if query is about retrieval, not because rg was used
```

### 9.5 RRF Fusion

For each signal, rank candidates by descending signal score. Candidates missing
from a signal receive a penalty rank.

```text
rrf(turn) =
  w_semantic * 1 / (k + rank_semantic(turn) + 1)
+ w_lexical  * 1 / (k + rank_lexical(turn) + 1)
+ w_evidence * 1 / (k + rank_evidence(turn) + 1)
```

Initial defaults:

```text
k = 60
w_semantic = 0.55
w_lexical = 0.30
w_evidence = 0.15
```

When evidence is disabled by query intent:

```text
w_semantic = 0.65
w_lexical = 0.35
w_evidence = 0.00
```

### 9.6 Parent Event Prior

Normalize `rrf(turn)` and parent event score to `[0, 1]` inside the current
candidate set.

```text
final_turn_score(turn) =
  0.85 * norm_rrf(turn)
+ 0.15 * norm_parent_event_score(turn)
```

The prior weight must remain low enough that a highly relevant turn from event-1
can outrank a weakly relevant turn from event-2 even if event-2 has the highest
event score.

### 9.7 Neighbor Smoothing

Selected turns may pull in immediate neighbors when the neighbor is needed for
coherence.

Recommended initial rule:

```text
if turn t is selected full
and t-1 or t+1 is in the same MemoryEvent
and neighbor score >= neighbor_threshold
then include neighbor as summary/preview before considering full
```

Neighbor smoothing must not expand to the full event by default.

## 10. Candidate Projection

### 10.1 New Card Kinds

Add or emulate these projected candidate kinds:

| Card kind | Origin | Purpose | Depths |
| --- | --- | --- | --- |
| `turn` | `CanonicalTurn` | Primary fine-grained context unit | `full -> summary -> preview -> stub -> omit` |
| `fact` | `FactRecord` linked to selected/retrieved turns | Stable claims and decisions | `full -> stub -> omit` |
| `tool_evidence` or turn-scoped `tool_cluster` | tool evidence linked to one or more selected turns | Historical tool evidence | `full -> outline -> stub -> omit` |
| `source_span` | source refs/spans linked to selected turns | Raw evidence pointer | `preview -> stub -> omit`, `full` only when restorable |
| `event` | `MemoryEvent` summary | Orientation/context for a group of selected turns | `summary -> preview -> stub -> omit` by default |

Existing `event:{event_id}` full rendering should remain available for
debugging and fallback, but it should not be the default richest representation
for automatic assembly once turn cards exist.

### 10.2 Score Assignment

Projected scores should be item-specific:

```text
turn card:
  retrieval_score = final_turn_score

fact card:
  retrieval_score = max(final_turn_score for linked source_turn_ids)
                  + small fact confidence/importance boost

tool evidence card:
  retrieval_score = max(final_turn_score for linked turn ids)
                  + gated tool evidence boost

source span card:
  retrieval_score = max(final_turn_score for linked turn ids)
                  + gated source/path evidence boost

event summary card:
  retrieval_score = parent_event_score
                  + coverage/orientation boost if any child turns selected
```

No projected card should inherit parent event score as its only score.

## 11. Tool Evidence Handling

### 11.1 Current Behavior

Current `CanonicalTurn` does not inline complete tool payloads into
`user_text` or `assistant_text`. It stores a compact `tool_outline` extracted
from `tool_use` and `tool_result` blocks, plus `source_refs` pointing back to
raw request paths.

Current event full materialization renders:

```text
Turn N
User: ...
Assistant: ...
Tools: <compact tool_outline>
```

Current event-level `tool_cluster:{event_id}` concatenates all tool outlines
from the event's turns.

### 11.2 Proposed Behavior

When a turn is selected:

```text
turn full:
  include user_text + assistant_text + compact tool_outline

turn summary:
  include turn summary and a compact tool hint if tool evidence exists

turn preview/stub:
  include short indication that tool evidence is available
```

Tool evidence should become turn-scoped:

```text
tool_evidence:{turn_id}
```

or, if keeping the existing kind for compatibility:

```text
tool_cluster:{turn_id}
```

Event-level tool clusters may still be useful when multiple selected turns from
the same event form a coherent tool chain. They should be constructed from
selected or high-scoring turns, not from every tool turn in the event.

### 11.3 Full Tool Payload Restoration

Initial implementation may continue using `tool_outline` only.

Later implementation should support restoring specific raw tool blocks through:

```text
CanonicalTurn.request_id
source_refs
source_spans
canonical_turns.raw_request_json
json_path
```

Restored tool payloads must be treated as historical context unless a separate
provider-safe contract explicitly states otherwise. The materializer must not
accidentally create live tool calls or broken `tool_use` / `tool_result` chains.

### 11.4 Tool Noise Controls

Tool/file evidence can improve precision for debugging and coding questions, but
it can introduce noise if treated as raw lexical text.

Controls:

```text
intent gate for tool/path evidence
stoplist generic tool names and common directories
exact path and error-line matches receive stronger boost than tool names
tool evidence budget cap
prefer outline/stub unless query asks for tool output or logs
```

## 12. Assembly Strategy

Assembly should remain deterministic and budget-aware.

Recommended order of responsibility:

```text
retrieval/rerank decides relevance
projection creates scored cards
planner applies budget, depth, and category constraints
materializer renders provider-safe context
```

### 12.1 Default Assembly Policy

1. Reserve protected budget for system messages, tools schema, current user
   message, recent protected turns, and provider overhead.
2. Group candidate cards by event for traceability, but sort globally by
   item-specific `retrieval_score`.
3. Insert a short event orientation summary for events with selected child turns
   when it fits budget.
4. Select high-scoring turn cards with richest depth that fits.
5. Add linked facts when compact and relevant.
6. Add tool evidence only when the query intent or selected turn score justifies
   it.
7. Add source spans primarily as appendix/debug evidence.
8. Downgrade or omit cards that exceed budget.

### 12.2 Category Caps

Initial caps should be configurable:

```text
turn context:      60-75% of memory assembly budget
facts:             10-20%
tool evidence:      0-20%, depending on query intent
source appendix:    0-10%
event summaries:    small fixed orientation budget
```

The purpose is to prevent a high-scoring event with many source/tool cards from
starving the actual turn content.

### 12.3 Event Summary Versus Full Turns

If only one or two turns from an event are selected full, the event summary can
be omitted or rendered as a compact orientation stub.

If many turns from the same event are selected, assembly may choose:

```text
event summary + top turns
```

instead of:

```text
all turns full
```

This prevents turn-level rerank from reconstituting a full event under another
name.

## 13. Data Model Changes

### 13.1 Required For MVP

MVP can use existing data:

```text
MemoryEvent
RawEventContextRef.canonical_turn_ids
CanonicalTurn
TurnTopicSignal
FactRecord.source_turn_ids/source_refs
EmbeddingRecord
```

This allows turn-level semantic scoring without adding a schema immediately.

### 13.2 Recommended Additions

Add `TurnSummary`:

```text
summary_id
turn_id
text
keywords
embedding_ref
summary_status
model
prompt_version
content_hash
created_at
```

Add turn chunk embeddings:

```text
turn_chunk_id
turn_id
chunk_index
side = user | assistant | tool | mixed
text
embedding_ref
content_hash
created_at
```

Add extracted tool evidence or a read model:

```text
tool_evidence_id
turn_id
request_id
tool_name
tool_use_id
kind = use | result | command | error | output
preview
source_ref
json_path
token_estimate
content_hash
created_at
```

These additions should be treated as derived indexes. The source of truth remains
the canonical turn and raw source material.

## 14. API And Trace Contract

`CandidateSet` metadata should identify the layered retriever:

```json
{
  "source": "es_mem_layered_turn_rerank",
  "card_projection": "memory_event_turn_assets_v1"
}
```

Retrieval trace should include:

```text
query hash and embedding model
event anchor hits
event summary scores
Top-K retrieved events
expanded turn ids
per-signal turn ranks/scores
final_turn_score
evidence gates enabled/disabled
projected card score derivation
```

Assembly trace should include:

```text
card_id
card_kind
origin_event_id
origin_turn_ids
retrieval_score
score_breakdown
selected depth
token cost
remaining budget before/after
blocked depths and reasons
category cap decisions
```

## 15. Implementation Plan

### Phase 1: Turn Candidate Rerank MVP

Scope:

```text
expand Top-K MemoryEvents to CanonicalTurns
score turns with TurnTopicSignal semantic similarity
add lexical scoring over user/assistant/topic text
add weak parent-event prior
emit trace
```

No schema change required if existing `TurnTopicSignal` is available.

Tests:

```text
event-2 high score does not force all event-2 turns above event-1 high lexical/semantic turn
missing TurnTopicSignal degrades gracefully
protected recent turns are skipped
trace includes turn scores
```

### Phase 2: Turn Cards And Planner Support

Scope:

```text
add/project `turn` cards
support turn depth order in GreedyAssemblyPlanner
keep event full as fallback/debug, not default auto richest depth
score fact/tool/source cards from linked turn scores
```

Tests:

```text
turn card full materializes user/assistant/tool_outline
fact score derives from linked turn score
tool evidence does not inherit whole-event score
budget downgrade works for turn cards
```

### Phase 3: Typed Evidence Signal

Scope:

```text
add query intent gates for fact/tool/path/source evidence
implement path and tool stoplists
add evidence score breakdown
add tool evidence budget cap
```

Tests:

```text
generic tool names do not dominate ranking
exact file path boosts the correct turn
pytest-only turn does not outrank target-file implementation turn
evidence disabled for broad conceptual query
```

### Phase 4: TurnSummary And Chunk Embeddings

Scope:

```text
add TurnSummary persistence
add turn chunk embeddings
update semantic signal to use max summary/topic/chunk similarity
backfill existing turns opportunistically
```

Tests:

```text
TurnSummary content_hash invalidation
chunk max similarity affects semantic rank
fallback to TurnTopicSignal when TurnSummary missing
```

### Phase 5: Tool Payload Restoration

Scope:

```text
extract tool evidence read model from raw_request_json/source refs
allow selected tool evidence full/outline/stub rendering
ensure historical tool evidence is not materialized as live provider tool calls
```

Tests:

```text
tool outline renders by default
full tool payload restores only specific source path
large tool output downgrades under budget
provider payload validation catches unsafe tool-chain restoration
```

### Phase 6: Inspector And TUI Trace

Scope:

```text
show Event Recall -> Turn Rerank -> Assembly stages
display signal breakdown per turn/card
surface evidence gate reasons
show selected/downgraded/omitted decisions
```

Tests:

```text
TUI fixtures include layered retrieval trace
rendering handles missing optional score fields
existing inspector views remain compatible
```

## 16. Rollback Strategy

The new retriever should be behind a config flag:

```yaml
memory:
  retrieval:
    strategy: event_only | layered_turn_rerank
```

Fallback behavior:

```text
if layered rerank fails:
  log fallback reason
  use existing event-only CandidateSet projection

if turn indexes missing:
  use event-only projection or semantic-only turn scoring, depending on available data

if typed evidence extraction fails:
  disable evidence signal and continue semantic+lexical scoring
```

No existing `MemoryEvent` records should require migration for Phase 1.

## 17. Acceptance Criteria

The refactor is acceptable when:

1. Top-K `MemoryEvent` retrieval remains available and traceable.
2. Top-K events are expanded into turn candidates.
3. Turn candidates receive item-specific scores.
4. A high event score alone does not cause all child cards to outrank a more
   relevant turn from another event.
5. Tool evidence is compact by default and gated before full expansion.
6. File path/tool signals do not dominate broad conceptual queries.
7. Assembly can materialize selected turn cards with compact tool outlines.
8. Inspector can show event recall, turn rerank, and assembly decisions.
9. Existing event-only retrieval can be restored by config.

## 18. Open Questions

1. What should the first production default be for `event_top_k` and maximum
   expanded turns per request?
2. Should fact retrieval remain constrained to Top-K events, or should there be
   a small independent global fact recall path?
3. Should `TurnSummary` be stored as a first-class model immediately, or should
   MVP use `TurnTopicSignal` until scoring value is proven?
4. What exact path/token stoplist should be used for coding sessions?
5. Should event orientation summaries be inserted before or after selected turn
   cards in final materialized context?
6. How much recent raw context should retrieval skip to avoid duplicates?
7. Which benchmark or golden trace set should be used to tune signal weights?

## 19. Decision Record

Status: DRAFT.

No final implementation decision has been recorded yet.

Recommended decision for review:

```text
Approve Option 2 as the target architecture.
Implement Phase 1 and Phase 2 behind a config flag.
Use emitted traces to tune signal weights before enabling by default.
```
