# Goal Decisions

Record design/product/implementation decisions that future turns must preserve.

## 2026-05-15 - RFC0005 Additive Contract Implementation

- Decision: Implement RFC0005 as additive models, adapters, DTO endpoints, and
  persistence support above the existing Atom/Segment/Recipe flows.
- Source: `docs/rfc/0005-contract-freeze-architecture-tui.md` sections 10-12
  and `docs/agents/architecture-agent.md` Full Completion Definition.
- Reason: Existing Web UI/API behavior must remain backward-compatible while
  TUI and architecture work converge on stable names and fallback states.
- Impact: Existing current endpoints are not removed; new contract read models
  and wrappers should bridge to current code.

## 2026-05-15 - Recipe Remains Atom-Keyed Compatibility Layer

- Decision: AssemblyPlan may reference logical blocks, but `recipe_compat` must
  resolve every item to `atom_id` keyed `Recipe.block_levels`.
- Source: `AGENTS.md`, `docs/01-architecture.md`, and RFC0005 compatibility
  rules.
- Reason: Saved recipes and current materializer flows depend on atom-keyed
  compatibility and must not be silently invalidated.
- Impact: Tests must cover AssemblyPlan to Recipe round trip using only atom IDs.

## 2026-05-15 - SQLite V4 Tracks Derived Contract Artifacts

- Decision: Add schema v4 tables for source refs/spans, context blocks,
  descriptors, summary cache refs, assembly plans/items, and materialized
  payload metadata.
- Source: RFC0005 persistence/privacy requirements and
  `docs/context-observation-compression-assembly-design.md` §11.1.
- Reason: Deleting a session must remove raw facts and derived artifacts rather
  than leaving summaries/descriptors/plans behind.
- Impact: Summary writes can now record `(session_id, block_id)` refs, and
  `delete_sessions()` cascades derived contract state plus unreferenced
  summary-cache rows.

## 2026-05-15 - Acceptance Remediation Contract Tightening

- Decision: Treat unavailable TUI action-preview target depths as explicit
  rejected previews with `status`, `code`, `requested_depth`, and
  `effective_depth`, rather than estimating against unavailable token costs.
- Decision: Keep `Depth.OMIT` out of `Recipe.block_levels`; native omit is
  applied only by `materialize_plan_payload()` using
  `recipe_compat.omitted_atom_ids`.
- Decision: The TUI HITL review DTO reads summary status from scheduler/status
  cache/store without calling `enqueue_on_demand()` or blocking on summaries.
- Source: Acceptance findings 1-3, `AGENTS.md` invariants, and
  `docs/01-architecture.md` §5.
- Reason: TUI/HITL estimates must match materializer behavior, saved Recipe
  compatibility must not lie about omit as stub, and summary state must be
  observable without adding hot-path LLM work.
- Impact: Frontend action-preview types are additive; legacy Recipe flows still
  use atom-keyed levels; unsafe/protected omit falls back transparent.
