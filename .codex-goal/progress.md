# Phase 3 Progress

## Completed

- Completed read-only project review on 2026-05-10:
  - reread required `.codex-goal/*` continuation ledger files
  - reviewed Phase 3 contract/release docs, architecture, roadmap, README,
    product guide, backend modules, frontend HITL editor, current uncommitted
    diff, and validation surface
  - confirmed current codebase still matches the main Phase 3 invariants:
    default transparent path, SQLite gate for rewrite modes, atom-keyed
    recipes, derived segments, explicit L2 missing-summary behavior, and
    no heavy new dependencies
  - identified post-release maintenance concerns for future work:
    large route/proxy/store/editor files, small docs wording drift, and a
    pending-detail summary merge edge case to consider if continuing polish
- Read required continuation files:
  - `AGENTS.md`
  - `.codex-goal/checklist.md`
  - `docs/phase3-kickoff-review.md`
  - `docs/rfc/0004-phase3-multilevel-hitl-ga.md`
  - `docs/00-vision.md` sections 三 and 六
  - `docs/01-architecture.md`
  - `docs/roadmap.md`
  - `docs/AGENT_HANDOVER.md`
  - `docs/REVIEWER_HANDOVER.md`
- Audited Phase 3 kickoff commit `48e6492` and confirmed it modified the M0
  contract documents.
- Reconstructed missing `.codex-goal/` ledger files.
- Completed M1 summary foundation:
  - added `ctxpress/blocks/summarizer.py`
  - migrated SQLite store to schema v3 with `summary_cache`
  - added `get_summary(content_hash, model_key)` and `write_summary(...)`
  - added `blocks.summarizer` config skeleton and example YAML
  - added focused summary/config/store tests
- Verified M1 with targeted pytest, ruff check, ruff format check, diff check,
  and full pytest.
- Completed M2 provider/budget foundation:
  - added provider-ready `SummaryRequest`
  - implemented Anthropic HTTP summary provider
  - implemented OpenAI-compatible HTTP summary provider
  - implemented DeepSeek provider as OpenAI-compatible with distinct identity
  - added provider factory using configured env key lookup
  - added timeout/base URL/concurrency configuration
  - added per-provider semaphore concurrency limit
  - added daily budget guard that blocks eager overrun but allows on-demand
  - added mock-transport provider tests with no real network calls
- Completed M3 backend summary lifecycle:
  - added `SummaryScheduler`
  - RequestEnd triggers eager queue after usage threshold
  - eager skips protected and recent atoms
  - duplicate summary jobs are not re-queued
  - pending detail triggers HITL on-demand enqueue
  - pending detail returns per-atom `summary_statuses`
  - `SummaryStatusUpdated` events are broadcast-ready through existing WS
  - release/apply path remains non-blocking with respect to summary jobs
- Completed M4 L2 apply + preview/release integration:
  - `apply_recipe()` accepts cached L2 summaries for Anthropic and OpenAI-chat
  - L2 rewrites emit `[ctxpress summary: ...]` text plus cached summary body
  - L2 tool-call rewrites include cached summary in structured metadata
  - missing L2 summaries raise `missing_summary`; no silent L1 downgrade
  - atoms API exposes `L2_SUMMARY` only when summarizer config is enabled and a
    matching cached summary exists
  - preview, inspector, proxy apply, and HITL release load summaries from the
    SQLite cache
  - HITL release persists the actual applied L2 recipe result
  - L0 metadata and L4 tombstone replacement contracts are pinned by tests
- Completed M5 segment schema + deterministic fallback view:
  - added `SegmentId`/`Segment` domain model
  - added deterministic compact-derived fallback segments
  - expanded SQLite schema v3 with `segments` and `segment_atoms`
  - existing v3 stores backfill missing M5 segment tables on open
  - added segment read/write APIs on `SqliteStore` and `WriteAheadStore`
  - workspace, turn-atoms, and pending-detail APIs now return
    `view_mode`, `segments`, and `segment_status`
  - stale/missing persisted segments fall back to compact-derived segments
  - segment recompute is verified not to modify saved recipes
  - frontend API types now include segment view fields and `L2_SUMMARY`
- Completed M6 LLM segmenter foundation:
  - HTTP summary providers expose `complete()` for generic segment prompts
  - `Segmenter.segment_full()` renders full segmentation prompts, parses JSON,
    validates coverage, and writes persisted segments
  - `Segmenter.segment_incremental()` extends existing labels without
    renaming and creates new segments for new topics
  - parser rejects missing atoms, unknown atoms, duplicate atom assignment, and
    current protected USER_MSG atoms that are not their own segment
  - provider/parse failures fall back to cached segments or empty cache
  - HITL pending detail triggers optional segmenter补齐 before building segment
    view
  - provider unavailable/no segmenter still falls back to compact view
