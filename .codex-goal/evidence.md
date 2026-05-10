# Phase 3 Evidence

## 2026-05-10 - Read-only Project Review

Purpose:

- Comprehensive project understanding and opinion pass requested by the user.
- No business-code edits were made for the review; the only ledger edits were
  this evidence/progress note.

Files and areas reviewed:

- `.codex-goal/objective.md`, `memory.md`, `decisions.md`, `checklist.md`,
  `progress.md`, `evidence.md`
- `docs/phase3-kickoff-review.md`
- `docs/rfc/0004-phase3-multilevel-hitl-ga.md`
- `docs/00-vision.md` sections 三 and 六
- `docs/01-architecture.md`
- `docs/roadmap.md`
- `docs/AGENT_HANDOVER.md`
- `docs/REVIEWER_HANDOVER.md`
- `README.md`, `ctxpress.yaml.example`, `docs/phase3-v0.3.0-release-notes.md`,
  `docs/product-function-guide.md`
- Core backend modules under `ctxpress/config.py`, `blocks/`, `recipe/`,
  `store/`, `proxy/`, and `web/routes.py`
- Frontend HITL/Inspector surfaces under `frontend/src/api/`,
  `frontend/src/store/`, and `frontend/src/components/`
- Current uncommitted diff and worktree status.

Commands run:

```bash
git status --short
git diff --stat
git diff --name-only
git diff --check
.venv/bin/pytest -q tests/test_recipe_apply.py tests/test_web_routes.py
.venv/bin/pytest -q
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
cd frontend && npm run typecheck
cd frontend && npm run build
```

Results:

- Targeted backend tests: `138 passed in 19.78s`.
- Full Python regression: `517 passed, 2 warnings in 50.54s`.
- Ruff lint: `All checks passed!`.
- Ruff format check: `72 files already formatted`.
- Whitespace check: no output from `git diff --check`.
- Frontend typecheck: passed.
- Frontend build: passed; Vite output JS gzip size `77.13 kB`.
- Warnings were dependency deprecations from `websockets` / `uvicorn`.
- Worktree still has pre-existing/uncommitted changes plus this ledger update:
  `ctxpress/recipe/apply.py`, `ctxpress/web/routes.py`, `docs/README.md`,
  `frontend/src/api/hitl.ts`, `frontend/src/components/PendingEditor.tsx`,
  `tests/test_recipe_apply.py`, `tests/test_web_routes.py`,
  `docs/product-function-guide.md`, `.codex-goal/progress.md`,
  `.codex-goal/evidence.md`.

## 2026-05-10 - Continuation Startup

Commands run:

```bash
pwd && rg --files -g 'AGENTS.md' -g '.codex-goal/*.md'
```

Result:

- Working directory:
  `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/ctxpress`
- Found `AGENTS.md`.
- Initial `rg --files` output did not list the hidden `.codex-goal` file, so a
  follow-up `find` was used.

Commands run:

```bash
find . -maxdepth 2 -name '.codex-goal' -o -path './.codex-goal/*'
git status --short
```

Result:

- Found `.codex-goal` and `.codex-goal/checklist.md`.
- Worktree status at startup:
  - `?? .codex-goal/`
  - `?? AGENTS.md`

## 2026-05-10 - Required Reading

Files read:

- `AGENTS.md`
- `.codex-goal/checklist.md`
- `docs/phase3-kickoff-review.md`
- `docs/rfc/0004-phase3-multilevel-hitl-ga.md`
- `docs/00-vision.md`
- `docs/01-architecture.md`
- `docs/roadmap.md`
- `docs/AGENT_HANDOVER.md`
- `docs/REVIEWER_HANDOVER.md`

## 2026-05-10 - M0 Contract Audit

Commands run:

```bash
git show --stat --oneline --decorate --no-renames 48e6492
git show --name-only --format='%H%n%s' 48e6492
```

Result:

- HEAD is `48e64920c9d4a6683c553ccea5327b491c586686`.
- Commit subject: `docs: lock phase 3 kickoff plan`.
- Files changed by the M0 contract commit:
  - `docs/01-architecture.md`
  - `docs/AGENT_HANDOVER.md`
  - `docs/README.md`
  - `docs/REVIEWER_HANDOVER.md`
  - `docs/phase3-kickoff-review.md`
  - `docs/rfc/0004-phase3-multilevel-hitl-ga.md`
  - `docs/roadmap.md`
- The commit stat shows 520 insertions and 63 deletions across 7 docs files.

M0 audit conclusion:

- Phase 3 schema/config/provider/fallback/cache-warning contract is already
  present in docs.
- Runtime Phase 3 code has not started; current SQLite schema is still v2.

## 2026-05-10 - M1 Implementation Evidence

