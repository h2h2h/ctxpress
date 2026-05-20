# ctxpress Memory Retrieval And Assembly Architecture

> Status: draft for refactor discussion, created 2026-05-20.
>
> Purpose: 固化下一轮重构的共同架构图。核心方向是先建立 without HITL
> 也完整可用的 `memory -> retrieval -> assembly -> materialization` 主链路，
> 再让 HITL 成为同一条链路上的可编辑中断点。

## 1. Core Thesis

ctxpress 后续不应把 HITL 作为主架构本身。HITL 应该是自动记忆检索与上下文
组装 pipeline 的可视化、可编辑外壳。

```text
Auto 是默认执行器。
HITL 是同一个执行器的可编辑中断点。
Inspector 是同一个执行器的可解释 trace。
```

因此，`AssemblyPlan` / draft 不只属于 HITL。without HITL 时，系统生成 draft
并由 AutoPolicy 自动确认；HITL 时，系统生成同一份 draft，并让用户通过 Cards
修改后再确认。

## 2. End-To-End Pipeline

```mermaid
flowchart TD
  Client["Client Request<br/>Claude Code / OpenCode / SDK"] --> Proxy["Proxy Transport<br/>format detection + transparent forwarding guard"]

  Proxy --> Obs["Observation Layer<br/>raw request/response facts<br/>PayloadAnalysis<br/>SourceRef / SourceSpan"]

  Obs --> Seg["Dynamic Event Segmentation<br/>topic / intent boundary detection<br/>event lifecycle update"]

  Seg --> Mem["Memory Construction<br/>MemoryEvent repository"]

  Mem --> Retrieve["Retrieval<br/>query understanding<br/>anchor scan<br/>interval expansion<br/>candidate rerank"]

  Retrieve --> Planner["Draft Planner<br/>candidate set -> AssemblyPlan<br/>depth + placement + rationale"]

  Planner --> Decision{"Execution Mode"}

  Decision -->|without HITL| Auto["AutoPolicy<br/>validate + accept draft"]
  Decision -->|HITL enabled / triggered| Hitl["HITL Editor<br/>Cards view of draft<br/>human edits depth / include / pin / omit"]

  Auto --> Mat["Deterministic Materializer<br/>AssemblyPlan + raw payload<br/>provider-valid payload"]
  Hitl --> Mat

  Mat --> Upstream["Upstream LLM Provider"]
  Upstream --> Proxy

  Obs -.trace.-> Inspector["Inspector<br/>wire view + memory trace<br/>retrieval trace<br/>assembly trace<br/>rewrite/materialization trace"]
  Seg -.trace.-> Inspector
  Mem -.trace.-> Inspector
  Retrieve -.trace.-> Inspector
  Planner -.trace.-> Inspector
  Mat -.trace.-> Inspector
```

## 3. Memory Model

底层记忆单元应以 event 为中心。Cards 不是底层记忆架构本体，而是面向 Auto
planner 与 HITL UI 的可组装投影。

```mermaid
flowchart TD
  Raw["Layer 0 Raw Source<br/>raw request / response<br/>provider payload<br/>SourceSpan"]

  Raw --> Atom["Atomic Block<br/>deterministic atom<br/>source refs<br/>token estimate"]

  Atom --> Event["MemoryEvent<br/>dynamic event interval<br/>stable event id<br/>time range / turn range"]

  Event --> Boundary["Boundary Anchor<br/>topic/intent transition<br/>coarse retrieval index"]
  Event --> Summary["Event Summary<br/>keywords / gist<br/>fine retrieval index"]
  Event --> Facts["Structured Facts<br/>LLM or human confirmed<br/>lifecycle + provenance"]
  Event --> Tools["Tool Clusters<br/>provider-safe tool chains"]
  Event --> Sources["Source Spans<br/>raw evidence pointers"]
  Event --> RawContext["Raw Event Context<br/>recoverable full text"]

  Boundary --> Cards["Cards View"]
  Summary --> Cards
  Facts --> Cards
  Tools --> Cards
  Sources --> Cards
  RawContext --> Cards

  Cards --> FactCard["Fact Card"]
  Cards --> SegmentCard["Segment/Event Card"]
  Cards --> ToolCard["ToolCluster Card"]
  Cards --> SourceCard["SourceSpan Card"]
```

## 4. Retrieval To Assembly

Retrieval 负责回答“哪些记忆相关”。Assembly 负责回答“这些记忆以什么形态进入
本轮请求”。

```mermaid
flowchart LR
  Query["Current User Message<br/>+ recent context"] --> QRep["Query Representation<br/>tags / BM25 terms / embedding<br/>task lineage / path hints"]

  QRep --> Anchor["Stage 1: Anchor Retrieval<br/>boundary anchor similarity<br/>top-k MemoryEvents"]

  Anchor --> Expand["Stage 2: Interval Expansion<br/>neighbor events<br/>same task lineage<br/>same tool/source chains"]

  Expand --> Rerank["Stage 3: Candidate Rerank<br/>event summary similarity<br/>fact match<br/>source/path match<br/>tool relevance"]

  Rerank --> Candidates["CandidateSet<br/>cards + scores + evidence"]

  Candidates --> Options["Depth Options<br/>full / summary / preview<br/>metadata / stub / omit"]

  Options --> Plan["AssemblyPlan<br/>selected items<br/>depth<br/>placement<br/>cache risk<br/>rationale"]
```

