# Goal Progress

## Completed

- Confirmed the worktree had no unrelated uncommitted changes before
  implementation; `git status --short --branch` showed only
  `## codex/tui-full`.
- Confirmed `codex/hitl-context-ide` did not exist and created it from the
  current integration baseline with `git switch -c codex/hitl-context-ide`.
- Read the required project, architecture, TUI, contract, HITL Context IDE,
  assembly, RFC, research, and TUI user guide documents.
- Read the existing `.codex-goal/` ledger and found it described prior
  TUI/M5/M6 goals rather than this Context IDE goal.
- Replaced `.codex-goal/` ledger contents with a HITL Context IDE objective,
  memory, decisions, checklist, progress, and evidence scaffold.
- Inspected the code modules listed in
  `docs/hitl-context-ide-implementation-guide.md`, including blocks,
  summary/enrichment, feedback, recipe/materializer/cache, SQLite store, web
  routes, TUI client/state/render/fixtures, and existing tests.
- Ran baseline validation: Ruff lint passed, Ruff format check failed on
  pre-existing formatting in `ctxpress/proxy/server.py` and
  `ctxpress/recipe/apply.py`, and full pytest passed.
- Added `ctxpress/hitl/` with logical draft DTOs, card read model, provider
  graph/tool safety, Context Manifest materialization, extractive summary
  fallback, and deterministic compiler.
- Added Context IDE routes for read/draft/compile/release while keeping legacy
  block-level HITL routes intact.
- Added release support for compiled logical draft payloads through
  `Recipe.materialized_payload`, SQLite round-trip, and proxy application.
- Updated the TUI client/state/render/fixtures to fetch and render the Context
  IDE and support add/remove/compile/release actions.
- Added unit, route, TUI, SQLite, and proxy-path tests for the Context IDE
  vertical slice.
- Updated the TUI user guide and design docs to describe the Context IDE flow
  and the block editor compatibility layer.
- Ran focused validation for Context IDE, TUI, web routes, hold, proxy
  integration, and SQLite materialized payload persistence.
- Ran final validation: Ruff lint passed, Ruff format check now fails only on
  pre-existing `ctxpress/recipe/apply.py`, CLI TUI demo smoke rendered, and full
  pytest passed with 611 tests.
- Completed checklist and evidence audit.
- Updated HITL Context IDE docs and goal overlay to make Fact Cards LLM/human
  structured facts only, with explicit supersession/conflict lifecycle
  requirements.

## In Progress

- Fact extraction/lifecycle refinement is designed but not yet implemented.

## Remaining

- Implement R15: remove rule/extractive facts from user-addable Fact Card
  inventory and expose pending/unavailable when LLM fact extraction is missing.
- Implement R16: add structured FactRecord/FactLink or equivalent payload support
  for same_as, supersedes, contradicts, and related_to updates.

## Blockers

- None currently.

## Open Questions

- None currently.
