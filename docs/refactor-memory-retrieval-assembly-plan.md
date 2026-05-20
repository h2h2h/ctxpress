# ctxpress 记忆检索与上下文组装重构方案

> Status: review draft, 2026-05-20.
>
> Purpose: 本文用于审阅下一轮 ctxpress 重构方向。重点是把 without HITL
> 的自动记忆管理主链路补齐，并让 HITL 成为同一条链路上的可编辑中断点，
> 而不是让 HITL 承担系统核心智能。

## 1. 背景问题

当前 ctxpress 已经有透明代理、Inspector、Atom、Segment、Summary、Fact、
Cards、HITL Context IDE 和 Materializer 等组件，但整体链路仍偏散：

```text
动态事件分割
-> 记忆系统构建
-> 记忆检索
-> 上下文组装
-> provider payload materialization
```

这条主 pipeline 还没有成为一等公民。过去实现较重视 HITL 的用户可编辑体验，
但 without HITL 时，系统仍缺少一套完整、可解释、可自动执行的上下文管理方案。

重构目标不是删除 HITL，而是重新定位 HITL：

```text
Auto 是默认执行器。
HITL 是同一个执行器的可编辑中断点。
Inspector 是同一个执行器的可解释 trace。
```

## 2. 总体架构结论

后续 ctxpress 应采用一条统一 pipeline：

```text
Observation
-> Canonicalization
-> Dynamic Event Segmentation
-> Memory Construction
-> Retrieval
-> Draft AssemblyPlan
-> Auto 或 HITL
-> Deterministic Materialization
```

without HITL 时，系统行为应类似 virtual-context 和 ES-Mem：

```text
current user message
-> retrieve relevant memory
-> assemble context under window budget
-> materialize payload
-> forward upstream
```

HITL 时，系统不另起一套逻辑，而是在同一条链路中暂停：

```text
current user message
-> retrieve relevant memory
-> build draft AssemblyPlan
-> show Cards view to user
-> user edits draft
-> materialize payload
-> forward upstream
```

核心原则：

```text
Retrieval decides relevance.
Assembly greedily chooses representation under budget.
Materializer enforces provider validity.
Inspector explains every decision.
```

## 3. 核心架构图

```mermaid
flowchart TD
  Client["Client Request<br/>Claude Code / OpenCode / SDK"] --> Proxy["Proxy Transport<br/>format detection + transparent guard"]

  Proxy --> Obs["Observation<br/>raw request/response facts<br/>PayloadAnalysis<br/>SourceRef / SourceSpan"]

  Obs --> Canon["Canonicalization<br/>extract new conversation progress<br/>CanonicalTurn"]

  Canon --> Seg["Dynamic Event Segmentation<br/>topic coherence<br/>intent boundary refinement"]

  Seg --> Mem["Memory Construction<br/>MemoryEvent repository<br/>summary / facts / tools / sources"]

  Mem --> Retrieve["Retrieval<br/>user message embedding<br/>MemoryEvent recall<br/>Card expansion + rerank"]

  Retrieve --> Planner["Draft Planner<br/>ranked Cards -> AssemblyPlan"]

  Planner --> Mode{"Execution Mode"}

  Mode -->|without HITL| Auto["AutoPolicy<br/>accept draft"]
  Mode -->|HITL enabled / triggered| Hitl["HITL Editor<br/>Cards view<br/>human edits draft"]

  Auto --> Mat["Deterministic Materializer<br/>provider-valid payload"]
  Hitl --> Mat

  Mat --> Upstream["Upstream LLM Provider"]
  Upstream --> Proxy

  Obs -.trace.-> Inspector["Inspector<br/>pipeline debugger"]
  Canon -.trace.-> Inspector
  Seg -.trace.-> Inspector
  Mem -.trace.-> Inspector
  Retrieve -.trace.-> Inspector
  Planner -.trace.-> Inspector
  Mat -.trace.-> Inspector
```

## 4. 单位定义

ctxpress 不应只有一个 `turn` 概念。建议分成三层单位：

```text
Raw Source Unit
  原始来源单位。来自 provider payload、request、response、tool output。

CanonicalTurn
  记忆构建输入单位。表示一次用户意图推进及其 assistant/tool 结果。

MemoryEvent
  检索和组装的核心记忆单位。由一个或多个 CanonicalTurn 动态组成。
```

再往上是 Card：

