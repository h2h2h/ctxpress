# ctxpress Context Assembly Vision

> Status: discussion draft.
> Purpose: capture the current design direction for ctxpress context assembly,
> compression, cache awareness, and HITL editing.

## 1. Core Positioning

ctxpress should evolve from a transparent observability and rewrite proxy into a
human-operable context assembly workbench.

The user-facing metaphor is "building context like Lego blocks":

- each block is understandable;
- each block can be expanded, collapsed, pinned, hidden, or restored;
- each assembly choice is explainable;
- cache impact is visible before a request is sent;
- risky or costly choices can be staged instead of applied immediately.

This direction is distinct from a fully automatic memory system. Projects like
`virtual-context` are closer to an autonomous virtual memory manager: they
compress, index, retrieve, page in, and page out context automatically. ctxpress
can borrow the virtual memory ideas, but its product center should remain a
HITL context editing surface.

In short:

```text
virtual-context: automatic context virtualization
ctxpress: inspectable and editable context assembly
```

## 2. Separate Logical Assembly From Physical Materialization

The most important architectural split is:

```text
Logical Assembly Plan      What the user wants to build
Physical Materialization   What can safely be sent this request
```

The logical plan should be permissive. Users should be able to drag, reorder,
pin, collapse, expand, replace with summary, or hide blocks freely.

The physical materializer should then decide how to turn that plan into a valid
Anthropic/OpenAI payload while respecting provider constraints, token budget, and
prompt cache economics.

This avoids turning cache protection into a hard UI constraint. Cache awareness
becomes instrumentation and policy, not a cage.

## 3. Cache Awareness As Terrain, Not A Wall

The assembly UI should show cache frontier information as "terrain":

```text
[ Cached Prefix Zone ] | [ Mutable Zone ]
     expensive to edit      cheap to edit
```

Every block should expose cache metadata:

```text
tokens: 3,240
cache_zone: inside_frontier | after_frontier | unknown
risk: safe | breaking | unknown
estimated_invalidated_cached_tokens: 42,000
estimated_extra_cost_usd: 0.13
```

Recommended user modes:

```text
Cache-safe
  Default. Prefer or only allow changes that preserve prompt-cache savings.

Balanced
  Allow cache-breaking edits, but require explicit confirmation.

Freeform
  User has full control. ctxpress only displays risk and cost.
```

The UI should not simply forbid cache-breaking edits. It should make the cost
obvious and let the user choose deliberately.

## 4. Staged Assembly

`virtual-context` has a useful idea: compaction and payload mutation can be
decoupled. It can compact in the background, but defer mutating the actual
request payload while the provider prompt cache is still warm.

ctxpress can adapt this into staged assembly:

```text
1. User edits the logical assembly plan.
2. ctxpress stores it as a staged recipe.
3. If the cache is warm, ctxpress can keep forwarding cache-safe payloads.
4. When cache TTL expires, hard threshold is reached, or user forces apply,
   ctxpress materializes the staged plan into the actual request payload.
```

This gives users freedom without wasting cache discounts. The system can say:

```text
Your new plan is saved.
Applying it now may invalidate 42k cached tokens.
Apply now / stage until cache cools / keep cache-safe subset
```

## 5. Blocks Must Be Understandable

We agreed that for users to assemble context clearly, every block must have a
human-readable face. But "human-readable" does not always mean "LLM-generated
summary".

A block should support multiple understanding levels:

```text
L0 Label
  Rule-generated title.
  Example: Read src/auth.py, 128 lines

L1 Preview
  Extractive preview and metadata.
  Example: first 200 chars, file path, tool name, exit code

L2 Synopsis
  Lightweight structured summary.
  Example: files touched, error observed, decision made, open task

L3 Semantic Summary
  LLM-generated, replaceable summary suitable for payload insertion.

L4 Full
  Original raw content.
```

For many tool-heavy blocks, deterministic summaries are better than generic LLM
summaries. Examples:

```text
Bash pytest
status: failed
files mentioned: tests/test_auth.py, ctxpress/auth.py
key error: AssertionError: token expired

Read src/session.py
lines: 1-220
symbols: SessionStore, create_session, expire_session
```

LLM summaries should be reserved for blocks that are long, semantic, or intended
to replace raw content in the final payload.

## 6. Handling Summary Latency And Cost

Summary generation should not live entirely on the request critical path.

Recommended strategy:

```text
1. Generate L0/L1 for every block synchronously using rules.
2. Generate L2/L3 lazily for visible blocks in the UI.
3. Backfill summaries after turn completion in a background worker.
4. Only summarize blocks above size or complexity thresholds.
5. Cache summaries by stable content hash.
6. Batch adjacent block summaries in one LLM call when possible.
7. Enforce daily budget, concurrency limit, timeout, and provider fallback.
8. Allow user-edited summaries; human-edited summaries win over generated ones.
```

This gives the UI immediate readability while letting richer summaries arrive
opportunistically.

## 7. Borrowed Ideas From virtual-context

The local `virtual-context` project offers several useful concepts.

### 7.1 Layered Memory

Its README describes:

```text
Layer 0: Raw conversation turns
Layer 1: Segment summaries + facts per tag
Layer 2: Tag summaries via greedy set cover
```

ctxpress can adopt the layered idea, but with a more user-editable shape:

```text
Atom
  Smallest traceable unit.

Segment
  User-facing Lego block. Usually the main drag/collapse/pin unit.

Topic
  A group or drawer containing related segments.

Fact
  Stable structured information that can be queried or injected separately.
```

