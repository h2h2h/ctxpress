# Goal Durable Memory

Facts, constraints, and context that must survive compaction or new sessions.

## User Constraints

- Work on `codex/hitl-context-ide`; do not implement this goal on
  `codex/tui-full`, `main`, or an unrelated branch.
- Transparent mode remains byte-identical unless auto/HITL rewrite is
  explicitly enabled.
- The compiler/materializer is deterministic and never calls an LLM, provider,
  or network service.
- The proxy request hot path must not wait on LLM summary/fact generation.
- Fact Cards must not be generated from rules, regexes, TF-IDF, or BM25. They
  come only from structured LLM extraction or human-confirmed artifacts.
- If LLM fact extraction is unavailable, Fact collection should show
  pending/unavailable rather than fabricated facts.
- Fact updates must preserve provenance and relation state: same_as, supersedes,
  contradicts, and related_to.
- User-selected cards are never silently dropped, truncated, or mode-switched.
- `cache_safe` is the default compile mode and preserves chronology/cache first.
- Tool Cluster is the provider-safe tool card unit; never keep orphan
  `tool_use` or `tool_result`.
- TUI render functions perform no I/O and consume DTOs only.
- Maintain `.codex-goal/checklist.md` as requirement -> artifact ->
  verification -> status.

## Required Reading Completed

- `AGENTS.md`
- `AGENTS.override.md`
- `docs/agents/architecture-agent.md`
- `docs/agents/tui-agent.md`
- `docs/agents/contract-first.md`
- `docs/00-vision.md`
- `docs/01-architecture.md`
- `docs/hitl-assembly-ux-plan.md`
- `docs/hitl-context-ide-implementation-guide.md`
- `docs/context-observation-compression-assembly-design.md`
- `docs/assembly-lego-editor-design.md`
- `docs/rfc/0005-contract-freeze-architecture-tui.md`
- `docs/rfc/0006-m6-semantic-feedback-staged-plans.md`
- `docs/research/virtual-context-comparison.md`
- `docs/tui-user-guide.md`

## Project Facts

- Previous `.codex-goal/` contents described the older TUI/M5/M6 goals on
  `codex/tui-full`; they were replaced for this HITL Context IDE goal on
  2026-05-18.
- Existing useful pieces from the docs include Atom/CompactGroup/Segment models,
  SummaryScheduler, SemanticCandidate/SemanticBlock persistence,
  Recipe/AssemblyPlan compatibility, MaterializedPayload, cache analysis,
  legacy HITL preview/release routes, and TUI client/state/render foundations.
- Suggested new package from the goal overlay:
  `ctxpress/hitl/{model.py,cards.py,compiler.py,manifest.py,provider_graph.py,summary_fallback.py}`.
- Existing compatibility routes must remain valid:
  `/_api/tui/hitl-review/{request_id}`,
  `/_api/hitl/{request_id}/preview`,
  `/_api/hitl/{request_id}/release`,
  `/_api/hitl/{request_id}/use-auto`, and
  `/_api/hitl/{request_id}/cancel`.
- Context IDE V1 implementation now lives in `ctxpress/hitl/` with
  `LogicalContextDraft`, context cards, extractive fallback summaries,
  ProviderGraph/tool safety, Context Manifest materialization, and a
  deterministic compiler.
- Context IDE backend routes now exist under
  `/_api/tui/hitl-context/{request_id}` with `draft`, `compile`, and `release`
  POST actions.
- Compiled logical draft release uses `Recipe.materialized_payload`; the proxy
  applies that provider payload directly when present.
- The TUI HITL screen now fetches `hitl_context`, renders Available Context /
  Context Draft / Compile Preview, and keeps the legacy block editor as a
  compatibility surface.

## Current Baseline

- Worktree was clean before branch creation.
- Branch `codex/hitl-context-ide` was created from `codex/tui-full` before
  implementation work.