Files changed/added:

- `ctxpress/blocks/summarizer.py`
- `ctxpress/blocks/__init__.py`
- `ctxpress/config.py`
- `ctxpress/store/sqlite.py`
- `ctxpress.yaml.example`
- `tests/test_blocks_summarizer.py`
- `tests/test_config.py`
- `tests/test_sqlite_store.py`

Implemented:

- SQLite schema v3 adds `summary_cache`.
- Summary cache key is `(content_hash, model_key)`.
- Store API:
  - `get_summary(content_hash, model_key)`
  - `write_summary(summary)`
- Summary domain model:
  - `SummaryRecord`
  - `SummaryProvider`
  - `StaticSummaryProvider`
  - `summary_model_key(...)`
  - `build_summary_record(...)`
- Config skeleton:
  - `blocks.summarizer.enabled`
  - `blocks.summarizer.provider`
  - `blocks.summarizer.model`
  - `blocks.summarizer.api_key_env`
  - `blocks.summarizer.eager_threshold`
  - `blocks.summarizer.max_concurrent`
  - `blocks.summarizer.cache_scope`
  - `blocks.summarizer.daily_budget_usd`
  - `blocks.summarizer.timeout_s`

Commands run:

```bash
.venv/bin/pytest -q tests/test_sqlite_store.py tests/test_config.py tests/test_blocks_summarizer.py
```

Result:

- `63 passed in 0.68s`

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
```

Result:

- `All checks passed!`
- `64 files already formatted`

Command run:

```bash
.venv/bin/pytest -q
```

Result:

- `442 passed, 3 warnings in 53.79s`
- Warnings were existing/dependency-style warnings:
  - `websockets.legacy` deprecation
  - `WebSocketServerProtocol` deprecation
  - `PytestUnhandledThreadExceptionWarning` in
    `tests/test_proxy_integration.py::test_held_upstream_error_returns_502`
    from an assertion inside a spawned test thread, while the test suite still
    exited green.

Command run:

```bash
git diff --check
```

Result:

- No output; whitespace check passed.

## 2026-05-10 - M10 Auto Mode With Cached L2 Evidence

Files changed/added for M10:

- `ctxpress/config.py`
- `ctxpress.yaml.example`
- `ctxpress/recipe/propose.py`
- `ctxpress/blocks/summary_scheduler.py`
- `ctxpress/proxy/server.py`
- `ctxpress/web/routes.py`
- `tests/test_config.py`
- `tests/test_recipe_propose.py`
- `tests/test_summary_scheduler.py`
- `tests/test_web_routes.py`
- `tests/test_proxy_integration.py`

Implemented:

- `auto.allow_l2_summary` primary opt-in flag.
- `auto.l2_timeout_s` bounded wait for hard-threshold auto summary work.
- `auto.use_llm_summary` retained as compatibility spelling.
- `propose_recipe()` can prefer `L2_SUMMARY` only when an eligible atom has a
  cached summary and auto L2 is enabled.
- Missing summary keeps the Phase 2 L4 fallback.
- Web proposal and HITL proposed auto recipe pass cache-safe atoms and cached
  summaries into proposal/apply.
- Direct proxy auto mode applies a proposal when `mode.default=auto` or
  `auto.enabled=true` and usage reaches the hard threshold.
- Soft threshold queues eager summary prep only.
- Auto summary waiting uses eager budget semantics and does not bypass the
  daily eager budget.

Initial focused validation:

```bash
.venv/bin/pytest -q tests/test_config.py::TestAutoConfigValidation tests/test_recipe_propose.py::TestL2OptIn tests/test_summary_scheduler.py::test_auto_eager_wait_has_strict_timeout
.venv/bin/pytest -q tests/test_web_routes.py::test_proposal_uses_cached_l2_when_auto_opted_in
```

Result:

- First focused proposal tests failed because the new test fixtures used a
  context window below the hard-threshold trigger; fixtures were corrected.
- First focused web proposal test failed for the same context-window reason;
  fixture was corrected with a per-model context-window override.

Final focused commands run:

```bash
.venv/bin/pytest -q tests/test_config.py::TestAutoConfigValidation tests/test_recipe_propose.py::TestL2OptIn tests/test_summary_scheduler.py::test_auto_eager_wait_has_strict_timeout
.venv/bin/pytest -q tests/test_web_routes.py::test_proposal_uses_cached_l2_when_auto_opted_in
.venv/bin/pytest -q tests/test_proxy_integration.py::test_auto_mode_uses_cached_l2_summary
.venv/bin/pytest -q tests/test_config.py tests/test_recipe_propose.py tests/test_summary_scheduler.py tests/test_web_routes.py::test_proposal_uses_cached_l2_when_auto_opted_in tests/test_proxy_integration.py::test_auto_mode_uses_cached_l2_summary
```

Result:

- Config/proposal/scheduler M10 focus: `10 passed in 0.35s`.
- Web proposal cached-L2 focus: `1 passed in 0.53s`.
- Direct proxy auto cached-L2 focus: `1 passed, 2 warnings in 0.80s`.
- Broader M10 focus: `63 passed, 2 warnings in 1.19s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
python3 -m py_compile ctxpress/proxy/server.py ctxpress/blocks/summary_scheduler.py ctxpress/recipe/propose.py ctxpress/web/routes.py ctxpress/config.py
.venv/bin/pytest -q
```

Result:

- Python lint: `All checks passed!`
- Python format: `71 files already formatted`
- `git diff --check`: no output; whitespace check passed
- Python compile check: no output; compile passed
- Final M10 full Python run: `510 passed, 2 warnings in 48.30s`
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M4 L2 Apply/API/Proxy Evidence

Files changed/added for M4:

- `ctxpress/recipe/apply.py`
- `ctxpress/web/routes.py`
- `ctxpress/proxy/server.py`
- `tests/test_recipe_apply.py`
- `tests/test_web_routes.py`
- `tests/test_proxy_integration.py`

Implemented:

- `apply_recipe(..., summaries=...)` supports `Level.L2_SUMMARY`.
- L2 Anthropic/OpenAI text rewrites use cached summary text with a structured
  `[ctxpress summary: ...]` header.
- L2 tool-call rewrites include the cached summary in structured metadata.
- Missing/blank L2 summaries raise `missing_summary`.
- Atoms serialization exposes `L2_SUMMARY` only when summarizer config is
  enabled and a matching cached summary is available.
- Preview, inspector visibility, proxy apply, and HITL release pass summary
  cache values into recipe apply.
- HITL release rejects missing L2 summary before upstream replay and persists
  successful L2 release as an applied recipe.
- L0 metadata and L4 tombstone replacement contracts have explicit
  non-LLM/single-line snapshot coverage.

Focused commands run:

```bash
.venv/bin/pytest -q tests/test_recipe_apply.py tests/test_web_routes.py::test_preview_l2_missing_summary tests/test_web_routes.py::test_atoms_available_levels_include_l2_when_summary_cached tests/test_web_routes.py::test_preview_l2_summary_success tests/test_web_routes.py::test_release_l2_missing_summary tests/test_web_routes.py::test_release_l2_with_cached_summary tests/test_proxy_integration.py::test_hold_release_l2_summary_records_applied_recipe
.venv/bin/pytest -q tests/test_recipe_apply.py::TestReplacementTextFormat
```

Result:

- M4 L2 focused suite: `39 passed, 2 warnings in 1.90s`.
- L0/L4 replacement contract focus after adding the contract test:
  `4 passed in 0.04s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn` in proxy
  integration tests.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
```

