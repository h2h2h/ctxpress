---
rfc_id: RFC-0014
title: TUI Conversation Snapshot Performance
status: DRAFT
author: Codex, with user discussion
reviewers: []
created: 2026-05-25
last_updated: 2026-05-25
decision_date:
---

# RFC 0014: TUI Conversation Snapshot Performance

## 1. Overview

This RFC documents the current TUI latency issue and proposes changes to make
the TUI request snapshot scale with visible UI data instead of total historical
conversation data.

The observed symptom is terminal UI stutter that becomes more noticeable as the
number of conversations grows. Investigation indicates that the backend TUI
snapshot endpoint rebuilds all conversations on each refresh, repeatedly reads
and scrubs raw request payloads, and returns full turn trees for every
conversation before the final response is capped to 100 rows.

The recommended near-term fix is to introduce a lightweight conversation list
DTO, return detailed turns only for the selected conversation, and add
request-local and short TTL caching for conversation derivation.

## 2. Background And Context

The live TUI refresh loop is driven by:

```text
ctxpress tui
-> TuiState.refresh()
-> LiveDataSource.snapshot()
-> TuiClient.fetch_snapshot()
-> several HTTP GETs against the local ctxpress backend
```

Relevant code locations:

| Area | File |
| --- | --- |
| TUI runtime loop | `ctxpress/tui/app.py` |
| TUI HTTP client snapshot | `ctxpress/tui/client.py` |
| TUI state and selection | `ctxpress/tui/state.py` |
| TUI rendering | `ctxpress/tui/render.py` |
| TUI request route | `ctxpress/web/routes.py` |
| Conversation derivation | `ctxpress/web/routes.py::_derive_conversations` |
| Conversation turn rows | `ctxpress/web/routes.py::_tui_turn_rows_for_sessions` |
| Raw request lookup | `ctxpress/web/routes.py::_get_raw_request` |
| In-memory store | `ctxpress/store/memory.py` |
| SQLite-backed store facade | `ctxpress/store/sqlite.py` |

Current live TUI refresh defaults:

```text
interval_s = 1.0
ui_fps = 8.0
```

`TuiClient.fetch_snapshot()` currently fetches:

```text
/_api/health
/_api/tui/overview
/_api/tui/context-cache
/_api/hitl/hold-next
/_api/tui/requests
/_api/turns/{request_id}/inspector
/_api/turns/{request_id}/messages
/_api/tui/hitl-review/{request_id}
/_api/tui/hitl-context/{request_id}
...
```

The most expensive steady-state endpoint is `/_api/tui/requests`.

## 3. Problem Statement

The `/_api/tui/requests` route does more work than the UI needs on every
refresh:

```text
1. Iterate all sessions and turns to create flat request rows.
2. Build all derived conversations.
3. For each session in conversation derivation, inspect latest raw request.
4. For each turn in each session, read raw request again for lineage.
5. For each conversation, build full turn rows.
6. For each turn row, read raw request again for user-turn grouping.
7. Return conversation objects that include full turns and turn_tree.
8. Only then cap conversations/turns/turn_tree to 100 rows.
```

This means response construction is approximately proportional to total stored
TUI-visible sessions and turns, not proportional to the rows rendered on screen.

The route is an async FastAPI handler, but most of the work is synchronous
Python object traversal, JSON decoding, secret scrubbing, and DTO construction.
While it runs, other lightweight UI endpoints can also be delayed.

## 4. Evidence

The following data was collected from the local development run on 2026-05-25.

### 4.1 Local Store Size

Read-only SQLite counts:

| Metric | Value |
| --- | ---: |
| `sessions` | 74 |
| `events` | 489 |
| `canonical_turns` | 306 |
| `forwarded_payloads` | 226 |
| sum of `sessions.turn_count` | 239 |
| max `sessions.turn_count` | 19 |

Raw request payload size in `canonical_turns`:

| Metric | Value |
| --- | ---: |
| total `raw_request_json` chars | 17,570,061 |
| average `raw_request_json` chars | 70,280 |
| max `raw_request_json` chars | 345,552 |

