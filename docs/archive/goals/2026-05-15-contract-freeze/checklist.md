# Goal Checklist

## Objective

原始目标：作为 ctxpress contract-first agent，冻结 architecture agent 与 TUI
agent 并行开发所需的最小 contract，输出 implementation RFC，不做大规模实现，
每个 contract 给 JSON 示例，明确 Observation/Compression/Assembly/TUI 字段
责任，并保证 checklist 中每个 requirement 都有 artifact 与 verification。

## Requirements

| ID | Requirement | Source | Artifact | Verification | Status |
|---|---|---|---|---|---|
| R1 | 读取用户指定的 5 个文件，并补读 AGENTS.md 要求的 goal docs / contract-first code-contract references | user goal, AGENTS.md, `docs/agents/contract-first.md` | `.codex-goal/evidence.md` required-reading entries | Inspect evidence file lists the required docs and code-contract files inspected | complete |
| R2 | 使用 `docs/agents/templates/*` 的结构初始化当前 goal 的 `.codex-goal/` 账本 | user goal, AGENTS.md | `.codex-goal/objective.md`, `memory.md`, `decisions.md`, `checklist.md`, `progress.md`, `evidence.md` | Inspect ledger files have template sections and current-goal content rather than stale Phase 3 objective | complete |
| R3 | 输出 implementation RFC | user goal, `docs/agents/contract-first.md` | `docs/rfc/0005-contract-freeze-architecture-tui.md` | Inspect RFC exists and has status/purpose/scope/migration/tests sections | complete |
| R4 | 冻结 `TurnContextInspector` contract, including wire view, composition view, block overlay, rewrite view | user goal, contract-first profile | RFC 0005 section `TurnContextInspector` | `rg -n "TurnContextInspector|wire_view|composition|block_overlay|rewrite_view" docs/rfc/0005-contract-freeze-architecture-tui.md` | complete |
| R5 | 冻结 `SourceRef` / `SourceSpan` contract with raw-unavailable state | user goal, AGENTS.md invariant | RFC 0005 section `SourceRef and SourceSpan` | `rg -n "SourceRef|SourceSpan|raw_request_unavailable" docs/rfc/0005-contract-freeze-architecture-tui.md` | complete |
| R6 | 冻结 `ContextBlock` / `BlockDescriptor` contract with token costs, confidence, provenance, depth, summary status | user goal, contract-first profile | RFC 0005 section `ContextBlock and BlockDescriptor` | `rg -n "ContextBlock|BlockDescriptor|token_cost_by_depth|summary_status|confidence|provenance" docs/rfc/0005-contract-freeze-architecture-tui.md` | complete |
| R7 | 冻结 `AssemblyPlan` / `AssemblyItem` contract above current Recipe compatibility layer | user goal, AGENTS.md invariant | RFC 0005 section `AssemblyPlan and AssemblyItem` | `rg -n "AssemblyPlan|AssemblyItem|recipe_compat|resolved_atom_ids|atom_id" docs/rfc/0005-contract-freeze-architecture-tui.md` | complete |
| R8 | 冻结 `MaterializedPayload` contract with validation, diff metadata, omitted refs, fallback transparent state | user goal, contract-first profile | RFC 0005 section `MaterializedPayload` | `rg -n "MaterializedPayload|validation|changed_paths|omitted_refs|fallback_transparent" docs/rfc/0005-contract-freeze-architecture-tui.md` | complete |
| R9 | 冻结 TUI DTOs for overview, context/cache, request list, HITL review, block detail, action preview | user goal, contract-first profile | RFC 0005 section `TUI DTOs` | `rg -n "TuiOverviewDto|TuiContextCacheDto|TuiRequestListDto|TuiHitlReviewDto|TuiBlockDetailDto|TuiActionPreviewDto" docs/rfc/0005-contract-freeze-architecture-tui.md` | complete |
| R10 | 每个 frozen contract 都提供 JSON 示例 | user goal | RFC 0005 JSON code blocks in each contract section | Inspect RFC sections 4-9 contain `json` fenced examples | complete |
| R11 | 明确字段由 Observation / Compression / Assembly / TUI 哪层负责 | user goal | RFC 0005 section `Layer Ownership` plus field tables per contract | Inspect ownership matrix and per-contract `Owner` columns | complete |
| R12 | 不做大规模实现，保持 runtime code 不变 | user goal | Git diff scope | `git status --short` and scoped diff checks show this goal changed only `.codex-goal/*` plus RFC 0005; unrelated pre-existing `AGENTS_` changes are documented and left untouched | complete |
| R13 | 记录验证命令和 completion audit 证据 | AGENTS.md goal ledger rules | `.codex-goal/evidence.md`, `.codex-goal/checklist.md` | Inspect evidence includes validation commands/results and checklist audit | complete |

## Constraints

