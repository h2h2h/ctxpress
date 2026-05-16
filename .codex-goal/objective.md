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

## Active Follow-up Goal: M5 Episode-Level Editing

Fully implement M5 Episode-Level Editing for the HITL Assembly Editor.

Acceptance requires the TUI to default to human-readable episode/group blocks,
allow expanding an episode to its child atom blocks, keep atom-level editing
available, and translate every episode-level depth/pin/omit/reset edit into
deterministic atom-level draft bodies for preview and release.

Backend DTO/read-model changes must be additive and expose episode/group rows
with resolved child atom IDs, aggregate depth/token/status/cache/provenance
fields, and child atom rows. Unsafe or partially unavailable episode edits must
be rejected or explicitly degraded; they must not silently pollute the draft.

## Active Follow-up Goal: M6 Semantic Feedback And Staged Plans

Fully implement the M6 contract from
`docs/rfc/0006-m6-semantic-feedback-staged-plans.md`.

Acceptance requires live TUI support for human summary editing, semantic
candidate confirm/reject, saved reusable recipes, staged plan apply/discard, and
cache-breaking confirmations. Backend work must include FeedbackEvent
persistence, human SummaryArtifact write/read/effective-summary selection,
semantic candidate and confirmed semantic block artifacts, SavedRecipe and
StagedPlan persistence, privacy-safe session deletion, additive TUI DTO fields
and endpoints, and tests/docs/evidence for every RFC0006 acceptance item.

Conservative RFC0006 defaults apply unless proven impossible by current code:
human summaries may be used by HITL/auto only when content hashes match and
config allows them; confirmed constraints default to `guideline` while
`requirement` needs explicit confirmation; saved recipes default to
conversation scope and never auto-apply on creation.
