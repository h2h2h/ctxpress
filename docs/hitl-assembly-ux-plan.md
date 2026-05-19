# HITL Context IDE UX Plan

> Purpose: revise the HITL Assembly Editor direction around the product vision
> of a context IDE. The user edits a logical context draft; ctxpress compiles it
> into an optimized, provider-valid physical payload.
>
> Related:
> [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md),
> [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md),
> [`research/virtual-context-comparison.md`](research/virtual-context-comparison.md),
> `../virtual-context/`,
> `~/repo-analyses/virtual-context-20260430/`.

## 1. Direction Change

The earlier plan over-weighted UI inventory, bucket dashboards, and
deterministic active-topic heuristics. That direction risked creating another
complex control panel. The revised direction is simpler and more central:

```text
HITL is a context IDE.
The user edits logical context.
The system continuously compiles logical context into physical context.
The user sees compiler output and compiler hints, not provider JSON.
```

The core experience should no longer be:

```text
select block -> set depth -> inspect diff -> release
```

It should become:

```text
review available context cards
edit a clean context draft
open card collections and load facts, summaries, tools, or sources when needed
unload unnecessary context
watch ctxpress compile the draft into an optimized physical payload
release when the compiled payload is valid
```

The important distinction:

```text
Logical context = what the user wants the model to know.
Physical context = how ctxpress encodes that intent in the provider payload.
```

The user should mostly operate on logical context. The compiler should own the
physical details: ordering, cache break minimization, provider schema safety,
summary fallback, omit safety, and final materialization.

## 2. Product Principles

### 2.1 Keep the Interface Small

HITL should not expose every internal concept. The first screen should show only
three ideas:

```text
1. What is currently in the context draft?
2. What can I add?
3. What can I unload?
```

Everything else is compiler output:

```text
compiled tokens
cache impact
missing summaries
invalid tool chains
provider validation errors
suggested fixes
```

### 2.2 Do Not Make Users Think in Depth Levels First

Depth levels remain useful internally, but they should not be the primary user
interaction. The user should think in terms of content intent:

```text
keep this fact
load this full message
keep this summary
remove this tool output
show me the source
make this available but not loaded
```

The compiler can decide whether the physical representation is full, summary,
preview, metadata, stub, or omitted.

### 2.3 Make Compilation Realtime

Every edit to the logical draft should trigger a compile preview:

```text
draft changed
-> compile logical draft
-> produce physical plan
-> validate provider payload
-> show compiled result and hints
```

This compile loop is the heart of the feature. It is what turns HITL from a
block editor into a context IDE.

### 2.4 Borrow Retrieval From virtual-context

The previous plan proposed a large deterministic active-topic scoring system.
That is too much product and implementation surface for this layer.

Instead, active context discovery should follow the virtual-context style:

```text
tag overlap
BM25 / full-text search
optional embedding similarity
rank fusion
token-budget-aware assembly
working-set style load/unload
```

For ctxpress, the first version should be lighter:

```text
Signal 1: tag / keyword overlap from summaries, titles, paths, semantic blocks
Signal 2: BM25 or SQLite FTS over block summaries, previews, source refs
Signal 3: optional embedding similarity, not required for correctness
Fusion: RRF-style rank fusion, or a simple rank-based approximation
```

The result is not a permanent bucket assignment. It is a candidate list for the
context IDE:

```text
Relevant facts
Relevant summaries
Relevant tools
Relevant sources
```

## 3. User Mental Model

The user sees a workspace, not a block table.

```text
Available Context        Context Draft             Compiled Payload
card collections         what the model should see  provider-valid request
facts / summaries        editable logical intent    optimized by compiler
tools / sources          clean and readable          cache-aware
progressively disclosed  no raw JSON editing         validated
```

The user can:

```text
add a fact to the draft
load a summary, tool excerpt, or source-backed full message into the draft
remove something from the draft
pin something as required
mark something as optional
search available context
ask compiler to fix or explain a problem
```

The compiler handles:

```text
which logical items become full messages
which become summaries
which become metadata hints
which are unloaded
where items are placed in the physical payload
how much cache is invalidated
whether provider schema remains valid
```

## 4. What Are the Building Blocks?

The term "block" is already overloaded. For the UX, use "context card" as the
visible shape of a building block.

A context card is a user-facing wrapper around one or more underlying atoms,
summaries, facts, or source spans. It is not a new source of truth.

```text
context card -> source refs -> atoms/raw payload
context card -> optional summary/fact artifacts
context card -> compiler constraints
```

### 4.1 Progressive Disclosure

The Available Context panel should not immediately render every individual card.
It should first show four card collections:

```text
Available Context
  Facts      12
  Summaries   6
  Tools       9
  Sources    14
```

This creates a small first screen and gives the user an immediate sense of the
available material. Selecting a collection reveals the concrete cards inside it:

```text
Facts(12)
  [ ] HITL should compile logical context into physical payload.
  [+] Cache frontier belongs to physical payload order.
  [!] Summary Card is missing source freshness.

Summaries(6)
  [+] HITL UX discussion                    820t  6 turns
  [ ] Cache frontier discussion             540t  4 turns

Tools(9)
  [ ] rg search: AssemblyPlan/materializer  18k   load excerpt
  [+] pytest result                         1.2k  loaded summary

Sources(14)
  [ ] ctxpress/web/routes.py                14k   8 spans
  [+] docs/hitl-assembly-ux-plan.md          4k   loaded
```

Selecting a concrete card then opens its details:

```text
card text or preview
source refs
loaded/available/required/unloaded state
compiler result
available actions
```

The disclosure ladder is:

```text
Card Collection -> Context Card -> Card Detail / Source
```

This is the main way to avoid both extremes:

```text
too little information: user cannot discover available context
too much information: user faces a giant block table
```

### 4.2 Card Collections

The first screen uses four collection types:

| Collection | Contains | Primary User Question |
|---|---|---|
| Facts | LLM-extracted or human-confirmed structured facts, decisions, constraints | What stable knowledge can I include? |
| Summaries | Semantic segments with summaries, topic/episode summaries | What compressed context is available? |
| Tools | Tool calls, tool results, terminal output, search results, test output | Which tool evidence should stay loaded? |
| Sources | Files, paths, source spans, raw message/source references | Which source material can I inspect or load? |

