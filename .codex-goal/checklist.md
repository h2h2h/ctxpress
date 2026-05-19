# Goal Checklist

## Objective

Implement HITL as a Context IDE: users select Fact, Semantic Segment,
ToolCluster, and SourceSpan cards, edit a `LogicalContextDraft`, see realtime
`cache_safe` compile/budget feedback, and release a provider-valid compiled
payload.

## Requirements

| ID | Requirement | Source | Artifact | Verification | Status |
|---|---|---|---|---|---|
| R1 | Context card read model exists with Facts, Summaries, Tools, and Sources collections and concrete cards. | `AGENTS.override.md`; implementation guide Phase 2 | `ctxpress/hitl/cards.py`; `ctxpress/hitl/model.py`; web routes | `tests/test_hitl_context_ide.py`; route tests | complete |
| R2 | `LogicalContextDraft` and `DraftSelection` are the primary new HITL draft model with add/remove and summary/full choices. | UX plan §7.10; implementation guide Phase 1 | `ctxpress/hitl/model.py`; TUI state/client | `tests/test_hitl_context_ide.py`; TUI tests | complete |
| R3 | BudgetEstimate supports live and compiled values, largest selected cards, and `context_window_exceeded` overflow handling. | UX plan §7.9; implementation guide Phase 4 | `ctxpress/hitl/compiler.py`; DTOs | `tests/test_hitl_context_ide.py` | complete |
| R4 | Segment summary readiness is explicit and extractive fallback is deterministic, source-backed, and warned when used. | `AGENTS.override.md`; UX plan §4.6; implementation guide Phase 3 | `ctxpress/hitl/summary_fallback.py`; card builder | `tests/test_hitl_context_ide.py` | complete |
| R5 | ToolCluster grouping associates tool chains to segments and validates no orphan `tool_use`/`tool_result`. | `AGENTS.override.md`; UX plan §7.8 | `ctxpress/hitl/provider_graph.py`; `ctxpress/hitl/cards.py` | `tests/test_hitl_context_ide.py`; route compile tests | complete |
| R6 | ProviderGraph identifies protected ranges, cache frontier, tool links, and safe manifest insertion slots. | `AGENTS.override.md`; UX plan §7.8 | `ctxpress/hitl/provider_graph.py` | `tests/test_hitl_context_ide.py` | complete |
| R7 | Context Manifest materializes selected synthetic context safely or returns structured hints/errors. | UX plan §7.7, §7.11; implementation guide Phase 5 | `ctxpress/hitl/manifest.py`; compiler/materializer | `tests/test_hitl_context_ide.py` | complete |
| R8 | Compiler returns structured errors/hints and never silently drops cards, truncates cards, or switches modes. | `AGENTS.override.md`; UX plan §§7.2, 7.9 | `ctxpress/hitl/compiler.py`; DTOs | compiler unit tests; route tests | complete |
| R9 | Context IDE API endpoints exist and legacy block-level HITL endpoints remain compatible. | `AGENTS.override.md` API rules; implementation guide Phase 6 | `ctxpress/web/routes.py` | `tests/test_hitl_context_ide_routes.py`; legacy tests | complete |
| R10 | TUI shows Available Context, Context Draft, and Compile Preview panels and supports V1 card actions. | `AGENTS.override.md` TUI rules; UX plan §10 | `ctxpress/tui/state.py`; `ctxpress/tui/render.py`; fixtures/client | `tests/test_tui.py`; demo smoke | complete |
| R11 | Release forwards the compiled logical draft payload and preserves draft on compile/release failure. | implementation guide Phase 8 | `ctxpress/web/routes.py`; `ctxpress/proxy/server.py`; `ctxpress/recipe/model.py` | route tests; proxy compiled-payload unit test | complete |
| R12 | Transparent proxy behavior, legacy HITL compatibility, and no-hot-path-LLM constraints still pass. | AGENTS invariants; user hard constraints | proxy/recipe/HITL existing modules | existing regression suite; code inspection | complete |
| R13 | Docs/user guide describe the Context IDE flow and compatibility status. | implementation guide Phase 9; completion definition | `docs/tui-user-guide.md`; `docs/hitl-context-ide-implementation-guide.md`; `docs/assembly-lego-editor-design.md` | docs diff inspection | complete |
| R14 | Tests and smoke evidence cover card builder, draft parsing, budget, provider graph, manifest, routes, TUI, release, legacy HITL, and transparent proxy. | `AGENTS.override.md` testing requirements | `tests/`; `.codex-goal/evidence.md` | required validation commands and smokes | complete |
| R15 | Fact Cards come only from structured LLM extraction or human-confirmed artifacts; rule/extractive facts are not user-addable. | user discussion; UX plan §4.6; implementation guide Phase 3 | `ctxpress/blocks/semantic_enrichment.py`; `ctxpress/hitl/cards.py`; `ctxpress/feedback/model.py`; store fact schema | `tests/test_semantic_enrichment.py`; fact card tests | complete |
| R16 | Fact lifecycle supports same_as, supersedes, contradicts, and related_to with provenance-preserving updates. | user discussion; virtual-context comparison §2.6 | `FactRecord`; `FactLink`; enrichment relation checker; card conflict metadata | supersession/conflict tests in `tests/test_semantic_enrichment.py` | complete |