Runtime consistency rule:

```text
If the current request does not need retrieval, ctxpress may forward without
waiting for prior enrichment jobs.

If the current request enters retrieval, ctxpress must wait until prior turns have
the minimum retrieval index available: canonical turn, MemoryEvent assignment,
event summary/index text, and card indexes required by the active retriever.
```

Query representation should start narrow:

```text
V1 required:
  current user message embedding

Optional later signals:
  explicit file paths / symbols when they are directly present in the user message
  lexical/FTS terms derived from the user message text
```

Do not invent path hints from assistant-side reasoning during retrieval. If a
path/symbol hint is used, it must be directly observed in the current user
message or already stored as structured memory metadata.

## 5. Auto And HITL Share The Same Draft

```mermaid
flowchart TD
  Plan["Draft AssemblyPlan"] --> AutoGate{"Need Human Review?"}

  AutoGate -->|no| AutoApply["Auto Apply<br/>policy accepts draft<br/>record decision trace"]
  AutoGate -->|yes| Review["HITL Review<br/>render cards from plan candidates"]

  Review --> UserEdit["User Edits<br/>include / remove<br/>depth<br/>pin<br/>omit"]
  UserEdit --> Approved["Approved AssemblyPlan"]

  AutoApply --> Compile["Materialize"]
  Approved --> Compile

  Compile --> Valid{"Provider Valid?"}
  Valid -->|yes| Send["Forward Materialized Payload"]
  Valid -->|no| Fallback["Fallback Policy<br/>conservative plan or fallback_transparent"]
  Fallback --> Send
```

## 6. Assembly Responsibilities

Assembly should remain deterministic on the request path. It consumes retrieval
scores and existing artifacts; it does not call an LLM.

The default Auto assembly policy should stay close to the virtual-context style:
sort all retrieved cards by relevance, then solve a bounded-window greedy fill
problem. Avoid a large hand-written intent rule system in the request path.

```text
Retrieval decides relevance.
Assembly greedily chooses representation under budget.
Materializer enforces provider validity.
Inspector explains every decision.
```

Initial Assembly inputs:

```text
candidate_id
candidate_kind
retrieval_score
confidence
source_refs
token_cost_by_depth
available_depths
summary_status
raw_state
cache_risk
recency
provider_safety
```

Initial Assembly outputs:

```text
AssemblyPlan
AssemblyItem[]
RecipeCompat
MaterializedPayload metadata
DecisionTrace for Inspector
```

Default greedy procedure:

```text
1. Reserve protected budget:
   system, tools, current user message, recent protected turns, provider safety overhead.

2. Sort retrieved cards by retrieval_score descending.

3. For each card, try that card type's allowed representations from richest to cheapest.

4. Pick the richest representation that fits the remaining budget and is provider-safe.

5. Continue until no remaining card can fit.

6. Materialize and validate. If validation fails, retry with cheaper representations or
   fallback_transparent.
```

Priority is therefore mostly encoded in retrieval ranking, not in assembly rules:

```text
higher score cards should get richer representations first;
lower score cards are downgraded or omitted as budget tightens.
```

Assembly may still enforce hard constraints, but these should remain few:

```text
protected provider prefix is not rewritten;
current user message remains full;
tool_use / tool_result chains are not broken;
raw-unavailable content cannot be rendered as full;
summary depth requires a ready or explicitly accepted summary.
```

Allowed depth candidates are card-type specific:

| Card kind | Richest-to-cheapest representations |
|---|---|
| `event` / `segment` | `full -> summary -> preview -> stub -> omit` |
| `fact` | `full -> stub -> omit` |
| `source_span` | `full -> preview -> stub -> omit` |
| `tool_cluster` | `full -> stub -> omit` |
| `atom` compatibility view | `full -> summary -> preview -> metadata -> stub -> omit` |

`tool_cluster` does not have `summary` in the default Auto assembly policy. If a
tool chain is highly relevant but too expensive for `full`, it should fall back
to a recoverable stub rather than a synthetic summary.

## 7. Inspector Role

Inspector should evolve from “raw payload viewer” into a pipeline debugger:

```text
wire view
raw source refs
event segmentation view
memory artifacts view
retrieval trace
candidate scores
assembly plan
depth and placement rationale
materialized diff
fallback reason
```

This makes without-HITL behavior inspectable, and makes HITL a natural extension
of the same trace rather than a separate product surface.

## 8. Refactor Implication

The next implementation discussion should split current `web/routes.py`,
`proxy/server.py`, and HITL helpers around this pipeline:

```text
memory construction adapters
retrieval service
assembly planner
materialization service
inspector trace DTO
HITL card projection
```

Compatibility constraint:

```text
Recipe.block_levels remains atom_id keyed while Recipe is the compatibility layer.
Cards may be event/semantic/tool/source views, but they must resolve to atom/source refs
before materialization.
```