Counts are part of the UX:

```text
Facts(12) means 12 fact cards are available.
Summaries(6) means the conversation can currently be represented as 6 semantic summary cards.
Tools(9) means 9 tool cards can be inspected or loaded.
Sources(14) means 14 source cards/spans are available.
```

The collection itself is not the compiler unit. The concrete card inside a
collection is the unit that can be added, required, unloaded, or inspected.

### 4.3 Card Types

First version card types:

| Card | User Meaning | Backing Data | Typical Action |
|---|---|---|---|
| Fact Card | Stable fact or decision | structured LLM fact record, fact relation state, human-confirmed artifact | add / remove |
| Summary Card | Semantic segment with a summary | segment state, summary artifact, compact fallback | add as summary / add as full / remove |
| Tool Card | Tool cluster evidence | tool_use/tool_result atoms, terminal/test/search output | add / remove |
| Source Card | File/path/source-span context | source refs, file mentions, path tags | inspect / add span / remove |

These cards replace the need for the user to reason about `atom_id` or legacy
recipe levels.

Full messages are not a first-level collection. They are source material that
can be reached from Summary, Tool, or Source cards through actions like:

```text
view source messages
load full message
load excerpt
load summary only
```

This keeps the first-level concept set small while still allowing precise
message-level inspection when needed.

### 4.4 Card States

Cards should have simple logical states:

```text
loaded       included in logical draft
available    known to ctxpress, not loaded
required     compiler must keep this information
optional     compiler may drop or compress if needed
unloaded     explicitly removed from this turn
error        cannot compile safely
```

Physical depth is derived by the compiler. The UI may reveal it as compiled
metadata, but it should not dominate the editing model.

Suggested state markers:

```text
[+] loaded
[ ] available
[*] required
[-] unloaded
[!] compile issue
```

### 4.5 Card Examples

```text
FACT
HITL should compile logical context into physical payload.
source: docs discussion, request req_...
state: loaded, required

TOOL
rg results for AssemblyPlan/materializer
tokens: 18k
state: unloaded
action: load excerpt

SUMMARY
Previous discussion about cache frontier
tokens: 460
state: loaded, optional
action: expand source

SOURCE
docs/hitl-assembly-ux-plan.md
spans: 4
state: available
action: inspect / load related
```

### 4.6 V1 Logical Input Rules

The first implementation should make the user operate on concrete cards inside
each collection, not on the collection itself and not on atoms.

```text
Facts(n)
  -> individual fact items

Summaries(n)
  -> individual semantic segment items

Tools(n)
  -> individual tool cluster items

Sources(n)
  -> individual source span or file-path span-group items
```

This is the V1 product contract:

| Collection | Concrete User Unit | V1 User Choice | Compiler Meaning |
|---|---|---|---|
| Facts | Fact item | add / remove | Added facts are hard includes. If they do not fit, compile returns an error. |
| Summaries | Semantic segment | summary / full / remove | `summary` inserts the segment summary. `full` loads the segment's covered turns/atoms. |
| Tools | Tool cluster | add / remove | Tool cluster includes tool name and tool result. No tool summary mode in V1. |
| Sources | Source span or file-path span group | add / remove / inspect | Source items are span-level, not whole-file by default. |

V1 intentionally avoids a larger state vocabulary in the UI:

```text
Fact add means include this fact.
Summary segment has only summary or full.
Tool cluster has no summary/excerpt mode yet.
Source card is span-scoped to avoid accidentally loading a large file.
```

Facts are treated as hard includes because the interaction is intentionally
simple. If selected facts exceed the target budget, the compiler should fail
with an actionable error rather than silently dropping facts.

Fact cards have a stricter generation contract than Summary cards:

```text
No LLM fact extraction -> no user-visible Fact card.
```

Rules, regexes, keywords, TF-IDF, or BM25 may help search, candidate retrieval,
or summary fallback, but they must not create facts that the user can add to the
logical draft. A rule-derived sentence is too noisy to represent durable
conversation knowledge. If LLM extraction is unavailable, the Fact collection
should show an explicit pending/unavailable state instead of fabricating facts.

Fact generation is segment-oriented:

```text
segment committed/frozen
  -> queue LLM fact extractor
  -> emit structured fact candidates with source refs
  -> run fact update / relation check
  -> expose active/current facts in Fact Card collection
```

The extractor output should be structured rather than plain strings:

```text
FactRecord
  fact_id
  subject
  verb
  object
  what
  fact_type: preference | decision | constraint | project_state | task_state | memory
  status: candidate | active | superseded | conflict | rejected
  confidence
  importance
  source_segment_id
  source_turn_ids
  source_refs
  created_at
  updated_at
```

The `what` field is the user-facing statement. The structured fields make
deduplication, supersession, retrieval, and HITL conflict hints possible. The UI
does not need to expose every field; it should expose enough provenance for the
user to trust the fact.

Fact update is part of the write/manage/read memory loop. New facts should not
be appended blindly. After a segment extractor emits candidate facts, ctxpress
should retrieve related existing facts and decide their relationship:

```text
same_as       same fact; merge provenance and refresh timestamp/confidence
supersedes    new fact replaces an older fact
contradicts   both facts remain, but HITL shows a conflict/hint
related_to    related context, no lifecycle change
unrelated     new active fact
```

The relation check should follow the virtual-context pattern:

```text
1. Retrieve possible old facts using structured keys, BM25/FTS, and optional embeddings.
2. Ask an LLM relation checker only on the small retrieved candidate set.
3. Never supersede a more specific old fact with a vague new fact.
4. Keep provenance for both sides of every merge, supersession, or conflict.
```

Fact Card inventory should default to current, useful facts:

```text
show active facts for this conversation/thread
show candidate facts that passed LLM extraction but still need user trust
show conflicts separately
hide superseded/rejected facts unless the user inspects history
exclude setup/system/tool-definition segments from user-facing facts
```

Summary cards need usable text before the user can make a good decision. The
background enrichment pipeline should therefore try to generate segment
summaries before HITL is opened:

```text
segment committed/frozen
  -> queue LLM segment summary

HITL opens or Summary collection expands
  -> prioritize missing segment summaries
```

