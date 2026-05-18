# `/goal` Prompt Templates

Copy these templates when starting Codex `/goal` sessions.

Important: these are full-goal prompts. The agent should continue through the
internal checkpoints until the full completion definition is satisfied. It
should not return merely because one migration step, demo, or foundation slice
is complete.

## Contract Revision Goal

Use this only when the shared contracts need another revision before
implementation continues.

```text
/goal
You are the contract-first agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/contract-first.md
3. docs/rfc/0005-contract-freeze-architecture-tui.md
4. docs/context-observation-compression-assembly-design.md
5. docs/abtop-tui-style-guide.md

Objective:
Revise or extend the shared contracts needed by architecture and TUI work:
TurnContextInspector, SourceRef/SourceSpan, ContextBlock/BlockDescriptor,
AssemblyPlan/AssemblyItem, MaterializedPayload, and TUI DTOs.

Constraints:
- Do not implement broad backend or TUI features.
- Prefer docs and small schema/model stubs only when necessary.
- Preserve current Recipe compatibility.
- Represent raw_request_unavailable, summary_missing, summary_stale,
  rewrite_unavailable, fallback_transparent, and cache_risk_unknown explicitly.
- Initialize or update `.codex-goal/` from `docs/agents/templates/`.
- Every checklist requirement must map to artifact, verification, and status.

Deliverables:
- A concise RFC or RFC patch under docs/.
- JSON examples for changed API responses.
- Ownership notes for architecture vs TUI agents.
- Acceptance tests each implementation agent should add.
```

## Architecture Full Goal

Use this for the complete backend/contract implementation goal. Start from
`codex/architecture-tui-base` and usually work on `codex/architecture-full`.

```text
/goal
You are the architecture agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/architecture-agent.md
3. docs/agents/contract-first.md
4. docs/00-vision.md
5. docs/01-architecture.md
6. docs/rfc/0005-contract-freeze-architecture-tui.md
7. docs/context-observation-compression-assembly-design.md
8. docs/product-function-guide.md

Objective:
Fully implement the Observation / Compression / Assembly architecture contracts
needed by RFC0005 and the TUI. This is not a slice goal. Continue until the
complete architecture checklist is satisfied.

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
- Maintain `.codex-goal/checklist.md` using the template contract:
  requirement -> artifact -> verification -> status.

Completion:
- Satisfy `docs/agents/architecture-agent.md` Full Completion Definition.
- Run targeted tests during implementation.
- Before completion, run relevant ruff/pytest checks and frontend checks if API
  TypeScript types changed.
- Record commands, failures, fixes, and final evidence in `.codex-goal/evidence.md`.
- Do not call update_goal(status="complete") until every checklist row is
  complete or explicitly accepted as deferred by the user.
```

## TUI Full Goal

Use this after Architecture Full Goal has landed or the needed DTO fixtures and
live endpoints are available. Start from `codex/architecture-tui-base` plus the
architecture branch/merge, and usually work on `codex/tui-full`.

```text
/goal
You are the TUI agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/tui-agent.md
3. docs/agents/contract-first.md
4. docs/00-vision.md
5. docs/01-architecture.md
6. docs/rfc/0005-contract-freeze-architecture-tui.md
7. docs/context-observation-compression-assembly-design.md
8. docs/abtop-tui-style-guide.md

Also inspect abtop source files listed in docs/agents/tui-agent.md before making
rendering architecture choices.

Objective:
Fully implement the abtop-inspired ctxpress TUI using the default Python + Rich
stack. This is not a foundation-only or demo-only goal. Continue until the
complete TUI checklist is satisfied.

Required implementation scope:
- `ctxpress tui --demo` with stable fixture DTOs.
- `ctxpress tui` live mode connecting to a local ctxpress backend.
- TUI app state, polling/tick loop, pure render functions, action dispatcher,
  and keyboard modes.
- Header/footer, btop-style panels, theme, meters/sparklines, clipping, and
  responsive layout primitives.
- Overview with context/cache, traffic, compression, assembly, health, and
  requests panels.
- Turn Inspector with Wire / Blocks / Rewrite / Raw views.
- HITL Review with block list, block detail, budget/cache strip, preview, and
  backend-supported release/cancel/fallback actions with confirmation.
- Help, filter, view menu, config, and dangerous-action overlays.
- Desktop, compact desktop, narrow, and too-small layouts.
- Explicit rendering for raw_request_unavailable, summary_missing,
  summary_stale, rewrite_unavailable, fallback_transparent, cache_risk_unknown,
  store_unavailable, and upstream_error.

Hard constraints:
- Use Python + Rich unless the user explicitly approves a different stack.
- Do not use Textual.
- draw/render functions do no I/O, network, sleeps, database reads, or LLM calls.
- TUI consumes DTOs and does not depend on internal Python domain dataclasses.
- Do not casually change backend schemas; request or add minimal endpoints only
  when they match the frozen contracts.
- Dangerous actions require confirmation overlays.
- Maintain `.codex-goal/checklist.md` using the template contract:
  requirement -> artifact -> verification -> status.

Completion:
- Satisfy `docs/agents/tui-agent.md` Full Completion Definition.
- Run targeted tests for formatting/layout/state/action helpers.
- Run `ctxpress tui --demo` smoke.
- Run live TUI smoke against an empty backend and a backend with at least one
  captured request.
- Record commands, failures, fixes, screenshots/output, and final evidence in
  `.codex-goal/evidence.md`.
- Do not call update_goal(status="complete") until every checklist row is
  complete or explicitly accepted as deferred by the user.
```

