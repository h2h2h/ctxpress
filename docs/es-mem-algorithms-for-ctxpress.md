# ES-Mem 算法在 ctxpress 中的使用参考

> Status: reference draft, 2026-05-20.
>
> Source: `/Users/huangzhenghao/Documents/论文/ES-Mem.pdf`
>
> Purpose: 本文提炼 ES-Mem 中真正需要进入 ctxpress 重构的算法部分，并将其映射到
> `CanonicalTurn -> MemoryEvent -> Card -> Assembly` 的目标架构。本文不复述论文实验，
> 只保留实现时需要参考的技术细节。

## 1. 需要引入的算法清单

ctxpress 不需要完整照搬 ES-Mem，而是应引入其中四个核心算法模块：

```text
1. Recurrent Topic Signal Extraction
   为每个 CanonicalTurn 抽取平滑的 topic / keywords 信号。

2. Dynamic Event Segmentation
   用 topic coherence 找候选边界，再用 intent-aware LLM 判别确认边界。

3. Layered Memory Construction
   以 MemoryEvent 为中心构建 Boundary Anchor、Event Summary、Raw Context。

4. Coarse-to-Fine Retrieval
   先用 Boundary Anchor 粗召回 MemoryEvent，再用 Event Summary 细排序。
```

进入 ctxpress 后，ES-Mem 的 Level 3 Raw Context 不应直接等同于“全部塞回上下文”。
ctxpress 应在召回 MemoryEvent 后展开 Cards，再交给 Assembly 做有限窗口贪心填充。

## 2. 概念映射

| ES-Mem | ctxpress 目标对象 | 说明 |
| --- | --- | --- |
| dialogue turn `u_t` | `CanonicalTurn` | 不直接使用 provider raw turn；先去重、规范化、绑定 tool/source provenance。 |
| event `M_i` | `MemoryEvent` | 动态分割得到的事件，是粗粒度检索单元。 |
| refined boundary `b_ref_i` | `BoundaryAnchor` | 表示从上一个事件切换到当前事件的语义边界，用于 anchor retrieval。 |
| event summary `s_i` | `EventSummary` | 表示事件内部内容，用于细粒度 rerank。 |
| raw context `r_i` | `RawEventContext` / `SourceSpan` | 原始上下文和证据来源，供 materialization 恢复。 |
| retrieved raw records | retrieved `MemoryEvent` -> projected Cards | ctxpress 需要多一步 Card projection，不能只返回 raw records。 |

推荐数据流：

```text
CanonicalTurn finalized
-> TurnTopicSignal extraction
-> topic coherence candidate boundary
-> intent-aware boundary refinement
-> MemoryEvent update
-> BoundaryAnchor / EventSummary / RawContext indexes
-> Retrieval
-> Card projection
-> Greedy Assembly
```

## 3. 算法 A：Turn Topic Signal 循环抽取

ES-Mem 在每个 turn 上抽取 topic 和 keywords，并把上一轮 topic 输出作为当前抽取的上下文。
这一步的目的不是生成最终摘要，而是获得一条平滑的语义轨迹，供边界检测使用。

### 输入

```text
previous_topic_signal:
  topic
  keywords

current_canonical_turn:
  user message
  assistant response summary
  tool call / tool result outline
  source refs
  touched paths / symbols, if explicitly observed
```

ctxpress 里不应把完整 raw payload 直接塞给该步骤。应优先使用 canonical 后的 turn 内容，
并保留 tool/source provenance。

### 输出

```text
TurnTopicSignal
  turn_id
  topic
  keywords[]
  topic_text
  embedding
  extractor_model
  source_content_hash
  created_at
```

其中 `topic_text` 可由 topic 和 keywords 拼接得到，例如：

```text
topic: ctxpress refactor
keywords: memory event, retrieval, assembly, HITL
```

`embedding` 应基于 `topic_text`，而不是整段 raw turn。这样做更接近 ES-Mem 的设计：
边界检测关注 topic trajectory，而不是原始文本长度。

### ctxpress 实现建议

这一步应作为 turn 完成后的异步 enrichment job。进入 retrieval 前，如果涉及尚未完成的历史
turn，则需要阻塞等待最小索引可用。

首轮没有上一轮 topic 时，可以使用空 topic 或 session bootstrap topic。第一轮默认归入第一个
`MemoryEvent`，不触发边界判定。

## 4. 算法 B：Topic Coherence 候选边界检测

ES-Mem 先用相邻 topic embedding 的语义耦合度找候选边界。核心思想是：如果相邻 turn 的
topic 表示突然变得不相干，则可能出现事件边界。

