# Goal Checklist

## Objective

Original objective: Fully implement the Observation / Compression / Assembly
architecture contracts needed by RFC0005 and the future TUI, preserving current
transparent and Recipe-based behavior.

## Requirements

| ID | Requirement | Source | Artifact | Verification | Status |
|---|---|---|---|---|---|
| R1 | SourceRef / SourceSpan models exist with SourceRef fields, SourceSpan fields, and explicit `raw_request_unavailable` / redacted handling. | user goal; RFC0005 §5; architecture profile item 1 | `ctxpress/observe/sources.py`; `ctxpress/web/routes.py`; `tests/test_architecture_contracts.py`; `tests/test_web_routes.py` | `test_source_refs_context_blocks_and_descriptors_are_explicit`; `test_raw_unavailable_context_block_uses_frozen_state`; `test_turn_context_inspector_raw_unavailable_state` | complete |
| R2 | ContextBlock / BlockDescriptor models exist with source refs/spans, token_cost_by_depth, available_depths, summary_status, provenance, confidence, protected state, cache_risk, selected_depth, and rationale. | user goal; RFC0005 §6; architecture profile item 2 | `ctxpress/blocks/model.py`; `ctxpress/blocks/descriptors.py`; `tests/test_architecture_contracts.py` | `test_source_refs_context_blocks_and_descriptors_are_explicit`; `test_descriptor_can_emit_summary_stale_alias` | complete |
| R3 | Every ContextBlock has at least one SourceRef or explicit raw-unavailable state. | RFC0005 §12 | `ctxpress/blocks/descriptors.py` | `test_source_refs_context_blocks_and_descriptors_are_explicit`; `test_raw_unavailable_context_block_uses_frozen_state` | complete |
| R4 | TurnContextInspector adapter/API/read model covers wire view, composition view, block overlay, and rewrite/fallback view without requiring summaries or rewrites to exist. | user goal; RFC0005 §4; architecture profile item 3 | `/_api/turns/{turn_id}/inspector` in `ctxpress/web/routes.py` | `test_turn_context_inspector_raw_unavailable_state`; `test_turn_context_inspector_rewrite_and_block_overlay`; existing fallback inspector tests | complete |
| R5 | AssemblyPlan / AssemblyItem exist above current Recipe with budget, cache policy, items, and deterministic `recipe_compat`. | user goal; RFC0005 §7; architecture profile item 4 | `ctxpress/recipe/model.py`; `tests/test_architecture_contracts.py` | `test_assembly_plan_recipe_compat_uses_atom_id_keys_only` | complete |
| R6 | MaterializedPayload wrapper exists for deterministic provider payload compilation with validation, changed paths, changed blocks, omitted refs, fallback_transparent, diff metadata, and provider payload metadata. | user goal; RFC0005 §8; architecture profile item 5 | `ctxpress/recipe/materializer.py`; `tests/test_architecture_contracts.py` | `test_materialized_payload_records_diff_and_zero_llm_calls`; `test_materialized_payload_missing_summary_falls_back_transparent` | complete |
| R7 | TUI-facing DTOs/endpoints or adapters exist for overview, context/cache, request list, HITL review, block detail, and action preview. | user goal; RFC0005 §9; architecture profile item 6 | `/_api/tui/overview`; `/_api/tui/context-cache`; `/_api/tui/requests`; `/_api/tui/hitl-review/{request_id}`; `/_api/tui/blocks/{block_id}`; `/_api/tui/action-preview`; `frontend/src/api/types.ts` | `test_tui_dto_endpoints_for_completed_turn`; `test_tui_hitl_review_dto_from_pending_review`; `npm run typecheck`; `npm run build` | complete |
| R8 | Persistence/privacy cleanup covers derived summaries, descriptors, plans/items, source refs/spans, and materialized metadata when sessions are deleted. | user goal; AGENTS.md; docs/01-architecture.md §9; design §11.1 | `ctxpress/store/sqlite.py` schema v4 and delete cleanup; `ctxpress/blocks/summary_scheduler.py` summary refs | `test_fresh_db_creates_v4_schema`; `test_v1_db_migrates_to_v4`; `test_v2_db_migrates_to_v4_preserves_recipes`; `test_existing_v3_db_backfills_architecture_contract_tables`; `test_delete_sessions_cleans_architecture_derived_artifacts` | complete |
| R9 | Backward-compatible Web UI/API behavior is preserved or explicitly documented. | user goal; RFC0005 §10; architecture profile item 7 | Existing routes retained; additive endpoints/types only | `tests/test_web_routes.py`; `npm run typecheck`; `npm run build`; full `.venv/bin/pytest -q` | complete |
| R10 | Transparent mode remains byte-identical unless auto/HITL rewrite is explicitly enabled. | hard constraint; AGENTS.md | proxy/recipe path unchanged for transparent mode | Full suite includes `tests/test_proxy_integration.py::test_non_streaming_body_passes_through_byte_identical`; `.venv/bin/pytest -q` | complete |
| R11 | Layer 0 raw request is never overwritten by rewritten/materialized data and remains recoverable. | hard constraint; AGENTS.md; RFC0005 §2.1 | `ctxpress/store/sqlite.py`; `ctxpress/recipe/materializer.py`; existing inspector/materializer paths | Existing raw-body store tests; `test_materialized_payload_missing_summary_falls_back_transparent`; full `.venv/bin/pytest -q` | complete |
| R12 | Materializer/compiler is deterministic and does not call LLM; proxy hot path defaults to 0 additional LLM calls. | hard constraint; architecture profile; design §12 | `ctxpress/recipe/materializer.py`; existing proxy auto/summary gating | `test_materialized_payload_records_diff_and_zero_llm_calls`; full proxy and summary scheduler tests; code inspection shows no provider/LLM call in materializer | complete |
| R13 | Missing raw/summary/rewrite/cache-risk states are explicit with RFC0005 fallback aliases. | hard constraint; RFC0005 §2.2 | `ctxpress/observe/sources.py`; `ctxpress/blocks/descriptors.py`; `ctxpress/web/routes.py`; `frontend/src/api/types.ts` | Tests cover `raw_request_unavailable`, `summary_missing`, `summary_stale`, `rewrite_unavailable`, `fallback_transparent`, `cache_risk_unknown` via contract/web route tests and existing fallback inspector tests | complete |
| R14 | Current Recipe-based flows continue to work. | hard constraint; RFC0005 compatibility | Existing `ctxpress/recipe/*`; new AssemblyPlan compat remains above Recipe | `tests/test_recipe_model.py`; `tests/test_recipe_apply.py`; `tests/test_proxy_integration.py`; full `.venv/bin/pytest -q` | complete |
| R15 | Do not implement abtop-style TUI renderer in this goal. | hard constraint; architecture profile Do Not | Only DTO/API/type additions; no TUI render/layout/key files added | `git diff --stat`; `git status --short` | complete |
| R16 | `.codex-goal/checklist.md` maps every requirement to artifact, verification, and final status; ledger files remain current. | AGENTS.md; architecture profile item 10 | `.codex-goal/*` | Completion audit and updated evidence/progress/decisions | complete |
| F1 | TUI action preview must reject or use an effective fallback depth when requested depth is unavailable; missing summaries must not produce fake `tokens_after=0` savings. | acceptance finding 1; RFC0005 explicit missing-summary contract | `ctxpress/web/routes.py`; `frontend/src/api/types.ts`; `tests/test_web_routes.py` | `test_tui_action_preview_rejects_unavailable_summary_depth`; targeted/full pytest; frontend typecheck/build | complete |
| F2 | `Depth.OMIT` must remain native AssemblyPlan/MaterializedPayload behavior, not compile to `L4_STUB`; protected atoms and unsafe paths fallback transparently. | acceptance finding 2; AGENTS.md Recipe compatibility invariant; docs/01-architecture.md §5 | `ctxpress/recipe/model.py`; `ctxpress/recipe/materializer.py`; `tests/test_architecture_contracts.py` | `test_assembly_plan_recipe_compat_omits_native_depth_without_stub_mapping`; `test_materialized_payload_omits_message_without_stub`; `test_materialized_payload_rejects_protected_omit` | complete |
| F3 | TUI HITL review block rows must reflect real summary status from scheduler/status cache/store without queuing or blocking LLM work. | acceptance finding 3; RFC0005 explicit summary states; proxy hot-path zero-LLM invariant | `ctxpress/web/routes.py`; `tests/test_web_routes.py` | `test_tui_hitl_review_dto_from_pending_review`; code inspection confirms no `enqueue_on_demand` in TUI HITL review route | complete |
| F4 | TUI action preview for `omit` must use the same deterministic provider-payload safety checks as materialization, rejecting unsafe tool linkage while preserving safe omit and protected-atom behavior. | follow-up acceptance finding; RFC0005 MaterializedPayload validation/fallback contract | `ctxpress/recipe/materializer.py`; `ctxpress/web/routes.py`; `tests/test_web_routes.py` | `test_tui_action_preview_rejects_unsafe_tool_use_omit`; safe/protected omit assertions in `test_tui_dto_endpoints_for_completed_turn`; targeted pytest | complete |

