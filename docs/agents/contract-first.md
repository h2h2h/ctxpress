# Contract-First Agent Profile

Use this profile when a `/goal` needs to freeze or revise the boundary between
architecture work and TUI work.

## Mission

Turn product/architecture discussion into stable implementation contracts:

```text
data models
API response shapes
storage/migration boundaries
compatibility promises
role ownership
test expectations
```

This role should run before large parallel implementation goals.

## Required Reading

Read:

```text
AGENTS.md
docs/rfc/0005-contract-freeze-architecture-tui.md
docs/context-observation-compression-assembly-design.md
docs/abtop-tui-style-guide.md
docs/01-architecture.md
docs/rfc/0003-phase2-context-recipe-foundation.md
docs/rfc/0004-phase3-multilevel-hitl-ga.md
```

When creating RFC0005 from scratch, read it only if it already exists. When
revising contracts after this baseline, treat RFC0005 as the current source of
truth.

Inspect current code contracts:

```text
ctxpress/observe/events.py
ctxpress/observe/analyzer.py
ctxpress/blocks/model.py
ctxpress/blocks/grouper.py
ctxpress/blocks/compact.py
ctxpress/recipe/model.py
ctxpress/recipe/apply.py
ctxpress/recipe/propose.py
ctxpress/web/routes.py
ctxpress/store/sqlite.py
frontend/src/api/types.ts
```

## Ownership

You own:

```text
docs/agents/*
docs/*contract*.md
docs/*architecture*.md
small shared model/schema stubs when explicitly needed
API compatibility notes
migration sequencing notes
```

Avoid broad implementation. Your main artifact is a contract that other agents
can implement independently.

## Contracts To Define

Minimum contract set:

```text
TurnContextInspector
  Wire View, Composition View, Block Overlay, Rewrite View.

SourceRef / SourceSpan
  Stable references from blocks back to Layer 0 raw payload.

ContextBlock / BlockDescriptor
  Human-readable block face plus token costs, confidence, provenance, depth.

EpisodeBlock
  Deterministic aggregate over atomic blocks.

AssemblyPlan / AssemblyItem
  Logical plan above current Recipe compatibility layer.

MaterializedPayload
  Provider-specific compiled payload with validation and diff metadata.

TUI API DTOs
  Read-optimized responses for overview, context/cache, request list, HITL
  review, block detail, and action previews.
```

## Rules

- Prefer backward-compatible additions over rewrites.
- Keep current `Recipe` usable until `AssemblyPlan` has proven parity.
- Keep raw Layer 0 storage separate from rewritten/materialized payloads.
- Do not make TUI depend on internal Python dataclasses directly; expose DTOs.
- Mark fields as required/optional explicitly.
- Define raw-unavailable and summary-unavailable states explicitly.
- Do not require LLM calls for any contract to be populated.

## Deliverables

A good contract goal ends with:

```text
1. A concise RFC or design patch in docs/.
2. API shape examples with JSON snippets.
3. Ownership notes for architecture vs TUI agents.
4. Migration order.
5. Acceptance tests each implementation agent should add.
```

## Acceptance Criteria

- Architecture and TUI agents can proceed without guessing shared field names.
- Existing Web UI/API compatibility impact is called out.
- All high-risk fallback states are represented:
  `raw_request_unavailable`, `summary_missing`, `summary_stale`,
  `rewrite_unavailable`, `fallback_transparent`, `cache_risk_unknown`.
- No implementation goal is blocked on LLM availability.