If the LLM summary is unavailable because of timeout, provider error, or budget,
ctxpress should use an extractive fallback rather than leaving the segment
blank:

```text
fallback topic label: top keywords, paths, symbols, and tool names
fallback gist: representative sentences or turns selected by TF-IDF/BM25
status: extractive fallback / LLM pending / LLM failed
```

The fallback is not treated as a high-quality abstractive summary. When the
compiler uses it, the compile result should include a warning.

Extractive fallback should be deterministic and source-backed:

```text
1. Build topic label
   Use high-signal keywords, file paths, symbols, tool names, and explicit user
   goal sentences.

2. Select representative sentences or turns
   Score with TF-IDF/BM25, boost user turns, paths/symbols, final decisions,
   and recent conclusions. Down-rank assistant process chatter and long raw
   tool output.

3. Bound the fallback
   Emit 3-6 bullets, roughly 200-500 tokens, always with source refs.
```

Fallback summaries must carry status:

```text
summary_status:
  llm_ready
  llm_pending
  llm_failed
  extractive_fallback
```

When the compiler uses `extractive_fallback`, it should compile with a warning
rather than presenting the fallback as equivalent to an LLM summary.

Tool clusters must be associated back to semantic segments by the compiler:

```text
Segment
  contains turns and atoms
  references tool clusters

ToolCluster
  contains tool name, tool_use atoms, tool_result atoms
  belongs to or supports one or more segments
```

This relationship lets compiled context stay coherent. If the user adds a tool
cluster independently, the compiler can place it with the related segment or
explain why doing so is unsafe.

Conflicts are compiler responsibilities, not first-screen UI complexity. Common
conflicts:

```text
Segment is loaded as full, but an internal tool cluster is removed.
Tool cluster is selected, but provider tool chain would be incomplete.
Summary mode is selected, but no LLM or extractive summary is available.
Selected facts/source spans/tool clusters exceed the target budget.
```

The compiler should return a structured hint instead of trying to guess the
user's intent:

```text
Cannot remove tool cluster because its parent segment is loaded as full.
Suggested fix: switch the segment to summary or keep the tool cluster.
```

## 5. Context Draft

The central editor is a clean context draft. It is the logical document the user
is assembling.

Example:

```text
Context Draft

Required Facts
  - HITL is a context IDE: user edits logical context, compiler emits payload.
  - Cache frontier belongs to physical payload order, not logical grouping.

Loaded Context
  - Source-backed message: user review of HITL UX plan
  - Summary: current implementation analysis around AssemblyPlan/materializer
  - Tool excerpt: rg results for materializer paths

Optional Context
  - Summary: previous block diff UI iteration
  - Summary: staged plan/cache discussion

Unloaded
  - Long rg output for unrelated docs
  - Old terminal output after tests passed
```

This draft is not provider JSON and not a raw message list. It is a logical
assembly document. Underneath, it maps to an `AssemblyPlan`.

The user edits this draft by adding/removing cards, not by manually choosing
depth for every atom.

## 6. Global Context Map

The Global Context Map remains useful, but it should be simpler and must not
pretend that logical grouping is the physical payload order.

It has two projections:

```text
Physical Timeline
  actual provider payload order
  owns cache frontier
  shows cache-sensitive prefix and physical placement

Logical Draft Map
  current logical composition
  shows loaded facts, summaries, tools, sources, optional content, and unloaded content
```

Example:

```text
Physical Timeline
[system][tools][msg0][msg1][summary-pack][current-user]
                      ^ cache frontier

Logical Draft
required facts 1.2k | loaded messages 18k | optional summaries 4k | unloaded 62k
```

This avoids the earlier mistake of drawing cache frontier on a bucket bar. Cache
frontier is a property of the physical compiled payload. Logical draft map is a
property of the context IDE.

## 7. Context Compiler

The compiler is the main feature.

It turns this:

```text
LogicalContextDraft
  required facts
  loaded context cards
  optional summaries
  explicitly unloaded items
  user constraints
```

Into this:

```text
PhysicalAssembly
  ordered provider payload edits
  chosen physical depth per atom/card
  placement decisions
  cache impact
  validation status
  materialized payload preview
  compiler hints
```

### 7.1 Compiler Inputs

```python
LogicalContextDraft:
    request_id: str
    base_request_id: str
    required_cards: list[str]
    loaded_cards: list[str]
    optional_cards: list[str]
    unloaded_cards: list[str]
    constraints: CompilerConstraints

CompilerConstraints:
    context_window: int
    target_tokens: int
    cache_policy: str
    preserve_recent_turns: int
    preserve_provider_structure: bool
    allow_summary: bool
    allow_preview: bool
    allow_omit: bool
```

Candidate inputs:

```text
raw payload
atoms
compact groups
summary artifacts
semantic blocks/facts
source refs
cache frontier analysis
provider format rules
retrieval candidate scores
```

### 7.2 Compiler Outputs

```python
CompileResult:
    status: "ok" | "warning" | "error"
    logical_plan_id: str
    physical_plan_id: str
    materialized_payload_id: str | None
    token_summary: TokenSummary
    cache_impact: CacheImpact
    physical_timeline: list[PhysicalSegment]
    card_results: list[CompiledCardResult]
    hints: list[CompilerHint]
    preview_payload: dict | None
```

Each card gets a compiler result:

```python
CompiledCardResult:
    card_id: str
    logical_state: str
    physical_depth: str
    placement: str
    tokens_before: int
    tokens_after: int
    changed: bool
    reason: str
```

Compiler hints are user-facing and actionable:

```text
Cannot load full tool result: target budget would be exceeded by 18k.
Suggested fix: load excerpt or keep summary.

Cannot omit message 4: it would orphan a tool_result.
Suggested fix: unload the paired tool_use/tool_result group together.

Loading this old message before cache frontier invalidates 12k cached tokens.
Suggested fix: place as appendix summary after frontier.
```

### 7.3 Optimization Objective

The compiler does not need exact mathematical optimality in v1. It needs stable,
explainable, cache-aware heuristics.

Objective:

```text
Satisfy all required cards.
Preserve provider-valid structure.
Stay under target token budget.
Minimize cache invalidation.
Maximize retrieved relevance.
Prefer summaries/facts over old full messages.
Preserve recent/current task context.
Respect explicit unloads.
```

