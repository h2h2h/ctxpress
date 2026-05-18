# ctxpress Docs

This directory is organized around the next development baseline: three-layer
architecture work plus an abtop-inspired TUI.

## Current Mainline

| Document | Purpose |
|---|---|
| [`../AGENTS.md`](../AGENTS.md) | Shared `/goal` automation rules and project invariants. |
| [`ctxpress-user-manual.md`](ctxpress-user-manual.md) | Complete Chinese TUI-first user manual covering setup, modes, Rich TUI, HITL, feedback, staged plans, and troubleshooting. |
| [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md) | Frozen boundary contracts for architecture/TUI parallel work. |
| [`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md) | M6 contract for human summaries, semantic feedback, saved recipes, and staged plans. |
| [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md) | Observation, Compression, and Assembly architecture design. |
| [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md) | Design for the HITL Assembly Editor and remaining semantic/staged workflow. |
| [`hitl-assembly-ux-plan.md`](hitl-assembly-ux-plan.md) | UX plan for HITL as a context IDE with logical drafts and realtime context compilation. |
| [`hitl-context-ide-implementation-guide.md`](hitl-context-ide-implementation-guide.md) | Execution guide for the HITL Context IDE `/goal` implementation. |
| [`abtop-tui-style-guide.md`](abtop-tui-style-guide.md) | TUI visual language, layout, and interaction guide. |
| [`tui-user-guide.md`](tui-user-guide.md) | How to run the TUI with OpenCode and read every UI pane. |
| [`01-architecture.md`](01-architecture.md) | Current architecture overview; should be updated as RFC0005 lands. |
| [`00-vision.md`](00-vision.md) | Product vision, positioning, and non-negotiable invariants. |
| [`product-function-guide.md`](product-function-guide.md) | Legacy product behavior reference retained for historical context. |

The next implementation wave should run as two full `/goal` sessions:

```text
1. Architecture Full Goal
   Finish the RFC0005 backend/contracts/DTOs first.

2. TUI Full Goal
   Build the complete Python + Rich abtop-style TUI against those contracts.
```

Internal migration steps and demo/foundation screens are progress checkpoints,
not completion points for these goals.

## Agent Profiles

| Profile | Use When |
|---|---|
| [`agents/contract-first.md`](agents/contract-first.md) | Freezing or revising shared contracts before parallel implementation. |
| [`agents/architecture-agent.md`](agents/architecture-agent.md) | Implementing Observation, Compression, Assembly, persistence, APIs, or proxy behavior. |
| [`agents/tui-agent.md`](agents/tui-agent.md) | Implementing the abtop-style terminal UI, demo mode, layout, and TUI integration. |
| [`agents/goal-prompts.md`](agents/goal-prompts.md) | Starting a new `/goal` session from a copyable prompt. |
| [`agents/templates/`](agents/templates/) | Initial `.codex-goal/` ledger templates. |

## RFCs

| RFC | Status | Purpose |
|---|---|---|
| [`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md) | Implemented reference | M6 semantic feedback, human summary, saved recipe, and staged plan contract. |
| [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md) | Current | Architecture/TUI contract freeze. |
| [`rfc/0004-phase3-multilevel-hitl-ga.md`](rfc/0004-phase3-multilevel-hitl-ga.md) | Historical reference | Phase 3 L2 summary, segments, cache warning, HITL GA. |
| [`rfc/0003-phase2-context-recipe-foundation.md`](rfc/0003-phase2-context-recipe-foundation.md) | Historical reference | Current Recipe compatibility layer and HITL beta foundation. |
| [`rfc/0002-phase1.5-web-ui-transition.md`](rfc/0002-phase1.5-web-ui-transition.md) | Archive reference | Web UI transition and old TUI removal rationale. |
| [`rfc/0001-phase1-proxy-monitor.md`](rfc/0001-phase1-proxy-monitor.md) | Archive reference | Original proxy monitor/TUI design. |

## Research

| Document | Purpose |
|---|---|
| [`research/virtual-context-comparison.md`](research/virtual-context-comparison.md) | Comparison with virtual-context and what ctxpress borrows or rejects. |
| [`research/client-integration.md`](research/client-integration.md) | Claude Code / OpenCode integration notes. |
| [`research/context-cache-logic.md`](research/context-cache-logic.md) | Context window, composition, and cache token logic notes. |

## Archive

Historical phase plans, release notes, old handover files, and superseded design
notes live under [`archive/`](archive/). They are useful for archaeology, but
they should not be part of default agent loading for architecture/TUI work.

| Folder | Contents |
|---|---|
| [`archive/agents/`](archive/agents/) | Old Phase 2/3 agent handover files and the retired Phase 3 `AGENTS` rulebook. |
| [`archive/design/`](archive/design/) | Superseded design notes such as the old context assembly vision and xAI-inspired visual guide. |
| [`archive/phases/`](archive/phases/) | Completed phase plans and one-off fix plans. |
| [`archive/releases/`](archive/releases/) | Historical release notes and release checklists. |
| [`archive/goals/`](archive/goals/) | Old goal-specific evidence files that should not remain in the active `.codex-goal/` ledger. |

## Suggested Reading Paths

For architecture work:

1. `../AGENTS.md`
2. `agents/architecture-agent.md`
3. `rfc/0005-contract-freeze-architecture-tui.md`
4. `context-observation-compression-assembly-design.md`
5. Relevant code and tests for the slice being changed

For the HITL Context IDE rewrite:

1. `../AGENTS.md`
2. `../AGENTS.override.md` when present
3. Create or switch to `codex/hitl-context-ide`
4. `agents/architecture-agent.md`
5. `agents/tui-agent.md`
6. `hitl-assembly-ux-plan.md`
7. `hitl-context-ide-implementation-guide.md`
8. `context-observation-compression-assembly-design.md`
9. `assembly-lego-editor-design.md`
10. `rfc/0005-contract-freeze-architecture-tui.md`
11. `rfc/0006-m6-semantic-feedback-staged-plans.md`
12. Current backend HITL routes, compiler/materializer, store, and TUI code

For legacy HITL Assembly Editor / "Lego" work:

1. `../AGENTS.md`
2. `agents/tui-agent.md`
3. `hitl-assembly-ux-plan.md`
4. `assembly-lego-editor-design.md`
5. `context-observation-compression-assembly-design.md`
6. `rfc/0005-contract-freeze-architecture-tui.md`
7. `rfc/0006-m6-semantic-feedback-staged-plans.md` when working on M6
8. Current TUI state/client/render code and HITL preview/release routes

For TUI work:

1. `../AGENTS.md`
2. `agents/tui-agent.md`
3. `rfc/0005-contract-freeze-architecture-tui.md`
4. `abtop-tui-style-guide.md`
5. `context-observation-compression-assembly-design.md`

For contract revisions:

1. `../AGENTS.md`
2. `agents/contract-first.md`
3. `rfc/0005-contract-freeze-architecture-tui.md`
4. `rfc/0006-m6-semantic-feedback-staged-plans.md` for M6 feedback/staging work
5. The affected architecture/TUI documents and current code contracts