| ID | Constraint | Source | How to verify | Status |
|---|---|---|---|
| C1 | Transparent mode byte-identical unless auto/HITL rewrite is explicitly enabled | AGENTS.md | RFC does not introduce default rewrite behavior; docs-only diff | complete |
| C2 | Original Layer 0 raw request data remains recoverable and is never overwritten | AGENTS.md | RFC requires SourceRef/raw_state and MaterializedPayload hashes/fallbacks | complete |
| C3 | `Recipe.block_levels` keys remain `atom_id` while Recipe is compatibility layer | AGENTS.md | RFC `AssemblyPlan` section includes `recipe_compat.block_levels` and `resolved_atom_ids` | complete |
| C4 | Materializer/compiler deterministic and never calls an LLM | AGENTS.md | RFC MaterializedPayload and shared rules state no LLM materialization | complete |
| C5 | Proxy hot path defaults to 0 additional LLM calls | AGENTS.md | RFC non-goals/shared rules preserve this invariant | complete |
| C6 | Missing summaries and raw/rewrite unavailable states are explicit | AGENTS.md, contract-first profile | RFC includes `summary_status`, `raw_request_unavailable`, `rewrite_unavailable`, `fallback_transparent`, `cache_risk_unknown` | complete |
| C7 | TUI draw/render code must not perform I/O or wait on network/LLM calls | AGENTS.md | RFC TUI DTO contract and tests require fixture DTOs and no I/O in render | complete |
| C8 | No client SDK/plugin changes required | AGENTS.md | RFC non-goals and API compatibility notes preserve proxy-only integration | complete |

## Tests

| Command | Purpose | Last result | Evidence file |
|---|---|---|---|
| `rg -n "TurnContextInspector|SourceRef|SourceSpan|ContextBlock|BlockDescriptor|AssemblyPlan|AssemblyItem|MaterializedPayload|TuiOverviewDto|TuiContextCacheDto|TuiRequestListDto|TuiHitlReviewDto|TuiBlockDetailDto|TuiActionPreviewDto" docs/rfc/0005-contract-freeze-architecture-tui.md` | Verify named contracts exist in RFC | passed 2026-05-15 | `.codex-goal/evidence.md` |
| `rg -n "raw_request_unavailable|summary_missing|summary_stale|rewrite_unavailable|fallback_transparent|cache_risk_unknown" docs/rfc/0005-contract-freeze-architecture-tui.md` | Verify explicit fallback states exist | passed 2026-05-15 | `.codex-goal/evidence.md` |
| `rg -n '^```json' docs/rfc/0005-contract-freeze-architecture-tui.md` | Verify JSON examples are present | passed 2026-05-15: 12 JSON examples | `.codex-goal/evidence.md` |
| `git status --short .codex-goal docs/rfc/0005-contract-freeze-architecture-tui.md ctxpress frontend/src` | Verify scoped docs/ledger-only goal changes | passed 2026-05-15: only ledger + RFC in scope | `.codex-goal/evidence.md` |
| `git diff --name-only -- ctxpress frontend/src` | Verify no tracked runtime code diffs from this goal | passed 2026-05-15: no output | `.codex-goal/evidence.md` |
| `git diff --check` | Whitespace validation | passed 2026-05-15 | `.codex-goal/evidence.md` |

## Completion Audit

Before calling update_goal(status="complete"):

### 2026-05-15 Audit Result

Objective restated as concrete deliverables:

- Read the required contract-first docs and current code-contract predecessors.
- Reinitialize `.codex-goal/` for this active goal using template structure.
- Produce an implementation RFC freezing the minimum architecture/TUI contracts.
- Include JSON examples and layer ownership for each contract.
- Avoid broad implementation and runtime code changes.
- Record artifact/verification for every checklist requirement.

Prompt-to-artifact audit:

| Requirement / gate | Concrete evidence | Audit result |
|---|---|---|
| Required docs read | `.codex-goal/evidence.md` startup section lists required docs and code-contract files | satisfied |
| Ledger initialized | `.codex-goal/objective.md`, `memory.md`, `decisions.md`, `checklist.md`, `progress.md`, `evidence.md` now contain current-goal content | satisfied |
| Implementation RFC | `docs/rfc/0005-contract-freeze-architecture-tui.md` | satisfied |
| Named contracts frozen | RFC sections 4-9 and contract-name `rg` verification | satisfied |
| JSON examples | RFC has 12 `json` fenced examples across contract sections | satisfied |
| Field ownership | RFC section 3 ownership matrix plus per-contract `Owner` tables | satisfied |
| No large implementation | Scoped status shows only ledger + RFC; `git diff --name-only -- ctxpress frontend/src` has no output | satisfied |
| Explicit fallback states | RFC includes all exact high-risk strings and validation `rg` passed | satisfied |
| Validation evidence | evidence records `rg`, scoped diff/status, and `git diff --check` results | satisfied |
| Pre-existing unrelated worktree changes | `AGENTS_.md` deletion and `AGENTS_old.md` untracked are documented as unrelated and left untouched | satisfied |

Before calling update_goal(status="complete"):

- [x] Every requirement maps to a concrete artifact.
- [x] Every constraint has been checked.
- [x] Required tests have been run or explicitly explained.
- [x] Failing tests are either fixed or documented as pre-existing with evidence.
- [x] No unsupported claim is made in the final answer.
- [x] Remaining work is empty or explicitly accepted by the user.
