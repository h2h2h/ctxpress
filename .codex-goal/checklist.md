# Goal Checklist

## Objective

原始目标：完成 ctxpress Phase 3 v0.3.0 施工，把 Phase 2 HITL beta foundation
升级为 HITL GA / 产品发布版：支持 L2 LLM summary、LLM semantic segments、
五档 level 编辑、cache warning、auto with L2、HITL GA polish、真实客户端
smoke 与 release docs。

## Requirements

| ID | Requirement | Source | Artifact | Verification | Status |
|---|---|---|---|---|---|
| R1 | M0: 锁定 Phase 3 schema/config/fallback/provider/cache-warning contract，不写 runtime feature | user goal, `docs/phase3-kickoff-review.md` | docs updates, `.codex-goal/*` | docs review, `git diff --check` | complete |
| R2 | M1: 实现 summary cache schema v3、summary domain model、fake/static provider；零网络、零 proxy hot path 改动 | RFC0004 M1 | `ctxpress/store/sqlite.py`, `ctxpress/blocks/summarizer.py`, config/tests | migration tests, store tests, config tests | complete |
| R3 | M2: 同时支持 Anthropic 与 OpenAI-compatible/DeepSeek真实 summarizer provider，使用 `httpx` 和 mock transport 测试 | user decision, RFC0004 M2 | summary provider modules, tests | provider tests with mocked HTTP; no real network | complete |
| R4 | M2/M3: daily budget 超限后停止 eager，但允许 HITL on-demand 显式触发 | user decision | summary scheduler/config/UI status | budget guard tests, on-demand tests | complete |
| R5 | M3: RequestEnd 后 eager queue、HITL 打开时 on-demand 补齐、summary status API/WS update；release 不等待 summary job | RFC0004 M3 | scheduler, pending/detail API, WS events | integration tests | complete |
| R6 | M4: `apply_recipe()` 支持 `L2_SUMMARY`；有 summary 时 rewrite，无 summary 时 validation error，不静默降级 | RFC0004 M4 | `ctxpress/recipe/apply.py`, preview/release paths, tests | Anthropic/OpenAI rewrite tests, missing-summary tests | complete |
| R7 | M4: L0/L4 replacement contract 更清晰：L0 结构化 metadata，L4 tombstone stub，不为 L0 引入 LLM | kickoff review §2.2 | recipe apply helpers, tests/docs | replacement snapshot tests | complete |
| R8 | M5: 实现 segment schema v3 与 deterministic fallback segments，recipe 仍只引用 atom_id | RFC0004 M5 | segment models/store/API | segment/store/API tests | complete |
| R9 | M6: 实现 LLM Segmenter full + incremental segmentation，失败退化为 compact，label 默认稳定 | RFC0004 M6 | `ctxpress/blocks/segmenter.py`, provider integration | parser/fallback/incremental tests | complete |
| R10 | M7: Pending editor 默认按 segment 展示，并支持 L0/L1/L2/L3/L4 五档控制与 L2 loading/disabled/error | RFC0004 M7 | frontend pending editor/components/types | frontend typecheck/build, targeted UI tests/manual smoke | complete |
| R11 | M8: 实现 cache frontier analyzer 与 model price registry；分类 safe/breaking/unknown + confidence | user decision, RFC0004 M8 | `ctxpress/recipe/cache.py`, price registry | analyzer tests for Anthropic and OpenAI-compatible/DeepSeek | complete |
| R12 | M8/M9: cache warning 第一版同时覆盖 Anthropic 与 OpenAI-compatible/DeepSeek；OpenAI-compatible 为 best-effort 并显示 confidence | user decision | API fields, UI banner, tests | backend analyzer tests, frontend warning tests | complete |
| R13 | M10: auto mode opt-in 使用 cached L2；无 key/timeout/缺 summary 时兼容 Phase 2 行为，auto 永不做 cache-breaking 操作 | RFC0004 M10 | proposer/apply/proxy paths, config | auto proposal/rewrite tests | complete |
| R14 | M11: HITL GA polish：undo/redo、keyboard shortcuts、draft autosave、reset to proposed、基础 accessibility | RFC0004 M11 | frontend editor components/store | typecheck/build, interaction tests/manual evidence | complete |
| R15 | M12: 完成 100K+ synthetic benchmark、真实客户端 smoke checklist、v0.3.0 release docs | RFC0004 M12 | docs, benchmark evidence, release notes | full validation and smoke evidence | complete |
| R16 | 每个实质步骤维护 `.codex-goal/progress.md`, `decisions.md`, `evidence.md`，并让 checklist 状态保持同步 | user goal | `.codex-goal/*.md` | inspect ledger updates | complete |

