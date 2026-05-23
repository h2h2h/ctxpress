# Memory Context Phase 0-10 Implementation Review

Date: 2026-05-23

Branch: `codex/memory-context-rfc-implementation`

Status: implementation review complete for phases 0-10. Phase 10 changes are
currently uncommitted at the time this document was written. Existing Web UI
changes under `frontend/` were intentionally left out of this review summary
except where they intersect with phase 9 visibility requirements.

## 1. Executive Summary

Phases 0-10 moved ctxpress memory from an augmentation-style path toward the
RFC-0007/0008/0009 design:

- Auto mode now has a two-state gate: `transport` or `context_assembly`.
- Retrieval is hierarchical: MemoryEvent recall remains the coarse layer, and
  CanonicalTurn reranking is available as the fine layer.
- Candidate assembly now works over projected cards rather than only
  MemoryEvent-level units.
- Replacement materialization is implemented and is now the default Phase 10
  auto materialization strategy.
- Manual HITL memory selection now uses a MemoryEvent browser and lazy event
  card loading rather than query-time retrieval.
- Internal detail tools provide progressive turn/event/full-text lookup for
  non-streaming auto context assembly.
- TUI and Inspector expose enough trace data to explain recall, reranking,
  projection, greedy decisions, replacement materialization, detail tool scope,
  and HITL lineage.

The implementation is cohesive and mostly follows the RFC direction. The most
important remaining cleanup is not correctness-critical: some compatibility
paths remain in place intentionally, and several interfaces still live in
route/server modules rather than dedicated services. This is acceptable for the
current phase but should be a future maintainability target.

## 2. Phase Commit Map

| Phase | Commit | Summary |
| --- | --- | --- |
| 0 | `6f739d6` | Contract and feature flag baseline for card kinds, config, DTOs, and compile overflow behavior. |
| 1 | `2f31cc9` | Full assistant response persistence and SSE text capture improvements. |
| 2 | `8f3d8f5` | Visible payload history sync and memory index readiness checks. |
| 3 | `afd6ec7` | Turn-level reranking with semantic, lexical, and typed-evidence signals. |
| 4 | `a8253da` | Turn-scoped card projection and greedy assembly behavior. |
| 5 | `fc79362` | Replacement materializer and provider-format support hooks. |
| 6 | `36e8347` | Auto transport/context_assembly gate and trace integration. |
| 7 | `410d6a5` | Internal memory detail tools and non-streaming tool loop. |
| 8 | `b7a9e33` | Manual HITL memory builder backend with event browse and lazy cards. |
| 9 | `38ec2a1` | TUI/Inspector trace visibility for phase 6-8 behavior. |
| 10 | uncommitted | Defaults migration: replacement assembly and manual HITL memory builder enabled by default; legacy manifest explicitly marked. |

## 3. Architecture As Implemented

The current request path is:

1. Proxy receives provider payload and persists raw/forwarded payload metadata.
2. Visible history sync derives CanonicalTurns for the payload-visible history.
3. Auto policy decides `transport` or `context_assembly` from token pressure
   and memory index readiness.
4. Retrieval recalls MemoryEvents, optionally reranks CanonicalTurns, and
   projects results into cards.
5. Greedy assembly selects depth per card under budget.
6. Replacement materialization builds a provider-safe payload containing
   mandatory content, current user message, open tool chains, and memory
   context.
7. Optional internal detail tools allow the upstream model to request event,
   turn, or full-text details within the selected scope.
8. Inspector/TUI read materialized metadata and store state to explain the
   decisions.

Manual HITL follows a related but human-selected path:

1. HITL opens a memory browser context when `hitl.memory_builder_enabled` is on.
2. The UI lists MemoryEvents first.
3. Event cards are loaded lazily for a selected MemoryEvent.
4. The user selects cards into a logical draft.
5. Compile maps logical selections back into an AssemblyPlan and materializes
   with replacement semantics for memory-browse contexts.
6. Release forwards the compiled provider payload.

