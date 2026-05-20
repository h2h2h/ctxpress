# ctxpress Memory / Retrieval / Assembly 重构实施计划

> Status: implementation plan draft, 2026-05-20.
>
> Scope: 后续代码重构应以本文为执行依据。本文承接：
>
> - `docs/refactor-memory-retrieval-assembly-plan.md`
> - `docs/memory-retrieval-assembly-architecture.md`
> - `docs/es-mem-algorithms-for-ctxpress.md`
>
> 目标是把 ctxpress 从 HITL-centric 的上下文编辑系统，重构为 without HITL
> 也完整可用的自动记忆检索与上下文组装系统；HITL 只是同一条链路上的可编辑中断点。

## 1. 重构目标

### 1.1 核心目标

重构后，ctxpress 应具备一条完整主链路：

```text
Observation
-> Canonicalization
-> Dynamic Event Segmentation
-> Memory Construction
-> Retrieval
-> Card Projection
-> AssemblyPlan
-> Auto / HITL
-> Deterministic Materialization
-> Upstream Provider
```

without HITL 时：

```text
current user message
-> retrieve relevant MemoryEvents
-> project Cards
-> greedy Assembly under window budget
-> materialize provider-valid payload
-> forward upstream
```

HITL 时：

```text
current user message
-> retrieve relevant MemoryEvents
-> project Cards
-> build same AssemblyPlan draft
-> user edits Cards / depth
-> materialize provider-valid payload
-> forward upstream
```

### 1.2 架构原则

```text
MemoryEvent 是持久记忆单元。
Card 是可组装投影，不是底层记忆本身。
Retrieval 负责相关性。
Assembly 负责在窗口预算内选择 depth。
Materializer 负责 provider-valid payload。
Inspector 负责解释每一步 trace。
```

### 1.3 非目标

本轮重构不做：

```text
1. 不重新设计所有 TUI 交互。
2. 不删除现有 HITL Context IDE。
3. 不把全部旧 Recipe / Atom / Segment 机制一次性推倒。
4. 不在 request path 上引入 LLM 做 Assembly 判断。
5. 不实现复杂多信号 retrieval。V1 以 current user message embedding 为主。
```

## 2. 目标对象分层

### 2.1 单位关系

```text
Raw Source Unit
  原始 provider payload、request、response、tool_use、tool_result、source span。

CanonicalTurn
  记忆构建输入单位。表示一次用户意图推进及其 assistant/tool 结果。

MemoryEvent
  动态事件分割后的持久记忆单元。由一个或多个 CanonicalTurn 组成。

Card
  从 MemoryEvent 资产投影出来的可组装候选项。

AssemblyItem
  Card 在某次请求中被选择后的具体放置结果，包括 depth、placement、token cost。
```

推荐关系：

```text
Raw Source Unit -> CanonicalTurn -> MemoryEvent -> Card -> AssemblyItem
```

### 2.2 MemoryEvent

`MemoryEvent` 是 retrieval 的核心召回单位。

建议字段：

```text
MemoryEvent
  event_id
  session_id
  conversation_id
  event_index
  start_turn_id
  end_turn_id
  start_ts
  end_ts
  status
  lifecycle_state
  summary_id
  boundary_anchor_id
  raw_context_ref_id
  created_at
  updated_at
```

状态建议：

```text
open
  当前正在追加 turns 的事件。

closed
  已确认边界，不再追加，除非发生修正。

provisional
  早期 turn 数不足或 enrichment 未完成，边界暂定。

superseded
  被后续 event split / merge 替代。
```

### 2.3 Card

Card 是 Assembly 和 HITL 共同使用的操作单位。

建议字段：

```text
Card
  card_id
  card_kind
  origin_event_id
  title
  preview_text
  full_text_ref
  source_refs[]
  backing_turn_ids[]
  backing_atom_ids[]
  available_depths[]
  token_cost_by_depth
  retrieval_score
  score_breakdown
  provenance
  state
```

四类 Card：

