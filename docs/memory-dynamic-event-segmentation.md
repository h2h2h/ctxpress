# MemoryEvent 动态切分算法说明与改进计划

本文档聚焦当前 TUI 链路使用的 MemoryEvent 动态切分流程。目标是解释现有算法如何把连续 canonical turns 切分为 MemoryEvents、当前日志中暴露出的局限，以及后续采用“适当调参 + keyword 辅助”方案时的改进方向。

## 当前算法目标

MemoryEvent 是 memory retrieval 和 context assembly 的基础聚合单元。它希望把连续对话中属于同一主题或同一任务的 turns 聚合在一起，并在出现新主题、新任务、不同话题时切分出新的事件。

现有实现位于 `ctxpress/memory/segmentation.py`，由 `MemoryEventBuilder.process_session()` 驱动。该流程是后台构建链路，不直接阻塞请求路径的主响应；请求完成后由 memory scheduler 调度处理对应 session。

## 输入与基础单位

切分算法的输入是同一个 session 下的 `CanonicalTurn` 序列。

每个 canonical turn 表示一轮完整交互，包含：

- `turn_id`
- `turn_index`
- `user_text`
- `assistant_text`
- `tool_outline`
- `source_refs`
- `content_hash`
- `metadata`

当前只处理已经闭合的 turn。代码中 `_turn_is_closed()` 要求 turn 至少包含 assistant response 或 tool outline。这样可以避免在用户刚发起请求、助手尚未完成回复时提前写入不完整 MemoryEvent。

进入切分前，会通过 `_dedupe_equivalent_turns()` 对等价 turn 去重。这个逻辑主要用于处理 history sync 场景，避免 ctxpress 中途接入已有对话时，把历史回合和真实请求回合重复算作两个 turns。

## 算法流程

### 1. 生成 turn topic signal

对每个 canonical turn，系统生成一个 `TurnTopicSignal`。

优先使用 memory LLM 提取：

- `topic`
- `keywords`
- turn-level candidate `facts`

如果 LLM 不可用、调用失败，或者没有返回 topic，则走 `_fallback_topic()` 的确定性降级逻辑。

随后系统会把 `topic + keywords` 拼成 `topic_text`，调用 embedding provider 得到向量，并写入 `embedding_records`。后续边界候选生成使用的不是整轮原文 embedding，而是 topic signal 的 embedding。

这一层的作用是把完整 turn 压缩成一个更适合做边界判断的语义表示。

### 2. 使用 MI 分数召回边界候选

系统对相邻两个 turn 的 topic embeddings 计算 `gaussian_mutual_information()`。

然后对当前 session 中所有相邻边的 MI 分数计算分位数阈值：

```text
threshold = quantile(mi_scores, segmentation.mi_quantile)
```

当前默认配置：

```text
mi_quantile = 0.35
boundary_threshold = 0.75
max_prompt_chars = 6000
```

只有满足以下条件的相邻边才会成为 `BoundaryCandidate`：

```text
mi_score <= threshold
```

也就是说，当前算法把“相邻 topic embedding 低一致性”的边视为潜在切分点，然后才会进入下一步 LLM 判定。超过阈值的边会直接跳过，不会调用 LLM。

### 3. 使用 LLM 精判候选边界

对每个 `BoundaryCandidate`，系统调用 boundary LLM。

prompt 输入包括：

- MI score
- candidate threshold
- left topic 和 keywords
- left turn 的 canonical text
- right topic 和 keywords
- right turn 的 canonical text

LLM 需要返回：

- `high_label`
- `high_prob`
- `low_label`
- `low_prob`
- 可选 `boundary_probability`

边界标签包括：

- 切分倾向：`Topic_Shift`、`New_Task`、`Different_Topic`
- 延续倾向：`Same_Topic`、`Direct_Resp`、`Continuation`

如果 LLM 返回 `boundary_probability`，系统直接使用它。否则根据 label/probability 做概率推导。最终：

```text
accepted = boundary_probability >= boundary_threshold
```

当前 `boundary_threshold = 0.75`，因此只有高置信的新话题或新任务才会真正切开 MemoryEvent。

### 4. 根据 accepted boundaries 写入 MemoryEvents

系统把所有 accepted boundary 的右侧 turn 作为新事件起点，然后把 turns 分组。

写入 MemoryEvent 时：

- 每个 group 生成一个 `event_id`
- 最后一个 event 标记为 `open`
- 前面的 events 标记为 `closed`
- 每个 event 写入 `raw_context_ref`
- 每个 event 生成或复用 summary
- closed event 生成 boundary anchor
- closed event 才会触发 event-level facts consolidation

这也是 facts 在 TUI 中应区分显示的原因：未闭合 event 下只应看到 turn-level candidate facts；闭合后才应看到 event-level 精炼 facts。

在在线增量构建中，closed MemoryEvent 的 turn membership 应保持稳定。换句话说，hybrid top-X 只负责发现新的候选边界；一旦某条边界已经被 LLM accepted，并且它使前序 MemoryEvent 闭合，该边界应作为 sticky boundary 继续参与后续分组，不应因为后续新 turn 改变全局排名而被撤销。

