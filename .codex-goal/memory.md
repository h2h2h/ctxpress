# Phase 3 Durable Memory

## Non-Negotiable Constraints

- Do not rely on chat context as the only memory; update this ledger after
  substantive work.
- Follow milestone order from `docs/phase3-kickoff-review.md`.
- Do not require client SDK/plugin code changes. ctxpress stays a proxy.
- Do not introduce Phase 4 features:
  - reorder/drop in UI or auto proposals
  - manual segment merge/split
  - recipe templates
  - cross-session memory/search
- Do not add torch, sentence-transformers, PostgreSQL, Redis, embeddings stack,
  or any new dependency without user approval.
- Summary providers must use existing `httpx`; provider tests must use mock
  transport and avoid real network calls.
- L2 is opt-in cost behavior. ctxpress must not silently spend user API budget.
- Daily budget exceeded means eager summary jobs stop; explicit HITL on-demand
  remains allowed.
- OpenAI-compatible/DeepSeek cache warning is heuristic and must expose
  confidence. Never present it as certain.

## Locked Architecture Invariants

- Default transparent mode must stay byte-identical.
- auto/HITL rewrite requires `observe.persist.enabled=true`; missing persistence
  is a startup error.
- Layer 0 raw request data must remain recoverable and must not be overwritten by
  rewrites, summaries, or segments.
- `Recipe.block_levels` keys are always atom_id.
- Segments are derived UI views and never recipe keys.
- Summary and segment data are stored in the same SQLite store for Phase 3.

## Current Baseline

- `main` HEAD at session start: `48e6492 docs: lock phase 3 kickoff plan`.
- Phase 2 v0.2.0 beta foundation is already complete.
- Existing schema version before M1 code is v2.
- `Level.L2_SUMMARY` is now supported by `apply_recipe()` when a cached summary
  is supplied; missing summaries raise `missing_summary`.
- Segment schema/API foundation is now present:
  - SQLite v3 has `segments` and `segment_atoms`
  - APIs expose `view_mode`, `segments`, and `segment_status`
  - compact-derived fallback segments are deterministic
- LLM segmenter full/incremental foundation is now implemented:
  - real HTTP providers expose `complete()`
  - invalid LLM segment output falls back safely
  - existing labels are not renamed during incremental segmentation
  - current protected USER_MSG must remain its own segment
- HITL pending editor now defaults to segment-shaped rows, has five-level
  controls, L2 loading/error/disabled states, compact fallback banner, and
  Original/Compare tabs.
- Cache frontier analyzer is now implemented:
  - Anthropic uses explicit `cache_control` high-confidence frontier
  - OpenAI-compatible/DeepSeek use best-effort usage-history confidence
  - no compatible cache signal returns unknown
  - auto proposal only considers cache-safe eligible atoms
- Cache warning UI/API is now implemented:
  - pending detail returns `cache_frontier` and `cache_risks`
  - pending editor shows breaking-cache warnings with tokens/cost/confidence
  - OpenAI-compatible/DeepSeek and non-high-confidence warnings are labeled
    best-effort
  - unknown cache impact shows a lighter confidence banner
- Auto with cached L2 is now implemented:
  - `auto.allow_l2_summary` is the primary opt-in flag
  - direct auto rewrite is active only when `mode.default=auto` or
    `auto.enabled=true`
  - cached L2 is selected only for cache-safe eligible atoms
  - no key/provider, disabled summarizer, missing summary, or timeout falls back
    to Phase 2 L4 behavior
- HITL GA editor polish is now implemented:
  - undo/redo snapshot stacks cover levels and pins
  - pins force L3 locally and are sent in `pinned_atoms`
  - localStorage drafts restore levels and pins for the pending request
  - keyboard shortcuts stay within SET_LEVEL/pin/reset/release/use-auto scope
- v0.3.0 release docs, synthetic benchmark, and user-authorized real smoke are complete:
  - package versions are bumped to `0.3.0`
  - synthetic benchmark covers 140K tokens, cached L2 apply, and fallback
    segments
  - OpenCode/DeepSeek real paid smoke completed through ctxpress on 2026-05-10
  - edited HITL release path completed on a DeepSeek OpenAI-compatible request
    with unprotected history; credentials were not written to repo files
- `.codex-goal/` initially contained only `checklist.md`; this session rebuilt
  the missing durable ledger files.
