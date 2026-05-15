# Goal Evidence

Record commands, outputs, manual smoke results, screenshots, and failures.

## 2026-05-15 - Goal Startup

Purpose:

- Verify active goal, branch baseline, and initial ledger state.

Commands run:

```bash
git status --short --branch
ls -la .codex-goal docs/agents docs/rfc
git branch --list codex/architecture-full
git switch -c codex/architecture-full
```

Result:

- Active goal was present.
- Initial branch was `codex/architecture-tui-base`.
- `.codex-goal/` did not exist.
- `codex/architecture-full` did not exist and was created successfully after
  sandbox escalation for writing git refs.

## 2026-05-15 - Required Reading

Purpose:

- Load goal rules, role profiles, current architecture contracts, and historical
  compatibility references before implementation.

Commands run:

```bash
sed -n '1,280p' AGENTS.md
sed -n '1,260p' docs/agents/architecture-agent.md
sed -n '1,180p' docs/agents/contract-first.md
sed -n '1,280p' docs/00-vision.md
sed -n '1,460p' docs/01-architecture.md
sed -n '1,780p' docs/rfc/0005-contract-freeze-architecture-tui.md
sed -n '1,1565p' docs/context-observation-compression-assembly-design.md
sed -n '1,885p' docs/product-function-guide.md
sed -n '18,650p' docs/rfc/0003-phase2-context-recipe-foundation.md
sed -n '17,620p' docs/rfc/0004-phase3-multilevel-hitl-ga.md
```

Result:

- Required docs were read.
- Concrete implementation checklist was derived into
  `.codex-goal/checklist.md`.

## 2026-05-15 - Focused Contract Implementation Tests

Purpose:

- Validate SourceRef/SourceSpan, ContextBlock/BlockDescriptor,
  AssemblyPlan/RecipeCompat, MaterializedPayload, TUI DTO endpoints, route
  compatibility, SQLite v4 migration, cleanup, and existing recipe behavior.

Commands run:

```bash
.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_web_routes.py tests/test_sqlite_store.py tests/test_recipe_model.py tests/test_recipe_apply.py
```

Result:

- First run after implementation: `190 passed in 21.53s`.
- After adding explicit `summary_stale` alias support: `191 passed in 18.93s`.

## 2026-05-15 - Lint And Format

Purpose:

- Validate Python lint and format baseline.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
```

Result:

- Initial lint found four issues: unused imports, duplicate migration branch,
  and one SIM108 style issue. Fixed.
- Initial format check found eight changed files needing formatting. Ran
  `.venv/bin/ruff format ctxpress/ tests/`.
- Final results:
  - `ruff check`: `All checks passed!`
  - `ruff format --check`: `76 files already formatted`

## 2026-05-15 - Full Python Suite

Purpose:

- Validate full project regression suite after shared model, route, and store
  changes.

Commands run:

```bash
.venv/bin/pytest -q
```

Result:

- Before final alias support: `527 passed, 2 warnings in 50.87s`.
- Final run after all changes: `528 passed, 2 warnings in 49.07s`.
- Warnings were dependency deprecations from `websockets.legacy` and
  `uvicorn.protocols.websockets.websockets_impl`.

## 2026-05-15 - Frontend Checks

Purpose:

- Validate frontend/API type changes because `frontend/src/api/types.ts` changed.

Commands run:

```bash
cd frontend && npm run typecheck
cd frontend && npm run build
```

Result:

- `npm run typecheck`: passed (`tsc --noEmit`).
- `npm run build`: passed (`tsc -b && vite build`, 50 modules transformed).

## 2026-05-15 - Diff Checks

Purpose:

- Inspect changed artifacts and whitespace errors before completion.

Commands run:

```bash
git status --short
git diff --stat
git diff --check
```

Result:

- `git diff --check`: passed with no output.
- Changed files are scoped to architecture contract models/adapters, store
  migration/cleanup, web DTO routes, frontend API types, tests, and
  `.codex-goal/`.

## 2026-05-15 - Acceptance Remediation Required Reading

Purpose:

- Confirm active remediation goal, branch, and required contract/ledger context
  before editing the P2 findings.

Commands run:

```bash
git status --short --branch
sed -n '1,260p' docs/01-architecture.md
sed -n '1,260p' .codex-goal/checklist.md
sed -n '1,260p' .codex-goal/evidence.md
```

Result:

- Active remediation goal was confirmed.
- Branch was `codex/architecture-full`.
- Required architecture/ledger context was read after compaction; `AGENTS.md`,
  the architecture role profile, and RFC0005 had already been read earlier in
  this active goal before implementation continued.

## 2026-05-15 - Acceptance Remediation Implementation

Purpose:

- Fix the three P2 acceptance findings without implementing TUI renderer work.

Changes:

- Finding 1: `/_api/tui/action-preview` now validates `to_depth` against
  descriptor availability, rejects unavailable summary depth with
  `summary_missing` and an effective fallback depth, and avoids fake token
  savings.
- Finding 2: `Depth.OMIT` no longer maps to `L4_STUB`; `RecipeCompat` records
  omitted atom IDs outside `block_levels`; `materialize_plan_payload()`
  deterministically removes whole message paths for native omit and falls back
  transparent for protected or unsafe omit.
- Finding 3: `/_api/tui/hitl-review/{request_id}` now maps scheduler/status
  cache/store states into DTO statuses and uses ready `summary_text` for gist
  without queuing or waiting for LLM summary work.

## 2026-05-15 - Acceptance Remediation Validation

Purpose:

- Validate the three remediation fixes, existing architecture contracts,
  formatting/linting, frontend API types, and full Python regression suite.

Commands run:

```bash
.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_web_routes.py
.venv/bin/pytest -q tests/test_architecture_contracts.py tests/test_web_routes.py tests/test_sqlite_store.py tests/test_recipe_model.py tests/test_recipe_apply.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
cd frontend && npm run typecheck
cd frontend && npm run build
.venv/bin/pytest -q
git diff --check
git diff --cached --check
```

Result:

- Initial focused remediation run failed once because the HITL review test used
  IDs from a different fixture. The test was corrected to use actual
  `group_atoms()` IDs.
- Focused contract/routes rerun: `115 passed in 23.32s`.
- Required targeted suite: `195 passed in 18.90s`.
- `ruff check`: `All checks passed!`.
- `ruff format --check`: `76 files already formatted`.
- `npm run typecheck`: passed (`tsc --noEmit`).
- `npm run build`: passed (`tsc -b && vite build`, 50 modules transformed).
- Full Python suite: `532 passed, 2 warnings in 48.61s`.
- Full suite warnings were existing dependency deprecations from
  `websockets.legacy` and `uvicorn.protocols.websockets.websockets_impl`.
- `git diff --check` and `git diff --cached --check`: passed with no output.

## 2026-05-15 - Unsafe Omit Action Preview Follow-up

Purpose:

- Fix the follow-up P2 finding where `/_api/tui/action-preview` still reported
  unsafe `omit` actions as `ok` even though materialization would fallback
  transparent.

Changes:

- Added `validate_omit_payload_safety()` in `ctxpress/recipe/materializer.py` to
  run the existing native omit validation on a deep copy of the raw payload.
- Updated `/_api/tui/action-preview` to call that helper for
  `to_depth="omit"` before estimating savings.
- Added route coverage for Anthropic tool-use omit that would orphan a later
  `tool_result`, plus safe omit and protected omit assertions.
- No frontend API type changes were needed; the previous additive
  `status/code/effective_depth` fields already cover this response.

Commands run:

```bash
.venv/bin/pytest -q tests/test_web_routes.py tests/test_architecture_contracts.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
git diff --check
```

Result:

- Targeted pytest: `116 passed in 18.33s`.
- `ruff check`: `All checks passed!`.
- `ruff format --check`: `76 files already formatted`.
- `git diff --check`: passed with no output.