Result:

- `All checks passed!`
- `66 files already formatted`
- No output from `git diff --check`; whitespace check passed.

Command run:

```bash
.venv/bin/pytest -q
```

Result:

- Final M4 full run: `472 passed, 2 warnings in 48.21s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M5 Segment Schema/API Evidence

Files changed/added for M5:

- `ctxpress/blocks/model.py`
- `ctxpress/blocks/segmenter.py`
- `ctxpress/blocks/__init__.py`
- `ctxpress/store/sqlite.py`
- `ctxpress/web/routes.py`
- `frontend/src/api/types.ts`
- `tests/test_blocks_model.py`
- `tests/test_sqlite_store.py`
- `tests/test_web_routes.py`

Implemented:

- `SegmentId` and `Segment` domain model.
- Deterministic fallback segments derived from `CompactGroup`.
- SQLite v3 tables:
  - `segments`
  - `segment_atoms`
- Existing v3 databases backfill missing M5 segment tables on open.
- Store APIs:
  - `get_segments(session_id)`
  - `write_segments(session_id, segments)`
  - `put_segments(segments)`
- API shape on turn-atoms, workspace, and pending-detail:
  - `view_mode`
  - `segments`
  - `segment_status`
  - retained `compact_groups`
- Stale persisted segments fall back to compact-derived segments.
- Segment rewrite/recompute does not mutate saved recipes.
- Frontend API types include segment fields and `L2_SUMMARY`.

Focused command run:

```bash
.venv/bin/pytest -q tests/test_blocks_model.py tests/test_sqlite_store.py::test_fresh_db_creates_v3_schema tests/test_sqlite_store.py::test_fresh_db_segment_tables_exist tests/test_sqlite_store.py::test_v1_db_migrates_to_v3 tests/test_sqlite_store.py::test_v2_db_migrates_to_v3_preserves_recipes tests/test_sqlite_store.py::test_existing_v3_db_without_segments_backfills_m5_tables tests/test_sqlite_store.py::test_segments_round_trip_and_replace tests/test_sqlite_store.py::test_segment_rewrite_does_not_change_saved_recipe tests/test_web_routes.py::test_turn_atoms_returns_compact_view_when_no_segments tests/test_web_routes.py::test_turn_atoms_returns_compact_view_when_segments_stale tests/test_web_routes.py::test_workspace_returns_stored_segment_view_when_current tests/test_web_routes.py::test_pending_detail_success
```

Result:

- M5 focused suite: `23 passed in 0.59s`.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
npm run typecheck
npm run build
```

