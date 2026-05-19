# Goal Evidence

Record commands, outputs, manual smoke results, screenshots, and failures.

## 2026-05-18 - Goal Start, Branch, Required Reads, Ledger Reset

Purpose:

- Confirm the worktree and branch requirements before implementation.
- Read the required documents and old ledger.
- Reset `.codex-goal/` to this HITL Context IDE goal.

Commands run:

```bash
git status --short --branch
git branch --show-current
git branch --list codex/hitl-context-ide
git switch -c codex/hitl-context-ide
wc -l AGENTS.md AGENTS.override.md docs/agents/architecture-agent.md docs/agents/tui-agent.md docs/agents/contract-first.md docs/00-vision.md docs/01-architecture.md docs/hitl-assembly-ux-plan.md docs/hitl-context-ide-implementation-guide.md docs/context-observation-compression-assembly-design.md docs/assembly-lego-editor-design.md docs/rfc/0005-contract-freeze-architecture-tui.md docs/rfc/0006-m6-semantic-feedback-staged-plans.md docs/research/virtual-context-comparison.md docs/tui-user-guide.md
sed -n '...' AGENTS.md AGENTS.override.md docs/agents/architecture-agent.md docs/agents/tui-agent.md docs/agents/contract-first.md docs/00-vision.md docs/01-architecture.md docs/hitl-context-ide-implementation-guide.md docs/hitl-assembly-ux-plan.md docs/context-observation-compression-assembly-design.md docs/assembly-lego-editor-design.md docs/rfc/0005-contract-freeze-architecture-tui.md docs/rfc/0006-m6-semantic-feedback-staged-plans.md docs/research/virtual-context-comparison.md docs/tui-user-guide.md
sed -n '...' .codex-goal/{objective.md,memory.md,decisions.md,checklist.md,progress.md,evidence.md}
sed -n '...' docs/agents/templates/{objective.md,checklist.md,progress.md,evidence.md}
```

Result:

- Initial worktree was clean on `codex/tui-full`; no unrelated uncommitted
  changes were present.
- `codex/hitl-context-ide` did not exist, so it was created successfully:
  `Switched to a new branch 'codex/hitl-context-ide'`.
- Required documents were read. Total required reading set size was 9,139 lines.
- Existing `.codex-goal/` ledger was for the prior TUI/M5/M6 goals and was
  replaced with the current HITL Context IDE ledger.

## 2026-05-18 - Baseline Validation Before Context IDE Code

Purpose:

- Record the pre-implementation validation baseline on
  `codex/hitl-context-ide`.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
