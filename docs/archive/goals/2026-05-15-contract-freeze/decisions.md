# Goal Decisions

Record design/product/implementation decisions that future turns must preserve.

## 2026-05-15 - Add A New Contract RFC

- Decision: create `docs/rfc/0005-contract-freeze-architecture-tui.md` instead
  of editing older Phase 2/3 RFCs in place.
- Source: user asked for an implementation RFC and a minimum contract freeze.
- Reason: architecture and TUI agents need a concise shared contract artifact;
  existing docs contain the broader design but not a single frozen boundary
  document with JSON examples.
- Impact: later implementation work should cite RFC 0005 for field names,
  ownership, and compatibility notes.

## 2026-05-15 - Keep Runtime Code Untouched

- Decision: make this goal documentation- and ledger-only.
- Source: user explicitly required no large-scale implementation.
- Reason: contract-first work should unblock parallel implementation without
  changing runtime behavior.
- Impact: validation focuses on document completeness, diff scope, and
  whitespace checks rather than full runtime regression.

## 2026-05-15 - Keep Recipe As Compatibility Layer

- Decision: `AssemblyPlan` v1 must include `recipe_compat.block_levels` keyed by
  `atom_id` and `AssemblyItem.resolved_atom_ids`.
- Source: AGENTS.md invariant and current architecture docs.
- Reason: this lets architecture work introduce a logical IR without silently
  invalidating saved recipes or current HITL paths.
- Impact: implementation agents can build `AssemblyPlan` above `Recipe` in an
  additive way.