## 4. Phase-By-Phase Review

### Phase 0: Contracts And Flags

Files reviewed:

- `ctxpress/config.py`
- `ctxpress/assembly/models.py`
- `ctxpress/retrieval/models.py`
- `ctxpress/hitl/model.py`
- `ctxpress/hitl/compiler.py`

Outcome:

- The ProjectedCard model covers event, turn, fact, tool evidence, source span,
  and legacy block-like cards.
- Config has independent gates for retrieval, replacement, legacy manifest,
  internal tools, and HITL memory builder.
- HITL compile now reports selected-card overflow rather than silently dropping
  user-selected cards.

Review notes:

- Phase 10 intentionally changed defaults for `replacement_assembly_enabled`
  and `hitl.memory_builder_enabled` to true. The flags still exist for rollback.

### Phase 1: Full Response Persistence

Files reviewed:

- `ctxpress/proxy/sse.py`
- `ctxpress/proxy/server.py`
- `ctxpress/memory/canonical_turns.py`
- `ctxpress/store/sqlite.py`

Outcome:

- Assistant text persistence no longer depends only on short previews.
- Streaming parser captures assistant text deltas for later CanonicalTurn
  updates.
- Store schema remains backward-compatible with preview-only rows.

Review notes:

- Full text availability is a prerequisite for `ctxpress_full_text_retrieval`.
  The code preserves truncation metadata so detail tools can honestly report
  truncated results.

### Phase 2: Payload History Sync And Index Readiness

Files reviewed:

- `ctxpress/memory/history.py`
- `ctxpress/memory/canonical_turns.py`
- `ctxpress/proxy/server.py`
- `ctxpress/web/routes.py`

Outcome:

- Visible payload history is converted into stable CanonicalTurns before
  retrieval decisions.
- `memory_index_status` distinguishes unavailable, indexing, caught_up, and
  failed-like conditions through structured reasons.
- Auto and HITL paths both use visible-turn readiness checks.

Review notes:

- This phase closes the late-attach gap: when a client connects after many
  turns, ctxpress can detect missing canonical/event coverage and transport
  while indexing catches up.

### Phase 3: Turn-Level Reranking

Files reviewed:

- `ctxpress/retrieval/models.py`
- `ctxpress/retrieval/service.py`
- `ctxpress/retrieval/turn_rerank.py`

Outcome:

- RetrievalTrace records event scores and turn scores.
- CandidateSet now carries `retrieved_turns`.
- Turn rerank uses three signals:
  - semantic embedding similarity;
  - lexical overlap with path/tool-noise filtering;
  - typed evidence from tools/files/source-like terms.
- Scores are fused with weighted RRF and parent event score.

Review notes:

- The implementation matches the prior discussion: tool/path tokens can help
  when they are typed evidence, while generic tool names and generic directories
  are filtered to reduce noise.

### Phase 4: Turn-Scoped Cards And Greedy Assembly

Files reviewed:

- `ctxpress/assembly/projection.py`
- `ctxpress/assembly/greedy.py`
- `ctxpress/assembly/materializer.py`
- `ctxpress/assembly/hitl_adapter.py`

Outcome:

- Projection switches to `memory_turn_assets_v1` when retrieved turns are
  present.
- Turn cards, turn facts, tool evidence cards, and turn source span cards are
  projected from reranked CanonicalTurns.
- Greedy assembly ranks cards by retrieval score, retrieval rank, kind, and id,
  then chooses the highest available depth under remaining budget.

Review notes:

- Event cards are still included in turn-scoped projection as coarse context,
  while concrete turn/fact/tool/source cards carry the finer granularity.
- This design preserves a compatibility path for event-only retrieval.

### Phase 5: Replacement Materializer

Files reviewed:

- `ctxpress/assembly/replacement.py`
- `ctxpress/proxy/formats/base.py`
- `ctxpress/proxy/formats/anthropic.py`
- `ctxpress/proxy/formats/openai_chat.py`
- `ctxpress/proxy/server.py`

Outcome:

- Replacement materialization builds a compact provider payload rather than
  appending context to the original payload.
- Mandatory content is preserved:
  - provider prompt/system/developer material where relevant;
  - current user message;
  - open tool chains;
  - optionally recent complete turns.
- It fails closed if mandatory content exceeds target, replacement exceeds
  target, or replacement does not save tokens.

Review notes:

- The materializer writes `omitted_refs`, message indices, diff summaries, and
  card lineage, which makes the Inspector trace explainable.

### Phase 6: Auto Two-State Trigger

Files reviewed:

- `ctxpress/proxy/auto_policy.py`
- `ctxpress/proxy/server.py`
- `ctxpress/inspector/pipeline.py`

Outcome:

- Auto mode now chooses between only `transport` and `context_assembly`.
- The primary gate is token pressure:
  `raw_payload_tokens >= context_window * assembly_threshold`.
- Index state must be `caught_up`; otherwise the request transports with a
  trace reason.
- `memory.run_after_turns` is retained as compatibility metadata, not as the
  primary auto decision.

Review notes:

- Phase 10 changed default materialization to replacement. If replacement is
  disabled and legacy manifest is not enabled, context_assembly records a
  materializer-disabled fallback and transports.

### Phase 7: Internal Detail Tools

Files reviewed:

- `ctxpress/tools/memory_detail.py`
- `ctxpress/proxy/formats/base.py`
- `ctxpress/proxy/formats/anthropic.py`
- `ctxpress/proxy/formats/openai_chat.py`
- `ctxpress/proxy/server.py`

Outcome:

- Internal tool definitions support progressive detail retrieval:
  - `ctxpress_list_events`;
  - `ctxpress_list_turns`;
  - `ctxpress_full_text_retrieval`.
- Tool scope is derived from selected cards and backing turns.
- Large histories require event-first drilldown.
- Tools are only available in the internal non-streaming loop.

Review notes:

- The tool loop is intentionally off by default via
  `auto.internal_detail_tools_enabled=false`, which is prudent until more live
  model behavior has been observed.

### Phase 8: Manual HITL Memory Builder Backend

Files reviewed:

- `ctxpress/web/routes.py`
- `ctxpress/assembly/hitl_adapter.py`
- `tests/test_hitl_context_ide_routes.py`

Outcome:

- HITL memory builder no longer requires query-time retrieval when
  `hitl.memory_builder_enabled` is enabled.
- `GET /_api/tui/hitl-context/{request_id}/events` lists MemoryEvents.
- `GET /_api/tui/hitl-context/{request_id}/events/{event_id}/cards` lazily
  projects cards for the selected MemoryEvent.
- Loaded event cards are merged into a HITL AssemblyContext.
- Memory-browse contexts compile and release through replacement
  materialization.

Review notes:

- The old query-time HITL retrieval path remains behind
  `hitl.memory_builder_enabled=false`, which is useful for rollback but should
  not be the default operating mode after Phase 10.

### Phase 9: TUI And Inspector Integration

Files reviewed:

- `ctxpress/tui/client.py`
- `ctxpress/tui/state.py`
- `ctxpress/tui/render.py`
- `ctxpress/tui/fixtures.py`
- `ctxpress/inspector/pipeline.py`

Outcome:

- TUI fetches MemoryEvents with HITL context and lazy-loads event cards.
- TUI renders a compact MemoryEvent browser before Available Context cards.
- Pipeline view renders event recall, turn rerank, card projection, assembly
  decisions, and materialization strategy.
- Inspector trace now exposes:
  - event recall;
  - turn rerank;
  - card projection;
  - replacement materialization details;
  - internal detail tool scope;
  - HITL draft/release lineage.

Review notes:

- Web UI type/render changes exist in the working tree but were intentionally
  not committed in the phase 9 commit and are not part of this summary's final
  code status.

### Phase 10: Legacy Cleanup And Defaults Migration

Files reviewed:

- `ctxpress/config.py`
- `ctxpress/proxy/server.py`
- `tests/test_config.py`
- `tests/test_proxy_integration.py`
- `docs/memory-context-rfc-0007-0009-implementation-guide.md`

Outcome:

- `auto.replacement_assembly_enabled` now defaults to true.
- `hitl.memory_builder_enabled` now defaults to true.
- `auto.legacy_manifest_assembly_enabled` remains false and is now reported in
  trace as `legacy_manifest` when explicitly enabled.
- Legacy manifest takes precedence over replacement only when explicitly set,
  making old behavior opt-in and visibly marked.

Review notes:

- This is a default migration rather than deletion of old code. That matches the
  implementation guide constraint: compatibility paths should remain until the
  new path has soaked.

## 5. Current Behavior Matrix

| Scenario | Current Behavior |
| --- | --- |
| Auto below token threshold | Transport; records transparent/forwarded payload. |
| Auto above threshold, index not caught up | Transport/fallback with structured reason such as `index_indexing`. |
| Auto above threshold, index caught up, replacement enabled | Retrieval, greedy assembly, replacement payload forwarding. |
| Auto above threshold, replacement disabled, legacy manifest disabled | Transport/fallback with `context_assembly_materializer_disabled`. |
| Auto above threshold, legacy manifest enabled | Old manifest insertion path runs and is trace-marked `legacy_manifest`. |
| Non-streaming auto with detail tools enabled | Adds internal tools and intercepts scoped tool calls. |
| Streaming auto with detail tools enabled | Detail tools are bypassed and trace records `streaming_bypass`. |
| HITL memory builder enabled | Manual MemoryEvent browser and lazy card loading. |
| HITL memory builder disabled | Compatibility query-time HITL retrieval path. |

## 6. Test Coverage Reviewed

Relevant test files added or expanded across the phases:

- `tests/test_config.py`
- `tests/test_canonical_turns.py`
- `tests/test_sqlite_store.py`
- `tests/test_sse_parser.py`
- `tests/test_memory_history_sync.py`
- `tests/test_memory_retrieval_assembly_models.py`
- `tests/test_retrieval_service.py`
- `tests/test_card_projection.py`
- `tests/test_greedy_assembly.py`
- `tests/test_hitl_assembly_adapter.py`
- `tests/test_replacement_materializer.py`
- `tests/test_auto_context_policy.py`
- `tests/test_proxy_integration.py`
- `tests/test_hitl_context_ide.py`
- `tests/test_hitl_context_ide_routes.py`
- `tests/test_tui.py`
- `tests/test_web_routes.py`

Most recently run verification:

```text
.venv/bin/ruff check ctxpress/config.py ctxpress/proxy/server.py tests/test_config.py tests/test_proxy_integration.py
.venv/bin/pytest tests/test_config.py tests/test_auto_context_policy.py tests/test_proxy_integration.py -k "auto_memory"
.venv/bin/pytest tests/test_config.py tests/test_hitl_context_ide_routes.py tests/test_web_routes.py -k "hitl_context or memory_browser or config"
.venv/bin/pytest tests/test_web_routes.py tests/test_proxy_integration.py
.venv/bin/pytest tests/test_config.py tests/test_canonical_turns.py tests/test_sqlite_store.py tests/test_sse_parser.py tests/test_memory_history_sync.py tests/test_memory_retrieval_assembly_models.py tests/test_retrieval_service.py tests/test_card_projection.py tests/test_greedy_assembly.py tests/test_hitl_assembly_adapter.py tests/test_replacement_materializer.py tests/test_auto_context_policy.py tests/test_hitl_context_ide.py tests/test_hitl_context_ide_routes.py tests/test_tui.py tests/test_web_routes.py tests/test_proxy_integration.py
```

The broadest recent run completed with:

```text
380 passed, 2 warnings
```

The warnings are from the `websockets` dependency deprecation path, not from the
memory implementation.

## 7. Review Findings

### Finding 1: Service Boundary Debt In Web Routes

Severity: maintainability, not immediate correctness.