Equivalent cost model:

```text
minimize:
  hard_constraint_violations
  + cache_break_penalty
  + token_over_budget_penalty
  + missing_required_card_penalty
  + provider_validation_penalty
  - relevance_value
  - user_required_bonus
```

Hard constraints always win:

```text
provider schema validity
protected system/tools/current user preservation
required facts included
explicit user unload respected unless structurally impossible
```

### 7.4 Compile Pipeline

```text
1. Build candidate cards
2. Retrieve relevant candidates using tag/BM25/optional embedding
3. Merge user draft edits
4. Resolve logical requirements
5. Generate candidate physical representations
6. Choose placement and depth with cache-aware heuristic
7. Validate provider payload
8. Emit physical timeline, preview payload, and hints
```

More detail:

```text
Build candidate cards
  atoms -> message/tool/source cards
  summaries -> summary cards
  semantic artifacts -> fact cards

Retrieve relevant candidates
  query = current request + recent prompt + selected draft cards
  signals = tag overlap + BM25/FTS + optional embeddings
  fusion = rank-based RRF-style merge

Merge user draft edits
  loaded/required/unloaded states override retrieval ranking

Generate physical representations
  fact manifest entry
  segment summary
  segment full turns/atoms
  tool cluster evidence
  source span content
  omit/unloaded

Choose placement and depth
  keep protected original positions
  avoid mutating cache-sensitive prefix
  place appended summaries/facts after frontier when possible
  keep current user turn intact

Validate
  no orphan tool result
  no protected omit
  summary or extractive fallback exists and matches content hash
  selected facts fit within budget
  segment-full/tool-cluster conflicts are surfaced as hints
  provider format supports chosen placement
```

### 7.5 Realtime Compile Loop

```text
user edits draft
-> local optimistic draft update
-> backend compile preview
-> UI updates physical timeline and hints
-> release enabled only when compile status is ok or acknowledged warning
```

Compile preview must be deterministic and should not call LLM.

If retrieval indexes are incomplete, compile still works:

```text
missing retrieval index -> fewer available cards
missing summary -> compiler chooses full/preview/metadata instead
missing raw request -> compile error for physical materialization
```

### 7.6 Compile Modes

The compiler should support three modes, with `cache_safe` as the default:

| Mode | Meaning | Allowed Behavior |
|---|---|---|
| `cache_safe` | Preserve chronology and cache first. | Keep original payload order, avoid mutating cache frontier prefix, append selected synthetic context after the frontier where possible. |
| `balanced` | Allow controlled compression when budget requires it. | May rewrite or omit older cached content only with visible cache impact and compiler hints. |
| `freeform` | Maximize compression/flexibility. | May reorder, rewrite, or drop more aggressively while preserving provider schema. |

V1 should implement `cache_safe` first. This keeps the compiler predictable:

```text
Preserve original conversation order.
Preserve provider-required structure.
Avoid changing cache frontier prefix.
Fail with actionable hints when selected context cannot fit safely.
```

In `cache_safe` mode, the compiler should behave like a chronological planner,
not a global prompt rewriter. The physical payload should keep the original
conversation as the main spine:

```text
system
tools
original cached messages
recent/full selected messages
ctxpress selected context manifest
current user message
```

### 7.7 Context Manifest

The Context Manifest is the compiler-generated synthetic context package for
the current HITL draft. It turns selected logical cards into provider-readable
text without forcing them back into arbitrary original message positions.

Example:

```text
<ctxpress_selected_context>
Facts:
- HITL is a context IDE.
- Cache frontier belongs to physical payload order.

Summaries:
- HITL UX redesign discussion:
  The discussion reframed HITL from a block-level editor into a context IDE.
  Users operate on facts, semantic segments, tool clusters, and source spans.

Sources:
- docs/hitl-assembly-ux-plan.md:357:
  V1 logical input rules define Fact, Summary, Tool, and Source card behavior.
</ctxpress_selected_context>
```

The manifest is different from a segment summary:

```text
segment summary = one segment's compressed meaning
manifest = the current compile's selected context package
```

The manifest is the preferred V1 physical representation for synthetic or
cross-cutting context:

| Logical Input | V1 Physical Form |
|---|---|
| Fact item | Manifest `Facts` entry |
| Summary segment in `summary` mode | Manifest `Summaries` entry |
| Source span | Manifest entry or appendix content |
| Tool cluster selected independently | Original tool chain when safe, plus optional manifest relation note |
| Summary segment in `full` mode | Original covered turns/atoms kept full |

Preferred placement:

```text
after cache frontier
before current user message
outside system/tools
outside tool_use/tool_result chains
```

If the provider format cannot safely insert a new message there, V1 can fall
back to prepending the manifest to the current user message:

```text
<ctxpress_selected_context>
...
</ctxpress_selected_context>

<user_request>
original current user content
</user_request>
```

The manifest has strict boundaries:

```text
Only include user-selected cards.
Keep source refs and card lineage.
Use extractive fallback summaries only with warnings.
Do not silently include retrieval suggestions.
Fail if selected facts or manifest content exceed budget.
```

Long evidence can later be split into an appendix:

```text
manifest = index, facts, short summaries, source references
appendix = longer source spans or tool evidence
```

For V1, the implementation may treat appendix as part of the manifest payload,
but the compiler result should still distinguish short selected context from
long evidence for UI clarity.

### 7.8 Provider Schema and Tool Chain Safety

The compiler must treat provider payload validity as a hard constraint. It
should not simply concatenate selected cards into the request. It must preserve
provider-specific message structure, protected payload regions, and tool
call/result chains.

V1 safety rules:

```text
Do not mutate system/tools in cache_safe mode.
Do not omit or downgrade protected atoms.
Do not insert manifest inside system/tools.
Do not insert manifest between tool_use and tool_result.
Do not keep a tool_result without the matching tool_use.
Do not keep a tool_use without the required tool_result when provider schema
requires paired tool results.
Do not let segment-full and internal tool-cluster removal silently conflict.
```

The compiler should build a provider graph before materialization:

```text
ProviderGraph
  messages
  roles
  atom -> payload paths
  tool_use -> tool_result links
  protected ranges
  cache frontier
  safe insertion slots
```

