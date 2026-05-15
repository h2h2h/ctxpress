# Goal Evidence

Record commands, outputs, manual smoke results, screenshots, and failures.

## 2026-05-15 - Startup And Required Reading

Purpose:

- Establish active goal state, inspect existing ledger, and read required
  contract-first docs before editing.

Commands run:

```bash
ls -la
rg --files
sed -n '1,260p' AGENTS.md
sed -n '1,260p' docs/agents/contract-first.md
sed -n '1,320p' docs/context-observation-compression-assembly-design.md
sed -n '1,260p' docs/abtop-tui-style-guide.md
sed -n '1,220p' docs/agents/templates/checklist.md
sed -n '1,220p' docs/00-vision.md
sed -n '1,260p' docs/01-architecture.md
sed -n '1,260p' docs/roadmap.md
sed -n '1,260p' docs/rfc/0003-phase2-context-recipe-foundation.md
sed -n '1,260p' docs/rfc/0004-phase3-multilevel-hitl-ga.md
rg --files .codex-goal
sed -n '1,260p' .codex-goal/checklist.md
sed -n '1,240p' .codex-goal/progress.md
sed -n '1,260p' .codex-goal/memory.md
sed -n '1,260p' .codex-goal/decisions.md
sed -n '1,320p' .codex-goal/evidence.md
```

Result:

- Active goal is the contract-first `/goal` objective.
- `.codex-goal/` existed but contained stale Phase 3 ledger content.
- Required docs were read before edits.
- Contract-first required code predecessors were then inspected:
  - `ctxpress/observe/events.py`
  - `ctxpress/observe/analyzer.py`
  - `ctxpress/blocks/model.py`
  - `ctxpress/blocks/grouper.py`
  - `ctxpress/blocks/compact.py`
  - `ctxpress/recipe/model.py`
  - `ctxpress/recipe/apply.py`
  - `ctxpress/recipe/propose.py`
  - `ctxpress/web/routes.py`
  - `ctxpress/store/sqlite.py`
  - `frontend/src/api/types.ts`

## 2026-05-15 - Contract RFC And Ledger Patch

Purpose:

- Add the requested implementation RFC and reinitialize the goal ledger using
  the template structure.

Files changed:

- `docs/rfc/0005-contract-freeze-architecture-tui.md`
- `.codex-goal/objective.md`
- `.codex-goal/memory.md`
- `.codex-goal/decisions.md`
- `.codex-goal/checklist.md`
- `.codex-goal/progress.md`
- `.codex-goal/evidence.md`

Result:

- RFC 0005 now defines the minimum contracts, ownership, examples, migration
  order, compatibility notes, and implementation-agent acceptance tests.
- Ledger now reflects the current contract-first goal instead of the prior
  Phase 3 goal.

## 2026-05-15 - Verification And Completion Audit

Purpose:

- Verify named contracts, fallback states, JSON examples, docs-only goal scope,
  and whitespace.

Commands run:

```bash
rg -n "TurnContextInspector|SourceRef|SourceSpan|ContextBlock|BlockDescriptor|AssemblyPlan|AssemblyItem|MaterializedPayload|TuiOverviewDto|TuiContextCacheDto|TuiRequestListDto|TuiHitlReviewDto|TuiBlockDetailDto|TuiActionPreviewDto" docs/rfc/0005-contract-freeze-architecture-tui.md
rg -n "raw_request_unavailable|summary_missing|summary_stale|rewrite_unavailable|fallback_transparent|cache_risk_unknown" docs/rfc/0005-contract-freeze-architecture-tui.md
rg -n '^```json' docs/rfc/0005-contract-freeze-architecture-tui.md
git status --short .codex-goal docs/rfc/0005-contract-freeze-architecture-tui.md ctxpress frontend/src
git diff --stat -- .codex-goal
git diff --name-only -- ctxpress frontend/src
git diff --check
git status --short
```

Result:

- Contract-name check passed. RFC 0005 contains:
  `TurnContextInspector`, `SourceRef`, `SourceSpan`, `ContextBlock`,
  `BlockDescriptor`, `AssemblyPlan`, `AssemblyItem`, `MaterializedPayload`,
  `TuiOverviewDto`, `TuiContextCacheDto`, `TuiRequestListDto`,
  `TuiHitlReviewDto`, `TuiBlockDetailDto`, and `TuiActionPreviewDto`.
- Fallback-state check passed. RFC 0005 contains the exact strings:
  `raw_request_unavailable`, `summary_missing`, `summary_stale`,
  `rewrite_unavailable`, `fallback_transparent`, and `cache_risk_unknown`.
- JSON example check passed with 12 `json` fenced examples.
- Scoped status for this goal showed only `.codex-goal/*` modifications and new
  `docs/rfc/0005-contract-freeze-architecture-tui.md`; no `ctxpress/` or
  `frontend/src` changes were present.
- `git diff --name-only -- ctxpress frontend/src` returned no output.
- `git diff --check` returned no output.
- Full `git status --short` still shows unrelated pre-existing worktree state:
  `D AGENTS_.md` and `?? AGENTS_old.md`. These were not touched for this goal.

Note:

- One initial JSON-fence `rg` command failed because backticks were not quoted
  correctly in zsh. The corrected `rg -n '^```json' ...` command passed.