### 输入

```text
H = [h_1, h_2, ..., h_T]

h_t:
  normalized embedding of TurnTopicSignal(t)
```

### 计算

对相邻 topic 向量 `h_t` 和 `h_{t+1}`：

```text
rho_t = PearsonCorrelation(h_t, h_{t+1})
MI_t  = -0.5 * log(1 - rho_t^2)
```

实现时需要做数值保护：

```text
rho_t = clamp(rho_t, -1 + eps, 1 - eps)
MI_t  = -0.5 * log(max(eps, 1 - rho_t^2))
```

`MI_t` 越低，表示相邻 turn 的 topic coupling 越弱，越可能是边界。

### 候选边界

论文使用动态分位数阈值：

```text
C = { t | MI_t <= Quantile_q(MI) }
```

论文参数：

```text
q = 0.35
```

ctxpress 初始可采用：

```text
q = 0.35
min_turns_for_quantile = 4 或 6
fallback = rolling threshold / simple cosine threshold
```

原因是在线对话早期 turn 数太少，分位数不稳定。T1/T2 这类早期阶段可以先延迟边界确认，
或者只记录 provisional candidate。

### 输出

```text
BoundaryCandidate
  left_turn_id
  right_turn_id
  mi_score
  quantile_threshold
  candidate_reason = "low_topic_coherence"
  state = "candidate"
```

## 5. 算法 C：Intent-Aware Boundary Refinement

Topic coherence 只产生候选边界，ES-Mem 还会用 LLM 做 intent-level 判别，避免把正常追问、
直接回答、细节展开误切成新事件。

### 输入

对候选边界 `t`，构造左右窗口：

```text
left_ctx  = turns [t-L+1, ..., t]
right_ctx = turns [t+1, ..., t+L]
```

论文动态分割阶段参数：

```text
L = 2
```

### 标签集合

ES-Mem 使用四类 intent label：

```text
boundary-positive:
  Topic_Intro
  Topic_Shift

boundary-negative:
  Detail_Elaborate
  Direct_Resp
```

LLM 输出最高置信标签和最低置信标签。设标签置信度为 `c`：

```text
p(label) = c       if label is boundary-positive
p(label) = 1 - c   if label is boundary-negative
```

最终边界概率：

```text
p_eb(t) = (p_high + p_low) / 2
```

若：

```text
p_eb(t) >= tau_c
```

则确认边界。

论文参数：

```text
tau_c = 0.75
```

### 输出

```text
BoundaryDecision
  candidate_id
  left_turn_id
  right_turn_id
  high_label
  high_prob
  low_label
  low_prob
  boundary_probability
  is_boundary
  model
  prompt_version
```

### ctxpress 在线化注意点

ES-Mem 的定义天然适合离线或已完成历史。ctxpress 是在线代理，因此需要区分：

```text
completed history:
  可以使用左右窗口，正常确认边界。

current in-flight request:
  不应等待未来 turn。只能对已完成 turn 做 memory construction。
```

所以，T2 完成后可以判断 T1/T2 之间的边界；但不能在 T2 user request 进入时要求 T2 response
已经存在。当前请求的 retrieval 只依赖此前已完成并 indexed 的 MemoryEvents。

## 6. 算法 D：Layered Memory Construction

ES-Mem 将事件记忆表示为：

```text
M_i = (b_ref_i, s_i, r_i, t_i)
```

ctxpress 可以扩展为：

```text
MemoryEvent
  event_id
  turn_range
  boundary_anchor
  event_summary
  raw_event_context
  facts
  tool_clusters
  source_spans
  lifecycle
  index_status
```

其中前三层来自 ES-Mem，`facts / tool_clusters / source_spans` 是 ctxpress 自身为了 Card
projection 和 materialization 增加的资产。

### Level 1：Boundary Anchor

Boundary Anchor 描述的是事件之间如何切换，而不是事件内部摘要。

生成输入：

```text
previous_event_summary
current_event_summary
raw_boundary_context
```

论文 refined boundary 生成阶段使用更大的边界上下文窗口：

```text
L = 4
```

ctxpress 中建议字段：

```text
BoundaryAnchor
  boundary_id
  from_event_id
  to_event_id
  text
  embedding
  boundary_turn_ids
  generation_model
  source_content_hash
```

示例语义：

```text
从“熟悉 ctxpress 项目结构”切换到“讨论 memory/retrieval/assembly 重构方案”。
```

### Level 2：Event Summary