Tool Card V1 uses `ToolCluster` as the concrete unit. A selected tool cluster
must include the provider-safe chain needed to make that tool evidence valid:

```text
ToolCluster
  tool_name
  tool_use atoms
  tool_result atoms
  related assistant/message atoms
  owning segment ids
  source refs
```

V1 allows users to add a tool cluster independently, but the compiler must
either include the complete safe chain or fail with a hint:

```text
Cannot add selected tool cluster because its matching tool_use is unavailable.
Suggested fix: load the parent segment as full, or remove this tool cluster.
```

Manifest insertion also uses safe slots. The preferred slot is:

```text
after cache frontier
before current user
at a full message/exchange boundary
outside any tool chain
```

If no provider-safe message slot exists, V1 may prepend the manifest to the
current user content, using a provider-specific content wrapper:

```text
<ctxpress_selected_context>
...
</ctxpress_selected_context>

<user_request>
original current user content
</user_request>
```

The fallback should still be treated as a physical payload edit and shown in
the compile result. If even this fallback is unsafe for the provider format, the
compiler should fail instead of guessing.

The recommended validation order is:

```text
1. Resolve cards to atoms, source refs, and synthetic text.
2. Build provider graph.
3. Find safe manifest slot.
4. Apply selected logical cards.
5. Validate tool chain, protected atoms, role/content schema, and cache mode.
6. Emit materialized preview or actionable compiler hints.
```

### 7.9 Budget and Overflow Handling

When the user's logical draft compiles into a physical payload that exceeds the
target context window, the compiler should explain the overflow and ask the
user to choose. It should not silently remove selected cards, truncate evidence,
or switch compile modes.

The live budget model:

```text
target_window
  - minimum_safe_tokens
  - selected_context_delta
  = remaining_tokens
```

Definitions:

```text
minimum_safe_tokens
  The physical context base that must remain in the selected compile mode.
  In cache_safe mode this includes system/tools, cache-frontier prefix,
  protected atoms, current user, provider-required tool chains, and required
  recent turns.

selected_context_delta
  Additional or protected token cost introduced by the user's selected cards.
  Facts, summary entries, source spans, and manifest wrappers usually add
  tokens. Segment-full or tool-cluster selections may add tokens or may simply
  prevent planned compression.

remaining_tokens
  The approximate budget left for more selected cards.
```

`minimum_safe_tokens` and `selected_context_delta` should be recomputed on every
draft edit using deterministic token metadata. This gives the user a live sense
of the cost of each building block:

```text
Safe base         52k
Selected context   7k
Remaining          5k
Target            64k

Add fact            +28t
Add segment summary +430t
Add source span     +1.8k
Add tool cluster    +12k, or +0 if already present and safe
```

Live estimates are allowed to be approximate. The final compile result is the
provider-aware truth:

```text
live estimate
  fast, deterministic, may have small error

compile result
  materialized payload tokens, provider validation, cache impact, and exact
  overflow/error state
```

Overflow policy:

```text
Do not drop selected facts.
Do not drop selected summaries.
Do not truncate selected source spans unless the user explicitly selected a
shorter span/excerpt.
Do not summarize tool clusters in V1.
Do not switch from cache_safe to balanced/freeform automatically.
```

Allowed automatic cleanup is limited to semantics-preserving normalization:

```text
deduplicate repeated facts
merge duplicate summary entries for the same segment
remove duplicate source refs
use extractive fallback summary with a warning when LLM summary is unavailable
```

If the compiled payload exceeds the target window, return a structured compiler
error:

```text
status: error
code: context_window_exceeded
mode: cache_safe
target_tokens: 64000
minimum_safe_tokens: 52000
selected_context_tokens: 19200
compiled_tokens: 71200
overflow_tokens: 7200
```

The error should explain what happened and suggest user-controlled choices:

```text
Cannot compile in cache_safe mode.

Reason:
The selected context exceeds the remaining budget. The largest removable
content is before the cache frontier, which cache_safe mode will not rewrite.

Suggested fixes:
- Remove one or more large selected cards.
- Switch a selected segment from full to summary.
- Remove selected source spans or tool clusters.
- Preview balanced mode and explicitly acknowledge cache impact.
```

This keeps the compiler trustworthy:

```text
compiler responsibility: estimate, validate, explain, and suggest
user responsibility: choose fewer cards or choose a different compile mode
```

### 7.10 Logical Draft Data Model

The logical draft should store the user's semantic selections, not atom-level
rewrite instructions. Atom-level operations are compiler output.

V1 draft shape:

```python
LogicalContextDraft:
    draft_id: str
    request_id: str
    base_request_id: str
    mode: "cache_safe" | "balanced" | "freeform"
    selections: list[DraftSelection]
    constraints: CompilerConstraints

DraftSelection:
    selection_id: str
    card_id: str
    card_kind: "fact" | "segment" | "tool_cluster" | "source_span"
    action: "add" | "remove"
    representation: "summary" | "full" | None
    priority: "hard" = "hard"
    source_refs: list[str] = []
    created_at: float
```

V1 user choices map to the draft like this:

```text
Fact item
  action=add
  representation=None

Semantic segment
  action=add
  representation=summary | full

Tool cluster
  action=add
  representation=None

Source span
  action=add
  representation=None
```

The UI can keep the interaction simple, while the schema leaves room for future
states such as optional, pinned, required, or priority ranking.

The compiler pipeline becomes:

```text
DraftSelection
  -> ResolvedCard
  -> PhysicalRepresentation
  -> CompileResult
```

### 7.11 V1 Manifest Materializer

The current `RecipeCompat` path is good at atom-level rewrite:

```text
AtomId -> Level
omitted atoms
original-position rewrite
```

The Context Manifest is synthetic context and does not map cleanly to an
existing atom. V1 should therefore add a thin logical-draft materializer rather
than forcing manifest into `RecipeCompat`.

V1 materializer:

```text
materialize_logical_draft_payload()
  -> resolve selected cards
  -> build manifest text
  -> find safe insertion slot
  -> insert manifest into provider payload
  -> validate provider graph
  -> return MaterializedPayload + card lineage
```

Physical behavior in V1:

