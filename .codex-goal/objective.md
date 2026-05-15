# Goal Objective

## Original Goal

Architecture Full Goal for ctxpress.

Start from `codex/architecture-tui-base`, create or use
`codex/architecture-full`, and fully implement the Observation / Compression /
Assembly contracts needed by RFC0005 and the future TUI.

Required implementation scope:

- SourceRef / SourceSpan models and raw_request_unavailable handling.
- ContextBlock / BlockDescriptor models with source refs, token_cost_by_depth,
  available_depths, summary_status, provenance, confidence, protected state,
  cache risk, selected depth, and rationale.
- TurnContextInspector adapter and API/read model covering wire view,
  composition view, block overlay, and rewrite/fallback view.
- AssemblyPlan / AssemblyItem above current Recipe, including recipe_compat that
  keeps atom_id keys.
- MaterializedPayload wrapper for deterministic provider payload compilation,
  validation, changed paths, omitted refs, fallback_transparent, and metadata.
- TUI-facing DTOs/endpoints or adapters for overview, context/cache, request
  list, HITL review, block detail, and action preview.
- Persistence/privacy fixes required by the contracts, including derived summary
  and descriptor cleanup when sessions are deleted.
- Backward-compatible Web UI/API behavior unless explicitly documented.

Hard constraints:

- Transparent mode remains byte-identical unless rewrite is explicitly enabled.
- Layer 0 raw request is never overwritten.
- Materializer/compiler does not call LLM.
- Proxy request hot path defaults to 0 extra LLM calls.
- Missing raw/summary/rewrite/cache-risk states are explicit.
- Current Recipe-based flows continue to work.
- Do not implement the abtop-style TUI renderer in this goal.
- Initialize and maintain `.codex-goal/` from `docs/agents/templates/`.
- Every checklist requirement must map to artifact, verification, and status.

## Deliverables

- Architecture contract models and adapters in Observation, Compression, and
  Assembly modules.
- Stable API or adapter DTOs for RFC0005 TUI read/action shapes.
- Persistence and privacy cleanup support for new derived artifacts.
- Backward-compatible current Web UI/API behavior.
- Focused regression tests plus broader validation before completion.
- Current `.codex-goal/` checklist, progress, decisions, and evidence.

## Acceptance Criteria

- Every requirement in `checklist.md` is complete or explicitly accepted by the
  user.
- Required validation has been run or explicitly explained.
- `progress.md`, `decisions.md`, and `evidence.md` are current.
