# Goal Durable Memory

Facts, constraints, and context that must survive compaction or new sessions.

## User Constraints

- Use architecture role rules from `docs/agents/architecture-agent.md` and
  contract-first boundary rules from `docs/agents/contract-first.md`.
- RFC0005 is the current frozen contract source for Architecture/TUI boundaries.
- Historical Phase 2/3 RFCs are compatibility references, not the new source of
  truth when they conflict with RFC0005.
- Do not stop at migration slices; this goal is complete only when the full
  architecture checklist is satisfied.
- Do not implement the abtop-style TUI renderer in this goal.

## Project Facts

- Current branch was created from `codex/architecture-tui-base` as
  `codex/architecture-full`.
- Current strategic architecture has Observation, Compression, Assembly, and
  future TUI surfaces sharing backend contracts.
- Existing `Recipe.block_levels` keys must remain `atom_id` keys while Recipe is
  the compatibility layer.
- Layer 0 raw request data is the recovery source for full depth and must never
  be overwritten by rewrites, summaries, descriptors, plans, or materialized
  payloads.
- Missing states that must be explicit include `raw_request_unavailable`,
  `summary_missing`, `summary_stale`, `rewrite_unavailable`,
  `fallback_transparent`, and `cache_risk_unknown`.

## Current Baseline

- `.codex-goal/` did not exist at goal start and has been initialized from the
  repository templates.
- Required documents have been read in the requested order before code changes.
- Architecture contract implementation is complete in the current worktree:
  SourceRef/SourceSpan, ContextBlock/BlockDescriptor, TurnContextInspector,
  AssemblyPlan/RecipeCompat, MaterializedPayload, TUI DTO endpoints, and SQLite
  v4 derived artifact cleanup are implemented and tested.
- Acceptance remediation fixed the three P2 gaps: unavailable action-preview
  depths are explicit rejected previews, AssemblyPlan `omit` is native rather
  than `L4_STUB`, and TUI HITL review summary statuses are read without queuing
  LLM summary work.
- Final validation evidence is recorded in `.codex-goal/evidence.md`.