## Constraints

| ID | Constraint | Source | How to verify | Status |
|---|---|---|---|---|
| C1 | 默认 transparent 必须 byte-identical，不得改变未 opt-in 的请求/响应 | `docs/00-vision.md`, `AGENTS.md` | proxy integration tests, focused byte-identical tests | complete: verified by full pytest |
| C2 | auto/HITL rewrite 必须要求 SQLite persistence；缺 persistence 启动报错 | Phase 2 locked decision | config/proxy tests | complete: verified by full pytest |
| C3 | Original Layer 0 永远可恢复；不得用 rewritten/summary 覆盖 raw request | project invariant | store/API tests, code review | complete: verified by tests and smoke Inspector raw/rewritten evidence |
| C4 | recipe 永远只引用 `atom_id`；segment 是派生视图，不作为 recipe key | architecture/RFC0004 | model/API tests, inspect recipe serialization | complete: verified by segment recompute recipe test and smoke release recipes |
| C5 | Phase 3 不启用 reorder/drop，不做手动 segment 合并/拆分，不做 recipe 模板，不做跨会话 memory/search | kickoff review | inspect UI/API/proposer; tests avoid REORDER/DROP behavior | complete |
| C6 | 不引入 heavy dependencies：禁止 torch、sentence-transformers、PostgreSQL、Redis；新增任何依赖需用户拍板 | project invariant | inspect `pyproject.toml`, lock files | verified for M1-M10 |
| C7 | Provider HTTP 使用已有 `httpx`；Anthropic 与 OpenAI-compatible/DeepSeek summarizer 都要支持；测试不打真实网络 | user decision | provider tests with mock transport | complete |
| C8 | Daily budget 超限后停止 eager，HITL on-demand 仍可显式触发 | user decision | budget/scheduler tests | complete |
| C9 | OpenAI-compatible/DeepSeek cache warning 必须标注 best-effort/confidence，不能伪装成确定事实 | user decision | API/UI tests and copy review | complete |
| C10 | L2 缺 summary 时不能静默降级；UI 禁用或后端 validation error | kickoff review | preview/release tests | complete |
| C11 | 不要求客户端 SDK/插件改代码；仍只通过 base URL proxy 接入 | `docs/00-vision.md` | docs review, real-client smoke | complete: OpenCode provider base URL pointed at ctxpress; no client SDK/plugin code changes |
| C12 | 每个 milestone 完成前必须跑相关测试；Phase 3 release 前必须 full pytest、ruff、frontend typecheck/build | user goal | evidence.md command records | complete |

## Tests