## Constraints

| ID | Constraint | Source | How to verify | Status |
|---|---|---|---|---|
| C1 | Work only on `codex/hitl-context-ide` unless user approves otherwise. | user objective; `AGENTS.override.md` | `git branch --show-current` | complete |
| C2 | No unrelated uncommitted changes before implementation. | user objective | `git status --short --branch` before edits | complete |
| C3 | Transparent mode remains byte-identical unless rewrite is explicitly enabled. | AGENTS.md; user hard constraints | existing transparent/proxy regression tests and diff inspection | complete |
| C4 | Compiler/materializer is deterministic and does not call LLM/network/provider APIs. | `AGENTS.override.md`; UX plan non-goals | code inspection; tests isolate compiler | complete |
| C5 | Proxy request hot path does not wait on LLM summary/fact generation. | AGENTS.md; user hard constraints | code inspection; existing proxy tests | complete |
| C6 | User-selected cards are not silently dropped, truncated, or mode-switched. | user hard constraints; UX plan §7.9 | compiler tests for overflow/conflicts | complete |
| C7 | `cache_safe` is default and preserves chronology/cache first. | `AGENTS.override.md`; UX plan §7.6 | compiler tests and DTO defaults | complete |
| C8 | ToolCluster safety prevents orphan tool chains and unsafe manifest insertion. | `AGENTS.override.md`; UX plan §7.8 | provider graph tests | complete |
| C9 | TUI render functions perform no I/O and consume DTOs only. | AGENTS.md; TUI rules | existing/static TUI tests and import inspection | complete |
| C10 | Existing `ctxpress/recipe/*` compatibility code is not moved or broken. | `AGENTS.override.md` architecture rules | existing recipe tests; diff inspection | complete |
| C11 | No new dependencies without explicit user approval. | AGENTS.md | `pyproject.toml` diff inspection | complete |
| C12 | Ledger remains current with evidence before completion. | AGENTS.md; `AGENTS.override.md` | checklist/evidence audit | complete |

## Tests

| Command | Purpose | Last result | Evidence file |
|---|---|---|---|
| `.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py tests/test_sqlite_store.py::test_write_recipe_round_trips_materialized_payload` | Focused Context IDE backend/TUI validation | passed: 55 tests | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py tests/test_web_routes.py` | Context IDE plus web route compatibility | passed: 178 tests | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_sqlite_store.py::test_write_recipe_round_trips_materialized_payload tests/test_hold.py tests/test_proxy_integration.py -q` | Legacy HITL/hold/proxy compatibility | passed with existing websocket deprecation warnings | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | Python lint | final passed: `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Python formatting | final failed only pre-existing `ctxpress/recipe/apply.py`; all touched files formatted | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | Full Python regression suite | final passed: `611 passed, 2 warnings in 52.40s` | `.codex-goal/evidence.md` |
| `.venv/bin/python -m ctxpress.cli tui --demo --once --size 120x32` | TUI demo smoke | passed/rendered demo overview | `.codex-goal/evidence.md` |
| route-level HITL Context IDE smoke | hold pending review, fetch context, add segment summary, compile, release compiled draft | passed via `tests/test_hitl_context_ide_routes.py` | `.codex-goal/evidence.md` |

## Completion Audit

Before calling update_goal(status="complete"):

- [x] Every requirement maps to a concrete artifact.
- [x] Every constraint has been checked.
- [x] Required tests have been run or explicitly explained.
- [x] Failing tests are either fixed or documented as pre-existing with evidence.
- [x] No unsupported claim is made in the final answer.
- [x] Remaining work is empty or explicitly accepted by the user.