## 当前日志暴露的问题

最近排查的 `event:765a97d9fc946ce740` 包含以下 turns：

```text
62ac20ca57d9  简单易懂地解释相对论
91e668f8564c  如何学习围棋
e350ca96059b  如何制作番茄炒蛋
b0da3ddfb753  番茄炒蛋面呢
c79373182af2  英雄联盟 鳄鱼 怎么玩
```

这个结果明显不理想。合理切分应至少把“相对论”、“围棋”、“番茄炒蛋/番茄炒蛋面”、“英雄联盟鳄鱼玩法”拆成不同 MemoryEvents，其中“番茄炒蛋”和“番茄炒蛋面”可以保留在同一事件中。

但该 session 中最终只产生了两个 boundary candidates，且都发生在该 event 之前：

```text
艾克背景 -> 学吉他      accepted
学吉他 -> 相对论        accepted
```

`event:765...` 内部没有任何 boundary candidate，因此 LLM 没有机会判断这些明显的新话题边界。

该 session 的相邻 MI 分数如下：

```text
艾克背景 -> 学吉他       MI=0.119439  threshold=0.125690  进入 LLM，accepted
学吉他 -> 相对论         MI=0.112693  threshold=0.125690  进入 LLM，accepted
相对论 -> 围棋           MI=0.138374  threshold=0.125690  被跳过
围棋 -> 番茄炒蛋         MI=0.240215  threshold=0.125690  被跳过
番茄炒蛋 -> 番茄炒蛋面   MI=0.805313  threshold=0.125690  被跳过，合理
番茄炒蛋面 -> 鳄鱼       MI=0.127774  threshold=0.125690  被跳过，仅略高于阈值
```

结论：这不是 boundary LLM 判断错误，而是候选召回阶段过窄，导致后续精判无法介入。

## 当前局限

### 1. MI quantile 是硬门控，召回不足

当前 `mi_quantile=0.35` 只召回当前 session 中最低的一小部分 MI 边。对于 turns 数量较少的 session，这个分位数阈值非常敏感，稍高一点的明显新话题就会被跳过。

例如：

- `番茄炒蛋面 -> 鳄鱼` 只比阈值高约 `0.002`，却完全不进入 LLM。
- `相对论 -> 围棋` 也只是略高于当前低分位阈值，但从用户意图看显然是新任务。

### 2. Embedding/MI 对“通用问法”不够可靠

`如何学习围棋` 和 `如何制作番茄炒蛋` 都是“如何类教程请求”，结构相似，assistant response 也都可能是步骤列表。topic embedding 可能捕捉到“教程/方法/步骤”这种共性，导致 MI 不够低。

这说明 MI 可以作为低成本候选召回信号，但不能作为唯一门控。

### 3. keyword 没有参与候选召回

当前 LLM 已经为每个 turn 生成 keywords，但 `_decide_boundaries()` 阶段只使用 embedding MI，不使用 keyword overlap、实体重叠、用户请求形态等信息。

这导致很多人眼明显不同的边被跳过，例如：

- `围棋` vs `番茄炒蛋`
- `相对论` vs `围棋`
- `番茄炒蛋面` vs `英雄联盟/鳄鱼/雷克顿`

这些场景用 keyword overlap 很容易发现低相关性。

### 4. candidate_reason 目前没有真正承载多信号原因

`BoundaryCandidate` 模型中有 `candidate_reason` 字段，默认是 `low_topic_coherence`，但当前只存在一种候选来源：低 MI。

后续如果引入 keyword 辅助，应把原因写入 candidate，例如：

- `low_topic_coherence`
- `near_mi_threshold`
- `low_keyword_overlap`
- `new_task_keyword_shift`
- `mixed_signal`

这样 TUI 才能解释“为什么这条边进入了 LLM”。

### 5. TUI/日志缺少 skipped edge 可观测性

当前日志只记录：

```text
boundary_candidate_count
boundary_decision_count
```

用户可以看到 event 分得不好，但看不到哪些相邻边被跳过，也看不到被跳过的原因。

这会让调参很困难。理想状态下，pipeline inspector 应显示每条 adjacent edge：

- left/right turn
- MI score
- threshold
- keyword overlap
- candidate/rejected/skipped
- reason

### 6. open event summary 可能掩盖混合事件

open event 的 summary 有刷新间隔，且 summary LLM 面对混杂 turns 时可能聚焦最近一两个 turn。`event:765...` 的 summary 最终偏向“番茄炒蛋面”，但 raw context 里实际包含相对论、围棋、烹饪和英雄联盟。

summary 不准确是下游症状，根因仍是 event 边界未切开。

## 改进计划

### 阶段 1：保守调参，提高候选召回

先把 `mi_quantile` 从 `0.35` 上调到更宽松的值，例如 `0.50` 或 `0.65`。

预期影响：

- `0.50` 可以召回更多临界边，例如 `番茄炒蛋面 -> 鳄鱼`。
- `0.65` 可以进一步召回 `相对论 -> 围棋` 这类略高 MI 的新话题。

风险：