| Card kind | 来源 | 语义 | 默认 depth |
| --- | --- | --- | --- |
| `segment` / `event` | Event Summary + Raw Event Context | 整个事件或事件片段 | `full -> summary -> preview -> stub -> omit` |
| `fact` | Facts / Fact Signals | 稳定结论、约束、决定 | `full -> stub -> omit` |
| `tool_cluster` | Tool Clusters | 一条 provider-safe 工具调用链 | `full -> stub -> omit` |
| `source_span` | Source Spans | 原始证据片段 | `full -> preview -> stub -> omit` |

注意：`tool_cluster` 默认没有 `summary` depth。要么完整保留 provider-safe 工具链，
要么降级为可恢复 stub，要么 omit。

## 3. 目标模块划分

当前实现中，`proxy/server.py`、`web/routes.py`、`store/sqlite.py`、`hitl/*`
承载了过多职责。重构时建议先增加新模块，再逐步迁移调用点。

### 3.1 新增模块建议

```text
ctxpress/memory/
  models.py
  canonical_turns.py
  topic_signals.py
  segmentation.py
  events.py
  summaries.py
  facts.py
  tool_clusters.py
  source_spans.py
  repository.py

ctxpress/retrieval/
  models.py
  es_mem.py
  indexes.py
  candidate_set.py
  trace.py

ctxpress/assembly/
  models.py
  card_projection.py
  greedy.py
  materialization_plan.py
  trace.py

ctxpress/inspector/
  pipeline_trace.py
  memory_trace.py
  retrieval_trace.py
  assembly_trace.py
```

### 3.2 现有模块迁移方向

```text
ctxpress/hitl/cards.py
  短期保留。
  后续改为消费 assembly.card_projection 的结果，再转换成 ContextCardDto。

ctxpress/hitl/compiler.py
  短期保留。
  后续应只负责 HITL draft 到 AssemblyPlan 的编辑和编译，不再拥有独立上下文逻辑。

ctxpress/blocks/semantic_enrichment.py
  可以拆出 summary/fact enrichment，与 memory enrichment job 对齐。

ctxpress/store/sqlite.py
  逐步拆 repository，先增加 memory/retrieval 相关表和方法。

ctxpress/web/routes.py
  route 只做 DTO 转换，不再组装复杂业务逻辑。
```

## 4. 数据库与索引计划

### 4.1 新表建议

```text
canonical_turns
  turn_id
  session_id
  conversation_id
  request_id
  response_id
  turn_index
  user_text
  assistant_text
  tool_outline
  source_refs_json
  content_hash
  created_at

turn_topic_signals
  signal_id
  turn_id
  topic
  keywords_json
  topic_text
  embedding_ref
  extractor_model
  prompt_version
  content_hash
  created_at

memory_events
  event_id
  session_id
  conversation_id
  event_index
  start_turn_id
  end_turn_id
  status
  lifecycle_state
  summary_id
  boundary_anchor_id
  raw_context_ref_id
  created_at
  updated_at

memory_event_turns
  event_id
  turn_id
  position

boundary_candidates
  candidate_id
  session_id
  left_turn_id
  right_turn_id
  mi_score
  quantile_threshold
  state
  created_at

boundary_decisions
  decision_id
  candidate_id
  high_label
  high_prob
  low_label
  low_prob
  boundary_probability
  accepted
  model
  prompt_version
  created_at

boundary_anchors
  boundary_anchor_id
  from_event_id
  to_event_id
  text
  embedding_ref
  boundary_turn_ids_json
  model
  prompt_version
  created_at

event_summaries
  summary_id
  event_id
  text
  keywords_json
  embedding_ref
  summary_status
  model
  prompt_version
  content_hash
  created_at

raw_event_context_refs
  raw_context_ref_id
  event_id
  canonical_turn_ids_json
  source_refs_json
  atom_ids_json
  payload_refs_json
```

### 4.2 向量索引

V1 可以先不引入独立向量数据库，采用 sqlite 存 embedding refs + 内存/本地索引实现。
后续再抽象 `VectorIndex`。

需要两个主索引：

```text
boundary_anchor_index
  key = boundary_anchor_id
  vector = embedding(boundary_anchor.text)

event_summary_index
  key = event_id
  vector = embedding(event_summary.text)
```

