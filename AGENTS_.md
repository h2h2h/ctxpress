# AGENTS.md · ctxpress Phase 3 Construction Rules

This file is for long-running Codex goal sessions working on ctxpress Phase 3.
It complements, but does not replace, the canonical docs under `docs/`.

## Mission

Complete ctxpress Phase 3 v0.3.0: move from Phase 2 HITL beta foundation to
HITL GA / product-release readiness.

The finished Phase 3 should provide:

- L2 LLM summaries with durable cache;
- Anthropic and OpenAI-compatible/DeepSeek summary providers;
- LLM semantic segments as an editor view;
- L0/L1/L2/L3/L4 per-atom controls;
- cache warning with cost/confidence feedback for Anthropic and
  OpenAI-compatible/DeepSeek;
- auto mode opt-in use of cached L2;
- HITL GA editor polish;
- 100K+ synthetic benchmark, real-client smoke checklist, and release docs.

## Required Reading

At the start of every new continuation turn, read:

1. `.codex-goal/objective.md`
2. `.codex-goal/memory.md`
3. `.codex-goal/decisions.md`
4. `.codex-goal/checklist.md`
5. `.codex-goal/progress.md`
6. `.codex-goal/evidence.md`

Before implementing a milestone, also read:

1. `docs/phase3-kickoff-review.md`
2. `docs/rfc/0004-phase3-multilevel-hitl-ga.md`
3. `docs/00-vision.md` sections 三 and 六
4. `docs/01-architecture.md`
5. `docs/roadmap.md`
6. `docs/AGENT_HANDOVER.md`
7. `docs/REVIEWER_HANDOVER.md`

Do not rely on chat history as the only source of truth.

## Non-Negotiable Invariants

- Default transparent mode must remain byte-identical.
- auto/HITL rewrite requires SQLite persistence. Missing persistence is a startup
  error, not a warning fallback.
- Original Layer 0 raw request data must remain recoverable. Never overwrite it
  with rewritten payload, summaries, or segments.
- `Recipe.block_levels` keys are always `atom_id`. Segments are derived views and
  must never become recipe keys.
- Phase 3 does not enable reorder/drop, manual segment merge/split, recipe
  templates, cross-session memory/search, embeddings, torch, PostgreSQL, or Redis.
- L2 is an opt-in cost feature. ctxpress must not silently spend user API budget.
- L2 missing-summary behavior must be explicit: UI disables L2 or backend returns
  validation error. Do not silently downgrade.
- cache warnings are observability, not blocking policy.
- OpenAI-compatible/DeepSeek cache warning is best-effort and must expose
  confidence. Do not present heuristic estimates as certain facts.
- No client SDK/plugin code changes may be required. ctxpress stays a proxy.

## Locked User Decisions

- First real summarizer provider set: support both Anthropic and
  OpenAI-compatible/DeepSeek.
- Provider implementation uses existing `httpx`; do not add official provider SDKs
  without explicit user approval.
- Tests for providers use mock transports and must not call real networks.
- Daily budget exceeded: stop eager summary jobs, but allow explicit HITL
  on-demand summary generation.
- cache warning first version covers both Anthropic and OpenAI-compatible/DeepSeek.
  Anthropic can be high confidence via `cache_control`; OpenAI-compatible/DeepSeek
  is best-effort via provider usage/cache-hit history and must show confidence.

## Milestone Order

Follow `docs/phase3-kickoff-review.md` section 4.

- M0: Contract lock and schema/config plan.
- M1: Summary cache schema v3, domain model, fake provider. No real network.
- M2: Anthropic + OpenAI-compatible/DeepSeek summary providers with budget guards.
- M3: Eager + on-demand summary scheduler.
- M4: L2 apply + preview API.
- M5: Segment schema + deterministic fallback segments.
- M6: LLM Segmenter.
- M7: Segment view + five-level HITL controls.
- M8: Cache frontier analyzer + model price registry.
- M9: Cache warning UI.
- M10: Auto mode with L2.
- M11: HITL GA polish.
- M12: Real client smoke + release docs.

Do not skip ahead into later milestones unless the earlier contract required by
the later work is already implemented and verified.

## Coding Guidelines

- Use existing patterns and small pure functions where possible.
- Use `rg` for searching.
- Use `apply_patch` for manual edits.
- Keep edits scoped to the milestone.
- Do not revert user changes or unrelated work.
- Do not add dependencies without explicit approval.
- Prefer standard library + existing project dependencies.
- For LLM HTTP providers, use `httpx` and injectable/mockable transports.
- For SQLite changes, preserve old databases via migrations and test upgrade paths.
- For frontend work, keep the app as a dense context workspace, not a marketing page.
- Use existing React/Zustand/component patterns.
- Add tests proportional to risk. Shared rewrite/proxy/store behavior needs strong
  regression tests.

## Goal Ledger Rules

Maintain `.codex-goal/` as the durable memory for the long-running goal:

- `objective.md`: original goal and acceptance criteria.
- `memory.md`: facts and user constraints that must not be forgotten.
- `decisions.md`: design decisions, date, reason, and source.
- `checklist.md`: requirements/constraints/tests/status.
- `progress.md`: completed work, remaining work, blockers, open questions.
- `evidence.md`: commands, outputs, failures, screenshots/smoke evidence.

After every substantive step:

- update `progress.md`;
- update `decisions.md` if a design decision was made;
- update `evidence.md` after commands/tests/manual smoke;
- update `checklist.md` statuses when requirements move.

If a requirement is ambiguous, record it in `progress.md` Open Questions. Confirm
what can be confirmed from code/tests; do not invent missing product decisions.

## Validation Baseline

Use targeted checks during milestones and full checks before marking major
milestones complete.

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

Record every command and result in `.codex-goal/evidence.md`.

## Completion Rule

Do not mark the `/goal` complete until `.codex-goal/checklist.md` has been audited
line by line and every remaining gap is either complete or explicitly accepted by
the user.