Result:

- Python lint: `All checks passed!`
- Python format: `67 files already formatted`
- `git diff --check`: no output; whitespace check passed
- Frontend typecheck: `tsc --noEmit` passed
- Frontend build: `tsc -b && vite build` passed; Vite built 50 modules

Command run:

```bash
.venv/bin/pytest -q
```

Result:

- Final M5 full run: `481 passed, 2 warnings in 47.50s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M6 LLM Segmenter Evidence

Files changed/added for M6:

- `ctxpress/blocks/summarizer.py`
- `ctxpress/blocks/segmenter.py`
- `ctxpress/proxy/server.py`
- `ctxpress/web/routes.py`
- `tests/test_segmenter.py`
- `tests/test_blocks_summarizer.py`
- `tests/test_web_routes.py`

Implemented:

- Real HTTP providers expose `complete(...)` for segment prompts.
- Full segmentation:
  - prompt rendering
  - JSON object parsing, including fenced JSON
  - segment creation and persistence
  - coverage/current-user validation
- Incremental segmentation:
  - `extend:<existing label>` without label rename
  - `new:<label>` for new segments
  - per-new-atom decision validation
- Fallback:
  - provider/parse/validation failure returns cached segments or empty cache
  - pending-detail with no usable segmenter remains compact fallback
- HITL:
  - pending-detail triggers optional segmenter补齐 before segment view
    serialization

Focused commands run:

```bash
.venv/bin/pytest -q tests/test_segmenter.py tests/test_blocks_summarizer.py::test_openai_compatible_provider_complete_uses_prompt_and_max_tokens tests/test_web_routes.py::test_pending_detail_triggers_segmenter_and_returns_segment_view
.venv/bin/pytest -q tests/test_segmenter.py tests/test_blocks_summarizer.py tests/test_summary_scheduler.py tests/test_web_routes.py::test_pending_detail_success tests/test_web_routes.py::test_pending_detail_triggers_segmenter_and_returns_segment_view tests/test_web_routes.py::test_turn_atoms_returns_compact_view_when_no_segments tests/test_web_routes.py::test_turn_atoms_returns_compact_view_when_segments_stale tests/test_web_routes.py::test_workspace_returns_stored_segment_view_when_current
```

Result:

- M6 narrow focused suite: `11 passed in 0.40s`.
- M6 broader focused suite: `39 passed in 0.59s`.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
```

Result:

- Python lint: `All checks passed!`
- Python format: `68 files already formatted`
- `git diff --check`: no output; whitespace check passed

Command run:

```bash
.venv/bin/pytest -q
```

Result:

- Final M6 full run: `492 passed, 2 warnings in 50.49s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M7 HITL Editor Segment View Evidence

Files changed/added for M7:

- `ctxpress/web/routes.py`
- `frontend/src/api/types.ts`
- `frontend/src/components/LevelControl.tsx`
- `frontend/src/components/PendingEditor.tsx`
- `frontend/src/components/WorkspaceSection.tsx`
- `tests/test_web_routes.py`

Implemented:

- Pending editor defaults to `segments`.
- Compact fallback banner appears when `view_mode=compact`.
- Five-level `LevelControl` supports L0/L1/L2/L3/L4.
- L2 uses atom `available_levels` and `summary_statuses` for ready/loading/error
  disabled states.
- Pending editor has Segments / Original / Compare tabs.
- Original tab uses `raw_request` from pending detail and is not rendered in the
  default segment view.
- Compare tab uses existing `preview.per_atom_diff`.
- Workspace controls also honor atom/group level availability after L2 was added
  to the shared `LevelControl`.

Commands run:

```bash
npm run typecheck
npm run build
.venv/bin/pytest -q tests/test_web_routes.py::test_pending_detail_success tests/test_web_routes.py::test_pending_detail_triggers_segmenter_and_returns_segment_view
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
.venv/bin/pytest -q
```

Result:

- Frontend typecheck: `tsc --noEmit` passed.
- Frontend build: `tsc -b && vite build` passed; Vite built 50 modules.
- M7 pending API focus: `2 passed in 0.87s`.
- Python lint: `All checks passed!`
- Python format: `68 files already formatted`
- `git diff --check`: no output; whitespace check passed
- Final M7 full Python run: `492 passed, 2 warnings in 49.47s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M8 Cache Frontier Analyzer Evidence