- 候选数量增加，LLM 调用增加。
- 一些真实 continuation 也可能进入 LLM，但只要 `boundary_threshold=0.75` 保持较高，误切风险由 LLM 精判控制。

建议先采用中等幅度，例如 `mi_quantile=0.65`，并用真实日志观察候选数量和 accepted rate。

### 阶段 2：加入 near-threshold margin

仅靠分位数容易出现“差一点点就被跳过”的问题。可以增加一个边界召回缓冲区：

```text
candidate if mi_score <= threshold
candidate if mi_score <= threshold + mi_margin
```

例如 `mi_margin=0.03`。

这可以覆盖 `番茄炒蛋面 -> 鳄鱼` 这种极接近阈值的 case，同时不会无脑放开所有边。

建议新增配置项：

```yaml
memory:
  segmentation:
    mi_quantile: 0.65
    mi_candidate_margin: 0.03
```

### 阶段 3：引入 keyword overlap 混合召回分数

对相邻两个 `TurnTopicSignal` 计算 keyword overlap。

可以使用简单、可解释的 Jaccard-like 指标：

```text
overlap = |left_keywords ∩ right_keywords| / min(|left_keywords|, |right_keywords|)
```

或者使用归一化 token set：

- topic tokens
- keywords tokens
- user_text 中的关键词 tokens

不要把 keyword 作为单独一路“未达到 MI 要求也强制进入 LLM”的旁路，而是把它并入统一的 hybrid boundary score：

```text
mi_boundary_score = normalized inverse MI
keyword_boundary_score = 1 - keyword_overlap

hybrid_boundary_score =
  w_mi * mi_boundary_score
+ w_keyword * keyword_boundary_score
```

候选召回统一变成：

```text
candidate if hybrid_boundary_score is in the current session's top X%
```

当前可以复用 `mi_quantile` 作为 top X 的比例含义；例如 `mi_quantile=0.35` 表示召回 hybrid score 最高的约 35% adjacent edges。后续如果命名需要更清晰，可以迁移为 `candidate_top_fraction`。

示例：

```text
如何学习围棋 -> 如何制作番茄炒蛋
```

两边都是“如何”类请求，embedding 可能觉得结构相似；但 keywords 几乎无交集，因此 keyword_boundary_score 会抬高 hybrid score，使这条边更可能进入 LLM 判定。

### 阶段 4：丰富 BoundaryCandidate 的 reason

候选生成可以从单一条件变成多信号合并：

```text
hybrid_boundary_score: selected by top hybrid score
low_topic_coherence: MI contribution is high
low_keyword_overlap: keyword contribution is high
mixed_signal: MI and keyword both contribute
```

如果多条规则同时命中，可以写成逗号分隔或结构化 reason。当前模型字段是字符串，短期可以先写简单字符串；长期可以考虑在 inspector trace 中输出更结构化的 `candidate_signals`。

### 阶段 5：TUI pipeline 展示 skipped adjacent edges

为调试动态切分，TUI 的 pipeline inspector 应展示完整 adjacent-edge 视图，而不仅是 candidates。

建议展示：

```text
edge 2->3  相对论 -> 围棋
  state: skipped / candidate / accepted / rejected
  mi: 0.138374
  threshold: 0.125690
  keyword_overlap: 0.00
  reason: skipped_by_mi_gate / low_keyword_overlap / near_mi_threshold
```

这样后续再遇到 bad event，可以快速判断问题来自：

- topic extraction
- embedding/MI
- candidate gating
- boundary LLM
- event materialization

## 推荐落地顺序

建议按以下顺序小步修改：

1. 新增 segmentation 配置项：`hybrid_mi_weight`、`hybrid_keyword_weight`。
2. 将默认或本地配置中的 `mi_quantile` 适度提高。
3. 在 `_decide_boundaries()` 中把低 MI 召回改为 hybrid boundary score 的 top X% 召回。
4. 增加 keyword overlap 分量，让明显低关键词重叠的新请求更容易进入 LLM。
5. 为每个 candidate 写入准确 `candidate_reason`。
6. 在 pipeline inspector/TUI 中补充 skipped adjacent edges。
7. 用 `event:765a97d9fc946ce740` 这类真实 case 增加回归测试。

在线实现还需要遵守一条稳定性规则：已 accepted 的边界必须 sticky，closed MemoryEvent 不应因后续 top-X 重排而重新合并。否则会出现已经切开的事件在新 turn 到来后又被粘回去的问题。

## 期望效果

改进后，`event:765a97d9fc946ce740` 这类 session 应表现为：

```text
艾克背景 -> 学吉他          split
学吉他 -> 相对论            split
相对论 -> 围棋              split
围棋 -> 番茄炒蛋            split
番茄炒蛋 -> 番茄炒蛋面      same event
番茄炒蛋面 -> 鳄鱼          split
```

也就是说，MI 继续负责低成本召回，keyword overlap 作为混合分数的一部分补齐明显跨主题但 embedding 没有拉开的边，LLM 继续作为最终精判器控制误切。

整体方向是提高候选召回率，同时保持最终切分的保守性和可解释性。
