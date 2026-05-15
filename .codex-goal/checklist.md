# Goal Checklist

## Objective

Original objective: Fully implement the abtop-inspired ctxpress TUI Full Goal
on branch `codex/tui-full`, using the accepted architecture contract from
baseline commit `f8eaf24`.

## Requirements

| ID | Requirement | Source | Artifact | Verification | Status |
|---|---|---|---|---|---|
| R1 | `ctxpress tui --demo` runs without a proxy and renders stable fixture DTOs. | user goal; TUI agent Full Completion Definition | `ctxpress/cli.py`; `ctxpress/tui/app.py`; `ctxpress/tui/fixtures.py` | demo smoke command; `tests/test_tui*.py` | complete |
| R2 | `ctxpress tui` connects to a live backend and consumes DTO/inspector/HITL endpoints. | user goal; TUI agent Full Completion Definition | `ctxpress/tui/client.py`; `ctxpress/tui/state.py` | live smoke command; client tests | complete |
| R3 | Overview renders context/cache, traffic, compression, assembly, health, and requests panels. | TUI agent Full Completion Definition; abtop style guide | `ctxpress/tui/render.py`; `ctxpress/tui/widgets.py` | render snapshot/text tests across sizes | complete |
| R4 | Turn Inspector supports Wire, Blocks, Rewrite, and Raw views. | TUI agent Full Completion Definition; RFC0005 | `ctxpress/tui/state.py`; `ctxpress/tui/render.py` | view-switch tests and render assertions | complete |
| R5 | HITL Review supports block list, block detail, budget/cache strip, preview, and backend-supported release/use-auto/fallback actions with confirmation for dangerous actions. | user goal; TUI agent Full Completion Definition | `ctxpress/tui/client.py`; `ctxpress/tui/state.py`; `ctxpress/tui/render.py`; `/_api/hitl/{request_id}/cancel` | action flow tests, web route test, and live smoke | complete |
| R6 | Help, filter, view menu, config, and dangerous-action confirmation overlays exist. | TUI agent Full Completion Definition; abtop style guide | `ctxpress/tui/state.py`; `ctxpress/tui/render.py` | overlay dispatch/render tests | complete |
| R7 | Desktop, compact desktop, narrow, and too-small layouts are explicit and usable. | TUI agent Full Completion Definition; abtop style guide | `ctxpress/tui/layout.py`; `ctxpress/tui/render.py` | render tests at representative terminal sizes | complete |
| R8 | Required fallback/risk states render explicitly: raw unavailable, summary missing/stale, rewrite unavailable, fallback transparent, cache risk unknown, store unavailable, upstream error, omit schema uncertain, protected atom. | AGENTS.md invariants; RFC0005; TUI agent | demo fixture; `ctxpress/tui/render.py` | render assertions for all state strings | complete |
| R9 | Render/draw functions perform no I/O, network, DB, sleeps, or LLM calls. | AGENTS.md invariant; TUI agent | `ctxpress/tui/render.py`; `ctxpress/tui/widgets.py`; `ctxpress/tui/layout.py` | AST/static test and code inspection | complete |
| R10 | TUI consumes DTO dictionaries rather than internal backend domain dataclasses. | TUI agent API boundaries; contract-first profile | `ctxpress/tui/dto.py`; TUI imports | import/static tests and code inspection | complete |
| R11 | CLI wiring is additive and preserves existing default/proxy/version behavior. | implementation rules; existing CLI contract | `ctxpress/cli.py` | demo/live CLI smoke commands; full pytest | complete |
| R12 | `.codex-goal/checklist.md` maps every requirement to artifact, verification, and status; ledger is current. | AGENTS.md ledger rules | `.codex-goal/*` | completion audit | complete |
| R13 | Final commit exists with message `implement abtop inspired tui`. | user goal | git commit | `git log -1 --oneline` | complete |
| F5 | Follow-up Finding 1: live Raw view shows real raw payload when `raw_state=available`, without breaking demo mode or moving I/O into render code. | review finding 1 | `ctxpress/tui/client.py`; `ctxpress/tui/render.py`; existing `/_api/turns/{id}/messages` endpoint | `test_live_raw_view_fetches_full_inspector_raw_payload`; render no-I/O static test; required targeted suite | complete |
| F6 | Follow-up Finding 2: request and HITL block lists window around the selected item, keep selection visible, show range/scroll hints, and clamp correctly after filtering. | review finding 2 | `ctxpress/tui/render.py`; `tests/test_tui.py` | `test_long_request_list_keeps_selected_request_visible`; `test_long_hitl_block_list_keeps_selected_block_visible`; required targeted suite | complete |
| F7 | Follow-up commit exists with message `fix tui raw view and list scrolling`. | follow-up objective | git commit | `git log -1 --oneline` | complete |
| H1 | HITL Assembly Lego Editor can select a pending HITL request and edit block depth choices. | HITL Assembly Lego Editor Goal; assembly lego design | `ctxpress/tui/state.py`; `ctxpress/tui/render.py`; `ctxpress/tui/client.py` | `test_hitl_draft_sets_depth_and_builds_release_body`; `test_live_source_release_uses_edited_draft_body`; live smoke | complete |
| H2 | Unavailable depth choices are explicitly rejected and do not pollute the local draft body. | assembly lego design acceptance item 2 | `ctxpress/tui/state.py`; `ctxpress/tui/render.py` | `test_hitl_draft_rejects_unavailable_depth_without_polluting_body` | complete |
| H3 | Pin/unpin affects the draft body and the release body. | assembly lego design acceptance item 3 | `ctxpress/tui/state.py`; `ctxpress/web/routes.py` | `test_hitl_draft_pin_omit_and_release_body_are_sent`; `test_release_pinned_atom_forces_l3` | complete |
| H4 | Omit/restore uses materializer safety validation and rejects unsafe/protected omissions. | assembly lego design acceptance item 4; AGENTS deterministic materializer invariant | `ctxpress/web/routes.py`; `ctxpress/recipe/materializer.py`; `ctxpress/proxy/server.py` | `test_hitl_draft_rejects_unsafe_omit_and_keeps_draft_clean`; `test_pending_preview_rejects_protected_omit`; `test_release_rejects_protected_omit`; live smoke | complete |
| H5 | TUI displays dirty count, draft token delta, preview status, effective draft depth, and rejected action details. | assembly lego design acceptance item 5 | `ctxpress/tui/render.py`; `ctxpress/tui/state.py` | `test_hitl_render_shows_dirty_count_and_preview_status`; `test_hitl_draft_rejects_protected_depth_downgrade` | complete |
| H6 | `POST /_api/hitl/{id}/preview` accepts TUI draft bodies and returns aggregate edited preview. | assembly lego design acceptance item 6 | `ctxpress/web/routes.py`; `ctxpress/tui/client.py` | `test_pending_preview_accepts_tui_draft_omit`; live smoke | complete |
| H7 | Confirmed `Enter` release submits edited draft body, not an empty body or unchanged proposed recipe. | HITL Assembly Lego Editor Goal; assembly lego design acceptance item 7 | `ctxpress/tui/state.py`; `ctxpress/tui/client.py`; `ctxpress/web/routes.py` | `test_live_source_release_uses_edited_draft_body`; `test_release_carries_tui_draft_omitted_atoms`; live smoke | complete |
| H8 | Release failure preserves the local draft and surfaces an error. | assembly lego design acceptance item 8 | `ctxpress/tui/state.py` | `test_hitl_release_failure_preserves_local_draft` | complete |
| H9 | Protected/system blocks cannot be dangerously downgraded or omitted. | assembly lego design acceptance item 9; AGENTS invariants | `ctxpress/tui/state.py`; `ctxpress/web/routes.py` | `test_hitl_draft_rejects_protected_depth_downgrade`; `test_release_protected_downgrade`; `test_pending_preview_rejects_protected_omit`; `test_release_rejects_protected_omit` | complete |
| H10 | Tests cover state reducer, client body, render dirty state, backend preview, and backend release. | assembly lego design acceptance item 10 | `tests/test_tui.py`; `tests/test_web_routes.py` | targeted and full pytest | complete |

