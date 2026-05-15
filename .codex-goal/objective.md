# Goal Objective

## Original Goal

Fully implement the ctxpress TUI Full Goal on top of accepted architecture
baseline `f8eaf24` from `codex/architecture-full`, using branch
`codex/tui-full`.

Role: ctxpress TUI coding agent. Read `AGENTS.md`,
`docs/agents/tui-agent.md`, `docs/agents/contract-first.md`, the required
product/architecture/RFC/design/style documents, and the listed abtop source
files before making TUI architecture choices.

## Deliverables

- Python + Rich terminal app under `ctxpress/tui/*`, with no Textual or new
  runtime dependency.
- `ctxpress tui --demo` renders stable fixture DTOs without a backend.
- `ctxpress tui` connects to a live ctxpress backend and consumes TUI DTO,
  Turn Context Inspector, and HITL endpoints.
- Overview, context/cache, request list, Turn Inspector, HITL Review, help,
  filter, view menu, config, and dangerous-action confirmation overlays.
- Desktop, compact desktop, narrow, and too-small responsive layouts.
- Explicit rendering of required raw/summary/rewrite/cache/store/upstream/omit
  and protected states.
- Tests, demo smoke evidence, live smoke evidence, completed ledger, and commit
  `implement abtop inspired tui`.

## Acceptance Criteria

- Every requirement in `checklist.md` is complete or explicitly accepted by the
  user.
- Required validation has been run or explicitly explained.
- Demo and live smoke evidence is recorded in `evidence.md`.
- `progress.md`, `decisions.md`, and `evidence.md` are current.

## Active Follow-up Goal: HITL Assembly Lego Editor

Implement the HITL Assembly Lego Editor from `docs/agents/goal-prompts.md` and
`docs/assembly-lego-editor-design.md`.

Acceptance requires the live TUI/backend path to select a pending HITL request,
edit block-level depth/pin/omit choices in a local draft, preview the edited
draft plan through `POST /_api/hitl/{id}/preview`, and release the edited draft
body through `POST /_api/hitl/{id}/release`.

The implementation must not stop at review-only UI or mock behavior. Backend
changes must remain additive and contract-shaped, render code must remain pure,
dangerous actions must still require confirmation, and tests/smoke evidence must
cover the reducer, client body, render dirty state, backend preview/release, and
failure preservation behavior.