```

Result:

- Ruff lint passed: `All checks passed!`.
- Ruff format check failed before Context IDE implementation:
  `Would reformat: ctxpress/proxy/server.py`,
  `Would reformat: ctxpress/recipe/apply.py`; 88 files were already formatted.
- Full pytest passed: `598 passed, 2 warnings in 50.63s`. The warnings were
  existing websocket deprecation warnings from dependency imports.

## 2026-05-18 - Context IDE Vertical Slice And Focused Validation

Purpose:

- Validate the new HITL Context IDE model/compiler/routes/TUI path.
- Check that legacy HITL, hold, and transparent proxy behavior still pass.

Implemented artifacts:

- `ctxpress/hitl/model.py`
- `ctxpress/hitl/cards.py`
- `ctxpress/hitl/compiler.py`
- `ctxpress/hitl/manifest.py`
- `ctxpress/hitl/provider_graph.py`
- `ctxpress/hitl/summary_fallback.py`
- `ctxpress/web/routes.py` Context IDE endpoints:
  `GET /_api/tui/hitl-context/{request_id}`,
  `POST /draft`, `POST /compile`, `POST /release`
- `ctxpress/recipe/model.py`, `ctxpress/store/sqlite.py`, and
  `ctxpress/proxy/server.py` compiled payload release path
- `ctxpress/tui/client.py`, `ctxpress/tui/state.py`, `ctxpress/tui/render.py`,
  and `ctxpress/tui/fixtures.py` Context IDE TUI support

Commands run:

```bash
.venv/bin/python -m py_compile ctxpress/hitl/__init__.py ctxpress/hitl/model.py ctxpress/hitl/summary_fallback.py ctxpress/hitl/provider_graph.py ctxpress/hitl/cards.py ctxpress/hitl/manifest.py ctxpress/hitl/compiler.py ctxpress/web/routes.py ctxpress/proxy/server.py ctxpress/recipe/model.py ctxpress/store/sqlite.py
.venv/bin/ruff check ctxpress/hitl ctxpress/web/routes.py ctxpress/proxy/server.py ctxpress/recipe/model.py ctxpress/store/sqlite.py
.venv/bin/ruff check --fix ctxpress/hitl/compiler.py ctxpress/hitl/manifest.py ctxpress/hitl/provider_graph.py
.venv/bin/pytest -q tests/test_hitl_context_ide.py
.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py
.venv/bin/ruff check ctxpress/hitl ctxpress/web/routes.py ctxpress/proxy/server.py ctxpress/recipe/model.py ctxpress/store/sqlite.py ctxpress/tui/client.py ctxpress/tui/state.py ctxpress/tui/render.py ctxpress/tui/fixtures.py tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py
.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py tests/test_sqlite_store.py::test_write_recipe_round_trips_materialized_payload
.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py tests/test_web_routes.py
.venv/bin/pytest -q tests/test_sqlite_store.py::test_write_recipe_round_trips_materialized_payload tests/test_hold.py tests/test_proxy_integration.py -q
```

Results:

- Syntax checks passed for new HITL modules and touched integration files.
- Focused Ruff checks passed after import cleanup.
- `tests/test_hitl_context_ide.py`: passed, including draft parsing,
  ContextCards, extractive fallback warning, ProviderGraph/tool safety, no
  tool-result-as-current-user slot, manifest materialization, overflow errors,
  and proxy materialized-payload application.
- `tests/test_hitl_context_ide_routes.py`: passed, including read/draft/compile
  and release of a compiled logical draft through the hold coordinator.
- Focused Context IDE/TUI/SQLite command passed: `55 passed in 0.63s`.
- Context IDE plus web route compatibility passed: `178 passed in 23.14s`.
- Hold/proxy integration command exited 0 with existing websocket deprecation
  warnings.

## 2026-05-18 - Final Validation And Smoke

Purpose:

- Run the required final validation commands after implementation, formatting,
  docs, and ledger updates.
- Confirm TUI demo smoke output includes the app dashboard.

Commands run:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/python -m ctxpress.cli tui --demo --once --size 120x32
.venv/bin/ruff format ctxpress/hitl/cards.py ctxpress/hitl/compiler.py ctxpress/hitl/provider_graph.py ctxpress/hitl/summary_fallback.py ctxpress/proxy/server.py ctxpress/tui/fixtures.py ctxpress/tui/render.py ctxpress/web/routes.py tests/test_tui.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py tests/test_sqlite_store.py::test_write_recipe_round_trips_materialized_payload
.venv/bin/pytest -q
```

Results:

- Initial final Ruff lint passed.
- Initial final Ruff format check reported touched implementation files plus
  pre-existing `ctxpress/recipe/apply.py`.
- Ran Ruff format on touched files only. Did not format
  `ctxpress/recipe/apply.py` because it was already the unrelated format
  failure in the pre-implementation baseline.
- Final Ruff lint passed: `All checks passed!`.
- Final Ruff format check failed only on pre-existing
  `ctxpress/recipe/apply.py`: `1 file would be reformatted, 98 files already
  formatted`.
- TUI demo smoke passed and rendered the overview dashboard with context/cache,
  traffic, compression, assembly, health, conversations, and signals panels.