可选后续索引：

```text
card_text_index
fact_text_index
source_span_index
tool_cluster_index
```

V1 retrieval 不依赖这些可选索引。

## 5. ES-Mem 算法落地

### 5.1 Turn Topic Signal

每个 `CanonicalTurn` 完成后，后台抽取：

```text
topic
keywords
topic_text
embedding(topic_text)
```

抽取输入应是 canonical 内容，不是完整 raw payload。

首轮默认创建第一个 `MemoryEvent`，不触发边界判断。

### 5.2 Topic Coherence 候选边界

对相邻 `TurnTopicSignal`：

```text
rho_t = PearsonCorrelation(h_t, h_{t+1})
MI_t  = -0.5 * log(max(eps, 1 - rho_t^2))
```

候选边界：

```text
C = { t | MI_t <= Quantile_0.35(MI) }
```

在线早期 turn 数不足时：

```text
turn_count < min_turns_for_quantile:
  不做最终边界确认，只记录 provisional candidate 或继续追加当前事件。
```

### 5.3 Intent-Aware Boundary Refinement

对候选边界 `t`：

```text
left_ctx  = turns[t-L+1 : t]
right_ctx = turns[t+1 : t+L]
L = 2
```

LLM 标签：

```text
positive:
  Topic_Intro
  Topic_Shift

negative:
  Detail_Elaborate
  Direct_Resp
```

确认边界：

```text
p_eb(t) >= 0.75
```

该步骤在后台 enrichment 中执行，不应在 Assembly request path 上临时调用 LLM。

### 5.4 Boundary Anchor

确认事件边界后，生成 `BoundaryAnchor`。

输入：

```text
previous_event_summary
current_event_summary
raw_boundary_context, L = 4
```

输出是描述“事件如何切换”的文本，不是事件内部摘要。

### 5.5 Event Summary

`EventSummary` 表示事件内部内容。

建议组成：

```text
event topic
event keywords
important user questions
assistant decisions / conclusions
tool/source outline
```

事件内新增 turn 后，需要刷新 open event summary。事件 close 后可冻结 summary，
除非发生 event split / merge。

## 6. Retrieval 详细计划

### 6.1 进入 Retrieval 前的阻塞规则

只有不需要 retrieval 的请求才允许不等待 enrichment。

```text
if request_does_not_need_retrieval:
  transparent forward, background jobs may continue

if request_enters_retrieval:
  wait until minimum retrieval index is available
```

最小 retrieval index：

```text
CanonicalTurn persisted
MemoryEvent assignment available
EventSummary available or accepted fallback
BoundaryAnchor available or accepted bootstrap/fallback anchor
Card projection source assets available
```

等待策略：

```text
short_wait_timeout_ms
if timeout:
  use last stable index or fallback transparent
  record trace
```

### 6.2 Query Representation

V1：

```text
query_text = current canonical user message
query_embedding = embedding(query_text)
```

不使用 LLM 生成 query rewrite，不使用 assistant 侧推理得到 path hints。

可选后续信号：

```text
explicit paths / symbols directly present in user message
lexical FTS terms from user message
structured memory metadata filters
```

### 6.3 Stage 1：BoundaryAnchor 粗召回

```text
S_bnd(q, i) = cosine(query_embedding, boundary_anchor_embedding_i)
anchor_top_k = 10
```

输出：

```text
AnchorHit
  boundary_anchor_id
  from_event_id
  to_event_id
  score_boundary
```

第一段事件没有前置 boundary 时，使用 bootstrap anchor 或 EventSummary fallback。

### 6.4 Stage 2：Interval Expansion

```text
w = 3
C = union({ event_j | abs(event_index_j - anchor_event_index) <= w })
```

候选 event 继承上下文分数：

```text
S_ctx(j) = max(score_boundary of covering anchors)
```

扩展必须限制在同一 conversation/session lineage 内。

### 6.5 Stage 3：EventSummary Rerank

```text
S_sum(q, j) = cosine(query_embedding, event_summary_embedding_j)
event_score = alpha * S_sum + (1 - alpha) * S_ctx
alpha = 0.70
event_top_k = 10
```

