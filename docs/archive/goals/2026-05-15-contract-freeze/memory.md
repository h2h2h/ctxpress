# Goal Durable Memory

Facts, constraints, and context that must survive compaction or new sessions.

## User Constraints

- Role: ctxpress contract-first agent.
- Do not do broad implementation.
- Output an implementation RFC.
- Every named contract needs JSON examples.
- Field ownership must be explicit across Observation, Compression, Assembly,
  and TUI.
- Each checklist requirement must have both an artifact and a verification.

## Project Facts

- `Recipe.block_levels` keys remain `atom_id` while Recipe is the compatibility
  layer.
- Original Layer 0 raw request data must remain recoverable and must not be
  overwritten by rewritten payloads, summaries, segments, or plans.
- Transparent mode remains byte-identical unless auto/HITL rewrite is
  explicitly enabled.
- Materializer/compiler is deterministic and must not call an LLM.
- Proxy request hot path defaults to 0 additional LLM calls.
- TUI draw/render code must not perform I/O, network calls, or LLM calls.
- TUI must consume DTOs rather than internal Python dataclasses.
- High-risk fallback states must be explicit:
  `raw_request_unavailable`, `summary_missing`, `summary_stale`,
  `rewrite_unavailable`, `fallback_transparent`, `cache_risk_unknown`.

## Current Baseline

- Existing code already has current predecessors:
  - `TurnMessagesResponse` in `frontend/src/api/types.ts`
  - `AtomEntry`, `SegmentEntry`, and `CompactGroupEntry`
  - `Recipe` / `Level` in `ctxpress/recipe/model.py`
  - `apply_recipe()` result and diffs in `ctxpress/recipe/apply.py`
  - pending HITL and preview DTOs in `frontend/src/api/types.ts`
- This goal should freeze the boundary contract before architecture and TUI
  implementation goals proceed.