### 7.2 Depth Levels

`virtual-context` uses topic depth:

```text
none     listed in hint only
summary  tag summary
segments individual segment summaries
full     full stored text
```

This maps well to ctxpress's assembly UI. Users think more naturally in terms
of topic/block depth than in raw atom levels.

Possible ctxpress UI wording:

```text
Hidden
Summary
Segment Detail
Full
Pinned Full
```

### 7.3 Working Set

`virtual-context` tracks a working set with:

```text
tag
depth
tokens
last_accessed_turn
```

ctxpress can translate that into an explicit context workspace:

```text
Current working set: 42k / 80k

- auth investigation       full      18k
- sqlite persistence       summary    2k
- HITL UI polish           hidden     0k, recoverable
- latest user request      pinned     1k
```

When a user expands one block beyond budget, ctxpress can suggest collapsing
cold blocks instead of simply refusing.

### 7.4 Greedy Budget Fill

`virtual-context` uses score-ordered greedy fill for assembly. ctxpress can use
the same broad idea, but the scoring should incorporate HITL-specific signals:

```text
score =
  relevance
  + user_pin_weight
  + current_task_overlap
  + unresolved_error_overlap
  + decision_or_constraint_weight
  + recency
  - token_cost
  - cache_break_risk
```

The auto proposal should be explainable:

```text
Included full because pinned by user.
Collapsed because old, low relevance, and after cache frontier.
Kept summary because it contains unresolved error evidence.
```

## 8. Assembly IR

ctxpress needs a first-class intermediate representation. The current recipe
model is useful but too small: `atom_id -> level` cannot express enough intent.

Suggested model:

```text
AssemblyPlan
  plan_id
  base_request_id
  conversation_id
  mode: cache_safe | balanced | freeform
  budget
  cache_policy
  items: list[AssemblyItem]
  staged: bool
  metadata

AssemblyItem
  item_id
  kind: atom | segment | topic | fact | system | tools | current_request
  source_refs
  depth: hidden | summary | segments | full
  placement: original_position | prepend_context | appendix | omitted
  pinned: bool
  user_edited: bool
  summary_ref
  token_estimate
  cache_risk
  rationale

MaterializedPayload
  provider_format
  rewritten_payload
  token_estimate
  cache_effect
  changed_paths
  omitted_refs
  restore_refs
```

This separates "what the plan means" from "how to write it back into a provider
payload".

## 9. Provider-Safe Materialization

Physical materialization should be provider-specific and validation-heavy.

For Anthropic:

- preserve stable system prefix where possible;
- add mutable context after the cache breakpoint;
- avoid mutating tools/system unless explicitly chosen;
- keep current user message full.

For OpenAI-compatible formats:

- inject assembled context into system/developer message where supported;
- avoid invalid message/tool call sequences;
- preserve tool result semantics.

All materialization should produce a diff:

```text
changed json paths
original tokens
new tokens
cache impact
validation result
fallback behavior
```

## 10. Product Principles

The assembly workbench should follow five principles:

```text
All blocks are understandable.
All compression is explainable.
All omissions are recoverable.
All cache breaks are visible before apply.
All user choices can be staged.
```

These principles make ctxpress different from a black-box auto-compressor.

## 11. Suggested Milestones

### M1: Readable Blocks

- Add deterministic L0/L1 block faces for all atom/segment types.
- Add summary status to each block: missing, queued, running, ready, failed.
- Keep existing rewrite behavior.

### M2: Stable Block Identity

- Split identity into:

```text
content_id: stable across requests
occurrence_id: this request's instance/path
```

- Reuse summaries, pins, and user decisions by content_id where safe.

### M3: Assembly Plan IR

- Add `AssemblyPlan` and `AssemblyItem`.
- Generate plans from current recipe model.
- Keep materialization compatible with current `apply_recipe`.

### M4: Cache-Aware Staging

- Add plan status: draft, staged, applied.
- Add cache-safe/balanced/freeform modes.
- Allow "stage until cache cools" behavior.

### M5: Working Set UI

- Move UI from atom-level controls toward segment/topic-level controls.
- Show token budget, cache frontier, and recommended collapses.
- Let users expand/collapse blocks like pages.

### M6: Better Auto Proposal

- Replace oldest-first-only downgrade with multi-factor scoring.
- Include relevance, unresolved errors, user pins, cache risk, and token cost.
- Make every automatic decision explainable.

## 12. Open Questions

1. Should user-edited summaries be stored as trusted artifacts that can replace
   LLM-generated summaries in future requests?

2. Should ctxpress let users edit summaries directly before applying a plan?

3. What is the right default cache mode: strict cache-safe or balanced with
   warnings?

4. Should staging be automatic whenever an edit touches the cache frontier?

5. Should topics be generated by LLM, deterministic clustering, or a hybrid?

6. How much of `virtual-context`'s tag/fact machinery belongs in ctxpress,
   and how much would make ctxpress too heavy?

7. What is the minimum Assembly IR that unlocks the next iteration without
   over-designing the system?

## 13. Current Working Thesis

ctxpress should not compete with automatic memory systems by becoming heavier.
Its opportunity is to become the clearest human interface for context assembly.

The core product promise:

```text
You can see exactly what the model will remember,
reshape it like a workspace,
understand the token and cache cost,
and apply or stage the result deliberately.
```