输出：

```text
RetrievedMemoryEvent
  event_id
  rank
  event_score
  score_boundary
  score_summary
  generating_anchor_ids[]
  expansion_distance
```

### 6.6 Card Projection

对 top-K MemoryEvents 投影：

```text
MemoryEvent
-> event/segment card
-> fact cards
-> tool_cluster cards
-> source_span cards
```

V1：

```text
card_score = event_score
```

后续可增加：

```text
asset-local similarity
fact confidence
human pin boost
source recency
tool/source dependency boost
```

### 6.7 CandidateSet

Retrieval 最终输出：

```text
CandidateSet
  request_id
  query_text_hash
  query_embedding_model
  retrieved_events[]
  candidate_cards[]
  retrieval_trace
```

Retrieval 不输出最终上下文，不决定 depth，不调用 materializer。

## 7. Assembly 详细计划

### 7.1 输入

```text
CandidateSet
  candidate_cards sorted by retrieval_score

Budget
  context_window
  reserved_provider_tokens
  reserved_current_user_tokens
  reserved_recent_context_tokens
  safety_margin
```

### 7.2 Depth 矩阵

| Card kind | depth order |
| --- | --- |
| `segment` / `event` | `full -> summary -> preview -> stub -> omit` |
| `fact` | `full -> stub -> omit` |
| `tool_cluster` | `full -> stub -> omit` |
| `source_span` | `full -> preview -> stub -> omit` |
| legacy `atom` | `full -> summary -> preview -> metadata -> stub -> omit` |

### 7.3 贪心算法

```text
1. Reserve protected budget:
   system prompt, tool definitions, current user message, provider overhead,
   current request must-keep context.

2. Sort candidate cards by retrieval_score desc.

3. For each card:
   try allowed depths from richest to cheapest.

4. Pick the richest depth that:
   fits remaining budget
   is provider-safe
   has required source available
   does not break tool chain integrity

5. If no depth fits, omit.

6. Generate AssemblyPlan and DecisionTrace.

7. Materialize and validate.

8. If validation fails:
   retry with cheaper depths or fallback transparent.
```

### 7.4 输出

```text
AssemblyPlan
  plan_id
  request_id
  mode
  items[]
  budget
  decision_trace
  materialization_policy

AssemblyItem
  card_id
  card_kind
  depth
  placement
  token_cost
  reason
  source_refs[]
```

`reason` 不应来自 LLM 推理。它应是 deterministic trace，例如：

```text
selected because retrieval_score rank=1 and full fits budget
downgraded from full to summary because full exceeded remaining budget
omitted because no available depth fits remaining budget
tool_cluster kept full because partial tool chains are invalid
```

## 8. Auto 与 HITL 统一

### 8.1 Auto Path

without HITL：

```text
CandidateSet
-> Greedy AssemblyPlan
-> AutoPolicy accept
-> Materializer
-> Upstream
```

AutoPolicy 只做 deterministic validation：

```text
plan status ok
budget not overflow
provider validation ok
no unsafe tool-chain split
no missing raw source for selected full depth
```

### 8.2 HITL Path

HITL 使用同一份 CandidateSet 和 AssemblyPlan draft。

```text
CandidateSet
-> Greedy AssemblyPlan draft
-> ContextCardDto view
-> user edits selection/depth
-> revised AssemblyPlan
-> Materializer
```

现有 `ContextCardDto` 可作为 UI DTO 保留，但应补齐：

```text
origin_event_id
retrieval_score
score_breakdown
available_depths
token_cost_by_depth
assembly_state
```

HITL 不应重新实现 retrieval 或 assembly 逻辑。

## 9. Inspector 计划

Inspector 从 payload viewer 升级为 pipeline debugger。

### 9.1 需要展示的 trace

```text
Canonicalization Trace
  raw payload -> canonical turn

Memory Trace
  turn topic signal
  MI candidate boundary
  intent boundary decision
  MemoryEvent assignment
  BoundaryAnchor / EventSummary status

Retrieval Trace
  query embedding
  boundary anchor hits
  interval expansion
  summary rerank
  retrieved events
  candidate cards

Assembly Trace
  sorted cards
  depth attempts
  budget changes
  selected / downgraded / omitted reasons

Materialization Trace
  AssemblyPlan -> provider payload diff
  validation result
  fallback result
```

