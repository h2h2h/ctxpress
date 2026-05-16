# RFC 0006: M6 Semantic Feedback And Staged Plans

> Status: proposed contract, 2026-05-16.
>
> Related:
> [`0005-contract-freeze-architecture-tui.md`](0005-contract-freeze-architecture-tui.md),
> [`../context-observation-compression-assembly-design.md`](../context-observation-compression-assembly-design.md),
> [`../assembly-lego-editor-design.md`](../assembly-lego-editor-design.md),
> [`../tui-user-guide.md`](../tui-user-guide.md)
>
> Purpose: freeze the contract for the next M6 wave: human-edited summaries,
> semantic candidate confirmation/rejection, saved recipes, and staged plans.

---

## 1. Decision Summary

M6 should not make the TUI a second backend. It adds four user-visible powers:

```text
edit summary
confirm/reject semantic candidate
save reusable recipe
stage/apply assembly plan
```

Those powers map to three backend-owned artifact families:

| Family | Owner | Examples | Used By |
|---|---|---|---|
| `FeedbackEvent` | Observation | user edited summary, confirmed decision, staged plan | audit, replay, debugging |
| `CompressionArtifact` | Compression | human summary, confirmed decision/constraint/issue/fact | block descriptors, future retrieval |
| `AssemblyArtifact` | Assembly | staged plan, saved recipe, cache impact | HITL, auto proposal, TUI |

Hard boundary:

```text
TUI edits DTO drafts.
Backend validates target hashes and writes artifacts.
Materializer only consumes AssemblyPlan/Recipe-compatible atom IDs.
No M6 operation calls an LLM in the request hot path.
```

M6 is not one giant feature. It should land in slices:

```text
M6A: human summary editing
M6B: semantic candidate confirm/reject
M6C: staged plan and saved recipe workflow
```

---

## 2. Non-Goals

M6 does not implement a full long-term memory graph.

M6 does not let users edit provider JSON.

M6 does not allow LLM candidates to become trusted constraints without explicit
human confirmation.

M6 does not make saved recipes auto-apply by default. A saved recipe is reusable
but inactive unless the user enables or applies it.

M6 does not require a new LLM call during proxy request forwarding. Async
candidate generation is allowed only outside the hot path and must degrade to
empty candidate lists when unavailable.

---

## 3. Ownership Boundaries

### Observation

Observation records that the user did something:

```text
who/what/when
target request/block/content hash
before/after payload
source UI/action
validation result
```

It does not decide whether a summary is good, whether a constraint is true, or
whether a plan should be applied.

### Compression

Compression owns durable semantic artifacts:

```text
human summary artifact
semantic candidate
confirmed decision/constraint/issue/fact block
candidate suppression
freshness/staleness
```

Compression artifacts must always trace back to source refs, source spans, or
an explicit human-created source.

### Assembly

Assembly owns plan artifacts:

```text
staged AssemblyPlan
saved recipe
cache impact
apply/discard state
recipe compatibility
```

Assembly may use confirmed semantic artifacts for scoring and long-term budget,
but it must not override provider/system/current-user constraints.

### TUI

TUI owns only local interaction state:

```text
draft summary text
selected candidate
confirm/reject overlay
draft plan edits
stage/apply/save form state
```

TUI submits actions to backend endpoints. It does not persist artifacts directly
and does not materialize provider payloads.

---

## 4. Common Wire Rules

Every M6 write request must include a target freshness guard:

```json
{
  "request_id": "req_123",
  "block_id": "cg_episode_1",
  "target_content_hash": "sha256:abc",
  "target_resolved_atom_ids": ["atom:a", "atom:b"]
}
```

Backend responses must reject stale targets:

```json
{
  "status": "rejected",
  "code": "stale_target",
  "message": "Block content changed; refresh before writing feedback.",
  "current_content_hash": "sha256:def"
}
```

All write responses should return:

| Field | Meaning |
|---|---|
| `status` | `ok`, `rejected`, `degraded`, `staged`, `applied`, `discarded` |
| `code` | machine-readable reason when not plain `ok` |
| `event_id` | feedback/audit event id if a write happened |
| `artifact` | created or updated artifact DTO when applicable |
| `warnings` | non-fatal user-visible warnings |

---

## 5. Feedback Event Contract

`FeedbackEvent` is the append-only audit source for human actions.

Required fields:

| Field | Type | Notes |
|---|---|---|
| `event_id` | string | stable id, e.g. `fbk_...` |
| `event_type` | enum | `edit_summary`, `confirm_candidate`, `reject_candidate`, `save_recipe`, `stage_plan`, `apply_staged_plan`, `discard_staged_plan` |
| `request_id` | string or null | request where action happened |
| `session_id` | string or null | privacy/deletion scope |
| `conversation_id` | string or null | product scope |
| `target_type` | enum | `block`, `candidate`, `plan`, `recipe` |
| `target_id` | string | block/candidate/plan/recipe id |
| `target_content_hash` | string or null | freshness guard |
| `actor` | enum | `human`, `system` |
| `source` | string | `tui`, `web`, `api` |
| `payload_before` | object | compact before state |
| `payload_after` | object | compact after state |
| `created_at` | number | unix seconds |

Deletion rule:

```text
delete_sessions(session_ids) must delete feedback events and artifacts scoped
only to those sessions, unless an artifact is explicitly shared by another
remaining session reference.
```

---

## 6. Human Summary Artifact

Human summaries are compression artifacts. They may replace LLM summaries only
when they match the same content hash.

Required fields:

| Field | Type | Notes |
|---|---|---|
| `summary_id` | string | stable id |
| `target_block_id` | string | atom/episode/semantic block id |
| `resolved_atom_ids` | string[] | atom-keyed traceability |
| `content_hash` | string | covered content hash |
| `summary_text` | string | user-authored text |
| `source` | enum | `human`, `llm`, `rule` |
| `trust_level` | enum | `candidate`, `human_verified`, `generated` |
| `status` | enum | `active`, `stale`, `superseded`, `deleted` |
| `freshness` | enum | `fresh`, `stale_content`, `unknown` |
| `created_by` | string | local user id or `local_user` |
| `created_at` | number | unix seconds |
| `updated_at` | number | unix seconds |
| `source_refs` | string[] | coverage source refs |

Priority rule:

```text
human_verified + active + matching content_hash
  wins over LLM summary for the same block/content.

human_verified + stale_content
  remains visible, but cannot be used as selected summary depth unless the user
  explicitly accepts stale summary in HITL.
```

Default assembly behavior:

```text
Human summaries may be used by HITL and auto when:
  status == active
  freshness == fresh
  content_hash matches the current block
  config allows human summaries

Default config recommendation:
  blocks.human_feedback.use_human_summaries = true
```

Protected block rule:

```text
Users may annotate protected blocks with summaries, but protected provider
structure still cannot be downgraded merely because a human summary exists.
```

### Summary Edit Endpoint

```text
PUT /_api/tui/blocks/{block_id}/summary
```

Request:

```json
{
  "request_id": "req_123",
  "target_content_hash": "sha256:abc",
  "target_resolved_atom_ids": ["atom:a", "atom:b"],
  "summary_text": "The user decided the materializer must stay deterministic.",
  "accept_stale_source": false
}
```

Response:

```json
{
  "status": "ok",
  "event_id": "fbk_summary_1",
  "artifact": {
    "summary_id": "sum_human_1",
    "target_block_id": "cg_episode_1",
    "content_hash": "sha256:abc",
    "source": "human",
    "trust_level": "human_verified",
    "status": "active",
    "freshness": "fresh",
    "summary_text": "The user decided the materializer must stay deterministic."
  },
  "warnings": []
}
```

---

## 7. Semantic Candidate And Block Contract

Semantic candidates are untrusted until confirmed. Confirmed candidates become
semantic blocks.

Kinds:

```text
issue
decision
constraint
fact
recipe_hint
```