### 4.2 Endpoint Latency

Observed local endpoint latency:

| Endpoint | Time | Response Size |
| --- | ---: | ---: |
| `/_api/tui/requests` | 1.86s to 1.97s | 694 KB |
| `/_api/health` | 0.56s to 0.94s in sampled runs | 226 to 228 B |

When the TUI requests endpoint was sampled concurrently with small endpoints,
the small endpoints were also delayed to approximately the same 1.9s range.
This suggests event-loop blocking or backend contention from synchronous route
work, not only terminal rendering overhead.

### 4.3 Response Payload Shape

For one captured `/_api/tui/requests` response:

| Field | Count |
| --- | ---: |
| `requests` | 100 |
| `conversations` | 37 |
| selected `turns` | 13 |
| selected `turn_tree` | 2 |

The response included full `turns` and `turn_tree` inside each conversation,
even though the TUI needs full turn detail only for the selected conversation.

Estimated response sizes from the captured JSON:

| Shape | Approx JSON Chars |
| --- | ---: |
| Current full response | 664,799 |
| Drop `turns`, `turn_tree`, `lineage_edges` from non-selected conversations | 190,132 |
| Drop `turns` and `turn_tree` from all conversation list rows | 133,469 |

The largest conversation object was approximately 185 KB and contained 59 turn
rows. Its largest repeated fields were `user_turn_summary`, `summary`, and
grouping IDs. This indicates that the conversation list DTO is carrying detail
well beyond what the conversation table needs.

## 5. Goals And Non-Goals

### Goals

1. Keep live TUI refresh responsive as conversation count grows.
2. Make `/_api/tui/requests` response construction scale with visible rows and
   the selected conversation, not all historical turns.
3. Avoid repeated raw request JSON decoding and secret scrubbing within one
   snapshot request.
4. Preserve current TUI behavior: conversation list, selected turn list,
   lineage grouping, and HITL integration.
5. Add performance guardrails in tests so future changes do not reintroduce
   full-payload conversation DTOs.

### Non-Goals

1. Redesign the Rich TUI layout.
2. Replace HTTP polling with WebSocket streaming.
3. Rebuild the session or conversation data model in SQLite.
4. Remove raw request inspection entirely, since lineage detection and user-turn
   grouping still depend on it.
5. Address memory build latency, LLM extraction latency, or auto-memory
   materialization failures. Those are related backend load sources but outside
   this RFC.

## 6. Evaluation Criteria

| Criterion | Target |
| --- | --- |
| Snapshot latency | `/_api/tui/requests` p50 below 200ms on the current local store; p95 below 500ms for 1,000 sessions with synthetic data |
| Response size | Default `/_api/tui/requests` response below 250 KB for current local store |
| UI behavior | Existing TUI selection and navigation behavior preserved |
| Work scaling | Conversation list path avoids per-turn raw payload reads for non-selected conversations |
| Implementation risk | Changes are incremental and covered by route/unit tests |
| Debuggability | DTO remains inspectable and exposes enough counts to explain collapsed rows |

## 7. Options Analysis

### Option 1: Keep Current Snapshot Shape And Lower Refresh Rate

**Description**: Leave backend DTOs unchanged and reduce TUI polling frequency,
for example from 1s to 3s or 5s.

**Advantages**:

- Low implementation effort.
- Reduces backend load per minute.
- No DTO compatibility risk.

**Disadvantages**:

- Does not fix the expensive endpoint.
- TUI still freezes during each refresh.
- Latency still grows with total conversation and raw payload size.
- User-visible freshness worsens.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Snapshot latency | Low | Per-request latency unchanged |
| Response size | Low | Response shape unchanged |
| UI behavior | Medium | Navigation preserved, freshness reduced |
| Work scaling | Low | Still total-session and total-turn dependent |
| Implementation risk | High score | Very small change |
| Debuggability | Medium | No new visibility |

**Effort Estimate**: XS.

