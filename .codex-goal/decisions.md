# Goal Decisions

Record design/product/implementation decisions that future turns must preserve.

## 2026-05-18 - Dedicated HITL Context IDE Branch

- Decision: Create and work on `codex/hitl-context-ide` for this goal.
- Source: `AGENTS.override.md` and user objective.
- Reason: The Context IDE rewrite must not be implemented directly on
  `codex/tui-full`, `main`, or an unrelated branch.
- Impact: Future edits for this goal should stay on this branch unless the user
  explicitly approves a different branch.

## 2026-05-18 - Reset Ledger To Current Goal

- Decision: Replace the prior TUI/M5/M6 `.codex-goal/` ledger with a HITL
  Context IDE ledger.
- Source: `AGENTS.md` ledger rules and `AGENTS.override.md` goal ledger rules.
- Reason: The prior ledger marked a different objective complete; using it for
  this goal would create false completion evidence.
- Impact: The new checklist is the completion contract for this branch.

## Accepted Product Decisions From Goal Overlay

- Users operate on concrete cards inside collections, not collections
  themselves.
- Facts are hard includes.
- Semantic Segment V1 supports only `summary`, `full`, or remove.
- Tool Card unit is `ToolCluster`; no tool summary mode in V1.
- Source Card unit is source span or file-path span group, not whole file.
- Compiler detects conflicts and returns hints; UI does not pre-block every
  case.
- Compile modes are `cache_safe`, `balanced`, and `freeform`; `cache_safe` is
  default.
- Context Manifest is the V1 synthetic context carrier.
- Manifest is inserted after cache frontier and before current user when safe;
  if no safe slot exists, V1 may prepend it to current user content.
- Compiler never silently drops selected cards or switches modes.
- Overflow returns `context_window_exceeded` plus suggested user choices.
- LLM enrichment is async/on-demand and never part of compiler/materializer.

## 2026-05-18 - Provider-Safe Current User Slot

- Decision: An Anthropic `user` message that contains only `tool_result` blocks
  is not treated as the current user request for Context Manifest insertion.
- Source: ToolCluster safety rule: never insert manifest between `tool_use` and
  `tool_result`.
- Reason: Inserting or prepending synthetic context into a tool-result message
  can break provider tool-chain semantics.
- Impact: `cache_safe` compile returns `no_safe_manifest_slot` when no natural
  final user request is available.

## 2026-05-18 - Compiled Logical Draft Release Carrier

- Decision: Context IDE release stores the compiler preview payload on
  `Recipe.materialized_payload`, and the proxy applies that payload directly
  when present.
- Source: Completion requirement that release forwards the compiled logical
  draft payload.
- Reason: This preserves legacy `Recipe` compatibility while avoiding a second,
  divergent materialization step on the hot path.
- Impact: SQLite recipe round-trip now preserves `materialized_payload`; legacy
  recipes without it still use existing recipe/materializer code.

## 2026-05-19 - Fact Cards Require LLM/Human Structured Facts

- Decision: Fact Cards must come from structured LLM extraction or
  human-confirmed artifacts. Rule, regex, TF-IDF, BM25, or extractive fallback
  output may support search and summaries, but must not surface as user-addable
  facts.
- Source: user discussion on Fact semantics and virtual-context comparison.
- Reason: A Fact represents durable, condensed, high-value conversation
  knowledge. Rule extraction creates noisy statements and cannot support
  reliable update/supersession semantics.
- Impact: Fact enrichment needs a structured lifecycle: candidate, active,
  superseded, conflict, rejected. New facts should be checked against related
  old facts for same_as, supersedes, contradicts, or related_to, while preserving
  provenance.