Candidate states:

```text
candidate -> confirmed
candidate -> rejected
candidate -> suppressed
candidate -> stale
```

Required `SemanticCandidate` fields:

| Field | Type | Notes |
|---|---|---|
| `candidate_id` | string | stable id |
| `kind` | enum | `issue`, `decision`, `constraint`, `fact`, `recipe_hint` |
| `text` | string | proposed semantic content |
| `state` | enum | `candidate`, `confirmed`, `rejected`, `suppressed`, `stale` |
| `source` | enum | `rule`, `llm`, `human` |
| `confidence` | number or null | source confidence |
| `target_block_id` | string or null | candidate source block |
| `resolved_atom_ids` | string[] | source atoms |
| `content_hash` | string | source hash guard |
| `source_refs` | string[] | source refs |
| `rationale` | string | why the candidate exists |
| `created_at` | number | unix seconds |
| `updated_at` | number | unix seconds |

Confirmed semantic block fields extend `ContextBlock`:

| Field | Type | Notes |
|---|---|---|
| `block_type` | enum | `issue`, `decision`, `constraint`, `fact`, `recipe` |
| `semantic_id` | string | stable semantic block id |
| `candidate_id` | string or null | source candidate |
| `text` | string | confirmed content |
| `trust_level` | enum | `human_confirmed`, `system_rule`, `generated_candidate` |
| `strength` | enum | `note`, `guideline`, `requirement` |
| `status` | enum | `active`, `stale`, `archived` |

Strength rules:

```text
decision default strength: guideline
constraint default strength: guideline
constraint strength=requirement requires explicit confirmation overlay

Even requirement constraints cannot override system/provider/current-user
messages; they influence retrieval, scoring, and payload inclusion.
```

### Candidate Confirm Endpoint

```text
POST /_api/tui/semantic-candidates/{candidate_id}/confirm
```

Request:

```json
{
  "request_id": "req_123",
  "target_content_hash": "sha256:abc",
  "edited_text": "Materializer/compiler must not call an LLM.",
  "strength": "requirement"
}
```

Response:

```json
{
  "status": "ok",
  "event_id": "fbk_confirm_1",
  "artifact": {
    "block_id": "sem_constraint_1",
    "block_type": "constraint",
    "text": "Materializer/compiler must not call an LLM.",
    "trust_level": "human_confirmed",
    "strength": "requirement",
    "status": "active"
  },
  "warnings": []
}
```

### Candidate Reject Endpoint

```text
POST /_api/tui/semantic-candidates/{candidate_id}/reject
```

Request:

```json
{
  "request_id": "req_123",
  "reason": "not actually decided"
}
```

Response:

```json
{
  "status": "ok",
  "event_id": "fbk_reject_1",
  "artifact": {
    "candidate_id": "cand_1",
    "state": "rejected",
    "suppression_key": "sha256:candidate-text-source"
  },
  "warnings": []
}
```

Candidate generation may use LLM asynchronously, but candidate confirmation is
always deterministic and user-driven.

---

## 8. Saved Recipe Contract

Saved recipes are reusable assembly strategies. They are not staged plans.

Default scope:

```text
conversation
```

Other scopes may be added later:

```text
session
workspace
global
```

Required `SavedRecipe` fields:

| Field | Type | Notes |
|---|---|---|
| `saved_recipe_id` | string | stable id |
| `name` | string | user-visible name |
| `scope` | enum | `conversation`, `session`, `workspace`, `global` |
| `status` | enum | `active`, `paused`, `archived` |
| `source_plan_id` | string or null | plan used to create it |
| `recipe_compat` | object | atom-keyed current compatibility view |
| `selectors` | object | optional future matching hints |
| `created_by` | string | local user id |
| `created_at` | number | unix seconds |
| `updated_at` | number | unix seconds |

Apply rule:

```text
Saved recipe does not auto-apply on creation.
Auto mode may only consider active saved recipes after a separate policy enables
that scope.
```

### Save Recipe Endpoint