```text
Card
  MemoryEvent 的可组装投影。
  面向 Auto Assembly 和 HITL UI。
```

一句话：

```text
CanonicalTurn 是记忆构建输入粒度。
MemoryEvent 是检索核心粒度。
Card 是组装和 HITL 操作粒度。
```

## 5. Memory Model

底层记忆应以 `MemoryEvent` 为中心，而不是直接以 Cards 为中心。

```mermaid
flowchart TD
  Raw["Layer 0 Raw Source<br/>raw request / response<br/>SourceSpan"]
  Raw --> Turn["CanonicalTurn<br/>user intent + assistant response<br/>tool_use/tool_result chain"]
  Turn --> Event["MemoryEvent<br/>dynamic event interval"]

  Event --> Boundary["Boundary Anchor<br/>topic/intent transition<br/>coarse retrieval index"]
  Event --> Summary["Event Summary<br/>topic / keywords / gist<br/>fine retrieval index"]
  Event --> Facts["Fact Signals / Facts<br/>structured facts and decisions"]
  Event --> Tools["Tool Clusters<br/>provider-safe tool chains"]
  Event --> Sources["Source Spans<br/>raw evidence pointers"]
  Event --> RawContext["Raw Event Context<br/>recoverable full text"]

  Boundary --> Cards["Cards View"]
  Summary --> Cards
  Facts --> Cards
  Tools --> Cards
  Sources --> Cards
  RawContext --> Cards

  Cards --> SegmentCard["Segment/Event Card"]
  Cards --> FactCard["Fact Card"]
  Cards --> ToolCard["ToolCluster Card"]
  Cards --> SourceCard["SourceSpan Card"]
```

每个 `MemoryEvent` 下挂：

```text
Boundary Anchor
  描述事件之间的转变，用于粗粒度检索。

Event Summary
  描述事件内部内容，用于细粒度检索和展示。

Facts
  稳定结论、约束、决定。可以来自 LLM structured extraction 或 human confirmation。

Tool Clusters
  一组 provider-safe 的工具调用链。

Source Spans
  指向原始上下文的证据片段。

Raw Event Context
  原始完整上下文，保证可恢复。
```

Card 不是底层记忆本身，而是这些记忆资产的可组装视图。

### 5.1 Card Model 对齐

当前实现里的 `Card` 主要是 HITL Context IDE 的 DTO，而不是持久化记忆单元。
代码中对应 `ContextCardDto`，由 `build_context_cards()` 从当前 review request
附近的 facts、segments、tool clusters、source spans 临时构造出来。TUI 通过
`card_id` 选择卡片，形成 `DraftSelection`；compiler 再把选择解析成
`ResolvedCard`，决定它最终进入 manifest，还是保留原始 atoms。

目标架构里应保留 Card，但要把它重新定义得更精确：

```text
MemoryEvent
  持久、可检索的记忆事件。
  负责表达“这段历史发生了什么”。

Card
  从 MemoryEvent 资产投影出来的可组装候选项。
  负责表达“这段记忆可以怎样被放回当前上下文”。
```

因此，二者不是并列关系：

```text
CanonicalTurn -> MemoryEvent -> Card -> AssemblyItem
```

`MemoryEvent` 是 retrieval 的粗粒度召回对象。`Card` 是 retrieval 召回之后
展开出来的细粒度候选对象，也是 Auto Assembly 和 HITL 共同消费的操作单位。

建议保留四类 Card，但每类 Card 必须明确自己投影的记忆资产：

| Card kind | 来自 MemoryEvent 的资产 | 语义 | 默认可用深度 |
| --- | --- | --- | --- |
| `segment` / `event` | Event Summary + Raw Event Context | 整个事件或事件片段 | `full -> summary -> preview -> stub -> omit` |
| `fact` | Facts / Fact Signals | 稳定结论、约束、决定 | `full -> stub -> omit` |
| `tool_cluster` | Tool Clusters | 一条 provider-safe 工具调用链 | `full -> stub -> omit` |
| `source_span` | Source Spans | 原始证据片段 | `full -> preview -> stub -> omit` |

这里的 `full` 不是全局同义词，而是 Card-specific：

```text
segment full      = 该事件对应的原始上下文。
fact full         = 完整 fact 文本和必要 provenance。
tool_cluster full = 完整工具调用链，不能只放半条链。
source_span full  = 原始证据 span。
```

Card 在新架构中的使用位置：