Files changed/added for M8:

- `ctxpress/recipe/cache.py`
- `ctxpress/recipe/model_registry.py`
- `ctxpress/recipe/propose.py`
- `ctxpress/proxy/server.py`
- `ctxpress/web/routes.py`
- `tests/test_recipe_cache.py`

Implemented:

- Cache frontier inference:
  - Anthropic explicit `cache_control` system/tool/message breakpoints
  - OpenAI-compatible/DeepSeek best-effort cache hit/create usage history
  - unknown state when no OpenAI-compatible cache signal exists
- SET_LEVEL risk classification:
  - safe
  - breaking
  - unknown
- Confidence labels:
  - high
  - medium
  - low
  - unknown
- Estimated invalidated cached tokens and extra cost when a price is known.
- Initial cache price registry for Anthropic, OpenAI-compatible, and DeepSeek.
- Auto proposal filtering through `eligible_atom_ids` so auto only downgrades
  cache-safe atoms.

External references checked for pricing:

- https://docs.anthropic.com/en/docs/about-claude/pricing
- https://platform.openai.com/docs/pricing/
- https://api-docs.deepseek.com/quick_start/pricing-details-usd

Focused commands run:

```bash
.venv/bin/pytest -q tests/test_recipe_cache.py tests/test_recipe_propose.py tests/test_web_routes.py::test_proposal_success
.venv/bin/pytest -q tests/test_recipe_cache.py tests/test_recipe_propose.py tests/test_web_routes.py::test_proposal_success tests/test_web_routes.py::test_proposal_block_levels_string_enum tests/test_proxy_integration.py::test_hold_use_auto_upstream_receives_proposed
```

Result:

- First M8 focused suite: `26 passed in 0.50s`.
- Broader M8 focused suite: `28 passed, 2 warnings in 1.13s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn` in proxy
  integration.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
.venv/bin/pytest -q
```

Result:

- Python lint: `All checks passed!`
- Python format: `71 files already formatted`
- `git diff --check`: no output; whitespace check passed
- Final M8 full Python run: `500 passed, 2 warnings in 50.05s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M9 Cache Warning UI Evidence

Files changed/added for M9:

- `ctxpress/web/routes.py`
- `frontend/src/api/types.ts`
- `frontend/src/components/PendingEditor.tsx`
- `tests/test_web_routes.py`

Implemented:

- Pending detail API fields:
  - `cache_frontier`
  - `cache_risks`
- Pending editor cache warning behavior:
  - breaking banner with invalidated cached tokens, estimated extra cost,
    confidence, and acknowledge button
  - best-effort label for OpenAI-compatible/DeepSeek or lower-confidence
    warnings
  - unknown cache impact banner
  - safe edits show no extra warning

Commands run:

```bash
npm run typecheck
npm run build
.venv/bin/pytest -q tests/test_web_routes.py::test_pending_detail_includes_cache_warning_fields tests/test_web_routes.py::test_pending_detail_success
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
.venv/bin/pytest -q
```

Result:

- Frontend typecheck: `tsc --noEmit` passed.
- Frontend build: `tsc -b && vite build` passed; Vite built 50 modules.
- M9 pending cache API focus: `2 passed in 1.26s`.
- Python lint: `All checks passed!`
- Python format: `71 files already formatted`
- `git diff --check`: no output; whitespace check passed
- Final M9 full Python run: `501 passed, 2 warnings in 49.76s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - M3 Scheduler/API Evidence

Files changed/added for M3:

- `ctxpress/blocks/summary_scheduler.py`
- `ctxpress/observe/events.py`
- `ctxpress/observe/__init__.py`
- `ctxpress/proxy/server.py`
- `ctxpress/proxy/hold.py`
- `ctxpress/web/routes.py`
- `tests/test_summary_scheduler.py`
- `tests/test_web_routes.py`

Implemented:

- Event lifecycle:
  - scheduler records `RequestStart.raw_body`
  - scheduler reacts to matching successful `RequestEnd`
  - eager generation queues only when usage ratio exceeds
    `blocks.summarizer.eager_threshold`
- HITL lifecycle:
  - `PendingReview` carries `raw_body`
  - `GET /_api/hitl/pending/{request_id}` triggers on-demand summary enqueue
  - response includes `summary_statuses` keyed by atom_id
- Status observability:
  - statuses include `missing`, `queued`, `running`, `ready`, `error`,
    `unavailable`
  - `SummaryStatusUpdated` events flow through the existing WebSocket broadcaster
- Safety:
  - eager skips protected atoms and last `protected_recent_atoms`
  - duplicate jobs for the same `(content_hash, model_key)` are not re-queued
  - release/apply does not wait for summary jobs

Commands run:

```bash
.venv/bin/pytest -q tests/test_summary_scheduler.py tests/test_blocks_summarizer.py tests/test_config.py tests/test_web_routes.py::test_pending_detail_success tests/test_web_routes.py::test_pending_detail_includes_summary_statuses_with_scheduler
```

Result:

- Initial M3 focused run found the eager test fixture used `claude-test`, which
  matched built-in `claude-` context-window heuristics and therefore stayed
  below threshold. The test was fixed to use `test-model` so config default
  context window applies.
- Final focused result: `57 passed in 0.54s`

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
```