`ctxpress/web/routes.py` now owns a significant amount of HITL memory browse
logic: event listing, card projection, card caching, draft loading, and compile
selection. The code is covered by tests, but it is dense for a route module.

Suggested follow-up:

- Extract a small `HitlMemoryBrowseService` or repository helper after the
  Phase 10 defaults settle.
- Keep route handlers as DTO and HTTP boundary code.

### Finding 2: Legacy Paths Are Still Present By Design

Severity: product semantics / future cleanup.

The old auto manifest insertion and HITL query-time retrieval paths remain
available behind explicit flags. This is intentional and useful for rollback.
The risk is conceptual confusion if future code treats those paths as peers to
the default replacement/manual-browser flow.

Mitigation already implemented:

- Phase 10 marks legacy auto materialization as `legacy_manifest` in trace.
- Defaults now favor replacement assembly and manual HITL memory browsing.

Suggested follow-up:

- Add a short user-facing config migration note once Web UI cleanup lands.
- Consider logging a one-line warning when `legacy_manifest_assembly_enabled`
  is enabled.

### Finding 3: Internal Detail Tool Loop Needs Live Soak

Severity: behavior risk with real upstream models.

The tool loop is bounded and tested with mocked upstreams, but model behavior
around tool-call retries and partial failures can vary by provider.

Mitigation already implemented:

- Internal detail tools remain disabled by default.
- Streaming requests bypass internal tools.
- Tool scope is restricted to selected cards and backing turns.

Suggested follow-up:

- Add live-session smoke tests before enabling internal tools by default.
- Track tool-call counts and loop exit reasons in operational logs.

### Finding 4: Token Estimation Is Still Estimate-Based In Several Paths

Severity: expected accuracy limitation.

Greedy assembly and replacement checks use the configured token counter. In
estimate mode, some card selection and replacement savings decisions can differ
from provider-native tokenization.

Mitigation already implemented:

- Replacement materializer fails closed when the materialized payload does not
  save estimated tokens or exceeds target.

Suggested follow-up:

- Add provider-token-counter integration before treating exact savings metrics
  as billing-grade.

## 8. Acceptance Criteria Status

| Area | Status | Evidence |
| --- | --- | --- |
| Replacement assembly passes integration tests | Met | `tests/test_replacement_materializer.py`, `tests/test_proxy_integration.py` |
| Manual HITL memory builder can release payloads | Met | `tests/test_hitl_context_ide_routes.py` |
| Auto transport/context_assembly traces are stable | Met for tested cases | `tests/test_auto_context_policy.py`, `tests/test_proxy_integration.py`, `tests/test_web_routes.py` |
| HITL selected cards are not silently dropped | Met | `tests/test_hitl_context_ide.py`, `ctxpress/assembly/hitl_adapter.py` overflow handling |
| Query-time HITL retrieval avoided in manual browser mode | Met | `_FailingRetrieval` guard in `tests/test_hitl_context_ide_routes.py` |
| Legacy manifest no longer default | Met | Phase 10 config default and proxy strategy test update |

## 9. Recommended Next Steps

1. Commit Phase 10 backend/docs/test changes separately from Web UI changes.
2. Decide whether to keep or discard the uncommitted Web UI phase 9 changes.
3. Run an end-to-end local session with:
   - small payload below threshold;
   - large payload with caught-up memory index;
   - HITL manual MemoryEvent selection and release.
4. After live soak, extract route-level HITL memory browse logic into a service.
5. Consider adding a config migration note documenting new defaults:
   `replacement_assembly_enabled=true` and `hitl.memory_builder_enabled=true`.

## 10. Final Assessment

The phase 0-10 construction has reached the intended architectural turn:
ctxpress is no longer centered on augmentation-only memory injection. Auto mode
now has a cost-control gate and replacement semantics; manual HITL now presents
memory as selectable building blocks over MemoryEvents and their cards.

The implementation is test-backed and traceable. Remaining concerns are mostly
operational and maintainability-oriented rather than fundamental design
blockers.
