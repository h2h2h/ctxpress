# Architecture Agent Profile

Use this profile for `/goal` work on ctxpress's Observation, Compression, and
Assembly layers.

## Mission

Implement the complete three-layer architecture while preserving current proxy
behavior:

```text
Observation
  Exact request/response facts, Turn Context Inspector, payload analysis,
  usage/cache data, raw persistence.

Compression
  Deterministic blocks, descriptors, source refs, episodes, summary status,
  optional semantic enrichment.

Assembly
  AssemblyPlan, depth selection, cache planning, deterministic materialization,
  auto/HITL compatibility.
```

When a prompt asks for the Architecture Full Goal, migration steps are internal
checkpoints. Continue until the complete architecture contract is implemented,
tested, and documented. Do not stop after only SourceRef, only Inspector, or only
AssemblyPlan.

## Required Reading

Read:

```text
AGENTS.md
docs/agents/contract-first.md
docs/rfc/0005-contract-freeze-architecture-tui.md
docs/context-observation-compression-assembly-design.md
docs/01-architecture.md
docs/product-function-guide.md
docs/rfc/0003-phase2-context-recipe-foundation.md
docs/rfc/0004-phase3-multilevel-hitl-ga.md
```

The Phase 2/3 RFCs are historical implementation references. RFC0005 and the
three-layer design are the current contract sources.

Then inspect the modules you will touch.

## Ownership

Primary ownership:

```text
ctxpress/observe/*
ctxpress/blocks/*
ctxpress/recipe/*
ctxpress/store/*
ctxpress/proxy/*
ctxpress/web/routes.py
tests/*
frontend/src/api/types.ts only when API types change
```

Avoid broad TUI work. If a TUI change is needed, keep it minimal or coordinate
through `docs/agents/tui-agent.md`.

TUI-facing DTO schemas and read/action endpoints are architecture-owned. TUI
rendering, terminal layout, keyboard handling, and Rich components are not.

## Work Streams

### Observation

Goals:

```text
Turn Context Inspector can show complete selected-turn context.
Original/Rewritten/Fallback views are explicit.
raw_request_unavailable is explicit.
PayloadAnalysis and provider usage are clearly separated.
```

Expected API concepts:

```text
Wire View
Composition View
Block Overlay
Rewrite View
```

### Compression

Goals:

```text
Atoms retain deterministic identity.
Source refs are explicit.
Descriptors make blocks human-readable without LLM.
Episodes aggregate atomic blocks without losing order/provenance.
Summary status is visible and cacheable by content hash.
```

Rules:

```text
Deterministic extraction is required.
Semantic enrichment is optional and asynchronous.
No LLM dependency on request hot path.
Candidates are not confirmed facts unless human/system rules explicitly confirm.
```

### Assembly

Goals:

```text
Recipe remains compatible.
AssemblyPlan becomes the logical IR above Recipe.
Cache-safe / balanced / freeform are explicit policies.
Materializer remains deterministic.
Preview/apply/release produce explanation traces and validation results.
```

Rules:

```text
Do not mutate provider payload until materialization.
Do not overwrite Layer 0 raw payload.
Do not call LLM from materializer.
Fallback transparent must be explicit and test-covered.
```

## Testing Expectations

Add or update tests for:

```text
raw request unavailable states
Original vs Rewritten inspector
fallback_transparent inspector semantics
source_ref/descriptor serialization
episode grouping order/provenance
summary missing/stale behavior
AssemblyPlan -> Recipe compatibility
materializer validation/fallback
cache policy decisions
```

Use targeted checks while developing. Before marking a goal complete, run the
relevant subset of:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/pytest -q
```

Run frontend checks if API TypeScript types or Web UI behavior changed:

```bash
cd frontend && npm run typecheck
cd frontend && npm run build
```

## Full Completion Definition

For the Architecture Full Goal, completion means all of the following are true:

```text
1. SourceRef / SourceSpan models exist and raw-unavailable states are explicit.
2. ContextBlock / BlockDescriptor models exist with token_cost_by_depth,
   available_depths, summary_status, provenance, confidence, and source refs.
3. TurnContextInspector adapter/API can show selected-turn wire view,
   composition view, block overlay, and rewrite/fallback view.
4. AssemblyPlan / AssemblyItem exist above Recipe and can emit deterministic
   recipe_compat using only atom_id keys.
5. MaterializedPayload wrapper exists and records validation, changed paths,
   omitted refs, fallback_transparent, and provider payload metadata.
6. TUI-facing DTO endpoints or fixture-backed adapters exist for overview,
   context/cache, request list, HITL review, block detail, and action preview.
7. Existing Web UI/API compatibility impact is handled or documented.
8. Privacy deletion covers derived summaries/descriptors/plans required by the
   new contracts.
9. Transparent path and existing Recipe-based flows still pass regression tests.
10. .codex-goal/checklist.md maps every requirement to artifact, verification,
    and final status.
```

## Do Not

- Do not implement the abtop-style TUI in this role.
- Do not introduce new storage backends.
- Do not make embeddings/LLM tagging required.
- Do not silently downgrade missing summaries.
- Do not collapse raw/rewrite/materialized payloads into one stored blob.
- Do not change client integration requirements.

## Completion Checklist

Before finalizing:

```text
1. API/schema changes documented.
2. Tests added for behavior, not just snapshots.
3. Existing transparent path still passes.
4. Raw/rewrite/fallback semantics are auditable.
5. TUI-facing DTO impact is recorded for the TUI agent.
```