Event Summary 表示事件内部发生了什么，用于 fine rerank 和 Card 展示。

ctxpress 中建议由以下信号组成：

```text
event topic
event keywords
important user questions
assistant decisions / conclusions
tool/source outline
```

注意：Event Summary 是 MemoryEvent 级别摘要，不等于 `segment` Card 的唯一展示文本。
Card 可以根据用途投影出 summary、preview、stub 等不同 representation。

### Level 3：Raw Event Context

Raw Event Context 是事实恢复来源，不能丢。

ctxpress 中它应主要保存引用关系，而不是复制一份不可追踪文本：

```text
RawEventContext
  canonical_turn_ids[]
  source_refs[]
  source_span_ids[]
  provider_payload_refs[]
```

Materializer 需要通过这些引用恢复原始上下文或原始 tool chain。

## 7. 算法 E：Coarse-to-Fine Retrieval

这是 ES-Mem 最适合直接进入 ctxpress 的 retrieval 主干。

### Stage 1：Boundary Scanning

输入当前 user message：

```text
q = current_user_message
e_q = embedding(q)
```

对所有 BoundaryAnchor 计算相似度：

```text
S_bnd(q, i) = cosine(e_q, embedding(boundary_anchor_i))
```

取 top-k anchors：

```text
A = top_k(S_bnd)
```

论文参数：

```text
k = 10
```

ctxpress V1 只要求 current user message embedding。不要在这里引入复杂 keyword/path hints。
后续可以把用户消息中显式出现的文件路径、符号名作为结构化过滤或 rerank 信号，但不应由
assistant 侧推理生成隐式 hints。

### Stage 2：Activated Memory Interval Expansion

对每个 anchor event `a`，向前后扩展窗口：

```text
C = union({ j | |j - a| <= w })
```

论文参数：

```text
w = 3
```

每个候选事件继承上下文分数：

```text
S_ctx(j) = max S_bnd(q, a), for anchors a whose window covers j
```

这一步的作用是避免只拿到边界点，而漏掉边界前后的完整语义事件。

ctxpress 中的 event ordering 可以先使用同一 conversation/session 内的 `event_index`。
跨 session 检索时，窗口扩展应只在同一 thread/conversation lineage 内进行，避免把无关 session
邻居拉进来。

### Stage 3：Summary Reranking And Fusion

对候选事件 `j`，计算 query 和 EventSummary 的相似度：

```text
S_sum(q, j) = cosine(e_q, embedding(event_summary_j))
```

最终分数：

```text
Score(j) = alpha * S_sum(q, j) + (1 - alpha) * S_ctx(j)
```

论文参数：

```text
alpha = 0.70
```

选择最终 top-K events。

论文参数：

```text
K = 5  for smaller backbones
K = 10 for GPT-4o-mini
```

ctxpress 建议：

```text
event_top_k_default = 10
event_top_k_min = 3
event_top_k_max = 20
```

最终是否进入上下文不由 top-K 直接决定，而由后续 Card projection + greedy Assembly 决定。

### 输出

```text
RetrievedMemoryEvent
  event_id
  rank
  score
  s_boundary
  s_summary
  generating_anchor_ids[]
  expansion_distance
  source = "es_mem_coarse_to_fine"
```

## 8. 从 Retrieved Events 到 Cards

ES-Mem 的最后一步是取 raw records 给 LLM。ctxpress 不能直接这么做，因为 ctxpress 还要回答：

```text
放什么？
放多深？
放哪里？
```

因此，ctxpress 应在 top-K MemoryEvents 后增加 Card projection：

```text
RetrievedMemoryEvent
-> Event assets
-> Candidate Cards
-> ranked cards
-> greedy Assembly
```

Card 的分数可以继承 event score，并按资产类型做轻量调整：

```text
card_score =
  event_score
  + optional asset-local similarity
  + optional provenance confidence
  + optional recency / pin boost
```

V1 可以先不做复杂调整：

```text
card_score = event_score
```

然后按统一分数排序进入 Assembly。

## 9. 推荐参数初始值

| 参数 | 论文值 | ctxpress 初始值 | 说明 |
| --- | ---: | ---: | --- |
| topic MI quantile `q` | 0.35 | 0.35 | 低 MI 的 bottom 35% 作为候选边界。 |
| boundary threshold `tau_c` | 0.75 | 0.75 | LLM intent 判定的确认阈值。 |
| segmentation window `L` | 2 | 2 | 候选边界左右各看 2 个 turns。 |
| refined boundary context `L` | 4 | 4 | 生成 BoundaryAnchor 时使用更宽边界上下文。 |
| anchor candidates `k` | 10 | 10 | BoundaryAnchor top-k。 |
| interval expansion `w` | 3 | 3 | anchor 前后扩展事件窗口。 |
| fusion weight `alpha` | 0.70 | 0.70 | EventSummary 分数权重大于 BoundaryAnchor 分数。 |
| final event top-K | 5/10 | 10 | 之后还会经 Card Assembly 控制窗口。 |

