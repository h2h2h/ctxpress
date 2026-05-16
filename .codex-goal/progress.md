# Goal Progress

## Completed

- Confirmed active goal is the TUI Full Goal.
- Confirmed clean baseline on `codex/architecture-full` at
  `f8eaf24 fix unsafe omit action preview`.
- Created and switched to `codex/tui-full`.
- Read the required goal documents:
  `docs/agents/tui-agent.md`, `docs/agents/contract-first.md`,
  `docs/00-vision.md`, `docs/01-architecture.md`, RFC0005, the
  three-layer design, abtop TUI style guide, and TUI Full Goal prompt.
- Read the required abtop source files for state/render/layout/theme/header,
  footer, and sessions behavior.
- Inspected ctxpress CLI and web API routes; existing architecture endpoints
  cover the TUI DTO surface.
- Reinitialized `.codex-goal/` for the TUI branch and mapped requirements to
  artifacts and verification.
- Implemented `ctxpress/tui/*`: demo fixtures, DTO helpers, live HTTP client,
  state/action dispatch, responsive layout helpers, pure Rich renderers, and
  runtime loop.
- Added `ctxpress tui`, `ctxpress tui --demo`, `--once`, `--size`,
  `--base-url`, and `--interval` CLI wiring.
- Added additive `/_api/hitl/{request_id}/cancel` route so the TUI can trigger
  backend-supported transparent fallback for pending HITL requests.
- Added focused tests in `tests/test_tui.py` and expanded
  `tests/test_web_routes.py` for HITL cancel behavior.
- Made the demo DTO timestamp deterministic so `ctxpress tui --demo` uses a
  stable fixture.
- Ran demo smoke, live empty-store smoke, and live one-captured-request smoke.
- Ran required targeted pytest, Ruff lint, Ruff format check, full pytest, and
  `git diff --check`.
- Committed the implementation with message `implement abtop inspired tui`.
- Completed the checklist audit.
- Completed follow-up fix for review Finding 1: live TUI now fetches raw payload
  from the existing full inspector endpoint `/_api/turns/{id}/messages` when
  `/_api/turns/{id}/inspector` reports `raw_state=available`, then renders that
  payload from state without adding render-time I/O. Demo mode remains unchanged.
- Completed follow-up fix for review Finding 2: request and HITL block tables
  now render a selected-item window instead of always slicing from the top, and
  include compact range/scroll hints like `13-24/30 ^v`.
- Added required follow-up tests in `tests/test_tui.py` for live raw payload
  rendering, long request list selection visibility/filter clamp, and long HITL
  block selection visibility.
- Ran follow-up required validation, recommended demo smoke, and full pytest.
- Committed the follow-up with message `fix tui raw view and list scrolling`.
- Completed the follow-up checklist audit.
- Completed HITL Assembly Lego Editor implementation:
  - Added local draft state/reducer for block depth overrides, pin/unpin,
    omit/restore, reset, aggregate preview, dirty count, and token delta.
  - Wired HITL keys: `Space`, `f/s/v/m/t`, `o`, `p`, `r`, `P`, and confirmed
    `Enter` release.
  - Updated live TUI client/source so release submits the edited draft body and
    preview submits the same draft shape to the backend.
  - Updated Rich HITL screen to render effective draft depth, flags, dirty
    count, token delta, preview status, available depths, rejected actions, and
    draft aggregate preview.
  - Added additive backend support for `Recipe.omitted_atoms`, TUI review block
    descriptors, omitted-atom preview/release parsing, materializer safety
    validation, recipe persistence, and proxy materialization of omitted atoms.
  - Added focused TUI/backend tests for reducer behavior, unavailable depth
    rejection, pin/omit body generation, release body submission, preview and
    release failure preservation, protected/unsafe rejection, dirty render state,
    TUI client bodies, and backend preview/release.
  - Ran demo smoke, live backend smoke with a held request and edited
    omit+preview release, targeted tests, Ruff checks, and full pytest.
- Completed M5 Episode-Level Editing:
  - Backend HITL review DTOs now default to episode/group rows with child atom
    rows and an additive `atom_blocks` compatibility list.
  - TUI HITL state now flattens expanded episode rows, preserves collapsed
    episode defaults, and keeps draft/release bodies atom-keyed.
  - Episode-level depth, pin, omit, and reset actions apply to resolved child
    atom IDs; expanded atom rows remain directly editable.
  - Group action preview resolves episode IDs back to child atoms for omit
    safety validation.
  - Demo fixture, TUI user guide, and assembly editor design docs now describe
    episode-first editing.
  - Added focused backend/TUI tests and ran focused, compatibility, lint,
    format, demo, live ASGI, full pytest, and diff sanity validation.
- Completed M6 Semantic Feedback And Staged Plans:
  - Added RFC0006 feedback artifact models and SQLite v5 persistence for
    feedback events, human summary artifacts, semantic candidates/blocks,
    saved recipes, and staged plans, plus MemoryStore support for non-persistent
    live mode.
  - Added delete-session cleanup for M6 artifacts and migration coverage from
    old schema versions.
  - Added human summary effective-selection logic with content-hash freshness
    guards and config gating in web/proxy summary maps.
  - Added additive backend endpoints for summary edit, candidate confirm/reject,
    saved recipes, staged plan stage/apply/discard, and TUI list/DTO fields.
  - Wired live/demo TUI client/state/render support for `E/C/R/W/S/A/D` actions
    and feedback/staged-plan panels without render-time I/O.
  - Updated architecture/TUI/assembly docs and goal ledger.
  - Ran M6 focused tests, compatibility tests, Ruff lint/format, full pytest,
    frontend typecheck/build, demo smoke, live ASGI smoke, and diff sanity.

## In Progress

- Completion audit for M6.

## Remaining

- None after audit.

## Blockers

- None.

## Open Questions

- None currently.
