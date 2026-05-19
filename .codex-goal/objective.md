# Goal Objective

## Original Goal

Implement HITL as a Context IDE for ctxpress on branch
`codex/hitl-context-ide`.

Users operate on concrete logical cards:

- Fact item
- Semantic Segment item: `summary` or `full`
- Tool Cluster item
- Source Span item

ctxpress compiles a `LogicalContextDraft` into a provider-valid physical payload
using `cache_safe` mode by default.

## Deliverables

- Backend Context IDE DTOs and endpoints:
  `GET/POST /_api/tui/hitl-context/{request_id}` plus `draft`, `compile`, and
  `release` actions.
- `LogicalContextDraft`, `DraftSelection`, budget, compile result, manifest,
  provider graph, and tool-cluster domain models.
- Context card collections for Facts, Summaries, Tools, and Sources.
- Fact Cards backed only by structured LLM extraction or human-confirmed
  artifacts, with provenance-preserving lifecycle updates.
- Deterministic compiler/materializer path that emits a Context Manifest or
  structured compiler errors with hints.
- Extractive segment fallback when LLM summaries are unavailable.
- TUI Context IDE panels/actions for Available Context, Context Draft, and
  Compile Preview.
- Release path that forwards the compiled logical draft payload.
- Compatibility with existing transparent proxy behavior and legacy HITL routes.
- Updated docs/user guide and smoke/test evidence.

## Acceptance Criteria

- Every requirement in `checklist.md` is complete or explicitly accepted by the
  user as deferred.
- Required validation has been run or explicitly explained.
- `progress.md`, `decisions.md`, and `evidence.md` are current.
- `update_goal(status="complete")` is called only after a real completion audit
  confirms no required work remains.
