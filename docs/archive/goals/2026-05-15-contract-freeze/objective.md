# Goal Objective

## Original Goal

```text
/goal
你是 ctxpress contract-first agent。

请先读取：
1. AGENTS.md
2. docs/agents/contract-first.md
3. docs/context-observation-compression-assembly-design.md
4. docs/abtop-tui-style-guide.md
5. docs/agents/templates/checklist.md

请初始化 .codex-goal/ 账本，使用 docs/agents/templates/* 作为模板。

目标：
冻结 architecture agent 与 TUI agent 并行开发所需的最小 contract：
TurnContextInspector、SourceRef、ContextBlock/BlockDescriptor、AssemblyPlan、
MaterializedPayload、TUI DTOs。

要求：
- 不做大规模实现。
- 输出 implementation RFC。
- 每个 contract 给 JSON 示例。
- 明确哪些字段由 Observation/Compression/Assembly/TUI 负责。
- checklist 中每个 requirement 必须有 artifact 和 verification。
```

## Deliverables

- Read required shared, role, architecture, TUI, and checklist-template docs.
- Reinitialize `.codex-goal/` ledger files for this contract-first goal using
  the template structure.
- Add an implementation RFC in `docs/rfc/` freezing the minimum contracts:
  - `TurnContextInspector`
  - `SourceRef` / `SourceSpan`
  - `ContextBlock` / `BlockDescriptor`
  - `AssemblyPlan` / `AssemblyItem`
  - `MaterializedPayload`
  - TUI DTOs
- Include JSON examples for every contract.
- Explicitly assign field ownership to Observation, Compression, Assembly, and
  TUI.
- Keep the change documentation-only and avoid broad runtime implementation.

## Acceptance Criteria

- Every requirement in `checklist.md` has a concrete artifact and verification
  method.
- Required validation has been run or explicitly explained.
- `progress.md`, `decisions.md`, and `evidence.md` are current.
