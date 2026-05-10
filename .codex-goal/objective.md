# Phase 3 Goal Objective

## Original Goal

Complete ctxpress Phase 3 v0.3.0 HITL GA construction, moving the v0.2.0
Phase 2 beta foundation to release-ready large-context HITL.

## Deliverables

- Finish Phase 3 M0-M12:
  - M0 contract/schema/config lock
  - M1 summary cache schema/domain/static provider
  - M2 Anthropic and OpenAI-compatible/DeepSeek summary providers
  - M3 eager and on-demand summary scheduler
  - M4 L2 apply and preview API
  - M5 segment schema and deterministic fallback segments
  - M6 LLM semantic segmenter
  - M7 segment view and L0-L4 HITL editor controls
  - M8 cache frontier analyzer and model price registry
  - M9 cache warning UI
  - M10 auto mode with cached L2
  - M11 HITL GA polish
  - M12 100K+ benchmark, real-client smoke, and v0.3.0 release docs
- Preserve Phase 2 locked invariants:
  - default transparent mode remains byte-identical
  - auto/HITL rewrite requires SQLite persistence
  - original Layer 0 is always recoverable
  - recipe keys are always atom_id, never segment_id
- Maintain `.codex-goal/` as the durable task ledger with real tests,
  evidence, and milestone completion audit.

## Acceptance Criteria

- M0-M12 checklist is complete or explicitly deferred by the user.
- L2 summary supports Anthropic and OpenAI-compatible/DeepSeek providers via
  existing `httpx`; tests use mock transports and make no real network calls.
- Daily budget overrun stops eager work but still allows explicit HITL
  on-demand summary generation.
- Cache warning covers Anthropic and OpenAI-compatible/DeepSeek; OpenAI-compatible
  and DeepSeek warning includes best-effort confidence.
- Missing L2 summary never silently downgrades: UI disables L2 or backend returns
  a validation error.
- Auto mode opt-in uses cached L2 and never performs cache-breaking operations.
- Transparent mode remains byte-identical; original Layer 0 remains recoverable.
- Full Python and frontend validation passes before release:
  - `.venv/bin/ruff check ctxpress/ tests/`
  - `.venv/bin/ruff format --check ctxpress/ tests/`
  - `.venv/bin/pytest -q`
  - `cd frontend && npm run typecheck`
  - `cd frontend && npm run build`
- Real smoke and benchmark evidence is recorded in `.codex-goal/evidence.md`.