**Risk Assessment**: Low code risk, but low probability of solving the reported
stutter when a refresh is in progress.

### Option 2: Lightweight Conversation List, Selected Conversation Details Only

**Description**: Change `/_api/tui/requests` so the top-level
`conversations` array contains list-row DTOs only. Detailed `turns` and
`turn_tree` are returned only in the existing top-level `turns` and `turn_tree`
fields for the selected conversation.

Conversation list rows would keep:

```text
conversation_id
primary_session_id
main_session_id
session_ids
state
request_kind
model
tokens
cache_read_ratio
total_turns
selected_turn_id
summary
started_at
last_seen
selected
lineage_edge_count or compact lineage summary
```

They would omit:

```text
turns
turn_tree
full lineage_edges for non-selected rows
long user_turn_summary payloads
```

**Advantages**:

- Directly reduces response size.
- Aligns backend work with what the TUI renders.
- Preserves current TUI mental model.
- Can be implemented without schema changes.

**Disadvantages**:

- Requires TUI state/render code to rely on top-level selected `turns` and
  `turn_tree` instead of per-conversation embedded details.
- Some callers may have implicitly relied on embedded conversation turn arrays.
- Does not fully eliminate conversation derivation cost unless paired with
  caching or derivation changes.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Snapshot latency | Medium | Less JSON construction and serialization; raw reads may remain |
| Response size | High | Captured response could drop from about 665 KB to about 190 KB or lower |
| UI behavior | High | Can preserve current screens |
| Work scaling | Medium | Selected-detail path scales better, but derivation still scans all sessions |
| Implementation risk | Medium | Requires DTO and state compatibility tests |
| Debuggability | High | Counts remain visible |

**Effort Estimate**: S to M.

**Risk Assessment**: Main risk is breaking TUI assumptions in
`TuiState.visible_turns()`. Mitigation is to support both old and new DTOs
during migration.

### Option 3: Request-Local Raw Cache And Short TTL Conversation Cache

**Description**: Keep the external DTO mostly stable, but cache expensive
intermediate work:

1. Add a request-local raw request cache for `_get_raw_request(turn_id)` during
   one `/_api/tui/requests` handler invocation.
2. Add a short TTL cache, for example 250ms to 1s, for `_derive_conversations`.
3. Invalidate or bypass the cache when session count, latest session `last_seen`,
   or pending HITL entries change.

**Advantages**:

- Reduces duplicate JSON decode and secret scrub work.
- Reduces repeated derivation when TUI fetches multiple endpoints close
  together, or when several clients poll.
- Can be combined with Option 2.

**Disadvantages**:

- Adds cache invalidation complexity.
- TTL caching can briefly show stale conversation grouping.
- If DTO still embeds full turns for every conversation, response size remains
  high.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Snapshot latency | Medium to High | Depends on hit rate and raw payload size |
| Response size | Low | Does not change payload by itself |
| UI behavior | High | External shape can remain compatible |
| Work scaling | Medium | Repeated work reduced, initial scan remains |
| Implementation risk | Medium | Cache key correctness matters |
| Debuggability | Medium | Cache metadata should be exposed in logs or trace |

**Effort Estimate**: S to M.

**Risk Assessment**: Main risk is stale grouping after a session completes.
Mitigation is to use a conservative cache key:

```text
(session_count, total_turns, max_last_seen, pending_request_ids_hash)
```

### Option 4: Persisted Conversation Index

**Description**: Introduce a stored conversation index table or in-memory index
maintained incrementally on request start/end. TUI reads precomputed
conversation rows instead of deriving them from all sessions and raw payloads.

**Advantages**:

- Best long-term scalability.
- Moves expensive lineage and grouping work out of the hot TUI polling path.
- Enables pagination, filtering, and conversation deletion by stable IDs.

**Disadvantages**:

- Highest implementation effort.
- Requires migration and backfill logic.
- Requires correctness rules for task lineage changes and reclassification.
- More state can become inconsistent if updates are missed.

