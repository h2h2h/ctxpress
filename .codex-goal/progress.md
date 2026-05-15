# Goal Progress

## Completed

- Created and switched to `codex/architecture-full` from
  `codex/architecture-tui-base`.
- Read the required documents in the requested order:
  `AGENTS.md`, `docs/agents/architecture-agent.md`,
  `docs/agents/contract-first.md`, `docs/00-vision.md`,
  `docs/01-architecture.md`, RFC0005, the three-layer architecture design,
  product function guide, RFC0003, and RFC0004.
- Initialized `.codex-goal/` from the repository templates.
- Added RFC0005 SourceRef / SourceSpan models and source helpers in
  `ctxpress/observe/sources.py`.
- Added ContextBlock / BlockDescriptor models and Atom/CompactGroup adapters in
  `ctxpress/blocks/model.py` and `ctxpress/blocks/descriptors.py`.
- Added AssemblyPlan / AssemblyItem / RecipeCompat above current Recipe in
  `ctxpress/recipe/model.py`.
- Added deterministic MaterializedPayload wrapper in
  `ctxpress/recipe/materializer.py`.
- Added `/_api/turns/{turn_id}/inspector` and the six TUI-facing DTO routes in
  `ctxpress/web/routes.py`.
- Added SQLite schema v4, derived artifact write helpers, summary cache refs,
  and session deletion cleanup for descriptors/source refs/plans/materialized
  metadata in `ctxpress/store/sqlite.py`.
- Updated frontend API types for the new inspector and TUI DTO shapes.
- Added focused tests in `tests/test_architecture_contracts.py`, expanded
  `tests/test_web_routes.py`, and expanded `tests/test_sqlite_store.py`.
- Ran focused tests, full Python suite, lint, format, frontend typecheck,
  frontend build, and `git diff --check`.
- Audited every checklist row and marked all requirements/constraints complete.
- Completed acceptance remediation for the three P2 findings:
  `/_api/tui/action-preview` now rejects unavailable summary depth with explicit
  status/code/effective depth; AssemblyPlan `omit` no longer maps to
  `L4_STUB` and materializes by deterministic message omission with protected
  fallback; `/_api/tui/hitl-review/{request_id}` reads summary statuses from the
  scheduler/status cache/store without queuing summary work.
- Added focused remediation tests for action-preview unavailable summary depth,
  native omit recipe compatibility/materialization/protected fallback, and HITL
  review summary status DTO mapping.
- Reran the required remediation validation suite, Python lint/format,
  frontend typecheck/build, and full pytest. All passed; full pytest reported
  only the existing websocket deprecation warnings.
- Completed the unsafe omit action-preview follow-up fix:
  `/_api/tui/action-preview` now calls the deterministic materializer omit
  safety helper before reporting `to_depth="omit"` as valid. Anthropic
  tool-use removal that would orphan a following tool-result now returns
  `status=rejected`, `code=omit_schema_uncertain`, `effective_depth=full`, and
  zero token savings. Safe omit remains `ok`, and protected omit still returns
  `protected_atom`.
- Added route tests for unsafe tool-use omit rejection plus safe/protected omit
  assertions, and reran the required targeted pytest and Ruff checks.

## In Progress

- None.

## Remaining

- None.

## Blockers

- None.

## Open Questions

- None for this goal.
