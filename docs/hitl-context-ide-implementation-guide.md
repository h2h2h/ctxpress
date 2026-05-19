# HITL Context IDE Implementation Guide

> Purpose: execution guide for a long-running `/goal` coding agent that will
> implement the HITL Context IDE described in
> [`hitl-assembly-ux-plan.md`](hitl-assembly-ux-plan.md).
>
> This is an implementation companion, not a replacement for the UX plan. The UX
> plan defines the product and compiler semantics. This guide defines work order,
> code ownership, acceptance criteria, and validation expectations.

## 1. Goal

Implement HITL as a Context IDE:

```text
Available Context -> Context Draft -> Compile Preview -> Release
```

The user operates on concrete logical cards:

```text
Fact item
Semantic Segment item: summary | full
Tool Cluster item
Source Span item
```

The compiler deterministically turns those selections into a provider-valid
physical payload while preserving chronology and cache by default.

## 2. Required Reading

Before reading and implementation, switch to the dedicated goal branch:

```bash
git switch -c codex/hitl-context-ide
```

If `codex/hitl-context-ide` already exists, use:

```bash
git switch codex/hitl-context-ide
```

Do not run this full implementation goal on `codex/tui-full`, `main`, or another
unrelated branch unless the user explicitly instructs otherwise.

At goal start, read in order:

```text
AGENTS.md
AGENTS.override.md
docs/agents/architecture-agent.md
docs/agents/tui-agent.md
docs/hitl-assembly-ux-plan.md
docs/hitl-context-ide-implementation-guide.md
docs/context-observation-compression-assembly-design.md
docs/assembly-lego-editor-design.md
docs/rfc/0005-contract-freeze-architecture-tui.md
docs/rfc/0006-m6-semantic-feedback-staged-plans.md
docs/tui-user-guide.md
docs/research/virtual-context-comparison.md
```

Then inspect the current code before editing:

```text
ctxpress/blocks/model.py
ctxpress/blocks/grouper.py
ctxpress/blocks/compact.py
ctxpress/blocks/segmenter.py
ctxpress/blocks/summary_scheduler.py
ctxpress/blocks/summarizer.py
ctxpress/feedback/model.py
ctxpress/recipe/model.py
ctxpress/recipe/materializer.py
ctxpress/recipe/apply.py
ctxpress/recipe/cache.py
ctxpress/store/sqlite.py
ctxpress/web/routes.py
ctxpress/tui/client.py
ctxpress/tui/state.py
ctxpress/tui/render.py
ctxpress/tui/fixtures.py
tests/test_segmenter.py
tests/test_summary_scheduler.py
tests/test_recipe_model.py
tests/test_recipe_apply.py
tests/test_recipe_cache.py
tests/test_web_routes.py
tests/test_tui.py
```

## 3. Current State

The repo already has a working block-level HITL Assembly Editor:

```text
TUI local draft state
block depth/pin/omit/reset
draft preview
edited release body
block diff overlay
pagination
inspector rewrite visibility
semantic candidate and staged plan foundations
```

The new work should not erase that functionality at the start. It should evolve
or bridge it toward the Context IDE.

Existing useful backend pieces:

```text
Atom / CompactGroup / Segment models
Fallback compact grouping
LLM Segmenter fallback
SummaryScheduler with async RequestEnd lifecycle and budget
SemanticCandidate / SemanticBlock persistence
Recipe / AssemblyPlan / AssemblyItem compatibility layer
MaterializedPayload deterministic wrapper
Cache frontier analysis
HITL hold/preview/release routes
TUI state/render/client architecture
```

Main gaps:

```text
LogicalContextDraft and DraftSelection DTOs
Context Card collection builder
Segment/tool/source/fact card resolution
Structured LLM Fact extraction and fact lifecycle updates
Segment-level enrichment and extractive summary fallback
ProviderGraph and safe manifest insertion
materialize_logical_draft_payload()
BudgetEstimate and context_window_exceeded errors
Context IDE TUI panels and actions
Release path for compiled logical draft payloads
Tests for the new logical/compiler path
```

V1 implementation status on the `codex/hitl-context-ide` branch:

```text
ctxpress/hitl/ contains the logical draft model, card read model, provider graph,
manifest materializer, extractive fallback, and deterministic compiler.

The backend serves:
GET  /_api/tui/hitl-context/{request_id}
POST /_api/tui/hitl-context/{request_id}/draft
POST /_api/tui/hitl-context/{request_id}/compile
POST /_api/tui/hitl-context/{request_id}/release

The TUI fetches the Context IDE DTO, renders Available Context / Context Draft /
Compile Preview, and can add/remove cards, compile, and release the compiled
logical draft. Existing block-level HITL routes and TUI controls remain as a
compatibility layer.
```