**Evaluation Against Criteria**:

| Criterion | Rating | Notes |
| --- | --- | --- |
| Snapshot latency | High | Hot path can become indexed lookup |
| Response size | High | Can pair with lightweight DTO |
| UI behavior | High | Can preserve or improve behavior |
| Work scaling | High | Designed to scale with page size |
| Implementation risk | Low to Medium score | More moving pieces |
| Debuggability | Medium | Requires index inspection tools |

**Effort Estimate**: L.

**Risk Assessment**: Main risk is introducing a second source of truth. Mitigate
with rebuild tooling and consistency tests comparing derived and indexed output.

## 8. Recommendation

Adopt a phased implementation:

```text
Phase 1:
  Option 2 plus request-local raw cache from Option 3.

Phase 2:
  Add short TTL conversation derivation cache from Option 3.

Phase 3:
  Consider Option 4 only if Phase 1 and Phase 2 do not meet scaling targets.
```

This recommendation is based on the current evidence:

1. The captured response can be substantially reduced by not embedding full turn
   detail in every conversation row.
2. The current handler reads raw requests multiple times in a single refresh.
3. The local store is not large, but the endpoint is already around 2s, so the
   hot path needs structural reduction rather than only refresh throttling.

The accepted trade-off is that the API DTO becomes more explicitly split into
list data and selected detail data. The benefit is that the TUI refresh cost
tracks what is actually displayed.

## 9. Technical Design

### 9.1 New DTO Shape

`GET /_api/tui/requests` should return:

```json
{
  "requests": [],
  "conversations": [
    {
      "conversation_id": "conv:...",
      "primary_session_id": "sess:...",
      "main_session_id": "sess:...",
      "session_ids": ["sess:..."],
      "state": "completed",
      "request_kind": "main",
      "model": "mimo-v2.5-pro",
      "tokens": 12345,
      "cache_read_ratio": 0.42,
      "total_turns": 12,
      "summary": "short row summary",
      "started_at": 1779710000.0,
      "last_seen": 1779710100.0,
      "selected": true,
      "selected_turn_id": "req...",
      "lineage_edge_count": 3
    }
  ],
  "turns": [
    {
      "request_id": "req...",
      "session_id": "sess:...",
      "summary": "turn summary",
      "user_turn_summary": "only for selected conversation",
      "..."
    }
  ],
  "turn_tree": [],
  "selected_request_id": "req...",
  "selected_turn_id": "req...",
  "selected_conversation_id": "conv:..."
}
```

During migration, the TUI state layer should tolerate both:

```text
legacy:
  selected conversation contains embedded turns and turn_tree

new:
  top-level turns and turn_tree contain selected conversation details
```

### 9.2 Conversation Derivation Split

Separate conversation derivation into two stages:

```text
derive_conversation_index(store)
  -> conversation rows, session membership, lineage summary

build_selected_conversation_details(store, selected_conversation)
  -> turns, turn_tree, full selected lineage_edges
```

The list stage should avoid per-turn raw payload parsing except where needed to
classify session kind and lineage. If classification still needs raw payloads,
it should use a request-local raw cache.

### 9.3 Request-Local Raw Request Cache

Add a small helper object for the route:

```python
class TuiSnapshotBuildContext:
    def __init__(self, store):
        self.store = store
        self.raw_by_turn_id = {}

    def raw_request(self, turn_id: str) -> dict | None:
        if turn_id not in self.raw_by_turn_id:
            self.raw_by_turn_id[turn_id] = _get_raw_request(self.store, turn_id)
        return self.raw_by_turn_id[turn_id]
```

Route helpers should accept this context rather than calling `_get_raw_request`
directly.

### 9.4 Short TTL Conversation Cache

The cache should store the list-stage output, not selected details:

```text
cache key:
  session_count
  total_turns
  max_session_last_seen
  pending_request_ids_hash

cache value:
  lightweight conversation index rows
  session membership
  compact lineage summaries
  generated_at
```