## Constraints

| ID | Constraint | Source | How to verify | Status |
|---|---|---|---|---|
| C1 | Transparent proxy mode remains byte-identical unless auto/HITL rewrite is explicitly enabled. | AGENTS.md | Required backend tests still pass; no proxy hot-path edits except additive cancel route | complete |
| C2 | Original Layer 0 raw request data remains recoverable and is never overwritten. | AGENTS.md | No store/raw mutation from TUI; existing web/architecture tests pass | complete |
| C3 | Materializer/compiler remains deterministic and does not call an LLM. | AGENTS.md | TUI does not import/call materializer/provider for rendering; architecture tests pass | complete |
| C4 | Proxy request hot path defaults to 0 additional LLM calls. | AGENTS.md | TUI client only polls DTO endpoints; no summary enqueue in TUI code | complete |
| C5 | TUI draw/render code performs no I/O or waits. | AGENTS.md; TUI agent | AST/static test and code inspection | complete |
| C6 | No new dependencies without explicit approval. | AGENTS.md | `pyproject.toml` unchanged; existing Rich/httpx dependencies reused | complete |
| C7 | No Textual or cross-language runtime. | TUI agent | dependency/import inspection | complete |
| C8 | No client SDK/plugin changes required. | AGENTS.md | No SDK/plugin files changed; proxy tests pass | complete |
| C9 | TUI interfaces remain dense, operational, and inspectable. | AGENTS.md frontend/TUI guidance; style guide | render smoke review and tests | complete |
| C10 | Missing summaries/raw/rewrite/cache-risk states are explicit and never faked. | AGENTS.md; RFC0005 | demo fixture/render tests and endpoint tests | complete |
| C11 | Dangerous actions require a confirmation overlay. | TUI agent | state/action tests | complete |
| C12 | HITL Lego backend changes are additive and do not require client SDK/plugin changes. | AGENTS.md; assembly lego design | Git diff inspection; full regression suite | complete |