| Command | Purpose | Last result | Evidence file |
|---|---|---|---|
| `.venv/bin/ruff check ctxpress/ tests/` | Python lint | passed 2026-05-10 | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Python formatting | passed 2026-05-10 | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | Full Python regression | passed 2026-05-10: 511 passed, 2 warnings | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_sqlite_store.py tests/test_config.py` | M1-M3 schema/config/provider/scheduler focus | passed 2026-05-10 with summary/provider/API tests: 57 passed latest focused set | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_recipe_apply.py tests/test_web_routes.py tests/test_proxy_integration.py` | L2 apply/API/proxy focus | passed 2026-05-10: M4 focused 39 passed + replacement contract 4 passed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_blocks_model.py tests/test_sqlite_store.py tests/test_web_routes.py` | M5 segment schema/store/API focus | passed 2026-05-10: focused 23 passed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_segmenter.py tests/test_blocks_summarizer.py tests/test_summary_scheduler.py tests/test_web_routes.py` | M6 segmenter/provider/HITL focus | passed 2026-05-10: focused 39 passed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_web_routes.py::test_pending_detail_success tests/test_web_routes.py::test_pending_detail_triggers_segmenter_and_returns_segment_view` | M7 pending detail raw/segment API focus | passed 2026-05-10: 2 passed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_recipe_cache.py tests/test_recipe_propose.py tests/test_web_routes.py tests/test_proxy_integration.py::test_hold_use_auto_upstream_receives_proposed` | M8 cache analyzer/auto safe focus | passed 2026-05-10: focused 28 passed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_web_routes.py::test_pending_detail_includes_cache_warning_fields tests/test_web_routes.py::test_pending_detail_success` | M9 cache warning API focus | passed 2026-05-10: 2 passed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_config.py tests/test_recipe_propose.py tests/test_summary_scheduler.py tests/test_web_routes.py::test_proposal_uses_cached_l2_when_auto_opted_in tests/test_proxy_integration.py::test_auto_mode_uses_cached_l2_summary` | M10 auto cached-L2/config/timeout/proxy focus | passed 2026-05-10: 63 passed, 2 warnings | `.codex-goal/evidence.md` |
| `cd frontend && npm run typecheck && npm run build` | M11 HITL editor polish validation | passed 2026-05-10 | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q -s tests/test_phase3_benchmark.py::test_phase3_synthetic_100k_cached_l2_benchmark` | M12 100K+ synthetic cached-L2 benchmark | passed 2026-05-10: 140,337 tokens, 2.9 ms benchmark path | `.codex-goal/evidence.md` |
| User-authorized OpenCode/DeepSeek smoke through ctxpress | M12 real-client smoke | passed 2026-05-10: OpenCode request `a76db565ed08` status 200; edited DeepSeek release `52b4e27fbe90` status 200; Inspector API raw/rewritten verified | `.codex-goal/evidence.md` |
| `cd frontend && npm run typecheck` | Frontend type safety | passed 2026-05-10 | `.codex-goal/evidence.md` |
| `cd frontend && npm run build` | Frontend production build | passed 2026-05-10 | `.codex-goal/evidence.md` |

## Completion Audit

### 2026-05-10 Audit Result

Objective restated as deliverables:

- Build Phase 3 M0-M12 features.
- Preserve Phase 2 invariants.
- Keep `.codex-goal/` current.
- Pass required Python/frontend validation.
- Record benchmark and real-client smoke evidence.

Prompt-to-artifact audit:

| Requirement / gate | Concrete evidence | Audit result |
|---|---|---|
| M0-M11 implementation | R1-R14 complete; evidence entries M0-M11 | satisfied |
| M12 100K+ synthetic benchmark | `tests/test_phase3_benchmark.py`; evidence shows 140,337 tokens and pass | satisfied |
| M12 release docs | `docs/phase3-v0.3.0-release-notes.md`, README/docs updates | satisfied |
| M12 real-client smoke | user-authorized OpenCode/DeepSeek smoke and edited DeepSeek HITL release evidence recorded | satisfied |
| L2 providers with `httpx` and mock tests | `ctxpress/blocks/summarizer.py`, `tests/test_blocks_summarizer.py` | satisfied |
| Eager budget stops, HITL on-demand allowed | `DailySummaryBudget`, `SummaryScheduler`, tests | satisfied |
| Cache warnings for Anthropic + OpenAI-compatible/DeepSeek best-effort confidence | `ctxpress/recipe/cache.py`, UI/API tests, M9 evidence | satisfied |
| Missing L2 summary explicit behavior | apply/release/preview tests and UI disabled state | satisfied |
| Auto cached L2 and no cache-breaking auto | `eligible_atom_ids`, M8/M10 tests | satisfied |
| Transparent byte-identical and Layer 0 recoverability | proxy/store/apply regression tests and full pytest | satisfied |
| Required validation commands | latest evidence: ruff, format, full pytest 511, frontend typecheck/build, diff check | satisfied |
| Durable ledger current | `.codex-goal/*` updated through M12 release-ready audit | satisfied |

Conclusion: all Phase 3 acceptance criteria now map to concrete artifacts and
evidence. The goal can be marked complete after final sanity checks pass.

Before marking the goal complete:

- [x] Every requirement maps to a concrete artifact.
- [x] Every requirement status is complete or explicitly accepted as deferred by the user.
- [x] Every constraint has been checked.
- [x] Required tests have been run or explicitly explained.
- [x] Failing tests are either fixed or documented as pre-existing with evidence.
- [x] `.codex-goal/progress.md`, `decisions.md`, and `evidence.md` are current.
- [x] No unsupported claim is made in the final answer.
- [x] Remaining work is empty or explicitly accepted by the user.