Result:

- `All checks passed!`
- `66 files already formatted`

Command run:

```bash
.venv/bin/pytest -q
```

Result:

- Final M3 full run: `464 passed, 2 warnings in 47.11s`.
- Warnings are existing dependency deprecations from `websockets`/`uvicorn`.

Command run:

```bash
git diff --check
```

Result:

- No output; whitespace check passed.

Dependency audit command:

```bash
rg -n "torch|sentence-transformers|PostgreSQL|Redis|aiosqlite|sqlmodel" pyproject.toml ctxpress tests docs .codex-goal
```

Result:

- No forbidden dependency appears in `pyproject.toml`, `ctxpress/`, or `tests/`.
- Matches are only existing documentation/ledger references to forbidden
  technologies.

## 2026-05-10 - M2 Provider/Budget Evidence

Files changed/added since M1:

- `ctxpress/blocks/summarizer.py`
- `ctxpress/config.py`
- `ctxpress.yaml.example`
- `tests/test_blocks_summarizer.py`
- `tests/test_config.py`

Implemented:

- `SummaryRequest` carries raw atom text/preview/context hint for provider
  prompts.
- `AnthropicSummaryProvider` uses `httpx.AsyncClient` with injectable transport.
- `OpenAICompatibleSummaryProvider` uses `httpx.AsyncClient` with injectable
  transport.
- `DeepSeekSummaryProvider` reuses OpenAI-compatible chat-completions shape and
  exposes provider/model key as `deepseek:{model}`.
- `build_summary_provider(...)` reads API keys from an injected environment
  mapping or `os.environ`; missing API key returns `None` rather than raising a
  startup error.
- HTTP providers enforce `max_concurrent` with an internal semaphore.
- `DailySummaryBudget` implements eager budget refusal and on-demand allowance.

Commands run:

```bash
.venv/bin/pytest -q tests/test_blocks_summarizer.py tests/test_config.py tests/test_sqlite_store.py
```

Result:

- First M2 run found two test expectation failures: OpenAI-compatible and
  DeepSeek requests correctly resolved to `/v1/chat/completions`, while tests
  expected `/chat/completions`.