## Constraints

| ID | Constraint | Source | How to verify | Status |
|---|---|---|---|---|
| C1 | Transparent mode byte-identical unless rewrite explicitly enabled. | AGENTS.md; user goal | `tests/test_proxy_integration.py::test_non_streaming_body_passes_through_byte_identical`; full pytest | complete |
| C2 | Original Layer 0 raw request data remains recoverable and is never overwritten. | AGENTS.md; user goal | Existing raw body persistence tests; materializer fallback tests; code inspection | complete |
| C3 | `Recipe.block_levels` keys remain `atom_id` while Recipe is compatibility layer. | AGENTS.md; RFC0005 | `test_assembly_plan_recipe_compat_uses_atom_id_keys_only`; existing recipe model tests | complete |
| C4 | Materializer/compiler does not call LLM. | AGENTS.md; RFC0005 | `test_materialized_payload_records_diff_and_zero_llm_calls`; code inspection | complete |
| C5 | Proxy request hot path defaults to 0 additional LLM calls. | AGENTS.md; design §12 | Existing proxy tests; summary scheduler remains optional/gated; materializer has no provider calls | complete |
| C6 | Missing summaries and raw/rewrite/cache-risk states are explicit. | AGENTS.md; RFC0005 | Contract/web tests and DTO aliases | complete |
| C7 | Cache warnings are observability/policy signals, not hidden blockers. | AGENTS.md; RFC0005 | `/_api/tui/action-preview` returns warnings and does not block; existing cache warning tests pass in full suite | complete |
| C8 | No client SDK/plugin changes are required. | AGENTS.md | Proxy integration tests pass; no SDK/plugin files changed | complete |
| C9 | No new dependencies without explicit approval. | AGENTS.md; RFC0005 | `pyproject.toml`, package manifests unchanged | complete |
| C10 | Use existing httpx patterns and mock transports for provider HTTP code. | AGENTS.md | No provider HTTP code added or changed for contracts | complete |
| C11 | SQLite changes include migrations and old database upgrade path tests. | AGENTS.md | v1/v2/v3 migration tests and v4 cleanup test | complete |
| C12 | Do not implement TUI render/layout/key handling. | user goal; architecture profile | No `ctxpress/tui` renderer files or Rich/Textual UI code added | complete |