The cache must not store selected `turns` or `turn_tree` because selection
changes frequently.

### 9.5 Pagination And Limits

The API should apply limits before expensive detail expansion:

```text
conversation_limit default: 100
turn_limit default: 100 for selected conversation
```

Future filters should also be applied before selected detail expansion where
possible.

### 9.6 Logging And Diagnostics

Add route-level timing metadata at debug or info level:

```text
tui_requests sessions=74 conversations=37
derive_ms=...
selected_detail_ms=...
raw_request_reads=...
raw_request_cache_hits=...
response_bytes=...
```

These values should make regressions visible without requiring profiling.

## 10. Implementation Plan

### Phase 1: Lightweight DTO And Request-Local Cache

1. Introduce a request-local build context for TUI snapshot helpers.
2. Update `_derive_conversations` and `_tui_turn_rows_for_sessions` to use the
   context for raw request access.
3. Split conversation list rows from selected conversation details.
4. Return full `turns` and `turn_tree` only at the top level.
5. Keep TUI state compatible with legacy embedded conversation details.
6. Add tests for:
   - non-selected conversation rows do not include `turns` or `turn_tree`
   - selected conversation still exposes turns
   - raw request lookup count does not exceed one per turn within a request
   - response shape remains consumable by `TuiState.visible_turns()`

### Phase 2: Short TTL Cache

1. Add a small cache object to app state.
2. Build cache key from session counters and pending request IDs.
3. Cache only lightweight conversation index output.
4. Add tests for cache invalidation on new completed turn and new pending HITL
   request.
5. Add timing logs for cache hit and miss paths.

### Phase 3: Indexed Conversation Model

1. Define a persisted or in-memory conversation index.
2. Add rebuild command or internal route for consistency checks.
3. Compare indexed output against derived output in tests.
4. Migrate TUI route to indexed lookup only after parity is proven.

## 11. Rollback Strategy

Phase 1 can be rolled back by:

1. Restoring legacy embedded conversation `turns` and `turn_tree`.
2. Leaving the request-local raw cache in place if it is isolated and covered by
   tests.

Phase 2 can be disabled with a config flag or by setting TTL to zero.

Phase 3 should be guarded behind a feature flag until the index has parity with
derived conversation output.

## 12. Test Plan

Add or update tests in `tests/test_tui.py`, `tests/test_web_routes.py`, or a
dedicated TUI route test module:

1. Snapshot shape test:
   - multiple conversations exist
   - non-selected rows are lightweight
   - selected top-level turns are present

2. Selection compatibility test:
   - selected conversation and selected turn remain stable across refreshes
   - keyboard navigation still maps to correct top-level turns

3. Raw lookup cache test:
   - a fake store counts `get_raw_request` calls
   - one route invocation does not call it more than once per turn

4. Synthetic scale test:
   - create 1,000 sessions with several turns each
   - assert bounded response shape
   - assert route completes below an agreed local threshold, or at minimum
     assert operation count is bounded by requested page size for selected
     details

5. Legacy DTO compatibility test:
   - `TuiState.visible_turns()` works with legacy embedded turns and new
     top-level selected turns.

## 13. Open Questions

1. Should `/_api/tui/requests` expose a `detail=selected|all|none` parameter for
   debugging and backward compatibility?
2. Should conversation list rows include compact lineage summaries or only
   counts until a conversation is selected?
3. What is the acceptable default freshness delay for a TTL cache: 250ms, 500ms,
   or 1s?
4. Should TUI route helpers use `asyncio.to_thread` for heavy synchronous work,
   or should the work be reduced enough that the route remains synchronous?
5. Should large `user_turn_summary` values be clipped in DTOs, with full text
   fetched from an inspector/detail endpoint?

## 14. Decision Record

No final decision has been made.

Current recommendation for review:

```text
Implement Phase 1 first:
  lightweight conversation list DTO
  selected conversation details only
  request-local raw request cache
```

Phase 2 TTL caching should follow if Phase 1 does not meet the latency target
or if multiple TUI clients are expected.