### 9.2 必须能回答的问题

```text
为什么这里切成一个 MemoryEvent？
为什么当前问题召回这些 MemoryEvents？
为什么这些 Cards 被召回？
为什么某张 Card 是 full / summary / stub / omit？
最终 payload 相比原始 payload 改了哪里？
如果 fallback，为什么 fallback？
```

## 10. 配置项

建议新增配置段：

```toml
[memory]
enabled = true
min_turns_before_retrieval = 2
retrieval_wait_timeout_ms = 1500

[memory.segmentation]
topic_quantile = 0.35
boundary_probability_threshold = 0.75
segmentation_window_turns = 2
refined_boundary_context_turns = 4
min_turns_for_quantile = 4

[memory.retrieval]
anchor_top_k = 10
expansion_window_events = 3
fusion_alpha = 0.70
event_top_k = 10
query_embedding_source = "current_user_message"

[memory.assembly]
safety_margin_tokens = 1024
fallback_on_validation_error = true
```

## 11. 分阶段实施计划

### Phase 0：冻结设计与基线

目标：先固定当前行为，避免重构时无法判断 regressions。

交付：

```text
1. 保留现有 HITL tests。
2. 增加当前 payload materialization golden tests。
3. 增加现有 ContextCardDto builder snapshot tests。
4. 记录当前 proxy happy path integration behavior。
```

完成标准：

```text
pytest 全量通过。
当前 HITL Context IDE 行为无变化。
```

### Phase 1：新增 Memory Domain Model 与 Store Schema

目标：引入新数据模型，但不改变 request path。

交付：

```text
ctxpress/memory/models.py
ctxpress/retrieval/models.py
ctxpress/assembly/models.py
sqlite migrations for new tables
repository methods
```

测试：

```text
model serialization tests
sqlite migration tests
repository roundtrip tests
```

完成标准：

```text
新 schema 可创建、读写、回放。
旧功能不读取新表也能正常工作。
```

### Phase 2：CanonicalTurn 写入

目标：在 request/response 完成后写入 `CanonicalTurn`。

交付：

```text
canonical turn extractor
tool/source provenance binding
content hash / dedupe
background job hook
```

测试：

```text
provider payload -> CanonicalTurn tests
tool_use/tool_result canonicalization tests
dedupe tests
```

完成标准：

```text
每轮完成后能稳定写入 CanonicalTurn。
透明转发路径不受影响。
```

### Phase 3：MemoryEvent 构建与 ES-Mem Segmentation

目标：后台构建 `TurnTopicSignal`、候选边界、边界决策和 `MemoryEvent`。

交付：

```text
topic signal extraction job
MI candidate boundary detector
intent-aware boundary refiner
MemoryEvent assign/split/update service
BoundaryAnchor generator
EventSummary generator
```

测试：

```text
MI calculation numeric tests
boundary candidate tests
LLM output parser tests
event assignment tests
summary/anchor lifecycle tests
```

完成标准：

```text
T1 自动创建第一个 MemoryEvent。
T2 后可更新同一 event 或确认边界并创建新 event。
event summary 和 boundary anchor 有可检索索引。
```

### Phase 4：Coarse-to-Fine Retrieval

目标：实现 ES-Mem 风格 retrieval，输出 `CandidateSet`。

交付：

```text
query embedding
BoundaryAnchor top-k
interval expansion
EventSummary rerank
RetrievedMemoryEvent trace
CandidateSet DTO
```

测试：

```text
boundary scan ranking tests
interval expansion tests
fusion score tests
retrieval trace snapshot tests
fallback when index missing tests
```

完成标准：

```text
给定 current user message，可返回稳定排序的 RetrievedMemoryEvents。
进入 retrieval 时遵守阻塞规则。
```

### Phase 5：Card Projection 与 Candidate Cards

目标：从 RetrievedMemoryEvents 生成统一 Cards。

交付：