## Tests

| Command | Purpose | Last result | Evidence file |
|---|---|---|---|
| `.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_web_routes.py tests/test_sqlite_store.py tests/test_recipe_model.py tests/test_recipe_apply.py` | Focused contract/regression validation during implementation | `191 passed in 18.93s` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | Python lint baseline before completion | `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Python format baseline before completion | `76 files already formatted` | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | Full Python regression suite before completion | `528 passed, 2 warnings in 49.07s` | `.codex-goal/evidence.md` |
| `cd frontend && npm run typecheck` | Frontend/API type validation after TypeScript API changes | passed: `tsc --noEmit` | `.codex-goal/evidence.md` |
| `cd frontend && npm run build` | Frontend build validation after TypeScript API changes | passed: Vite build completed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_web_routes.py tests/test_sqlite_store.py tests/test_recipe_model.py tests/test_recipe_apply.py` | Acceptance remediation targeted suite for F1-F3 and regressions | `195 passed in 18.90s` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | Acceptance remediation Python lint | `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Acceptance remediation Python format | `76 files already formatted` | `.codex-goal/evidence.md` |
| `cd frontend && npm run typecheck` | Acceptance remediation frontend/API type validation | passed: `tsc --noEmit` | `.codex-goal/evidence.md` |
| `cd frontend && npm run build` | Acceptance remediation frontend build validation | passed: Vite build completed, 50 modules transformed | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | Acceptance remediation full Python regression suite | `532 passed, 2 warnings in 48.61s` | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_web_routes.py tests/test_architecture_contracts.py` | Follow-up unsafe omit action-preview route and contract validation | `116 passed in 18.33s` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | Follow-up unsafe omit lint validation | `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Follow-up unsafe omit format validation | `76 files already formatted` | `.codex-goal/evidence.md` |

## Completion Audit

Before calling update_goal(status="complete"):

- [x] Every requirement maps to a concrete artifact.
- [x] Every constraint has been checked.
- [x] Required tests have been run or explicitly explained.
- [x] Failing tests are either fixed or documented as pre-existing with evidence.
- [x] No unsupported claim is made in the final answer.
- [x] Remaining work is empty or explicitly accepted by the user.
