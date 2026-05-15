# `/goal` Prompt Templates

Copy these templates when starting new Codex `/goal` sessions.

## Contract Goal

```text
/goal
You are the contract-first agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/contract-first.md
3. docs/rfc/0005-contract-freeze-architecture-tui.md
4. docs/context-observation-compression-assembly-design.md
5. docs/abtop-tui-style-guide.md

Objective:
Revise or extend the minimal contracts needed for parallel architecture and TUI work:
TurnContextInspector, SourceRef, ContextBlock/BlockDescriptor, AssemblyPlan,
MaterializedPayload, and TUI DTOs.

Constraints:
- Do not implement broad backend or TUI features.
- Prefer docs and small schema/model stubs only when necessary.
- Preserve current Recipe compatibility.
- Represent raw_request_unavailable, summary_missing, rewrite_unavailable,
  fallback_transparent, and cache_risk_unknown explicitly.
- Initialize or update `.codex-goal/` from `docs/agents/templates/`, especially
  the checklist table mapping each requirement to artifact and verification.

Deliverables:
- A concise implementation RFC under docs/.
- JSON examples for the key API responses.
- Ownership notes for architecture vs TUI agents.
- Acceptance tests each implementation agent should add.
```

## Architecture Goal

```text
/goal
You are the architecture agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/architecture-agent.md
3. docs/agents/contract-first.md
4. docs/rfc/0005-contract-freeze-architecture-tui.md
5. docs/context-observation-compression-assembly-design.md
6. docs/01-architecture.md

Objective:
Implement the next slice of the Observation/Compression/Assembly architecture:
<replace with exact slice>.

Scope:
- Own backend architecture, persistence, APIs, tests.
- Do not implement the abtop-style TUI.
- If TUI needs a new field, expose a stable DTO and document it.

Hard constraints:
- Transparent mode remains byte-identical.
- Layer 0 raw request is never overwritten.
- Materializer/compiler does not call LLM.
- Request hot path defaults to 0 extra LLM calls.
- Missing raw/summary/rewrite states are explicit.
- Maintain `.codex-goal/checklist.md` using the template contract:
  requirement -> artifact -> verification -> status.

Validation:
- Run targeted tests for the slice.
- Before goal completion, run relevant ruff/pytest checks.
- Update .codex-goal evidence/progress/checklist if present.
```

## TUI Foundation Goal

```text
/goal
You are the TUI agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/tui-agent.md
3. docs/rfc/0005-contract-freeze-architecture-tui.md
4. docs/abtop-tui-style-guide.md
5. docs/context-observation-compression-assembly-design.md

Objective:
Build the first abtop-inspired ctxpress TUI foundation using demo/mock data:
theme, panel block, header/footer, context/cache panel, requests panel,
desktop layout, narrow layout, help/view overlays.

Scope:
- Prefer ctxpress/tui/* and minimal cli wiring.
- Do not change backend API schemas.
- Demo mode must work without a running proxy.

Hard constraints:
- draw/render functions do no I/O.
- TUI is dense, keyboard-first, and responsive.
- Overview is a dashboard, not a documentation page.
- Dangerous actions can be mocked but must use confirmation flow.
- Maintain `.codex-goal/checklist.md` using the template contract:
  requirement -> artifact -> verification -> status.

Validation:
- Add tests for pure formatting/layout helpers where practical.
- Run the TUI demo smoke command.
- Update .codex-goal evidence/progress/checklist if present.
```

## TUI Integration Goal

```text
/goal
You are the TUI integration agent for ctxpress.

Read, in order:
1. AGENTS.md
2. docs/agents/tui-agent.md
3. docs/agents/contract-first.md
4. docs/rfc/0005-contract-freeze-architecture-tui.md
5. docs/abtop-tui-style-guide.md
6. docs/context-observation-compression-assembly-design.md

Objective:
Connect the TUI to real ctxpress read-only APIs for overview, request list,
context/cache, Turn Context Inspector, and block overlay.

Scope:
- Start read-only.
- Do not add HITL release/apply actions until read-only states are stable.
- If an API field is missing, document it first; add minimal backend support only
  when the contract is clear.

Required states:
- raw_request_unavailable
- summary_missing / summary_queued / summary_stale
- rewrite_unavailable
- fallback_transparent
- cache_risk_unknown
- store/upstream unavailable
- Maintain `.codex-goal/checklist.md` using the template contract:
  requirement -> artifact -> verification -> status.

Validation:
- Demo mode still works.
- Real API mode handles empty store, raw unavailable, and at least one normal
  captured request.
- Update .codex-goal evidence/progress/checklist if present.
```

## Assembly Goal

```text
/goal
You are the architecture agent for ctxpress, focused on Assembly.

Read:
1. AGENTS.md
2. docs/agents/architecture-agent.md
3. docs/agents/contract-first.md
4. docs/rfc/0005-contract-freeze-architecture-tui.md
5. docs/context-observation-compression-assembly-design.md

Objective:
Introduce or extend AssemblyPlan above the current Recipe compatibility layer,
including cache-safe/balanced/freeform policy, depth resolution, preview/apply
trace, and deterministic materialization.

Hard constraints:
- Current Recipe-based flows continue to work.
- Materializer does not call LLM.
- Layer 0 raw payload remains untouched.
- Fallback transparent is explicit and test-covered.
- TUI-facing DTO impact is documented.

Validation:
- Add tests for AssemblyPlan -> Recipe/materializer compatibility.
- Add tests for cache policy and fallback behavior.
```