## 4. Non-Negotiable Behavior

These constraints override implementation convenience:

```text
Transparent mode remains byte-identical unless auto/HITL rewrite is enabled.
Layer 0 raw payloads remain recoverable and are never overwritten.
The compiler/materializer does not call an LLM.
The proxy request hot path does not wait on LLM enrichment.
Missing summaries, stale summaries, raw-unavailable, and fallback states are explicit.
Facts selected by the user are hard includes; if they do not fit, compile errors.
Rules or extractive fallbacks must not create user-visible Fact cards.
Fact cards come only from structured LLM extraction or human-confirmed artifacts.
The compiler does not silently drop selected cards.
The compiler does not silently switch cache_safe to balanced/freeform.
Tool clusters are provider-safe groups, not arbitrary tool_result snippets.
TUI render functions perform no I/O.
Existing block-level HITL behavior stays working until intentionally replaced.
```

## 5. Target Architecture

### 5.1 Read Model

The Context IDE read model is:

```text
HitlContextIdeDto
  card_collections
  available_cards
  draft
  compile_result
  global_map
```

Collections are only entry points:

```text
Facts(n)
Summaries(n)
Tools(n)
Sources(n)
```

The concrete user units are:

```text
Fact item
Semantic Segment item
Tool Cluster item
Source Span item
```

### 5.2 Draft Model

The draft stores semantic choices, not atom rewrite instructions:

```text
LogicalContextDraft
  draft_id
  request_id
  base_request_id
  mode: cache_safe | balanced | freeform
  selections: DraftSelection[]
  constraints

DraftSelection
  selection_id
  card_id
  card_kind: fact | segment | tool_cluster | source_span
  action: add | remove
  representation: summary | full | null
  priority: hard
  source_refs
  created_at
```

V1 mapping:

```text
Fact item -> add, representation=null
Segment summary -> add, representation=summary
Segment full -> add, representation=full
Tool cluster -> add, representation=null
Source span -> add, representation=null
```

### 5.3 Compiler

The compiler pipeline:

```text
DraftSelection
  -> ResolvedCard
  -> PhysicalRepresentation
  -> ManifestPlan / provider-safe full groups
  -> MaterializedPayload
  -> CompileResult
```

Default mode is `cache_safe`:

```text
preserve original chronology
preserve cache frontier prefix
insert manifest after frontier and before current user when safe
fail with hints rather than making hidden tradeoffs
```

### 5.4 Manifest

V1 synthetic context goes through a Context Manifest:

```text
Fact item -> Manifest Facts section
Segment(summary) -> Manifest Summaries section
Source span -> Manifest Sources section or appendix part
Segment(full) -> original covered turns/atoms kept full
Tool cluster -> original provider-safe tool chain kept full
```

The preferred insertion slot:

```text
after cache frontier
before current user
at full message/exchange boundary
outside system/tools
outside tool chains
```

Fallback:

```text
prepend manifest to current user content
```

If the fallback is unsafe for the provider format, compile must fail.

## 6. Implementation Phases

These phases are work order, not stopping points. A `/goal` agent must continue
until the full acceptance checklist is complete.

### Phase 0: Goal Ledger and Baseline

Initialize `.codex-goal/` from templates and create a checklist before code
changes.

Confirm the working branch is `codex/hitl-context-ide` or another explicit
user-approved goal branch before implementation starts.

Checklist rows must include at least:

```text
R1 Context card read model
R2 LogicalContextDraft DTO and state
R3 BudgetEstimate live/compiled values
R4 Segment summary/fallback availability
R5 ToolCluster safe grouping
R6 ProviderGraph and safe insertion slots
R7 V1 manifest materializer
R8 compile error/hint semantics
R9 Context IDE TUI panels/actions
R10 release path for compiled draft
R11 compatibility with existing block HITL
R12 tests and smoke evidence
R13 LLM-only structured Fact Card generation
R14 Fact lifecycle updates: same_as, supersedes, contradicts, related_to
```

Record current baseline test results in `.codex-goal/evidence.md`.

### Phase 1: Domain and DTO Contracts

Add or update dataclasses/types for:

```text
CardCollectionDto
ContextCardDto
LogicalContextDraft
DraftSelection
ResolvedCard
PhysicalRepresentation
BudgetEstimate
CompileResult
CompilerHint
ManifestSection
ManifestPlan
ProviderGraph
ToolCluster
FactRecord
FactLink
FactRelationResult
```

Suggested locations:

```text
ctxpress/hitl/model.py
ctxpress/hitl/cards.py
ctxpress/hitl/compiler.py
ctxpress/hitl/provider_graph.py
ctxpress/hitl/manifest.py
```

Keep existing `ctxpress/recipe/*` compatibility intact. Do not move legacy
Recipe code into HITL modules.

### Phase 2: Context Card Builder

Build cards from current persisted and derived data:

```text
Fact cards
  active/candidate structured Fact records from LLM extraction or human confirmation.
  Do not surface rule-derived facts as user-addable Fact cards.

Summary cards
  semantic segments with LLM summary or extractive fallback.

Tool cards
  provider-safe ToolCluster groups associated back to segment ids.

Source cards
  source spans or file-path span groups, not whole files by default.
```

Start with deterministic card generation. Retrieval ranking can be basic at
first, but card identity and source refs must be stable.

### Phase 3: Segment Enrichment, Fact Extraction, and Summary Fallback

Implement enough enrichment to make Summary cards understandable:

```text
committed/frozen segment -> LLM summary when provider is configured and budget allows
LLM unavailable/error/timeout -> extractive fallback
summary_status: llm_ready | llm_pending | llm_failed | extractive_fallback
```

Fallback requirements:

```text
topic label from keywords, paths, symbols, tool names, explicit user goals
3-6 representative bullets
roughly 200-500 tokens
source refs always included
assistant process chatter and raw long tool output down-ranked
```

Do not make embeddings or external vector models required for V1.

Implement enough fact enrichment to make Fact cards trustworthy:

```text
committed/frozen segment -> LLM structured fact extraction when provider is configured and budget allows
LLM unavailable/error/timeout -> Fact collection shows pending/unavailable, not rule-generated facts
fact extractor output -> FactRecord candidates with source refs
candidate facts -> relation/update pass before becoming active/current inventory
```

When ctxpress is running in an interactive terminal and an in-process LLM
compaction call is awaited, show a Rich `Status` spinner so the user can see that
summary/fact enrichment is still in progress. Do not add this spinner to the
compiler/materializer path, because compile preview remains deterministic and
LLM-free.

Suggested fact types:

```text
preference
decision
constraint
project_state
task_state
memory
```

Suggested fact statuses:

```text
candidate
active
superseded
conflict
rejected
```

Fact update should be explicit and provenance-preserving:

```text
same_as       merge provenance; keep one current fact
supersedes    mark old fact superseded_by new fact
contradicts   keep both and expose a HITL conflict hint
related_to    link only
unrelated     activate as a new fact
```

Use a small related-fact candidate set before asking an LLM relation checker:

```text
structured key overlap: subject / verb / object / fact_type
SQLite FTS or BM25 over `what` and source summaries
optional embedding similarity if an external embedding provider is configured
```

The first implementation may store structured payloads in the existing
semantic-artifact tables if that keeps migration small, but the schema must not
collapse facts to opaque text. If existing tables cannot cleanly represent
status, provenance, and fact links, add a small `FactRecord` / `FactLink` storage
layer.

### Phase 4: Budget and Compile Preview

Implement deterministic live and compiled budget estimates:

```text
target_window
  - minimum_safe_tokens
  - selected_context_delta
  = remaining_tokens
```

On overflow:

```text
status: error
code: context_window_exceeded
include largest selected cards
include suggested user actions
do not drop selected cards
do not switch modes
```

### Phase 5: ProviderGraph and Manifest Materializer

Implement provider-safe materialization:

```text
build provider graph
identify protected ranges
identify cache frontier
identify tool_use/tool_result links
find safe manifest slot
insert manifest or prepend to current user
validate provider shape
emit MaterializedPayload plus card lineage
```

Tests must cover OpenAI-chat and Anthropic-shaped payloads where existing
format helpers support them.

### Phase 6: API Endpoints

Add Context IDE endpoints without breaking existing routes:

```text
GET  /_api/tui/hitl-context/{request_id}
POST /_api/tui/hitl-context/{request_id}/draft
POST /_api/tui/hitl-context/{request_id}/compile
POST /_api/tui/hitl-context/{request_id}/release
```

Existing block-level endpoints should remain until the new flow is proven:

```text
GET  /_api/tui/hitl-review/{request_id}
POST /_api/hitl/{request_id}/preview
POST /_api/hitl/{request_id}/release
```

If both systems coexist, clearly mark old block-level routes as compatibility
paths in code comments and docs.

### Phase 7: TUI Context IDE

Evolve the HITL screen toward:

```text
Available Context
Context Draft
Compile Preview
```

Minimum V1 interactions:

```text
open collection
select concrete card
add/remove fact
add segment as summary/full
add/remove tool cluster
add/remove source span
show live budget estimate
show compile errors/hints
preview compile
release compiled draft
```

Keep rendering pure. Backend calls go through client/state action methods.

### Phase 8: Release Integration

Release must forward the compiled logical draft payload, not a stale block-level
body. Requirements:

```text
compile before release or require a fresh successful compile result
release uses the compiled materialized payload/plan
fallback transparent remains explicit
failed compile preserves local draft
failed release preserves local draft
old block-level release tests continue to pass until intentionally retired
```

### Phase 9: Polish and Migration

After the end-to-end path works:

```text
update docs/tui-user-guide.md
update docs/README.md if reading paths change
update docs/assembly-lego-editor-design.md to mark compatibility status
remove obsolete UI affordances only when replacement is tested
add migration notes if persistence schema changes
```

## 7. Test Plan

Add focused tests as features land. The initial V1 landed as combined test
modules rather than one file per row:

```text
tests/test_hitl_context_ide.py
  draft parsing, cards, provider graph, manifest materialization, compiler,
  overflow, extractive fallback, provider safety, proxy compiled-payload path

tests/test_semantic_enrichment.py or dedicated fact tests
  LLM-only fact surfacing, no rule facts in Fact Card inventory,
  structured fact parsing, supersession/conflict lifecycle, provenance retention

tests/test_hitl_context_ide_routes.py
  GET context, POST draft, POST compile, POST release, error bodies

tests/test_tui.py
  Context IDE navigation, selection state, render budget/hints, release body

tests/test_sqlite_store.py
  recipe materialized_payload round-trip
```

Run targeted tests while developing. Before completion, run at least:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
```

If frontend TypeScript/API types change, also run:

```bash
cd frontend && npm run typecheck
cd frontend && npm run build
```

Run smoke validation and record evidence:

```text
ctxpress tui --demo shows Context IDE fixture state.
live backend with no pending HITL renders an empty state.
hold-next + one live request shows available cards, draft, compile preview.
user can add a fact/summary/source or tool cluster, compile, and release.
overflow shows context_window_exceeded with hints.
tool chain conflict shows a structured compiler error.
```

## 8. Completion Criteria

The goal is complete only when all are true:

```text
1. HITL Context IDE read model exists and is served by backend API.
2. LogicalContextDraft selections replace atom-depth editing as the primary new flow.
3. Available Context uses Facts, Summaries, Tools, and Sources collections.
4. Fact cards are LLM/human structured facts only; rule-derived facts are not
   user-addable.
5. Fact lifecycle handles same_as, supersedes, contradicts, and related_to with
   provenance.
6. Summary cards have LLM summaries or extractive fallback with explicit status.
7. ToolCluster is the Tool Card unit and provider-safe grouping is validated.
8. The compiler supports cache_safe mode with live budget estimates.
9. Context Manifest materialization works in provider-safe slots or current-user fallback.
10. Overflow and provider/schema conflicts return structured errors and hints.
11. TUI can add/remove V1 card types, compile, inspect hints, and release.
12. Existing transparent proxy behavior and legacy HITL compatibility tests pass.
13. Docs and user guide reflect the new Context IDE flow.
14. `.codex-goal/checklist.md` maps every requirement to artifact and verification.
```

Do not mark the `/goal` complete because only the backend model, only the TUI
screen, or only manifest insertion works. Completion is end-to-end.

## 9. Suggested First Implementation Slice

Start with the smallest end-to-end vertical slice:

```text
one LLM/human Fact card + one Segment summary card
LogicalContextDraft with selections
cache_safe BudgetEstimate
manifest insertion before current user
compile preview endpoint
TUI fixture/render for Available Context / Draft / Compile Preview
tests for model, compiler, route, render
```

Then expand:

```text
Source spans
Tool clusters
provider graph conflict detection
release integration
summary fallback
live enrichment
balanced/freeform previews
```

This order gives useful evidence early without pretending the full goal is done.
