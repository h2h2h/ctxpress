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
  Copyable /goal prompt templates for common work streams.

templates/
  Reusable `.codex-goal/` ledger templates. Copy these into `.codex-goal/`
  when starting a new long-running goal.
```

Use one primary role per `/goal`. If a task crosses roles, prefer splitting it
into separate goals and coordinating through the contract docs/API schema.