- Completed M7 HITL editor segment view + five-level controls:
  - pending editor defaults to `segments` instead of `compact_groups`
  - compact fallback shows a segment-unavailable banner
  - `LevelControl` supports L0/L1/L2/L3/L4
  - L2 is enabled only when present in atom `available_levels`
  - L2 queued/running/error/unavailable states surface through disabled controls
    and badges
  - pending editor adds Original and Compare tabs without rendering large raw
    JSON by default
  - pending detail API now includes `raw_request` for the Original tab
  - workspace controls also honor atom/group level availability
- Completed M8 cache frontier analyzer + price registry:
  - added `ctxpress/recipe/cache.py`
  - added `ctxpress/recipe/model_registry.py`
  - Anthropic cache frontier uses `cache_control` breakpoints with high
    confidence
  - OpenAI-compatible/DeepSeek use best-effort cache usage history with
    medium/low confidence
  - no OpenAI-compatible cache signal returns unknown instead of a false warning
  - SET_LEVEL risk classification returns safe/breaking/unknown, confidence,
    invalidated cached tokens, and estimated extra cost
  - initial cache price registry covers Anthropic, OpenAI-compatible, and
    DeepSeek models
  - auto proposal now accepts `eligible_atom_ids`; proxy/web auto paths pass
    only cache-safe atoms
- Completed M9 cache warning UI/API:
  - pending detail returns `cache_frontier`
  - pending detail returns per-atom `cache_risks`
  - pending editor derives warning state from current edited levels
  - breaking edits show invalidated cached tokens, estimated extra cost,
    confidence, and acknowledge action
  - OpenAI-compatible/DeepSeek lower-confidence warnings are labeled
    best-effort
  - unknown cache impact shows a lightweight confidence banner
  - safe edits show no extra warning
- Completed M10 auto mode with cached L2:
  - added `auto.allow_l2_summary` and bounded `auto.l2_timeout_s`
  - kept `auto.use_llm_summary` as a compatibility spelling
  - `propose_recipe()` can prefer `L2_SUMMARY` only when explicitly allowed and
    a cached summary is present for a cache-safe eligible atom
  - missing summaries, disabled summarizer, missing provider/key, and timeouts
    fall back to the Phase 2 L4 behavior
  - soft threshold queues eager summary prep without rewriting
  - hard threshold applies direct auto rewrite through the proxy and records the
    applied auto recipe
  - auto still filters through cache-safe atom IDs before any downgrade
- Completed M11 HITL GA editor polish:
  - pending editor state now has undo/redo snapshot stacks
  - atom pinning is supported locally and passed to release
  - Reset proposed restores the auto proposal
  - localStorage draft persistence restores levels/pins after refresh
  - keyboard shortcuts cover undo/redo, up/down selection, 0-4 level changes,
    pin toggle, release, and fallback-to-auto
  - basic accessibility attributes were added to tabs, level controls,
    warnings, selected atom rows, and release actions
- Completed M12 synthetic benchmark and release-candidate docs:
  - bumped Python and frontend package versions to `0.3.0`
  - added `tests/test_phase3_benchmark.py` for reproducible 100K+ synthetic
    cached-L2 benchmark
  - benchmark result: 140,337 input tokens, 82 atoms, 82 fallback segments,
    19 L2 atoms, 107,610 rewritten tokens, 2.9 ms benchmark path
  - added `docs/phase3-v0.3.0-release-notes.md`
  - updated README/docs roadmap/handover references for v0.3.0 release docs
  - reran full release validation commands
- Completed M12 user-authorized real smoke:
  - started ctxpress with SQLite persistence, HITL enabled, and DeepSeek
    upstream `https://api.deepseek.com`
  - confirmed OpenCode `deepseek/deepseek-v4-pro` traffic reached ctxpress as
    OpenAI-compatible `openai-chat`
  - released OpenCode request `a76db565ed08` through HITL with
    `recipe:hitl_user:a76db565ed08:f15175c3ff37`
  - confirmed upstream DeepSeek completion with status 200 and response preview
    `ctxpress coordinated HITL ok`
  - verified edited HITL release on DeepSeek request `52b4e27fbe90`, changing
    unprotected atom `atom:76d6ad30a4e3b4c7` to `L1_PREVIEW`
  - confirmed Inspector API exposes raw request, rewritten request, rewritten
    view, and changed atom for the edited release
  - updated release docs from release candidate to release-ready

## In Progress

- None.

## Remaining

- None.

## Blockers

- None.

## Open Questions

- None.