```text
1. Memory Construction
   生成 MemoryEvent 及其 summary、facts、tool clusters、source spans。

2. Card Projection
   把一个或多个 MemoryEvent 的资产投影为候选 Cards。

3. Retrieval
   先召回 MemoryEvent，再展开 Cards，并给每张 Card 附上 retrieval_score。

4. Auto Assembly
   按 retrieval_score 排序，把 Cards 转成有限窗口下的贪心填充问题。

5. HITL
   展示同一批 Cards，让用户修改 include/remove/depth。

6. Inspector
   解释每张 Card 来自哪个 MemoryEvent、为什么被召回、为什么使用某个 depth。
```

这也意味着：Card 可以缓存和索引，但它不应该成为系统唯一的记忆事实来源。
如果 Card 的展示形态、depth 或 UI 字段变化，底层 `MemoryEvent` 不应因此失真。

## 6. 新对话运行流程示例

### T1

用户发送：

```text
先熟悉 ctxpress 项目，之后我们讨论重构计划
```

流程：

```text
1. 客户端请求进入 proxy。
2. 原始 payload 进入 Observation。
3. 对 request 进行 Canonicalization，提取 CanonicalTurn T1 的 user side。
4. 由于未达到上下文管理阈值，例如 turn < 2，直接 transparent forward 完整 payload。
5. 收到 upstream response 后，对 response 进行 Canonicalization。
6. 返回原始 response 给客户端。
7. 后台任务启动：
   - T1 summary extraction，参考 ES-Mem 的 event summary 思路。
   - fact signals extraction，参考 virtual-context 的 fact extraction 思路。
   - tool clusters indexing。
   - source spans indexing。
8. 因为是第一轮，不触发主题一致性检测。
9. 自动创建 MemoryEvent E1，并把 T1 归入 E1。
10. 更新 E1 的 summary、facts、tool clusters、source spans 索引。
```

### T2

用户发送：

```text
without HITL 时 Assembly 怎么决定放什么、放多深、放哪里？
```

流程：

```text
1. 如果本轮仍不需要 retrieval，则可以不等待 T1 的 enrichment 完成。
2. request 进入 Observation 和 Canonicalization。
3. 由于仍未达到上下文管理阈值，例如 turn <= 2，直接 transparent forward 完整 payload。
4. 收到 response 后进行 Canonicalization，并返回原始 response。
5. 后台任务启动：
   - T2 summary extraction。
   - T2 fact signals extraction。
   - 使用 ES-Mem 的循环提取策略：当前 turn topic/summary 可参考前一轮 topic/summary。
6. 此时触发主题一致性检测：
   - 先计算 T1/T2 topic coherence。
   - 如果语义耦合度低，再启动 LLM intent boundary refinement。
7. 根据边界结果：
   - 若 T2 延续 T1，则 T2 归入 E1，并更新 E1。
   - 若 T2 开启新主题，则关闭 E1，创建 E2，并把 T2 归入 E2。
8. 更新相关 MemoryEvent 的 summary、facts、tool clusters、source spans。
```

### T3

当下一轮请求到来并触发上下文管理：

```text
1. 当前请求需要 retrieval。
2. ctxpress 必须等待 prior turns 的最低可用检索索引完成。
3. 当前 user message 做 embedding。
4. 粗粒度检索 MemoryEvent。
5. 展开命中的事件区间。
6. 从事件中展开 Cards。
7. Cards 按相似度和检索分数排序。
8. Assembly 在有限窗口下做 greedy fill。
9. Materializer 生成 provider-valid payload。
10. Forward upstream。
```

## 7. 阻塞与一致性规则

需要收紧一致性边界：

```text
只有当当前请求不需要 retrieval 时，才允许不等待 prior enrichment jobs。

一旦当前请求进入 retrieval，就必须等待 prior turns 具备最低可用检索索引。
```

最低可用检索索引包括：

```text
CanonicalTurn 已落库。
MemoryEvent assignment 已完成。
event summary / index text 已可用。
active retriever 所需的 card indexes 已可用。
```

这意味着：

```text
Canonical index 强一致。
Retrieval index 在 retrieval 前必须补齐。
Assembly 只消费已经 ready 的 artifacts。
```

## 8. Retrieval 方案

ctxpress 的 Retrieve 方案应定义为：

```text
Event-anchored retrieval
-> Card expansion
-> ranked CandidateSet
```

它不直接产出 prompt 文本，而是产出可供 Assembly 使用的候选集。