## Tests

| Command | Purpose | Last result | Evidence file |
|---|---|---|---|
| `.venv/bin/pytest -q tests/test_tui*.py tests/test_web_routes.py tests/test_architecture_contracts.py` | Required targeted TUI/backend contract validation | `124 passed in 20.27s` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | Python lint baseline | `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Python format baseline | `86 files already formatted` | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | Full Python regression suite | `541 passed, 2 warnings in 50.92s` | `.codex-goal/evidence.md` |
| `ctxpress tui --demo` smoke | Demo mode terminal smoke | passed, rendered compact overview with required states | `.codex-goal/evidence.md` |
| `ctxpress tui` live smoke with empty backend and one captured request | Live backend terminal smoke | passed empty store and one captured request cases | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_tui.py tests/test_web_routes.py tests/test_architecture_contracts.py` | Follow-up raw view and list scrolling validation | `127 passed in 20.44s` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | Follow-up Python lint | `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | Follow-up Python format | `86 files already formatted` | `.codex-goal/evidence.md` |
| `git diff --check` | Follow-up whitespace/diff sanity | passed with no output | `.codex-goal/evidence.md` |
| `.venv/bin/ctxpress tui --demo --once --size 100x30` | Follow-up demo smoke | passed, rendered compact overview with request range hint | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | Follow-up full Python regression suite | `544 passed, 2 warnings in 48.97s` | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_tui.py tests/test_web_routes.py -q` | HITL Lego focused TUI/backend validation | `138 passed` | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_sqlite_store.py tests/test_recipe_model.py tests/test_hold.py` | Recipe/materializer/store compatibility after `omitted_atoms` | `85 passed in 1.09s` | `.codex-goal/evidence.md` |
| `.venv/bin/python -m ctxpress.cli tui --demo --once --size 120x32` | HITL Lego demo smoke baseline | passed, rendered demo overview and required states | `.codex-goal/evidence.md` |
| `.venv/bin/python -c '...'` | HITL Lego live backend smoke with held request, edited preview, and edited omit release | `live-smoke ok blocks=2 saved=100 omitted=['a_free']` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff check ctxpress/ tests/` | HITL Lego lint baseline | `All checks passed!` | `.codex-goal/evidence.md` |
| `.venv/bin/ruff format --check ctxpress/ tests/` | HITL Lego format baseline | `87 files already formatted` | `.codex-goal/evidence.md` |
| `.venv/bin/pytest -q` | HITL Lego full Python regression suite | `565 passed, 2 warnings in 50.31s` | `.codex-goal/evidence.md` |

## Completion Audit

Before calling update_goal(status="complete"):

- [x] Every requirement maps to a concrete artifact.
- [x] Every constraint has been checked.
- [x] Required tests have been run or explicitly explained.
- [x] Failing tests are either fixed or documented as pre-existing with evidence.
- [x] No unsupported claim is made in the final answer.
- [x] Remaining work is empty or explicitly accepted by the user.