## HITL Context IDE Goal

Use this for the full HITL rewrite discussed in
`docs/hitl-assembly-ux-plan.md`. This goal crosses backend, compiler, store/API,
and TUI work. It should usually run on a dedicated branch such as
`codex/hitl-context-ide`. Create or switch to that branch before implementation.

```text
/goal
You are the HITL Context IDE implementation agent for ctxpress.

Before changing code:
1. Confirm the worktree has no unrelated uncommitted changes.
2. Create or switch to the dedicated goal branch:
   - If missing: git switch -c codex/hitl-context-ide
   - If present:  git switch codex/hitl-context-ide
3. Do not implement this goal on codex/tui-full, main, or any unrelated branch
   unless the user explicitly approves a different branch.

Read, in order:
1. AGENTS.md
2. AGENTS.override.md
3. docs/agents/architecture-agent.md
4. docs/agents/tui-agent.md
5. docs/agents/contract-first.md
6. docs/00-vision.md
7. docs/01-architecture.md
8. docs/hitl-assembly-ux-plan.md
9. docs/hitl-context-ide-implementation-guide.md
10. docs/context-observation-compression-assembly-design.md
11. docs/assembly-lego-editor-design.md
12. docs/rfc/0005-contract-freeze-architecture-tui.md
13. docs/rfc/0006-m6-semantic-feedback-staged-plans.md
14. docs/research/virtual-context-comparison.md

Objective:
Fully implement HITL as a Context IDE. Users should operate on Fact items,
Semantic Segment items, Tool Cluster items, and Source Span items, edit a
LogicalContextDraft, see realtime cache_safe compile/budget feedback, and
release a provider-valid compiled payload.

Required implementation scope:
- Context card collections and concrete cards for Facts, Summaries, Tools, and
  Sources.
- LogicalContextDraft and DraftSelection models/DTOs with cache_safe,
  balanced, and freeform modes.
- Segment summary readiness and deterministic extractive fallback.
- ToolCluster grouping associated back to semantic segments.
- ProviderGraph, safe insertion slots, and tool chain validation.
- Context Manifest planning and materialize_logical_draft_payload().
- BudgetEstimate and context_window_exceeded compiler errors/hints.
- Backend endpoints for GET context, POST draft, POST compile, and POST release.
- TUI Available Context, Context Draft, and Compile Preview panels/actions.
- End-to-end release of the compiled logical draft.
- Compatibility with existing transparent proxy behavior and current block-level
  HITL routes while the migration is underway.

Hard constraints:
- Transparent mode remains byte-identical unless rewrite is explicitly enabled.
- The compiler/materializer is deterministic and never calls an LLM.
- Request hot path must not wait on LLM summary/fact generation.
- User-selected cards are not silently dropped, truncated, or mode-switched.
- cache_safe is the default compile mode and preserves chronology/cache first.
- Tool Cluster is a provider-safe group; never keep orphan tool_use/tool_result.
- TUI render functions perform no I/O and consume DTOs only.
- Initialize or update `.codex-goal/` from templates.
- Maintain `.codex-goal/checklist.md` using requirement -> artifact ->
  verification -> status.

Verification:
- Add/update backend tests for cards, draft parsing, compiler budget,
  ProviderGraph, manifest materialization, routes, and release behavior.
- Add/update TUI tests for collection navigation, draft selections, budget/hints,
  compile preview, and release body.
- Run targeted tests during implementation.
- Before completion, run `.venv/bin/ruff check ctxpress/ tests/`,
  `.venv/bin/ruff format --check ctxpress/ tests/`, and `.venv/bin/pytest -q`
  unless the user explicitly accepts a narrower validation set with evidence.
- Record commands, failures, fixes, and smoke evidence in `.codex-goal/evidence.md`.

Completion:
The goal is complete only when the user can arm HITL, open the TUI Context IDE,
select concrete Facts/Summaries/Tools/Sources, compile with budget/cache/schema
feedback, resolve compiler errors, release the compiled draft, and observe the
upstream payload or explicit fallback. Do not call update_goal(status="complete")
until every checklist row is complete or explicitly accepted as deferred.
```

## HITL Assembly Lego Editor Goal