### 8.1 V1 Query Representation

V1 先保持简单：

```text
current user message embedding
```

后续可选增强：

```text
explicit file paths / symbols
  仅当路径或符号直接出现在当前 user message 中。

lexical / FTS terms
  直接从当前 user message 文本派生。

structured memory metadata
  例如已存储的 source path、symbol、tool name、task lineage。
```

禁止在 retrieval 阶段临场“猜测”路径或符号 hint。若使用 path/symbol hint，
它必须来自当前 user message 的显式文本，或已存储的结构化 memory metadata。

### 8.2 Retrieval Stages

```mermaid
flowchart LR
  Query["Current User Message"] --> Embed["User Message Embedding"]

  Embed --> EventRecall["Stage 1<br/>MemoryEvent Recall<br/>boundary / summary index"]

  EventRecall --> Expand["Stage 2<br/>Event Interval Expansion<br/>neighbor events<br/>same event relations"]

  Expand --> CardRecall["Stage 3<br/>Card Expansion<br/>segment / fact / tool / source cards"]

  CardRecall --> Rerank["Stage 4<br/>Card Rerank<br/>similarity score"]

  Rerank --> Candidates["Ranked CandidateSet"]
```

输出对象：

```text
RetrievalCandidate
  candidate_id
  card_kind
  memory_event_id
  retrieval_score
  score_breakdown
  source_refs
  resolved_atom_ids
  available_depths
  token_cost_by_depth
  summary_status
  raw_state
```

核心边界：

```text
virtual-context 检索 tags / summaries。
ES-Mem 检索 event boundaries。
ctxpress 应检索 MemoryEvent，并把结果投影成可组装 Cards。
```

## 9. Assembly 方案

Assembly 不做复杂 intent rule system。重要性主要由 Retrieval 的 score 决定。

默认策略应接近 virtual-context：

```text
将所有召回的 Cards 按相似度和 retrieval_score 排序，
然后转换为有限上下文窗口下的 greedy fill 问题。
```

### 9.1 Greedy Fill

```text
1. 预留 protected budget：
   system、tools、current user message、recent protected turns、provider safety overhead。

2. 将 retrieved cards 按 retrieval_score 从高到低排序。

3. 对每个 card，按该 card 类型允许的 depth 从 richest 到 cheapest 尝试。

4. 选择预算内能放下，且 provider-safe 的最高 depth。

5. 继续处理后续 cards，直到没有 card 能放入剩余预算。

6. materialize 并 validate。

7. 如果 validation 失败，降级相关 card 或 fallback_transparent。
```

一句话：

```text
优先级高的尽量 full。
放不下就降级。
优先级低的自然变成 stub 或 omit。
```

### 9.2 Card-Specific Depth

不同 Card 的可用 depth 不同：

| Card kind | Richest-to-cheapest representations |
|---|---|
| `event` / `segment` | `full -> summary -> preview -> stub -> omit` |
| `fact` | `full -> stub -> omit` |
| `source_span` | `full -> preview -> stub -> omit` |
| `tool_cluster` | `full -> stub -> omit` |
| `atom` compatibility view | `full -> summary -> preview -> metadata -> stub -> omit` |

特别约束：

```text
tool_cluster 默认没有 summary。
如果工具链很相关但 full 放不下，应降级为 recoverable stub，而不是 synthetic summary。
```

### 9.3 少量硬约束

Assembly 只保留少量硬约束：

```text
system/tools/provider protected prefix 不乱改。
current user message 保持 full。
tool_use / tool_result 链不能被拆坏。
raw-unavailable 不能渲染为 full。
summary depth 需要 ready summary，或用户显式接受。
```

其余重要性判断应尽量前置到 Retrieval score。

## 10. HITL 定位

HITL 不再是独立主链路，而是同一个 `Draft AssemblyPlan` 的可编辑中断点。

```mermaid
flowchart TD
  Plan["Draft AssemblyPlan"] --> Gate{"HITL Triggered?"}

  Gate -->|no| Auto["AutoPolicy Accepts Draft"]
  Gate -->|yes| UI["HITL Cards UI"]

  UI --> Edit["User Edits<br/>include / remove<br/>depth / pin / omit"]
  Edit --> Approved["Approved AssemblyPlan"]

  Auto --> Mat["Materialize"]
  Approved --> Mat
```

HITL UI 展示的 Cards 来自 Retrieval 和 Assembly 的候选集：

