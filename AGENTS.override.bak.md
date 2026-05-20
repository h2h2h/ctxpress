# AGENTS.override.md · HITL Context IDE Goal Overlay

This override is for the upcoming long-running `/goal` implementation of the
HITL Context IDE. It supplements `AGENTS.md`; if there is a conflict,
`AGENTS.md` wins unless the user explicitly changes the goal.

Use this file only for the HITL Context IDE rewrite. Do not apply it to generic
bugfixes, release work, or unrelated TUI polish.

## Goal Identity

The active objective is:

```text
Implement HITL as a Context IDE.

Users operate on concrete logical cards:
  Fact item
  Semantic Segment item: summary | full
  Tool Cluster item
  Source Span item

ctxpress compiles the LogicalContextDraft into a provider-valid physical
payload using cache_safe mode by default.
```

This is an end-to-end goal. Do not stop after only backend models, only a read
API, only a TUI mockup, or only manifest insertion.

## Branch Requirement

Before implementation, work on a dedicated branch:

```text
codex/hitl-context-ide
```

If the branch does not exist, create it from the current integration baseline
before code changes. If it already exists, switch to it. Do not run the full
HITL Context IDE `/goal` directly on `codex/tui-full`, `main`, or another
unrelated branch unless the user explicitly says to.

Record the branch switch in `.codex-goal/progress.md` and keep the branch name
visible in status updates.

## Required Reading

At goal start, read in order:

```text
AGENTS.md
AGENTS.override.md
docs/agents/architecture-agent.md
docs/agents/tui-agent.md
docs/agents/contract-first.md
docs/00-vision.md
docs/01-architecture.md
docs/hitl-assembly-ux-plan.md
docs/hitl-context-ide-implementation-guide.md
docs/context-observation-compression-assembly-design.md
docs/assembly-lego-editor-design.md
docs/rfc/0005-contract-freeze-architecture-tui.md
docs/rfc/0006-m6-semantic-feedback-staged-plans.md
docs/research/virtual-context-comparison.md
docs/tui-user-guide.md
```

Then inspect the code modules listed in
`docs/hitl-context-ide-implementation-guide.md` before editing.

## Goal Ledger

Initialize `.codex-goal/` from `docs/agents/templates/` before substantive code
changes if it does not already exist.

The checklist must include requirements for:

```text
context card read model
LogicalContextDraft and DraftSelection
BudgetEstimate and overflow handling
LLM-only structured Fact generation
Fact lifecycle updates and provenance
segment summary readiness and extractive fallback
ToolCluster grouping and segment association
ProviderGraph and safe manifest slots
Context Manifest materialization
compiler errors and hints
Context IDE TUI panels/actions
compiled logical draft release path
legacy HITL and transparent proxy compatibility
tests and smoke evidence
```

Every checklist row must map to:

```text
requirement
source document
artifact path
verification command or manual smoke
status
```

## Product Decisions Already Made

Treat these as accepted decisions unless the user explicitly reopens them:

```text
1. Card collections are progressive-disclosure entry points.
2. Users operate on concrete small cards inside each collection.
3. Fact add/remove is simple; selected facts are hard includes.
4. Semantic Segment supports only summary/full/remove in V1.
5. Tool Card unit is ToolCluster; no tool summary mode in V1.
6. Source Card unit is source span or file-path span group, not whole file.
7. Compiler detects conflicts and returns hints; UI does not pre-block every case.
8. Compile modes are cache_safe, balanced, and freeform.
9. cache_safe is the default and preserves chronology/cache first.
10. Context Manifest is the V1 synthetic context carrier.
11. Manifest is inserted after cache frontier and before current user when safe.
12. If no safe slot exists, V1 may prepend manifest to current user content.
13. Compiler never silently drops selected cards or switches modes.
14. Overflow returns context_window_exceeded plus suggested user choices.
15. LLM enrichment is async/on-demand and never part of compiler/materializer.
16. Fact cards are produced only by structured LLM extraction or human
    confirmation; rule/extractive fallbacks must not surface as user-addable
    facts.
17. Fact updates preserve lifecycle and provenance: same_as merges,
    supersedes marks old facts stale, contradicts creates a conflict, and
    related_to links without replacement.
```

## Architecture Rules

New code should make the logical/physical boundary explicit:

```text
LogicalContextDraft
  user intent

ResolvedCard
  source refs, atom refs, synthetic text, constraints

PhysicalRepresentation
  manifest entry, full original atoms, provider-safe tool chain, source span

ManifestPlan
  selected synthetic context package and insertion plan

CompileResult
  materialized preview, budget, cache impact, timeline, card lineage, hints
```

Suggested new package:

```text
ctxpress/hitl/
  model.py
  cards.py
  compiler.py
  manifest.py
  provider_graph.py
  summary_fallback.py
```

Do not move or break existing `ctxpress/recipe/*` compatibility code. The new
logical compiler may reuse existing `MaterializedPayload`, token counters,
cache analyzers, and recipe/materializer validation helpers.

## Compiler Rules

The compiler is deterministic:

```text
no LLM calls
no network calls
no provider calls
no hidden mode switch
no hidden card dropping
```

In `cache_safe` mode:

```text
preserve original conversation order
preserve system/tools/current user
preserve cache frontier prefix
prefer manifest after frontier and before current user
fail with hints if selected context cannot fit safely
```

Budget model:

```text
target_window
  - minimum_safe_tokens
  - selected_context_delta
  = remaining_tokens
```

Provider safety model:

```text
build ProviderGraph before materialization
identify protected ranges
identify cache frontier
identify tool_use/tool_result links
identify safe insertion slots
validate before release
```

ToolCluster rules:

```text
never keep orphan tool_result
never keep tool_use without required tool_result
never insert manifest between tool_use and tool_result
fail if an independently selected ToolCluster cannot be made provider-safe
```

## Enrichment Rules

Semantic enrichment is background/supporting infrastructure:

```text
RequestEnd may update semantic units and segment state.
Committed/frozen segments may queue LLM summaries.
HITL opening or collection expansion may queue missing summaries.
LLM failure must not make the UI unusable.
```

Extractive fallback is required:

```text
topic label from keywords, paths, symbols, tool names, user goal sentences
3-6 representative bullets
roughly 200-500 tokens
always source-backed
status: extractive_fallback
compiler warning when used
```

Do not add mandatory embedding/vector-model dependencies for V1.

Fact enrichment has a stricter rule than summary enrichment:

```text
committed/frozen segment may queue LLM structured fact extraction
LLM unavailable/error/timeout -> Fact collection shows pending/unavailable
rules/regex/TF-IDF/BM25 must not create user-visible Fact cards
new fact candidates must run relation/update checks before active inventory
```

If an in-process LLM enrichment call is awaited from an interactive terminal,
wrap the await in a Rich `Status` spinner. Keep the compiler/materializer path
LLM-free and spinner-free.

Fact records should remain structured:

```text
subject, verb, object, what, fact_type, status, confidence, importance,
source_segment_id, source_turn_ids, source_refs, created_at, updated_at
```

Fact relation/update handling:

```text
same_as       merge provenance
supersedes    mark old fact superseded_by new fact
contradicts   keep both and return a HITL conflict hint
related_to    link without replacement
```

## API Rules

Add Context IDE endpoints without breaking existing block-level routes:

```text
GET  /_api/tui/hitl-context/{request_id}
POST /_api/tui/hitl-context/{request_id}/draft
POST /_api/tui/hitl-context/{request_id}/compile
POST /_api/tui/hitl-context/{request_id}/release
```

Existing compatibility routes remain valid during migration:

```text
GET  /_api/tui/hitl-review/{request_id}
POST /_api/hitl/{request_id}/preview
POST /_api/hitl/{request_id}/release
POST /_api/hitl/{request_id}/use-auto
POST /_api/hitl/{request_id}/cancel
```

If an old route is kept only for compatibility, document that in code or docs.

## TUI Rules

The target HITL screen shape is:

```text
Available Context
Context Draft
Compile Preview
```

Minimum V1 actions:

```text
open Facts/Summaries/Tools/Sources collection
add/remove Fact item
add Segment as summary/full
add/remove ToolCluster
add/remove SourceSpan
show live budget estimate
show compile errors and hints
compile preview
release compiled draft
```

Rendering rules:

```text
draw/render functions perform no I/O
state/client methods own backend calls
demo fixtures must include success, overflow, missing summary/fallback, and tool conflict
small terminal layouts must remain usable
```

## Testing Requirements

Add tests proportional to each change. Expected new or expanded test areas:

```text
card collection builder
logical draft parsing and state
budget estimate and overflow errors
provider graph and safe insertion slots
tool chain grouping validation
manifest materialization and lineage
Context IDE routes
TUI state transitions and render output
release compiled draft path
legacy block HITL compatibility
transparent proxy regression
```

Before completing the goal, run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
```

If frontend API types or Web UI behavior change, also run:

```bash
cd frontend && npm run typecheck
cd frontend && npm run build
```

Record all validation in `.codex-goal/evidence.md`.

## Completion Definition

The goal is complete only when:

```text
1. Backend serves HITL Context IDE DTOs.
2. LogicalContextDraft is the primary new HITL draft model.
3. Context cards exist for Facts, Summaries, Tools, and Sources.
4. Fact cards are structured LLM/human facts only; no rule-derived fact cards.
5. Fact lifecycle handles merge, supersession, conflict, and related links with
   provenance.
6. Summary cards are understandable via LLM summary or extractive fallback.
7. Compiler supports cache_safe mode with live budget and overflow hints.
8. Context Manifest materializes safely or errors with hints.
9. ToolCluster safety is validated.
10. TUI can edit a logical draft and show compile preview.
11. Release forwards the compiled logical draft payload.
12. Existing transparent behavior and compatibility HITL tests pass.
13. Docs/user guide are current.
14. `.codex-goal/checklist.md` is complete with evidence.
```

Do not call `update_goal(status="complete")` until every item is complete or the
user explicitly accepts a documented deferral.