```text
Fact item -> Manifest
Segment(summary) -> Manifest
Source span -> Manifest or appendix section
Segment(full) -> original covered turns/atoms kept full
Tool cluster -> original provider-safe tool chain kept full
```

Internal manifest planning structures:

```python
ManifestSection:
    section: "facts" | "summaries" | "sources" | "tools"
    title: str
    text: str
    card_ids: list[str]
    source_refs: list[str]
    token_estimate: int

ManifestPlan:
    sections: list[ManifestSection]
    insertion: "before_current_user" | "prepend_current_user"
    wrapper: "ctxpress_selected_context"
```

The output must preserve lineage:

```text
manifest section -> selected card ids
selected card -> source refs
selected card -> resolved atom ids when applicable
physical payload path -> selected card ids
```

This is what lets the UI explain why a piece of text appears in the compiled
payload.

## 8. Context Enrichment Pipeline

The context IDE needs a background pipeline that produces useful building
blocks before the user opens HITL. This should not be a full-text segmentation
LLM that reruns over the entire conversation every time. It should be an online
memory pipeline:

```text
Raw turns
  -> semantic units
  -> boundary features
  -> online boundary scorer
  -> adaptive boundary selector
  -> segment state updater
  -> segment compactor
  -> card/index builder
  -> context assembler
```

This maps directly to the agent memory loop:

```text
write:  observe turns, score boundaries, create segments, extract facts
manage: freeze segments, summarize, supersede facts, index cards
read:   retrieve cards, edit draft, compile physical context
```

The compiler stays deterministic and does not call LLMs. LLM work belongs to
the enrichment pipeline, either after request completion or on explicit
on-demand actions.

### 8.1 Current ctxpress Fit

ctxpress already has useful pieces:

```text
Segmenter
  currently supports full/incremental LLM segmentation over atoms.

SummaryScheduler
  already listens to RequestEnd, checks usage threshold, dedupes by
  content_hash/model_key, respects eager budget, and runs summaries
  asynchronously.

SQLite store
  already persists segments and segment_atoms.

SemanticCandidate/SemanticBlock
  already model fact/decision/constraint candidates and confirmed facts.
```

The new plan should reuse these pieces but change the center of gravity:

```text
old center: LLM returns complete atom segmentation
new center: online boundary scorer creates/updates segment state
LLM role: ambiguous-boundary verifier and segment compactor
```

The existing LLM `Segmenter` can remain as a fallback or migration bridge, but
the primary path should be scoring-and-selection, not full regeneration.

### 8.2 Semantic Units

Raw atoms remain the canonical source references. Boundary decisions should
operate on semantic units, usually an exchange:

```text
user message
assistant response
related tool calls/results
```

Candidate split positions should be conservative:

```text
before a new user request
after a tool-result group has completed
after an assistant has completed a task
at explicit session/task boundaries
```

Avoid splitting in the middle of an assistant response or inside an
unmatched tool_use/tool_result chain. The segment can still resolve to
turn-level or atom-level spans, but scoring should see the local exchange.

### 8.3 Boundary Scoring

For each candidate boundary, compute explainable features:

```text
semantic_shift_adj
  1 - cosine(previous_unit_embedding, current_unit_embedding)

semantic_shift_segment
  1 - cosine(active_segment_centroid, current_unit_embedding)

semantic_shift_tail
  1 - cosine(active_segment_tail_embedding, current_unit_embedding)

intent_change
  difference between follow-up, correction, new task, tool result, clarification

entity_shift
  1 - overlap(active_segment_entities, current_unit_entities)

explicit_cue
  phrases such as "换个问题", "另外", "回到刚才", "new question", "back to"

time_gap
  normalized time gap between units

role_prior
  user turns are more likely boundary candidates than assistant/tool turns

segment_len_pressure
  active_segment_tokens / target_segment_tokens
```

MVP scoring can be a transparent weighted formula:

```text
score =
  0.35 * semantic_shift_segment
+ 0.20 * semantic_shift_tail
+ 0.15 * semantic_shift_adj
+ 0.15 * intent_change
+ 0.07 * entity_shift
+ 0.05 * explicit_cue
+ 0.03 * segment_len_pressure
```

The exact weights are implementation defaults, not product truth. They should
be calibrated with downstream context assembly metrics rather than only
boundary F1.

### 8.4 Boundary Selection

Scoring and selection must be separate. A boundary score is evidence; selection
is a policy decision tied to downstream use.

Recommended policy:

```text
if score >= theta_high:
    split if minimum size is satisfied
elif theta_low <= score < theta_high:
    create provisional boundary or ask LLM verifier
else:
    continue active segment
```

Default starting values:

```text
theta_low:  0.45
theta_high: 0.70
target_segment_tokens: 300-1200
hard_max_segment_tokens: 2000-3000
min_segment_turns: 2 or 3
editable_horizon: latest 4-8 turns
freeze_delay: 2 user turns or 4 total turns
```

Two granularity modes should share the same scores but use different selection
policies:

```text
retrieval_mode
  cuts slightly finer so relevant context can be recalled precisely.

compression_mode
  cuts more conservatively so active work is not prematurely summarized away.
```

The stored segment should include both a contiguous span and optional thread
linking:

```text
segment_id: contiguous span in the conversation
thread_id: non-contiguous topic/task link for "return to previous topic"
```

This preserves chronological segments while still letting the IDE show that a
new segment continues an older thread.

### 8.5 LLM Verifier

The verifier only runs on ambiguous boundaries or high-value sessions. It must
not rewrite the conversation or return copied text. It receives indexed turns
around the candidate boundary and returns structured decision JSON:

```json
{
  "is_boundary": true,
  "confidence": 0.87,
  "old_topic": "semantic segmentation architecture",
  "new_topic": "evaluation metrics",
  "reason_type": "new_user_goal",
  "reason": "The new turn asks about evaluation rather than algorithm design."
}
```

Use schema-constrained output when the provider supports it. Store verifier
results as weak labels so a future lightweight scorer can be trained or
calibrated.

### 8.6 Segment Compaction and Fact Extraction

Once a segment is committed or frozen, run a segment compactor. This should
produce all enrichment artifacts in one call:

```text
segment summary
topic label
entities/tags
decisions
constraints
fact candidates
code refs/source refs
open tasks
```