- Focused Context IDE/TUI/SQLite validation after formatting passed:
  `56 passed in 0.67s`.
- Full pytest passed: `611 passed, 2 warnings in 52.40s`. The warnings are the
  existing websocket deprecation warnings from `tests/test_proxy_integration.py`.

## 2026-05-19 - Fact Design Documentation Update

Purpose:

- Record the agreed Fact direction before implementation: Fact Cards are
  LLM/human structured facts only, and rules/extractive fallbacks must not
  surface user-addable facts.
- Add fact lifecycle requirements for same_as, supersedes, contradicts, and
  related_to updates.

Commands run:

```bash
git diff --check -- docs/hitl-assembly-ux-plan.md docs/hitl-context-ide-implementation-guide.md AGENTS.override.md docs/research/virtual-context-comparison.md .codex-goal/checklist.md .codex-goal/decisions.md .codex-goal/memory.md .codex-goal/objective.md
git diff --stat -- docs/hitl-assembly-ux-plan.md docs/hitl-context-ide-implementation-guide.md AGENTS.override.md docs/research/virtual-context-comparison.md .codex-goal/checklist.md .codex-goal/decisions.md .codex-goal/memory.md .codex-goal/objective.md
```

Results:

- Whitespace check passed with no output.
- Documentation diff covered the UX plan, implementation guide, virtual-context
  comparison, goal overlay, and goal ledger.
- New pending checklist rows R15/R16 capture implementation work still needed.

## 2026-05-19 - Structured Fact Implementation

Purpose:

- Implement the agreed LLM-only Fact path.
- Ensure rule/extractive output no longer creates user-addable Fact Cards.
- Add basic fact lifecycle handling and provenance-preserving storage.

Commands run:

```bash
.venv/bin/pytest -q tests/test_semantic_enrichment.py
.venv/bin/ruff check ctxpress/blocks/semantic_enrichment.py ctxpress/feedback ctxpress/hitl/cards.py ctxpress/store/memory.py ctxpress/store/sqlite.py ctxpress/web/routes.py tests/test_semantic_enrichment.py
.venv/bin/pytest -q tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_sqlite_store.py tests/test_semantic_enrichment.py
.venv/bin/ruff format ctxpress/blocks/semantic_enrichment.py
.venv/bin/pytest -q
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/blocks/semantic_enrichment.py ctxpress/feedback ctxpress/hitl/cards.py ctxpress/store/memory.py ctxpress/store/sqlite.py ctxpress/web/routes.py tests/test_semantic_enrichment.py
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q tests/test_semantic_enrichment.py tests/test_sqlite_store.py
.venv/bin/pytest -q
```

Results:

- Semantic enrichment tests passed: `5 passed in 0.13s`.
- Focused Ruff check passed: `All checks passed!`.
- HITL/SQLite/semantic focused regression passed: `54 passed in 1.10s`.
- Formatted touched `ctxpress/blocks/semantic_enrichment.py`.
- Additional semantic/SQLite targeted regression passed: `42 passed in 0.96s`.
- Final full pytest passed: `619 passed, 2 warnings in 54.77s`. The warnings are the
  existing websocket deprecation warnings from `tests/test_proxy_integration.py`.
- Full Ruff lint passed: `All checks passed!`.
- Touched-file Ruff format check passed: `8 files already formatted`.
- Full Ruff format check still fails only on pre-existing
  `ctxpress/recipe/apply.py`.

## 2026-05-19 - DeepSeek Compactor Robustness Fix

Purpose:

- Handle observed HITL enrichment failures:
  `SummaryProviderResponseError: deepseek summary response contained no text`
  and `JSONDecodeError: Expecting property name enclosed in double quotes`.
- Keep empty provider responses as quiet fallback cases instead of terminal
  stack traces.
- Accept common JSON-ish model output from compactor calls.

Commands run:

```bash
.venv/bin/pytest -q tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py
.venv/bin/ruff check ctxpress/blocks/summarizer.py ctxpress/blocks/semantic_enrichment.py tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py
.venv/bin/ruff check --fix ctxpress/blocks/semantic_enrichment.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/blocks/summarizer.py ctxpress/blocks/semantic_enrichment.py tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py
.venv/bin/pytest -q tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py
.venv/bin/pytest -q
.venv/bin/ruff format --check ctxpress/ tests/
```

Results:

- DeepSeek/summarizer plus semantic enrichment tests passed: `30 passed in
  0.29s`.
- Focused HITL/summarizer regression passed: `42 passed in 0.49s`.
- Full pytest passed: `624 passed, 2 warnings in 55.13s`. The warnings are the
  existing websocket deprecation warnings.
- Full Ruff lint passed: `All checks passed!`.
- Touched-file format check passed.
- Full Ruff format check still fails only on pre-existing
  `ctxpress/recipe/apply.py`.

## 2026-05-19 - File Logging

Purpose:

- Add a simple file logging path so console application logs can also be
  inspected after the fact.
- Default path: `~/.ctxpress/logs/ctxpress.log`.

Commands run:

```bash
.venv/bin/pytest -q tests/test_logging.py tests/test_config.py tests/test_cli.py
.venv/bin/ruff check ctxpress/_logging.py ctxpress/config.py ctxpress/cli.py tests/test_logging.py tests/test_config.py
.venv/bin/ruff format --check ctxpress/_logging.py ctxpress/config.py ctxpress/cli.py tests/test_logging.py tests/test_config.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/pytest -q
.venv/bin/ruff format --check ctxpress/ tests/
```

Results:

- Focused logging/config/CLI tests passed: `41 passed in 0.24s`.
- Focused Ruff check passed: `All checks passed!`.
- Focused format check passed: `5 files already formatted`.
- Full Ruff lint passed: `All checks passed!`.
- Full pytest passed: `629 passed, 2 warnings in 56.13s`. The warnings are the
  existing websocket deprecation warnings.
- Full Ruff format check still fails only on pre-existing
  `ctxpress/recipe/apply.py`.

## 2026-05-19 - Log-Driven Provider Failure Cleanup

Purpose:

- Inspect `~/.ctxpress/logs/ctxpress.log` after runtime use.
- Fix noisy fallback behavior observed in the log:
  DeepSeek empty text, compactor non-strict JSON fallback, and `httpx.ConnectError`
  stack traces from summary provider calls.

Commands run:

```bash
tail -n 240 ~/.ctxpress/logs/ctxpress.log
rg -n "ERROR|WARNING|Traceback|Exception|SummaryProviderResponseError|JSONDecodeError|segment compactor|failed|no text|non-strict|fallback|sqlite|write_|fact|summary" ~/.ctxpress/logs/ctxpress.log
.venv/bin/pytest -q tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py
.venv/bin/ruff check ctxpress/blocks/summarizer.py ctxpress/blocks/semantic_enrichment.py tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/blocks/summarizer.py ctxpress/blocks/semantic_enrichment.py tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py
.venv/bin/pytest -q tests/test_blocks_summarizer.py tests/test_semantic_enrichment.py tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_logging.py
.venv/bin/pytest -q
.venv/bin/ruff format --check ctxpress/ tests/
```

Results:

- Runtime log showed provider fallback, not main request failure.
- Summary provider network errors now log one concise line and keep traceback at
  debug level.
- Segment compaction records `ctxpress:llm_failed` fallback artifacts and avoids
  immediate repeated LLM retries for the same segment/content.
- Focused provider/enrichment tests passed: `32 passed in 0.21s`.
- Focused HITL/logging regression passed: `45 passed in 0.42s`.
- Full Ruff lint passed: `All checks passed!`.
- Full pytest passed: `631 passed, 2 warnings in 53.97s`.
- Full Ruff format check still fails only on pre-existing
  `ctxpress/recipe/apply.py`.