- After fixing expectations and adding concurrency coverage:
  `77 passed in 0.72s`

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
```

Result:

- `All checks passed!`
- `64 files already formatted`

Command run:

```bash
.venv/bin/pytest -q
```

Result:

- First M2 full run before concurrency addition: `455 passed, 2 warnings in 50.08s`.
- Final M2 full run after concurrency addition:
  `456 passed, 2 warnings in 49.12s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn` in existing
  proxy integration tests.

Command run:

```bash
git diff --check
```

Result:

- No output; whitespace check passed.

## 2026-05-10 - M11 HITL GA Editor Polish Evidence

Files changed for M11:

- `frontend/src/store/pending.ts`
- `frontend/src/components/PendingEditor.tsx`
- `frontend/src/components/LevelControl.tsx`

Implemented:

- Editor snapshot stacks for undo/redo.
- Atom pinning with `pinned_atoms` passed to release.
- Reset to proposed action.
- Local draft persistence in `localStorage` keyed by pending request id.
- Draft restore validates current atom IDs before applying saved levels/pins.
- Keyboard shortcuts:
  - undo/redo
  - up/down selection
  - 0-4 level changes
  - pin toggle
  - release
  - use-auto fallback
- Accessibility polish:
  - `role=tablist`/`role=tab` for pending views
  - `role=alert` for cache warning banners
  - `aria-label`/`aria-pressed` on level and pin controls
  - selected atom row state through `aria-selected`
  - release/use-auto action labels

Initial validation:

```bash
npm run typecheck
npm run build
```

Result:

- First run found TypeScript narrowness errors for optional selected atom IDs
  and undo/redo stack entries. Guards were added.

Final commands run:

```bash
npm run typecheck
npm run build
git diff --check
```

Result:

- Frontend typecheck: `tsc --noEmit` passed.
- Frontend build: `tsc -b && vite build` passed; Vite built 50 modules.
- `git diff --check`: no output; whitespace check passed.

## 2026-05-10 - M12 Release Candidate Evidence

Files changed/added for M12:

- `ctxpress/version.py`
- `pyproject.toml`
- `frontend/package.json`
- `frontend/package-lock.json`
- `tests/test_phase3_benchmark.py`
- `docs/phase3-v0.3.0-release-notes.md`
- `README.md`
- `docs/README.md`
- `docs/roadmap.md`
- `docs/AGENT_HANDOVER.md`
- `docs/REVIEWER_HANDOVER.md`

Implemented:

- Version metadata bumped to `0.3.0`.
- Reproducible 100K+ synthetic benchmark test.
- v0.3.0 release-candidate notes with benchmark, validation matrix,
  real-client smoke checklist, code-size review, and known boundaries.
- README/docs roadmap/handover updated from Phase 3 kickoff status to v0.3.0
  release-candidate status.

Benchmark command:

```bash
.venv/bin/pytest -q -s tests/test_phase3_benchmark.py::test_phase3_synthetic_100k_cached_l2_benchmark
```

Result:

```text
phase3_100k_benchmark atoms=82 segments=82 tokens=140337 rewritten=107610 l2_atoms=19 elapsed_ms=2.9
1 passed in 0.02s
```

Non-consuming real-client detection commands:

```bash
which opencode
which claude
opencode --version
claude --version
env | rg '^(ANTHROPIC_API_KEY|OPENAI_API_KEY|DEEPSEEK_API_KEY)='
```

Result:

- `opencode`: `/opt/homebrew/bin/opencode`
- `claude`: `/Users/huangzhenghao/.nvm/versions/node/v22.20.0/bin/claude`
- `opencode --version`: `1.14.41`
- `claude --version`: `2.1.128 (Claude Code)`
- No `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or `DEEPSEEK_API_KEY` was present
  in the Codex process environment.

Real paid smoke status:

- Not executed.
- Reason: real OpenCode/Claude Code smoke can send paid provider requests and
  requires explicit user authorization.

Release validation commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
cd frontend && npm run typecheck
cd frontend && npm run build
.venv/bin/pytest -q
```

Result:

- Python lint: `All checks passed!`
- Python format: `72 files already formatted`
- `git diff --check`: no output; whitespace check passed
- Frontend typecheck: `ctxpress-ui@0.3.0 typecheck` / `tsc --noEmit` passed.
- Frontend build: `ctxpress-ui@0.3.0 build` / `tsc -b && vite build` passed;
  Vite built 50 modules.
- Full Python regression: `511 passed, 2 warnings in 50.23s`.
- Warnings are dependency deprecations from `websockets`/`uvicorn`.

## 2026-05-10 - Completion Audit Evidence

Files inspected:

- `AGENTS.md`
- `.codex-goal/objective.md`
- `.codex-goal/memory.md`
- `.codex-goal/checklist.md`
- `.codex-goal/progress.md`
- `.codex-goal/decisions.md`
- `.codex-goal/evidence.md`
- `docs/phase3-v0.3.0-release-notes.md`
- `docs/phase3-kickoff-review.md`
- `docs/rfc/0004-phase3-multilevel-hitl-ga.md`

Audit conclusion before user authorization:

- M0-M11 and M12 synthetic benchmark/release-doc work are complete with concrete
  artifacts and validation evidence.
- Required release validation passed.
- At that point, the objective was incomplete because M12 still required
  real-client smoke evidence, and the available evidence only contained
  non-consuming client detection plus an explicit paid-smoke authorization
  blocker.
- This audit was superseded later on 2026-05-10 after the user authorized and
  Codex completed the DeepSeek real smoke below.

## 2026-05-10 - M12 User-Authorized DeepSeek Real Smoke Evidence

User provided DeepSeek OpenAI-compatible model/base URL/API key details and
authorized a small paid smoke. The API key is treated as sensitive:

- not written to repo files;
- not copied into `.codex-goal/` evidence;
- not echoed in command output.

Smoke runtime:

- ctxpress config: `.codex-goal/phase3-smoke-ctxpress.yaml`
- listen: `127.0.0.1:5757`
- upstream: `https://api.deepseek.com`
- persistence: `/private/tmp/ctxpress-phase3-smoke.db`
- HITL: enabled
- OpenCode provider base URL: existing local config points DeepSeek at
  `http://127.0.0.1:5757`
- model: `deepseek-v4-pro`

Server command:

```bash
.venv/bin/python -m ctxpress.cli proxy -c .codex-goal/phase3-smoke-ctxpress.yaml --log-level info
```

