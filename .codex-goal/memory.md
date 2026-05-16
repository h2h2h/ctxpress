# Goal Durable Memory

Facts, constraints, and context that must survive compaction or new sessions.

## User Constraints

- Work on `codex/tui-full` from accepted architecture baseline commit
  `f8eaf24`.
- Complete the full TUI goal, not a foundation or demo-only subset.
- Use Python + Rich; no Textual or cross-language runtime unless explicitly
  approved.
- Do not add dependencies without explicit user approval.
- Do not change client SDK/plugin behavior. ctxpress remains a proxy.
- TUI draw/render code must not perform I/O, network calls, DB work, sleeps, or
  LLM calls.
- TUI consumes RFC0005 DTOs and inspector/action endpoints; avoid backend schema
  changes unless an additive endpoint is truly missing.
- Dangerous actions must require confirmation overlay.
- Maintain `.codex-goal/` after substantive work.
- Commit final work as `implement abtop inspired tui`.

## Project Facts

- Existing architecture branch already added these live DTO endpoints:
  `/_api/tui/overview`, `/_api/tui/context-cache`, `/_api/tui/requests`,
  `/_api/tui/hitl-review/{request_id}`, `/_api/tui/blocks/{block_id}`,
  `/_api/tui/action-preview`, and `/_api/turns/{turn_id}/inspector`.
- Existing HITL action endpoints are `/_api/hitl/{request_id}/release` and
  `/_api/hitl/{request_id}/use-auto`.
- Existing CLI entry point is `ctxpress.cli:main`; default and `proxy`
  subcommands run the backend.
- `rich>=13.7`, `httpx[http2]>=0.27`, and `fastapi/uvicorn` are already project
  dependencies.
- Required TUI explicit states include `raw_request_unavailable`,
  `summary_missing`, `summary_stale`, `rewrite_unavailable`,
  `fallback_transparent`, `cache_risk_unknown`, `store_unavailable`,
  `upstream_error`, `omit_schema_uncertain`, and `protected_atom`.
- HITL Assembly Lego Editor source of truth is
  `docs/assembly-lego-editor-design.md`.
- The Lego editor must release the edited local draft body, not an empty body
  or unchanged proposed recipe.
- Omit edits must use deterministic materializer safety validation and must not
  allow protected atom removal.
- TUI render code still must not import backend domain models or perform I/O.
- M5 Episode-Level Editing must default HITL review to episode/group rows while
  preserving expanded child atom editing.
- Episode UI state is only a view; preview/release bodies must remain
  deterministic atom-keyed draft bodies.
- Partially unsafe, protected, or unavailable episode edits must be rejected or
  explicitly degraded with visible warnings, never silently applied to a subset.

## Current Baseline

- Branch: `codex/tui-full`.
- Baseline commit: `f8eaf24 fix unsafe omit action preview`.
- Architecture ledger was replaced on this branch with TUI-specific ledger
  files before implementation.
