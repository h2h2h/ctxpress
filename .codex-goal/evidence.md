# Goal Evidence

Record commands, outputs, manual smoke results, screenshots, and failures.

## 2026-05-15 - Goal Start And Required Reads

Purpose:

- Confirm baseline, branch, required documents, and existing API surface before
  implementation.

Commands run:

```bash
git status --short --branch
git log -1 --oneline
git branch --list codex/tui-full
git switch -c codex/tui-full
sed -n '...' docs/agents/tui-agent.md docs/agents/contract-first.md docs/00-vision.md docs/01-architecture.md docs/rfc/0005-contract-freeze-architecture-tui.md docs/context-observation-compression-assembly-design.md docs/abtop-tui-style-guide.md docs/agents/goal-prompts.md
sed -n '...' /Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop/src/{app.rs,theme.rs,ui/mod.rs,ui/header.rs,ui/footer.rs,ui/sessions.rs}
sed -n '...' ctxpress/cli.py ctxpress/web/routes.py ctxpress/proxy/server.py tests/test_web_routes.py
```

Result:

- Baseline was clean at `f8eaf24 fix unsafe omit action preview`.
- Created branch `codex/tui-full`.
- Required documents and abtop source files were read.
- Existing backend has TUI DTO, inspector, action-preview, and HITL action
  endpoints sufficient for the TUI goal.

## 2026-05-15 - TUI Implementation Validation

Purpose:

- Validate TUI render/state/client behavior, backend contract compatibility,
  live/demo smoke, lint, format, and full regression suite.

Commands run:

```bash
.venv/bin/python -m ctxpress.cli tui --demo --once --size 100x30
.venv/bin/python -m ctxpress.cli proxy --listen 127.0.0.1:5760 --upstream http://127.0.0.1:1 --log-level error
.venv/bin/python -m ctxpress.cli tui --base-url http://127.0.0.1:5760 --once --size 100x30
curl -sS -o /tmp/ctxpress_tui_smoke_response.txt -w '%{http_code}\n' -X POST http://127.0.0.1:5760/v1/messages -H 'content-type: application/json' --data '{"model":"claude-sonnet-4","messages":[{"role":"user","content":"hello tui smoke"}],"max_tokens":16}'
.venv/bin/python -m ctxpress.cli tui --base-url http://127.0.0.1:5760 --once --size 100x30
.venv/bin/pytest -q tests/test_tui*.py tests/test_web_routes.py tests/test_architecture_contracts.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
git diff --check
git log -1 --oneline
```

Result:

- Demo smoke passed and rendered compact overview, requests, and all required
  explicit state labels.
- Live smoke against an empty backend passed and rendered health/context/cache
  DTOs with no requests.
- Captured-request live smoke passed after a proxy request returned `502` from
  the intentionally unavailable upstream; the TUI rendered one completed
  request (`hello tui smoke`), updated context/cache, health, and error counts.
- Required targeted pytest: `124 passed in 20.27s`.
- Ruff lint: `All checks passed!`.
- Ruff format check: `86 files already formatted`.
- Full pytest: `541 passed, 2 warnings in 50.92s`. Warnings were existing
  websocket deprecation warnings from dependency imports.
- `git diff --check` passed with no output.
- Commit evidence: `git log -1 --oneline` shows the required message
  `implement abtop inspired tui`.

## 2026-05-15 - Follow-up Raw View And List Scrolling Fix

Purpose:

- Validate the two P2 review fixes: live Raw view raw-payload loading and
  selected-item windowing for long request/HITL block lists.

Commands run:

```bash
.venv/bin/pytest -q tests/test_tui.py
.venv/bin/pytest -q tests/test_tui.py tests/test_web_routes.py tests/test_architecture_contracts.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
.venv/bin/ctxpress tui --demo --once --size 100x30
.venv/bin/pytest -q
git log -1 --oneline
```

Result:

- Focused TUI tests: `10 passed in 0.11s`.
- Required targeted suite: `127 passed in 20.44s`.
- Ruff lint: `All checks passed!`.
- Ruff format check: `86 files already formatted`.
- `git diff --check` passed with no output.
- Demo smoke passed and rendered compact overview with request range hint
  `requests 1-3/3`.
- Full pytest: `544 passed, 2 warnings in 48.97s`. Warnings were the existing
  websocket deprecation warnings from dependency imports.
- Commit evidence: `git log -1 --oneline` shows the required message
  `fix tui raw view and list scrolling`.

## 2026-05-15 - HITL Assembly Lego Editor Validation

Purpose:

- Validate the HITL Lego Editor end-to-end: local draft depth/pin/omit editing,
  aggregate preview, edited release body, backend omit materialization, failure
  preservation, and regression safety.

Commands run:

```bash
.venv/bin/ruff check ctxpress/tui/state.py ctxpress/tui/client.py ctxpress/tui/render.py ctxpress/recipe/model.py ctxpress/recipe/materializer.py ctxpress/proxy/server.py ctxpress/web/routes.py ctxpress/store/sqlite.py
.venv/bin/python -m py_compile ctxpress/tui/state.py ctxpress/tui/client.py ctxpress/tui/render.py ctxpress/recipe/model.py ctxpress/recipe/materializer.py ctxpress/proxy/server.py ctxpress/web/routes.py ctxpress/store/sqlite.py
.venv/bin/pytest -q tests/test_tui.py tests/test_web_routes.py
.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_sqlite_store.py tests/test_recipe_model.py tests/test_hold.py
.venv/bin/python -m ctxpress.cli tui --demo --once --size 120x32
.venv/bin/python -c '...'  # ASGI live HITL smoke with held request, preview, and release
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
git diff --check
```

Result:

- Initial focused lint and py-compile passed.
- Focused TUI/backend tests: `138 passed in 22.18s`.
- Recipe/materializer/store compatibility tests: `85 passed in 1.09s`.
- Demo smoke passed and rendered the stable demo overview with required state
  labels.
- Live backend smoke passed with one held request:
  `live-smoke ok blocks=2 saved=100 omitted=['a_free']`. The smoke posted a
  TUI draft body with `block_levels={"a_free": "L1_PREVIEW"}` and
  `omitted_atoms=["a_free"]`, previewed it through `/_api/hitl/{id}/preview`,
  released it through `/_api/hitl/{id}/release`, and confirmed the coordinator
  received a `hitl_user` recipe with `omitted_atoms={a_free}`.
- Ruff lint: `All checks passed!`.
- Ruff format check: `87 files already formatted`.
- Full pytest: `565 passed, 2 warnings in 50.31s`. Warnings were the existing
  websocket deprecation warnings from dependency imports.
- `git diff --check` passed with no output.
