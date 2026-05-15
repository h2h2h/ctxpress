# AGENTS.md · ctxpress Goal Automation Rules

This file is the shared rulebook for Codex `/goal` sessions in this repository.
It defines project-wide constraints. Role-specific instructions live under
`docs/agents/` and must be explicitly loaded by the `/goal` prompt.

## Loading Model

Use this split:

```text
AGENTS.md
  Shared rules for every agent in this repo.

docs/agents/*.md
  Role profile rules. Load only the profile named by the goal prompt.

docs/*.md
  Product, architecture, RFC, and design references.
```

Do not infer a role from the branch name or files alone. A goal prompt should say
which role it wants, for example:

```text
You are the architecture agent. Read AGENTS.md and
docs/agents/architecture-agent.md before changing code.
```

If a role profile conflicts with this file, this file wins.

## Current Strategic Direction

ctxpress is evolving into an observable, editable context assembly proxy:

```text
Observation Layer
  Records exact request/response facts, payload composition, usage, cache hints,
  and Turn Context Inspector data.

Compression Layer
  Converts Layer 0 facts into understandable, traceable context blocks.

Assembly Layer
  Builds deterministic AssemblyPlans and materializes provider-valid payloads.

TUI
  Provides an abtop-inspired terminal surface for monitoring, inspection, and
  fast HITL decisions.
```

## Continuous Goal Semantics

`/goal` work in this repo is expected to continue until the stated objective is
actually complete. Milestones, migration order entries, and checklist sections
are internal progress markers, not stopping points.

The next wave is split into two full implementation goals:

```text
Architecture Full Goal
  Implement the complete Observation/Compression/Assembly contract surface from
  RFC0005: SourceRef/SourceSpan, BlockDescriptor, TurnContextInspector,
  AssemblyPlan/Recipe compatibility, MaterializedPayload, TUI-facing DTOs,
  persistence/privacy fixes required by those contracts, and tests.

TUI Full Goal
  Implement the complete abtop-style terminal UI after the architecture
  contract is available: demo mode, live mode, overview, context/cache, request
  list, inspector, HITL review, overlays, responsive layouts, actions supported
  by the backend contract, and tests/smoke validation.
```

Do not call `update_goal(status="complete")` merely because one migration step,
foundation, or demo screen is done. Completion requires satisfying the full
goal's checklist and leaving no unaccepted required work.

## Non-Negotiable Invariants

- Transparent mode must remain byte-identical unless auto/HITL rewrite is
  explicitly enabled.
- Original Layer 0 raw request data must remain recoverable. Never overwrite it
  with rewritten payloads, summaries, segments, or materialized plans.
- Turn Context Inspector must make raw-unavailable states explicit.
- `Recipe.block_levels` keys remain `atom_id` while Recipe is the compatibility
  layer. Segments/episodes may be views, but must not silently invalidate saved
  recipes.
- Materializer/compiler must be deterministic and must not call an LLM.
- Proxy request hot path defaults to 0 additional LLM calls.
- LLM usage belongs to optional, budgeted, asynchronous semantic enrichment.
- Missing summaries must be explicit. Do not silently pretend L2 is available.
- Cache warnings are observability and policy signals, not hidden blockers.
- TUI draw/render code must not perform I/O or wait on network/LLM calls.
- No client SDK/plugin changes may be required. ctxpress remains a proxy.

## Required Reading For Any Goal

At goal start, read:

```text
AGENTS.md
docs/00-vision.md
docs/01-architecture.md
docs/rfc/0005-contract-freeze-architecture-tui.md
```

Then read the role profile named by the goal prompt:

```text
docs/agents/architecture-agent.md
docs/agents/tui-agent.md
docs/agents/contract-first.md
```

For three-layer architecture work, also read:

```text
docs/context-observation-compression-assembly-design.md
```

For TUI work, also read:

```text
docs/abtop-tui-style-guide.md
```

Historical phase plans, old handover files, and release notes live under
`docs/archive/`. Treat them as background evidence only; do not load them by
default unless a goal explicitly asks for prior-phase archaeology.

If `.codex-goal/` exists for the active goal, read its ledger files before
changing code:

```text
.codex-goal/objective.md
.codex-goal/memory.md
.codex-goal/decisions.md
.codex-goal/checklist.md
.codex-goal/progress.md
.codex-goal/evidence.md
```

## Worktree Rules

- The worktree may be dirty. Never revert changes you did not make.
- If you find unrelated user changes, leave them alone.
- If user changes affect your task, work with them and mention the interaction.
- Do not use destructive git commands unless the user explicitly asks.
- Prefer small, reviewable patches.

## Implementation Rules

- Search with `rg`.
- Use existing project patterns before adding abstractions.
- Use `apply_patch` for manual edits.
- Keep schema/API changes backward compatible unless the goal explicitly says to
  break compatibility.
- Add tests proportional to risk.
- Do not add new dependencies without explicit user approval.
- For provider HTTP code, use existing `httpx` patterns and mock transports in
  tests.
- For SQLite changes, add migrations and test old database upgrade paths.
- For frontend/TUI changes, keep interfaces dense, operational, and inspectable.
- The default TUI implementation stack is Python + Rich, with no Textual or
  cross-language runtime unless the user explicitly approves a different stack.

## Goal Ledger Rules

For long-running `/goal` work, maintain `.codex-goal/` as durable memory:

```text
objective.md   original goal and acceptance criteria
memory.md      facts and constraints that must not be forgotten
decisions.md   design decisions, date, reason, and source
checklist.md   requirements, constraints, tests, and status
progress.md    completed work, remaining work, blockers, open questions
evidence.md    commands, outputs, failures, screenshots, smoke evidence
```

When starting a new goal, initialize the ledger from:

```text
docs/agents/templates/objective.md
docs/agents/templates/memory.md
docs/agents/templates/decisions.md
docs/agents/templates/checklist.md
docs/agents/templates/progress.md
docs/agents/templates/evidence.md
```

The checklist is the authoritative completion contract. Use this schema:

```text
Requirements:
  ID, Requirement, Source, Artifact, Verification, Status

Constraints:
  ID, Constraint, Source, How to verify, Status

Tests:
  Command, Purpose, Last result, Evidence file
```

Every requirement must map to a concrete artifact and verification method before
implementation is considered complete.

After substantive work:

- update `progress.md`;
- update `decisions.md` when a design decision is made;
- update `evidence.md` after commands/tests/manual smoke;
- update `checklist.md` when requirement status changes.

Before calling `update_goal(status="complete")`, audit `checklist.md` line by
line and confirm:

```text
1. Every requirement maps to a concrete artifact.
2. Every constraint has been checked.
3. Required tests have been run or explicitly explained.
4. Failing tests are fixed or documented as pre-existing with evidence.
5. No unsupported claim is made in the final answer.
6. Remaining work is empty or explicitly accepted by the user.
```

## Validation Baseline

Use targeted checks during implementation and broader checks before milestone
completion.

Python:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
```

Frontend:

```bash
cd frontend && npm run typecheck
cd frontend && npm run build
```

TUI checks assume the default Python + Rich stack: add targeted unit tests for
pure render/state helpers and a demo/live smoke command. If the user explicitly
approves a different stack, add the corresponding validation commands to the
role profile before marking the goal complete.

Record every validation command and result in `.codex-goal/evidence.md` when
working under `/goal`.

## Recommended Branches

Use `codex/architecture-tui-base` as the integration base for the next wave of
work. Split implementation branches by full goal:

```text
codex/architecture-full
codex/tui-full
```

Prefer merging in this order:

```text
architecture-full
-> tui-full
```