```text
POST /_api/tui/recipes
```

Request:

```json
{
  "request_id": "req_123",
  "source_plan_id": "plan_req_123",
  "name": "ctxpress architecture safety defaults",
  "scope": "conversation",
  "recipe_compat": {
    "block_levels": {"atom:a": "L1_PREVIEW"},
    "pinned_atoms": ["atom:b"],
    "omitted_atom_ids": ["atom:c"]
  }
}
```

Response:

```json
{
  "status": "ok",
  "event_id": "fbk_recipe_1",
  "artifact": {
    "saved_recipe_id": "saved_recipe_1",
    "name": "ctxpress architecture safety defaults",
    "scope": "conversation",
    "status": "active"
  },
  "warnings": []
}
```

---

## 9. Staged Plan And Cache Impact Contract

Staged plans are pending assembly decisions. They may be applied later after
revalidation.

Required `StagedPlan` fields:

| Field | Type | Notes |
|---|---|---|
| `staged_plan_id` | string | stable id |
| `plan_id` | string | AssemblyPlan id |
| `request_id` | string or null | current request if staged from HITL |
| `base_request_id` | string | raw payload snapshot |
| `session_id` | string | deletion scope |
| `conversation_id` | string or null | product scope |
| `status` | enum | `staged`, `applied`, `discarded`, `expired`, `invalid` |
| `recipe_compat` | object | atom-keyed plan body |
| `cache_impact` | object | see below |
| `created_at` | number | unix seconds |
| `expires_at` | number or null | optional TTL |

`CacheImpact` fields:

| Field | Type | Notes |
|---|---|---|
| `strategy` | enum | `cache_safe`, `balanced`, `freeform` |
| `risk` | enum | `safe`, `breaking`, `unknown` |
| `frontier_position` | number or null | estimated stable prefix boundary |
| `invalidated_cached_tokens` | number | estimated invalidated provider cache |
| `estimated_extra_cost_usd` | number or null | optional cost estimate |
| `crossing_blocks` | string[] | blocks that cross the cache frontier |
| `requires_confirmation` | boolean | true for meaningful cache break |
| `confidence` | enum | `high`, `medium`, `low`, `unknown` |

Stage/apply behavior:

```text
stage:
  persists a draft plan; does not release a held request.

apply staged plan:
  revalidates base payload, atom ids, protected atoms, summary freshness, and
  omit schema safety before materialization.

discard:
  marks the staged plan discarded; does not delete audit events.
```

### Stage Plan Endpoint

```text
POST /_api/hitl/{request_id}/stage
```

Request:

```json
{
  "plan_id": "plan_req_123",
  "recipe_compat": {
    "block_levels": {"atom:a": "L1_PREVIEW"},
    "pinned_atoms": ["atom:b"],
    "omitted_atom_ids": ["atom:c"]
  },
  "cache_impact_ack": false
}
```

Response:

```json
{
  "status": "staged",
  "event_id": "fbk_stage_1",
  "artifact": {
    "staged_plan_id": "staged_1",
    "status": "staged",
    "cache_impact": {
      "strategy": "balanced",
      "risk": "breaking",
      "invalidated_cached_tokens": 42000,
      "requires_confirmation": true,
      "confidence": "medium"
    }
  },
  "warnings": ["cache_breaking"]
}
```

### Apply And Discard Endpoints

```text
POST   /_api/tui/staged-plans/{staged_plan_id}/apply
DELETE /_api/tui/staged-plans/{staged_plan_id}
```

Apply response must reuse the same validation vocabulary as HITL release:

```text
protected_atom
missing_summary
stale_summary
omit_schema_uncertain
raw_request_unavailable
stale_target
cache_breaking_confirmation_required
```

---

## 10. TUI DTO Additions

### `TuiBlockDetailDto`

Additive fields:

```json
{
  "summary_artifacts": [
    {
      "summary_id": "sum_human_1",
      "source": "human",
      "trust_level": "human_verified",
      "status": "active",
      "freshness": "fresh",
      "summary_text": "..."
    }
  ],
  "semantic_candidates": [
    {
      "candidate_id": "cand_1",
      "kind": "constraint",
      "text": "Materializer/compiler must not call an LLM.",
      "state": "candidate",
      "source": "rule",
      "confidence": 0.92
    }
  ],
  "feedback_actions": {
    "can_edit_summary": true,
    "can_confirm_candidate": true,
    "can_reject_candidate": true,
    "can_save_recipe": true,
    "can_stage_plan": true
  }
}
```

### `TuiHitlReviewDto`

Additive fields:

```json
{
  "staged_plan_count": 1,
  "cache_impact": {
    "risk": "breaking",
    "invalidated_cached_tokens": 42000,
    "requires_confirmation": true
  },
  "feedback_summary": {
    "human_summaries": 2,
    "candidate_count": 5,
    "confirmed_semantic_blocks": 3
  }
}
```

### `TuiContextCacheDto`

Existing `outside.staged_plan_count` remains valid. M6 may add:

```json
{
  "outside": {
    "staged_plan_count": 1,
    "saved_recipe_count": 2,
    "semantic_artifact_count": 7
  }
}
```

---

## 11. Persistence Requirements

Implementation may choose exact table names, but must support these logical
queries:

```text
get feedback events by request/session/conversation
get effective summary for block/content_hash
get semantic candidates for block/request
get confirmed semantic blocks for conversation/session
get staged plans by request/conversation/status
get saved recipes by scope/status
delete feedback/artifacts by session with shared-reference safety
```

Suggested SQLite tables:

```text
feedback_events
summary_artifacts
semantic_candidates
semantic_blocks
saved_recipes
staged_plans
artifact_refs
```

All artifacts carrying user text are privacy-bearing derived data and must be
covered by session deletion.

---

## 12. UX Contract

The TUI should expose M6 as explicit modes, not invisible magic:

| Key | Meaning |
|---|---|
| `E` | edit selected block summary |
| `C` | confirm selected semantic candidate |
| `R` | reject selected semantic candidate |
| `S` | stage current draft plan |
| `A` | apply selected staged plan |
| `W` | save current draft as reusable recipe |

Dangerous confirmations:

```text
constraint strength=requirement
cache impact requires_confirmation
apply staged plan after base payload changed
save recipe with scope wider than conversation
using stale human summary
```

No visible text should pretend an LLM candidate is true. Candidate rows must use
candidate language until confirmed.

---

## 13. Acceptance Tests For Implementation

Backend tests:

```text
edit summary writes human SummaryArtifact and FeedbackEvent
human summary wins over LLM summary only when content_hash matches
stale summary target is rejected with stale_target
protected block summary does not make protected block reducible
confirm candidate creates confirmed semantic block and event
reject candidate suppresses candidate and event
saved recipe is inactive by default
stage plan persists atom-keyed recipe_compat and cache impact
apply staged plan revalidates protected/omit/summary/raw safety
delete_sessions removes M6 derived artifacts
```

TUI tests:

```text
summary edit overlay builds correct request body
candidate confirm/reject overlays require confirmation
stage plan uses current draft body and shows cache impact
apply staged plan requires confirmation when cache breaking
feedback actions render unavailable/stale/rejected states explicitly
render code remains pure and consumes DTOs only
```

Regression tests:

```text
existing atom-level and episode-level HITL release still pass
materializer remains deterministic
proxy hot path still does not call summary/candidate LLM
full pytest and ruff pass
```

---

## 14. Open Product Decisions

This RFC makes conservative defaults. These are the only choices that may need
explicit product override before implementation:

1. **Human summaries in auto mode**: default proposed here is enabled when
   content hash matches and config allows it.
2. **Confirmed constraint strength**: default proposed here is `guideline`;
   `requirement` needs a stronger confirmation overlay.
3. **Saved recipe scope**: default proposed here is `conversation`; wider scope
   requires explicit user selection.

If these defaults stand, M6 implementation can proceed without additional
product discussion.