```text
event/segment card projection
fact card projection
tool_cluster card projection
source_span card projection
card dedupe
card score inheritance
ContextCardDto adapter
```

测试：

```text
MemoryEvent -> Cards tests
tool_cluster no-summary depth tests
source span recoverability tests
existing HITL card tests adapter compatibility
```

完成标准：

```text
Auto 和 HITL 都能消费同一批 projected Cards。
现有 HITL UI 至少能通过 adapter 显示新 Cards。
```

### Phase 6：Greedy Assembly

目标：实现 deterministic Auto Assembly。

交付：

```text
budget model
depth matrix
greedy fill algorithm
AssemblyPlan
AssemblyTrace
Recipe/materializer compatibility adapter
```

测试：

```text
budget reservation tests
depth downgrade tests
tool_chain integrity tests
provider validation fallback tests
golden AssemblyPlan tests
```

完成标准：

```text
CandidateSet -> AssemblyPlan 可稳定运行。
高分 card 优先 full，不够预算时按 card-specific depth 降级。
Assembly 不调用 LLM。
```

### Phase 7：接入 without HITL request path

目标：让 Auto 成为默认执行器。

交付：

```text
request path retrieval gate
retrieval wait/fallback policy
AutoPolicy
materialization integration
trace persistence
config flags
```

测试：

```text
transparent under threshold tests
retrieval after threshold tests
index timeout fallback tests
materialized payload validity tests
end-to-end proxy tests
```

完成标准：

```text
without HITL 时，ctxpress 能自动 retrieve + assemble + forward。
不需要 retrieval 的早期 turn 不阻塞 enrichment。
需要 retrieval 的请求必须等待最小索引或显式 fallback。
```

### Phase 8：HITL 迁移到同一 Draft

目标：HITL 不再拥有独立组装逻辑，而是编辑 Auto draft。

交付：

```text
AssemblyPlan -> HITL draft adapter
HITL edits -> AssemblyPlan patch
ContextCardDto fields update
compiler compatibility cleanup
TUI display update
```

测试：

```text
HITL draft selection tests
depth edit tests
compile preview tests
legacy context card compatibility tests
```

完成标准：

```text
Auto 和 HITL 展示/编辑的是同一套 Cards。
HITL 改 depth 后 materialized payload 与 AssemblyPlan 一致。
```

### Phase 9：Inspector Pipeline Debugger

目标：把 pipeline trace 暴露给 Web/TUI Inspector。

交付：

```text
memory trace API
retrieval trace API
assembly trace API
materialization diff view data
TUI/Inspector DTOs
```

测试：

```text
trace persistence tests
route DTO tests
snapshot tests
```

完成标准：

```text
可从 Inspector 解释一个请求的 canonicalization、memory、retrieval、assembly、materialization 全链路。
```

### Phase 10：清理旧路径

目标：删除或降级旧的重复逻辑。

清理对象：

```text
HITL-only card construction duplicate paths
ad hoc summary fallback paths
route-layer business logic
store/sqlite.py oversized repository methods
Recipe.block_levels direct ownership of logical assembly
```

完成标准：

```text
旧 DTO 作为兼容层存在。
核心业务逻辑集中在 memory/retrieval/assembly 模块。
```

## 12. 测试矩阵

### 12.1 单元测试

```text
CanonicalTurn extraction
TopicSignal parser
MI calculation
BoundaryDecision parser
MemoryEvent assignment
BoundaryAnchor generation parser
EventSummary lifecycle
Retrieval scoring
Interval expansion
Card projection
Greedy Assembly
Materialization adapter
```

### 12.2 集成测试

```text
T1 transparent forward + background memory build
T2 no retrieval + optional non-blocking enrichment
T3 retrieval waits for index + assembly
retrieval timeout fallback
HITL draft edits same AssemblyPlan
tool_cluster full/stub/omit behavior
```

### 12.3 Golden Tests

建立少量固定对话：

```text
1. 项目熟悉 -> 重构讨论 -> 继续追问 Retrieve
2. 工具调用链产生代码事实 -> 后续询问原因
3. 用户偏好更新 -> 后续检索最新有效偏好
4. 大段 source spans -> budget 不足时降级
```