OpenCode command:

```bash
opencode run --pure --dir /private/tmp --model deepseek/deepseek-v4-pro --title ctxpress-phase3-smoke --format json "Reply with only: ctxpress coordinated HITL ok"
```

Result:

```text
ctxpress coordinated HITL ok
```

Durable store evidence for the OpenCode request:

```json
{
  "request_id": "a76db565ed08",
  "format": "openai-chat",
  "model": "deepseek-v4-pro",
  "streaming": true,
  "upstream_url": "https://api.deepseek.com/chat/completions",
  "status_code": 200,
  "usage": {
    "input_tokens": 44,
    "output_tokens": 35,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 12672
  },
  "response_preview": "ctxpress coordinated HITL ok",
  "recipe": {
    "recipe_id": "recipe:hitl_user:a76db565ed08:f15175c3ff37",
    "source": "hitl_user",
    "apply_status": "applied",
    "estimated_tokens_saved": 0
  }
}
```

Observation:

- The OpenCode request contained only protected atoms (`TOOLS_DEF`,
  `SYSTEM_PROMPT`, current `USER_MSG`), so the release kept atoms at `L3_FULL`
  rather than violating protected-atom invariants.

Edited HITL release smoke:

- Sent a low-cost OpenAI-compatible DeepSeek request through ctxpress with
  history so an unprotected atom existed.
- Released request `52b4e27fbe90` with atom `atom:76d6ad30a4e3b4c7` set to
  `L1_PREVIEW`.

Result:

```json
{
  "request_id": "52b4e27fbe90",
  "format": "openai-chat",
  "model": "deepseek-v4-pro",
  "atom_count": 4,
  "target_atom": "atom:76d6ad30a4e3b4c7",
  "target_kind": "USER_MSG",
  "target_tokens": 15,
  "release": {
    "status": "released",
    "request_id": "52b4e27fbe90",
    "recipe_id": "recipe:hitl_user:52b4e27fbe90:c47c36ce56d2"
  },
  "upstream_status": 200
}
```

Durable store evidence for the edited release:

```json
{
  "request_id": "52b4e27fbe90",
  "format": "openai-chat",
  "model": "deepseek-v4-pro",
  "streaming": false,
  "upstream_url": "https://api.deepseek.com/chat/completions",
  "history_messages": 2,
  "status_code": 200,
  "usage": {
    "input_tokens": 91,
    "output_tokens": 12,
    "cache_creation_input_tokens": 0,
    "cache_read_input_tokens": 0
  },
  "recipe": {
    "recipe_id": "recipe:hitl_user:52b4e27fbe90:c47c36ce56d2",
    "source": "hitl_user",
    "apply_status": "applied",
    "estimated_tokens_saved": -42
  }
}
```

Inspector API verification:

```json
{
  "request_id": "52b4e27fbe90",
  "has_raw": true,
  "has_rewritten_request": true,
  "has_rewritten_view": true,
  "apply_status": "applied",
  "changed_atoms": ["atom:76d6ad30a4e3b4c7"],
  "message_diffs": [
    {
      "message_index": 1,
      "atom_id": "atom:76d6ad30a4e3b4c7",
      "level": "L1_PREVIEW",
      "changed": true,
      "original_tokens": 15,
      "rewritten_tokens": 57
    }
  ]
}
```

## 2026-05-10 - Final Completion Audit Evidence

Files inspected/updated after paid smoke:

- `README.md`
- `docs/phase3-v0.3.0-release-notes.md`
- `docs/README.md`
- `docs/roadmap.md`
- `docs/AGENT_HANDOVER.md`
- `docs/REVIEWER_HANDOVER.md`
- `.codex-goal/memory.md`
- `.codex-goal/decisions.md`
- `.codex-goal/progress.md`
- `.codex-goal/checklist.md`
- `.codex-goal/evidence.md`

Audit conclusion:

- M0-M11 are complete with tests and artifacts.
- M12 100K+ synthetic benchmark is complete.
- M12 release docs are complete.
- M12 user-authorized real smoke is complete.
- Required Python and frontend validation passed before the real smoke; only
  docs/ledger changed afterward.
- No known Phase 3 acceptance criteria remain open.

Final sanity commands:

```bash
git diff --check
rg -n "sk-[A-Za-z0-9]|api key:|api_key|apiKey|Authorization: Bearer" .codex-goal README.md docs ctxpress.yaml.example
```

Result:

- `git diff --check`: no output; whitespace check passed.
- secret scan found only non-secret config field names/placeholders:
  `api_key_env`, `ANTHROPIC_API_KEY`, and placeholder `Authorization: Bearer ...`.
- ctxpress smoke server was stopped cleanly after evidence capture.