```text
/goal
You are the TUI/assembly editor agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/tui-agent.md
3. docs/assembly-lego-editor-design.md
4. docs/context-observation-compression-assembly-design.md
5. docs/rfc/0005-contract-freeze-architecture-tui.md
6. docs/tui-user-guide.md

Objective:
Implement the missing block-by-block HITL Assembly Editor so the user can
assemble context like Lego blocks from the TUI. This is not a mockup,
foundation-only, or docs-only goal. Continue until the editor can modify,
preview, and release an edited draft plan.

Required implementation scope:
- Local HITL draft state keyed by request/plan.
- Block-level depth changes for full, summary, preview, metadata, stub, and
  omit where available.
- Pin/unpin and omit/restore actions with visible dirty state.
- Reuse backend/materializer safety semantics: protected blocks, missing
  summary, raw unavailable, and unsafe omit must be rejected or degraded
  explicitly.
- Aggregate draft preview using the existing HITL preview route or a minimal
  additive endpoint.
- Release must submit the edited draft body, including block_levels,
  pinned_atoms, and operations. It must not silently release an unedited empty
  body when the user has draft changes.
- UI must show draft token delta, cache risk, preview status, changed count,
  and release confirmation based on the edited draft.
- Demo fixtures must include dirty draft and rejected-action examples.
- Tests must cover state reducer behavior, client request bodies, render output,
  backend preview/release validation, and failure preservation of local draft.

Hard constraints:
- Render/draw functions still perform no I/O.
- TUI consumes DTOs; keep backend changes additive and contract-shaped.
- Materializer remains deterministic and never calls an LLM.
- Request hot path must not wait on summary generation.
- Do not claim full Lego assembly is complete until release actually sends and
  applies user-edited block-level choices.

Completion:
- User can arm HITL, open TUI, select a pending request, change at least one
  block depth, preview the draft, and release it.
- The upstream payload reflects the edited draft or shows an explicit validated
  fallback.
- Run targeted TUI/backend tests, ruff check/format, demo smoke, and a live
  smoke with one held request where edited draft release succeeds.
- Record evidence in `.codex-goal/evidence.md`.
- Do not call update_goal(status="complete") until every requirement maps to an
  artifact and verification result.
```

## M6 Semantic Feedback And Staged Plans Goal

Use this after RFC0006 has been accepted. This is the implementation goal for
human summary editing, semantic candidate confirmation/rejection, saved recipes,
and staged plans.

```text
/goal
You are the M6 semantic feedback and staged plan agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/architecture-agent.md
3. docs/agents/tui-agent.md
4. docs/00-vision.md
5. docs/01-architecture.md
6. docs/rfc/0005-contract-freeze-architecture-tui.md
7. docs/rfc/0006-m6-semantic-feedback-staged-plans.md
8. docs/context-observation-compression-assembly-design.md
9. docs/assembly-lego-editor-design.md
10. docs/tui-user-guide.md

Objective:
Fully implement the M6 contract from RFC0006. Users must be able to edit human
summaries, confirm/reject semantic candidates, save a reusable recipe, and stage
or apply an assembly plan without breaking existing HITL atom/episode editing.

Required implementation scope:
- FeedbackEvent persistence and privacy-safe session deletion.
- Human SummaryArtifact write/read/effective-summary selection.
- SemanticCandidate confirm/reject and confirmed semantic block read model.
- SavedRecipe persistence, inactive-by-default behavior, and DTOs.
- StagedPlan persistence, cache impact DTO, apply/discard validation, and TUI
  actions.
- Additive TUI DTO fields/endpoints from RFC0006.
- TUI overlays/actions for summary edit, candidate confirm/reject, save recipe,
  stage plan, apply/discard staged plan, and cache-breaking confirmation.
- Tests and docs for every RFC0006 acceptance item.

Hard constraints:
- Proxy request hot path must not call an LLM.
- Materializer remains deterministic and provider-schema safe.
- TUI render/draw code performs no I/O and consumes DTOs only.
- Human summaries require matching content_hash before they can be used as
  effective summary depth.
- LLM/rule candidates remain untrusted until human-confirmed.
- Saved recipes do not auto-apply by default.
- Stage/apply must revalidate protected atoms, raw availability, summary
  freshness, and omit schema safety.

Verification:
- Add backend tests for every RFC0006 Backend Tests row.
- Add TUI tests for every RFC0006 TUI Tests row.
- Run focused TUI/backend tests, recipe/materializer/store compatibility tests,
  ruff check, ruff format --check, git diff --check, and full pytest.
- Record evidence in .codex-goal/evidence.md and keep checklist requirements
  mapped to artifacts and verification.

Completion:
The goal is complete only when the M6 workflows work end-to-end in live TUI mode,
all existing atom/episode HITL editing still passes, docs are current, and every
checklist row is complete or explicitly accepted as deferred by the user.
```