Facts should first be written as `SemanticCandidate(kind="fact")`, not as
trusted facts. User confirmation or deterministic rules can promote them into
`SemanticBlock(block_type="fact")`.

Code conversations need a code-aware extraction policy:

```text
keep:
  final design decisions
  user constraints/preferences
  file paths, modules, symbols, interfaces
  bug status, test status, commit status
  config and environment facts

avoid:
  discarded hypotheses
  assistant process chatter
  stale intermediate mistakes
  investigation noise that is not reusable context
```

Fact supersession should be added before facts become heavily used:

```text
same object/path/entity + conflicting value -> candidate supersedes older fact
newer source date protects newer facts from older evidence
human-confirmed facts require explicit replacement or higher-confidence source
```

### 8.7 Indexes

Each segment should keep three representations:

```text
raw refs
  exact source atoms/messages/tool spans

summary
  compact text usable directly in context

index vectors/text
  retrieval representation for tags, BM25/FTS, optional embeddings
```

Do not store only summaries. Summaries are lossy. Do not store only embeddings.
Embeddings cannot be cited or inserted into the provider payload.

Minimum persistent model additions:

```python
SemanticUnit:
    unit_id: str
    session_id: str
    atom_ids: list[str]
    role_mix: str
    text_hash: str
    tokens: int
    embedding_ref: str | None
    metadata: dict

SegmentState:
    segment_id: str
    session_id: str
    start_unit_id: str
    end_unit_id: str
    status: "provisional" | "committed" | "frozen"
    thread_id: str | None
    topic_label: str
    boundary_confidence: float
    centroid_embedding_ref: str | None
    tail_embedding_ref: str | None
    tokens: int

SegmentEnrichment:
    segment_id: str
    content_hash: str
    summary_text: str
    tags: list[str]
    facts: list[str]
    source_refs: list[str]
    provider: str
    model: str
    status: "ready" | "stale" | "error"
```

The existing `segments` and `segment_atoms` tables can support a first version,
but richer status, thread, boundary confidence, and enrichment metadata will
need either new tables or JSON metadata columns.

### 8.8 Trigger and Cost Policy

LLM work should be tied to lifecycle events and budget policy:

```text
RequestEnd
  update units, compute boundary score, update provisional/committed segments

usage >= soft threshold
  prioritize segment compaction for older committed segments

HITL opens
  fill missing card metadata cheaply; queue missing summaries if useful

user expands a card/collection
  on-demand enrich the selected segment/card

hard threshold
  wait briefly for already-running enrichment, but avoid launching a large
  expensive batch in the request hot path
```

Cost controls:

```text
dedupe by segment content_hash + model_key
summarize/extract facts once per committed segment
skip LLM for tiny segments; use preview/source refs
cap concurrent compactions
respect daily/session budget
prefer cheap model for background enrichment
allow higher quality model only for explicit on-demand refinement
persist errors and do not retry aggressively
```

### 8.9 Downstream Assembly Use

The context assembler should consume segments in layers:

```text
1. system/developer/tool instructions
2. current active segment raw turns
3. recent committed segment summaries
4. retrieved historical segments
5. same-thread older segments
6. confirmed facts/preferences/project state
7. necessary tool/source evidence
```

This makes segmentation a context-control mechanism, not a cosmetic grouping
feature. It directly reduces irrelevant tokens and makes "Lost in the Middle"
style failures less likely by moving the most relevant information into
explicit, well-placed context.

### 8.10 Evaluation

Do not evaluate only boundary F1. The important product metric is whether
context assembly improves.

Track:

```text
boundary:
  window-tolerant F1, Pk, WindowDiff

granularity:
  boundary density, segment length distribution, over/under segmentation

segment quality:
  purity, coverage, human coherence rating, thread-link accuracy

context assembly:
  relevant-turn recall
  irrelevant-token ratio
  answer accuracy on session questions
  prompt token cost
  latency p50/p95
  boundary revision rate
```

The key metric for HITL is:

```text
Can the IDE show the user the right facts, summaries, tools, and sources before
they manually dig through raw history?
```

## 9. Retrieval Design

The context IDE needs a good "available context" panel. This should be powered
by retrieval, not by a hand-written active-topic classifier.

Borrow from virtual-context:

```text
Tag overlap: good for topic continuity and working set.
BM25/FTS: good for exact terms, file paths, symbols, commands.
Embedding: optional recall for semantic mismatch.
RRF: avoids comparing incompatible raw scores.
```

ctxpress v1 retrieval:

```text
Index text:
  card title
  gist
  summary text
  source paths
  source refs
  semantic fact text
  small preview

Query text:
  current user message
  recent user messages
  selected draft card titles
  file paths/symbols from current request

Signals:
  keyword/tag overlap
  SQLite FTS BM25
  optional embedding score

Fusion:
  RRF-style rank merge
```

Retrieval output:

```text
candidate cards
why matched
score/rank
suggested logical state: available / loaded / optional
```

Important: retrieval suggests available cards. It does not decide physical
payload. The compiler does that.

## 10. UI Shape

Keep the UI focused:

```text
╭─ Global Context Map ─────────────────────────────────────────────╮
│ Physical: [system][tools][msg0][summary-pack][current] ^cache    │
│ Draft: required facts 1.2k | loaded context 18k | optional 4k     │
├─ Available Context ──────┬─ Context Draft ───────┬─ Compile ─────┤
│ Facts(12) Summaries(6)   │ logical document      │ timeline      │
│ Tools(9) Sources(14)     │ add/remove/reorder    │ hints/errors  │
│ collection -> cards      │ required/optional     │ token/cache   │
╰──────────────────────────────────────────────────────────────────╯
```

### 10.1 Available Context

This panel uses progressive disclosure. The first level is a compact collection
list:

```text
Facts(12)
Summaries(6)
Tools(9)
Sources(14)
```

Selecting a collection opens a searchable list of concrete context cards:

```text
Facts -> fact cards
Summaries -> semantic summary cards
Tools -> tool call/result cards
Sources -> file/path/source-span cards
```

It should support:

```text
select collection
open card list
search
filter by type
sort by relevance / tokens / recency
load
load excerpt
load source-backed full message
add as required fact
keep available
```

### 10.2 Context Draft

This is the central editor.

It should look like a clean context document, not a table:

```text
Required Facts
Loaded Context
Optional Summaries
Unloaded
```

Each entry is a card row with concise metadata:

```text
title
kind
tokens
source
state
compiler status
```

### 10.3 Compile Panel

This panel shows what the compiler did:

```text
compiled tokens / window
cache impact
physical timeline
validation status
compiler hints
```

It is the user's confidence panel before release.

## 11. API and DTO Direction

The API should center on draft and compile, not block-level preview.

```text
GET  /_api/tui/hitl-context/{request_id}
POST /_api/tui/hitl-context/{request_id}/draft
POST /_api/tui/hitl-context/{request_id}/compile
POST /_api/tui/hitl-context/{request_id}/release
```

Possible DTOs:

```python
HitlContextIdeDto:
    request_id: str
    card_collections: list[CardCollectionDto]
    available_cards: list[ContextCardDto]
    draft: LogicalContextDraftDto
    compile_result: CompileResultDto
    global_map: GlobalContextMapDto

CardCollectionDto:
    collection_id: str
    kind: "facts" | "summaries" | "tools" | "sources"
    title: str
    count: int
    loaded_count: int
    issue_count: int
    total_tokens: int

ContextCardDto:
    card_id: str
    collection_id: str
    kind: str
    title: str
    text_preview: str
    source_refs: list[str]
    backing_atom_ids: list[str]
    tokens_full: int
    tokens_summary: int | None
    state: str
    retrieval: RetrievalExplanationDto | None

LogicalContextDraftDto:
    draft_id: str
    request_id: str
    base_request_id: str
    mode: str
    selections: list[DraftSelectionDto]
    constraints: dict

DraftSelectionDto:
    selection_id: str
    card_id: str
    card_kind: str
    action: str
    representation: str | None
    priority: str
    source_refs: list[str]

CompileResultDto:
    status: str
    token_summary: dict
    budget_estimate: BudgetEstimateDto
    cache_impact: dict
    physical_timeline: list[dict]
    card_results: list[dict]
    hints: list[dict]
    preview_payload: dict | None

BudgetEstimateDto:
    target_tokens: int
    minimum_safe_tokens: int
    selected_context_tokens: int
    remaining_tokens: int
    overflow_tokens: int
    estimate_state: "live" | "compiled"
    largest_selected_cards: list[dict]
```

Existing `Recipe` remains a compatibility subset. Existing `block_levels` can
still be produced by the compiler, but the UI should stop treating it as the
primary user-facing model.

## 12. Implementation Phases

### Phase 1: Context Cards and Draft Read Model

Goal: replace the long block table with context cards and a logical draft.

Backend:

```text
Build ContextCardDto from atoms, compact groups, summaries, semantic blocks.
Build initial LogicalContextDraft from the current proposed recipe.
Expose read-only compile result using current apply_recipe/materializer path.
```

TUI:

```text
Available Context panel
Context Draft panel
Compile panel with token/cache summary
No full rewrite of release path yet
```

### Phase 2: Online Segmentation Read Model

Goal: stop treating segmentation as full conversation regeneration.

Backend:

```text
Introduce semantic unit/exchange builder on top of atoms.
Add boundary feature extraction and deterministic boundary scorer.
Add adaptive boundary selector with provisional/committed/frozen states.
Persist segment status, confidence, token counts, and optional thread_id.
Keep existing fallback Segmenter for migration and recovery.
```

TUI:

```text
Summary collections can distinguish provisional, committed, and ready cards.
Show missing/pending summary status without blocking the editor.
```

### Phase 3: Segment Enrichment and Fact Candidates

Goal: produce useful Summary and Fact Cards before the user edits the draft.

Backend:

```text
Extend SummaryScheduler into segment-level enrichment work.
Run summary + fact extraction together for committed/frozen segments.
Write segment summaries as summary artifacts.
Write extracted facts as SemanticCandidate(kind="fact").
Deduplicate by segment content_hash + model_key.
Respect eager/on-demand budget and concurrency caps.
```

TUI:

```text
Facts collection shows generated candidates separately from confirmed facts.
Summary cards show pending/ready/stale enrichment state.
Card details show source refs and confidence.
```

### Phase 4: Retrieval-backed Available Context

Goal: stop hand-authoring active-topic rules.

Backend:

```text
Add SQLite FTS/BM25 or equivalent search over cards.
Add tag/keyword overlap.
Add optional embedding hook later.
Return retrieval explanations.
```

TUI:

```text
Search cards.
Sort by relevance/tokens/recency.
Load selected card into draft.
Unload selected draft card.
```

### Phase 5: Realtime Compiler

Goal: make compile the main loop.

Backend:

```text
Implement compile_logical_draft().
Choose physical depth and placement.
Validate provider schema.
Return physical timeline and compiler hints.
```

TUI:

```text
Every draft edit triggers compile preview.
Release is enabled/blocked by compile status.
Compiler hints become visible and actionable.
```

### Phase 6: Full AssemblyPlan Plumbing

Goal: align architecture with documentation.

Backend:

```text
LogicalContextDraft maps to AssemblyPlan.
CompileResult maps to MaterializedPayload.
Proxy forwards materialize_plan_payload output.
Persist AssemblyPlan and MaterializedPayload metadata.
```

TUI:

```text
Release approved draft.
Inspector/rewrite view reads materialized metadata.
```

### Phase 7: IDE Polish

Goal: make the experience feel like a real context IDE.

```text
keyboard-first load/unload
search command palette
compiler quick fixes
source peek
physical timeline diff
draft history
```

## 13. Non-goals

Do not do these in the first redesign:

```text
Do not ask the user to edit provider JSON.
Do not make bucket dashboards the central experience.
Do not make users manually choose depth for every block.
Do not let retrieval decide final payload placement.
Do not call LLM from the compiler.
Do not hide compiler errors behind a generic failed state.
```

## 14. Success Criteria

The redesign succeeds when the user can say:

```text
I know what facts are currently in the draft.
I know which summaries, tools, and source-backed messages are loaded.
I can search and load missing context.
I can unload noisy context.
I can see how ctxpress compiled my logical draft into a physical payload.
I understand why compile failed and how to fix it.
```

The desired product feeling is:

```text
This is not a depth editor.
This is an IDE for the model's context.
```