这些参数都应放入配置，并写入 `RetrievalTrace`，方便 Inspector 展示和回放。

## 10. 与 ctxpress Request Path 的阻塞关系

ES-Mem 的算法有两类时间属性：

```text
request-path retrieval:
  query embedding
  boundary anchor scan
  interval expansion
  summary rerank
  card projection
  greedy assembly

background enrichment:
  turn topic extraction
  MI sequence update
  intent-aware boundary refinement
  boundary anchor generation
  event summary refresh
  facts/tool/source index update
```

规则：

```text
如果本轮不需要 retrieval：
  可以不阻塞等待 enrichment。

如果本轮进入 retrieval：
  必须等待相关历史 turn 至少完成：
    CanonicalTurn
    MemoryEvent assignment
    BoundaryAnchor or fallback EventSummary index
    EventSummary index
    Card projection 所需资产索引
```

若索引未完成，可以选择：

```text
1. short wait with timeout
2. use last stable MemoryEvent index
3. fallback transparent forwarding
```

但不能在 retrieval 中静默使用半成品索引而不记录 trace。

## 11. Inspector 需要记录的 Trace

为了后续调试，ES-Mem 相关算法必须生成可解释 trace：

```text
TopicExtractionTrace
  turn_id
  topic
  keywords
  previous_topic_id
  embedding_model

BoundaryCandidateTrace
  left_turn_id
  right_turn_id
  mi_score
  quantile_threshold
  selected_as_candidate

BoundaryDecisionTrace
  candidate_id
  high_label / high_prob
  low_label / low_prob
  boundary_probability
  accepted

MemoryEventTrace
  event_id
  turn_range
  boundary_anchor_id
  summary_id
  raw_context_refs

RetrievalTrace
  query_text_hash
  query_embedding_model
  anchor_top_k
  expansion_window
  fusion_alpha
  event_scores[]
  card_scores[]
```

Inspector 的目标不是只展示最终 payload，而是能回答：

```text
为什么这里切成 MemoryEvent？
为什么当前问题召回这些 MemoryEvents？
为什么这些 Cards 被组装进上下文？
为什么某张 Card 是 full / stub / omit？
```

## 12. 不应照搬的部分

以下部分不建议直接照搬：

```text
1. 不直接以 raw dialogue turn 作为底层单位。
   ctxpress 应使用 CanonicalTurn。

2. 不在 retrieval 后直接返回 raw event context。
   ctxpress 应先投影 Cards，再由 Assembly 控制 depth。

3. 不把 ES-Mem 的 prompt 原文硬编码为唯一实现。
   应抽象为 prompt version，并适配 code-agent/tool-heavy 对话。

4. 不把 top-K 当作最终上下文大小。
   top-K 只是 retrieval 候选，最终窗口由 greedy Assembly 决定。

5. 不在当前 request 里依赖未来 turns。
   只对已完成历史构建 MemoryEvent。
```

## 13. 最小可实施版本

MVP 可以按以下顺序落地：

```text
Phase 1: MemoryEvent schema
  CanonicalTurn
  TurnTopicSignal
  MemoryEvent
  BoundaryAnchor
  EventSummary
  RawEventContext refs

Phase 2: Background segmentation
  recurrent topic extraction
  MI candidate boundary
  LLM boundary refinement
  event update / split

Phase 3: Retrieval
  current user message embedding
  BoundaryAnchor top-k
  interval expansion
  EventSummary rerank
  RetrievedMemoryEvent trace

Phase 4: Card projection
  event -> segment/event card
  facts -> fact cards
  tool clusters -> tool_cluster cards
  source spans -> source_span cards

Phase 5: Assembly
  sort cards by score
  card-specific depth degradation
  bounded-window greedy fill
  materialization + trace
```

这份 MVP 的关键验收标准：

```text
without HITL 时，ctxpress 能完整完成：
current user message -> MemoryEvent retrieval -> Card projection -> greedy Assembly -> payload。

HITL 时，用户看到的是同一批 Cards 和同一份 Assembly draft，而不是另一套逻辑。
```
