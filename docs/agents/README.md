# ctxpress Agent Profiles

This directory contains role profiles for Codex `/goal` sessions.

The root `AGENTS.md` is always shared. These files are loaded explicitly by the
goal prompt to define role-specific scope, ownership, and acceptance criteria.

Recommended profiles:

```text
contract-first.md
  Use before broad architecture/TUI work. Owns schema, API, terminology, and
  compatibility boundaries.

architecture-agent.md
  Owns Observation, Compression, Assembly, persistence, API, and proxy rewrite
  integration.

tui-agent.md
  Owns the abtop-inspired terminal UI, demo mode, layout, rendering primitives,
  and eventual API integration.

goal-prompts.md
  Copyable /goal prompt templates. The default implementation templates are
  full-goal prompts, not slice prompts.

templates/
  Reusable `.codex-goal/` ledger templates. Copy these into `.codex-goal/`
  when starting a new long-running goal.
```

Use one primary role per `/goal`. If a task crosses roles, prefer splitting it
into separate goals and coordinating through the contract docs/API schema.

Recommended implementation order:

```text
1. Architecture Full Goal
   Use architecture-agent.md and finish the full RFC0005 backend/DTO contract.

2. TUI Full Goal
   Use tui-agent.md after architecture contracts are available and finish the
   complete Python + Rich terminal UI.
```

Do not treat internal migration steps, foundation screens, or demo mode as goal
completion unless the user explicitly narrows the objective.