验证：

```text
MemoryEvent boundaries
RetrievedMemoryEvents order
CandidateCards order
AssemblyPlan depth
Materialized payload shape
Inspector trace
```

## 13. 兼容策略

### 13.1 与 Atom / Segment / Recipe 兼容

短期：

```text
Atom 仍作为 provider payload materialization 的低层单位。
Segment 可作为 MemoryEvent 的 fallback source。
Recipe.block_levels 仍作为 materializer 兼容层。
```

中期：

```text
AssemblyPlan 成为逻辑计划。
Recipe 成为 AssemblyPlan -> provider payload 的兼容输出。
```

长期：

```text
Recipe 不再承载 retrieval/assembly 决策，只承载 materialization 细节。
```

### 13.2 与 HITL Context IDE 兼容

短期：

```text
ContextCardDto 保留。
build_context_cards() 可先作为 adapter。
```

中期：

```text
ContextCardDto 从 CandidateSet/AssemblyPlan 派生。
DraftSelection patch AssemblyPlan。
```

长期：

```text
HITL Context IDE 只编辑 AssemblyPlan，不维护独立上下文模型。
```

## 14. 风险与缓解

| 风险 | 缓解 |
| --- | --- |
| 在线 enrichment 未完成导致 retrieval 使用旧索引 | 明确 retrieval blocking rule、timeout fallback、trace 记录。 |
| Event boundary 早期不稳定 | 支持 provisional event，turn 数不足时延迟确认。 |
| LLM boundary 判别输出不稳定 | 严格 JSON parser、prompt_version、fallback to continuation。 |
| Assembly 过度塞入上下文 | budget reserve、safety margin、greedy downgrade、validation fallback。 |
| Tool chain 被截断 | `tool_cluster` full/stub/omit，不允许 summary 或半链 full。 |
| HITL 与 Auto 分叉 | 以 CandidateSet/AssemblyPlan 为单一数据源，HITL 只做 view/edit adapter。 |
| 旧测试大量破坏 | 分阶段 feature flag，先新增模型和 adapters，再切 request path。 |

## 15. Feature Flags

建议所有阶段都可控：

```text
memory.enabled
memory.write_canonical_turns
memory.build_events
memory.retrieve_enabled
memory.auto_assembly_enabled
hitl.use_assembly_plan
inspector.pipeline_trace_enabled
```

默认 rollout：

```text
Phase 1-3:
  write-only, no request path behavior change

Phase 4-6:
  shadow mode, compute retrieval/assembly trace 但不改 payload

Phase 7:
  opt-in auto assembly

Phase 8:
  opt-in HITL adapter

Phase 9:
  inspector visible
```

## 16. 最终验收标准

重构完成后，应满足：

```text
1. without HITL 可完整运行 memory -> retrieval -> assembly -> materialization。

2. HITL 与 Auto 使用同一 CandidateSet 和 AssemblyPlan。

3. Retrieval V1 使用 current user message embedding，
   执行 BoundaryAnchor scan -> interval expansion -> EventSummary rerank。

4. Assembly 不使用 LLM，而是按 retrieval_score 和 card-specific depth 做贪心填充。

5. MemoryEvent 是持久检索单元，Card 是可组装投影。

6. 进入 retrieval 时必须等待最小索引，或显式 fallback 并记录 trace。

7. Inspector 能解释 MemoryEvent 边界、retrieval 分数、Card 选择、depth 降级和 payload 改写。

8. 现有 HITL Context IDE 在兼容层下继续可用。
```

## 17. 第一批建议任务

建议下一步从低风险、可并行的基础设施开始：

```text
Task 1: 新增 memory/retrieval/assembly model dataclasses。
Task 2: 新增 sqlite migrations 和 repository roundtrip tests。
Task 3: 实现 CanonicalTurn extraction shadow write。
Task 4: 实现 TurnTopicSignal parser 与 job skeleton。
Task 5: 实现 MI candidate detector 的纯函数测试。
```

这五个任务不需要改动 request path，可先打好地基，再进入 event segmentation 和 retrieval。
