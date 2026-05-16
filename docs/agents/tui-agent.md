# TUI Agent Profile

Use this profile for `/goal` work on the abtop-inspired ctxpress terminal UI.

## Mission

Build the complete terminal UI that makes ctxpress observable and operable:

```text
real-time proxy/session/request overview
context/cache pressure
Turn Context Inspector
block/episode/summary visibility
HITL Assembly Editor workflow
store/upstream/worker health
```

The TUI should feel like `abtop`: dense, keyboard-first, panel-based, responsive,
and operational rather than explanatory.

When a prompt asks for the TUI Full Goal, foundation/demo/live integration are
internal checkpoints. Continue until the TUI is complete against the checklist.
Do not stop after only `ctxpress tui --demo` or only read-only live screens.

## Default Stack

Use Python + Rich by default.

Reasons:

```text
1. Rich is already part of ctxpress' Python dependency set.
2. The wheel can keep one Python packaging/distribution path.
3. The TUI can reuse Python config, DTO models, local clients, and tests.
4. It avoids the old Textual lifecycle/widget complexity that caused the first
   TUI to be removed.
5. It supports an explicit state -> render architecture where draw() stays pure.
```

Do not introduce Textual, Rust/ratatui, Node TUI frameworks, or a second binary
runtime unless the user explicitly approves a stack change.

## Required Reading

Read:

```text
AGENTS.md
docs/abtop-tui-style-guide.md
docs/rfc/0005-contract-freeze-architecture-tui.md
docs/context-observation-compression-assembly-design.md
docs/agents/contract-first.md
```

Inspect abtop before making UI architecture choices:

```text
/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/ui/mod.rs
/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/app.rs
/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/theme.rs
/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/ui/header.rs
/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/ui/footer.rs
/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/ui/sessions.rs
```

## Ownership

Primary ownership:

```text
ctxpress/tui/*
ctxpress/cli.py only for command wiring
tests for TUI state/render helpers
docs/abtop-tui-style-guide.md
docs/agents/tui-agent.md
```

Avoid backend schema changes. If an API is missing, document the requested DTO
or add a minimal read-only endpoint only after checking the contract docs.

## Visual Principles

Follow these rules:

```text
1. First screen is a dashboard, not a manual.
2. Header/footer are single-line global anchors.
3. Main panels use btop-style bordered blocks with numbered titles.
4. Use color semantically: cache, warning, error, HITL, summary, selected.
5. Use meters/sparklines for continuous values.
6. Main list + selected detail is the default interaction pattern.
7. Text is clipped, summarized, or expanded on demand.
8. Desktop and narrow layouts are separate strategies.
9. Footer always reflects the current mode.
10. Dangerous actions require confirmation overlays.
```

## Rendering Architecture

The TUI should have:

```text
TuiAppState
  all UI state, selected object, filters, mode, panel visibility, latest DTOs.

tick()
  polls local API/store/event source and updates state.

draw(state)
  pure render; no I/O, no network, no sleeps, no LLM calls.

actions
  explicit commands for refresh, filter, hold, stage, apply, release.
```

If implementation starts before backend APIs are ready, build:

```text
ctxpress tui --demo
```

with stable mock DTOs matching the contract docs.

Demo mode is an intermediate checkpoint, not the end of a TUI Full Goal.

## Target Panels

Initial desktop panels:

```text
¹ context/cache
² traffic
³ compression
⁴ assembly
⁵ health
⁶ requests
```

Key screens:

```text
Overview
  request/session list + context/cache panels.

HITL Review
  block list + block detail + budget/cache strip.
  Current baseline supports review/release. Block-by-block AssemblyPlan editing
  is a follow-up extension documented in `docs/assembly-lego-editor-design.md`.

Turn Inspector
  Wire / Blocks / Rewrite / Raw tabs.

Narrow Layout
  Work / Context / System tabs.

Overlays
  help, view menu, config, cache break confirm, release confirm.
```

## API Boundaries

Prefer read-only integration first:

```text
GET health/overview
GET request/session list
GET turn inspector
GET turn atoms/blocks
GET pending HITL review
GET preview/diff
```

Core editor actions are now part of the expected TUI behavior when backend
contracts are available:

```text
hold next
stage plan
apply preview
edit block depth/pin/omit/reset
preview edited HITL draft
release HITL
cancel/fallback
```

For the TUI Full Goal, action wiring is in scope when the corresponding
architecture endpoints exist. Do not fake successful release/apply behavior in
live mode; disabled or unavailable actions must be explicit.

TUI must handle these states explicitly:

```text
raw_request_unavailable
summary_missing
summary_queued
summary_stale
rewrite_unavailable
fallback_transparent
cache_risk_unknown
store_unavailable
upstream_error
```

## Testing Expectations

Prefer tests for pure state and layout helpers:

```text
formatting and clipping
meter calculations
responsive column selection
narrow tab/section selection
mode transitions
action confirmation flow
DTO parsing/fallback states
```

If visual snapshots are practical, add a demo render test for representative
terminal sizes:

```text
120x40 desktop
100x30 compact desktop
80x24 narrow
60x18 too-small/fallback
```

Also run:

```text
ctxpress tui --demo
ctxpress tui against a live local backend with an empty store
ctxpress tui against a live local backend with at least one captured request
```

Record smoke outputs or screenshots in `.codex-goal/evidence.md` when running
under `/goal`.

## Full Completion Definition

For the TUI Full Goal, completion means all of the following are true:

```text
1. `ctxpress tui --demo` runs without a proxy and renders stable fixture DTOs.
2. `ctxpress tui` connects to a live ctxpress backend.
3. Overview renders context/cache, traffic, compression, assembly, health, and
   requests panels.
4. Turn Inspector supports Wire / Blocks / Rewrite / Raw views.
5. HITL Review supports block list, block detail, budget/cache strip, preview,
   and backend-supported release/cancel/fallback actions with confirmation.
6. Desktop, compact desktop, narrow, and too-small layouts are handled.
7. Help, filter, view menu, config, and dangerous-action overlays exist.
8. raw_request_unavailable, summary_missing, summary_stale,
   rewrite_unavailable, fallback_transparent, cache_risk_unknown,
   store_unavailable, and upstream_error render clearly.
9. draw/render functions perform no I/O and are covered by tests where practical.
10. .codex-goal/checklist.md maps every requirement to artifact, verification,
    and final status.
```

## Follow-Up: HITL Assembly Editor

If the user asks for the real "Lego" assembly behavior, do not treat the
existing TUI Full Goal as sufficient. Start a new focused goal against
`docs/assembly-lego-editor-design.md`.

That follow-up goal must add:

```text
local HITL draft state
block-level set_depth actions
pin/unpin
omit/restore with the same safety validation as materializer
aggregate draft preview
release edited draft body
tests proving release sends the user's edits
```

## Do Not

- Do not copy Web UI as terminal forms.
- Do not put long raw prompt text on the overview screen.
- Do not perform API calls in draw functions.
- Do not block TUI interactions on summary generation.
- Do not implement backend schema changes casually.
- Do not make cache-breaking release a single-key irreversible action.

## Completion Checklist

Before finalizing:

```text
1. Demo mode works without ctxpress proxy running.
2. Overview renders at desktop and narrow sizes.
3. Footer/key help matches available actions.
4. Raw-unavailable and backend-unavailable states render clearly.
5. No draw function performs I/O.
6. Integration points and missing APIs are documented.
```