```text
Segment/Event Card
Fact Card
ToolCluster Card
SourceSpan Card
```

用户修改的是 draft，而不是 provider JSON。

## 11. Inspector 定位

Inspector 应从 raw payload viewer 演进为 pipeline debugger。

需要展示：

```text
wire view
canonical turn view
event segmentation result
memory artifacts
retrieval trace
candidate scores
assembly plan
depth selection result
placement result
materialized diff
fallback reason
```

这样 without HITL 的行为也能解释清楚：

```text
为什么召回这些 MemoryEvents？
为什么展开这些 Cards？
为什么这个 Card 是 full，而另一个是 stub？
为什么某个 tool cluster 被 omit？
materialized payload 和原始 payload 有何差异？
```

## 12. 与当前实现的映射

当前实现中已有一部分基础：

| 现有概念 | 新架构位置 |
|---|---|
| `RequestStart` / `RequestEnd` | Observation event |
| raw request body in SQLite | Layer 0 Raw Source |
| `Atom` | Raw source derived atomic unit |
| `Segment` / `CompactGroup` | MemoryEvent/Card predecessor |
| `SummaryScheduler` | Memory construction enrichment |
| `SemanticEnrichmentScheduler` | fact signals / semantic artifacts |
| `Recipe` | atom-keyed compatibility layer |
| `AssemblyPlan` | target draft plan |
| `MaterializedPayload` | deterministic materialization result |
| current HITL Cards | HITL UI projection, not bottom memory model |
| current Inspector routes | future pipeline debugger predecessor |

需要重构的重点模块：

```text
ctxpress/web/routes.py
  目前混合 route、DTO assembly、HITL adapter、conversation derivation。

ctxpress/proxy/server.py
  目前混合 proxy forwarding、auto rewrite、HITL hold、summary queue。

ctxpress/store/sqlite.py
  目前混合 schema、migration、artifact repository。

ctxpress/hitl/*
  保留 Context IDE，但重新定位为 AssemblyPlan 的 HITL editor。
```

## 13. 推荐重构阶段

### Phase A: 文档和接口冻结

```text
冻结 CanonicalTurn、MemoryEvent、RetrievalCandidate、AssemblyPlan trace DTO。
不改变 runtime 行为。
```

### Phase B: CanonicalTurn 和 MemoryEvent

```text
从 raw request/response 中形成 CanonicalTurn。
实现 MemoryEvent assignment。
先支持简单策略，再接入 ES-Mem 风格 topic coherence / boundary refinement。
```

### Phase C: Retrieval Service

```text
实现 current user message embedding -> MemoryEvent recall。
实现 event expansion -> Card candidate expansion。
输出 ranked CandidateSet 和 score trace。
```

### Phase D: Auto Assembly

```text
实现 virtual-context 风格 greedy fill。
支持 card-specific depth matrix。
输出 AssemblyPlan 和 materialization trace。
```

### Phase E: Inspector 升级

```text
新增 pipeline trace view。
展示 canonical、event、retrieval、assembly、materialization。
```

### Phase F: HITL 迁移

```text
让 HITL editor 消费同一份 AssemblyPlan / CandidateSet。
保留旧 block-level HITL 兼容层，直到新链路稳定。
```

## 14. 不变量

重构过程中必须保持：

```text
Transparent mode 默认不改 payload。
只有 auto/HITL rewrite 显式启用时才 materialize rewritten payload。
Layer 0 raw source 永远可恢复。
Recipe.block_levels 在兼容层继续保持 atom_id keyed。
Materializer 不调用 LLM。
Assembly request path 不调用 LLM。
Retrieval 进入时必须等待最低可用检索索引。
HITL 用户编辑 draft，不直接编辑 provider JSON。
Tool chains 不可被拆坏。
Inspector 必须解释 fallback 和 raw-unavailable 状态。
```

## 15. Open Questions

后续需要继续细化：

```text
1. CanonicalTurn 如何精确从重复 payload 中抽取新增内容？
2. MemoryEvent assignment 的最小可用策略是什么？
3. V1 embedding provider 是否作为可选配置，还是先用本地/静态 fallback？
4. Retrieval score 的计算字段和权重如何定义？
5. MemoryEvent 和 Card indexes 在 SQLite 中如何建表？
6. Inspector trace DTO 如何与 Web UI / TUI 共用？
7. 旧 Recipe / HITL route 的迁移期限如何安排？
```
