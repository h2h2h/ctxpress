# virtual-context Cache Protection Notes

本文整理 `virtual-context` 在 compaction / retrieval / tool paging 过程中保护 provider prompt cache 的核心做法，并抽象出对 ctxpress 后续 context assembly 策略有用的设计原则。

## 核心结论

`virtual-context` 并不是让压缩永远不破坏 cache，而是把 cache miss 控制在少数明确时刻：

1. 后台可以先完成 compaction，但不必立刻改写真实 forwarded payload。
2. 如果 provider cache 仍然是 warm 的，并且只是有新的 compaction 结果待应用，payload mutation 会被延迟。
3. 当 cache 变 cold、payload 超过硬阈值，或没有待 flush 工作时，系统才把压缩结果反映到 payload。
4. 一旦压缩结果进入 payload，后续请求应尽量复用同一段稳定压缩前缀，而不是每轮重新生成不同文本。

所以它解决的不是“压缩是否会破坏 cache”，而是“什么时候允许破坏 cache，以及破坏后如何重新稳定下来”。

## 关键概念

### Stable Prefix 与 Mutable Suffix

Provider prompt cache 通常更依赖前缀稳定性。`virtual-context` 因此尽量保持 system prompt、历史稳定块和已 flush 的压缩内容 byte-stable，把每轮变化的提示、retrieval hint、tool paging 提醒放在更靠近当前 user message 的位置。

Anthropic 格式下，动态 VC context 会被追加到最后一个 user message 后面，并在前一个稳定 text block 上设置 cache breakpoint。对应实现见：

- `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context/virtual_context/proxy/formats.py`
- `AnthropicFormat.inject_context()`

`tool_query.py` 里也明确避免把 VC context 包进 caller 的 system prompt，因为那会让整个 system prompt 变成 mutable，从而破坏稳定 cache prefix。

### Compacted 与 Flushed

`virtual-context` 使用两个水位线区分“状态上已压缩”和“payload 中已应用压缩”：

- `compacted_prefix_messages`：engine 已经把多少历史 message 压缩进内部 summary / segment 状态。
- `flushed_prefix_messages`：真实 forwarded payload 已经把多少历史 message 的压缩结果应用出去。

这两个字段定义在：

- `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context/virtual_context/types.py`
- `EngineState`

这个拆分非常重要：如果只有 `compacted`，那么 MemoryEvent / segment 一闭合就必须改 prompt；有了 `flushed`，系统可以先准备压缩结果，再等 cache-friendly 的时机进入 payload。

## Flush Gate

核心逻辑在：

- `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context/virtual_context/proxy/server.py`
- `FLUSH_GATE`

简化后的状态机如下：

```text
ct = compacted_prefix_messages
ft = flushed_prefix_messages

if defer_payload_mutation is false:
    ft = ct
    本轮直接允许 payload mutation

else:
    cache_age = now - last_request_time

    if cache_age >= flush_ttl:
        cache cold
        ft = ct
        本轮允许 payload mutation

    else if ct > ft:
        cache warm 且有 pending compaction
        本轮 defer payload mutation

    else:
        cache warm 但没有 pending compaction
        payload 已经反映当前压缩水位，正常运行 mutation
```

注意这里的重点是：cache warm 时，如果 `ct > ft`，说明“有新压缩结果还没有进入 payload”。这时如果立刻改写旧历史，会破坏 cache，所以选择 defer。

## Payload Mutation 被延迟的内容

当 `_warm_defer = True` 时，`virtual-context` 会跳过一些最容易改写历史前缀的步骤：

- drop compacted non-tool turns
- collapse old tool chains
- stub old media / tool outputs

其中 `drop_compacted_turns()` 会删除 protected recent window 之外、已经被 compacted segments 表达过的普通历史 turn。实现见：

- `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context/virtual_context/proxy/message_filter.py`
- `drop_compacted_turns()`

这个函数有几个值得迁移的设计点：

1. 只处理 protected recent window 之外的历史。
2. 当前 trailing user message 不参与删除。
3. tool-bearing turns 不直接删除，而交给 chain collapse / restore ref 机制处理。
4. `drop_boundary` 支持 partial flushing，即只把一部分已压缩前缀真正应用到 payload。

这说明 `virtual-context` 的压缩不是一次性粗暴替换，而是“按边界、按保护窗口、按可恢复性”逐步进入 payload。

## Safety Valve

如果 cache warm 时一直 defer，但 payload 已经过大，系统会触发 safety valve：

```text
if warm_defer and outbound_tokens > context_window * hard_threshold:
    flushed_prefix_messages = compacted_prefix_messages
    强制重新运行 drop / collapse / stub
```

这意味着 cache 保护不是无限优先。真正的优先级是：

```text
provider correctness / context budget > cache reuse > prompt 稳定性
```

换句话说，cache warm 时尽量不动旧历史；但如果不动会导致上下文过大，则强制 flush，接受一次 cache miss。

## 什么时候可以做 Replacement

这里的 replacement 指：

```text
把旧的 full turns 从真实 forwarded payload 中拿掉，
换成更短、更稳定的 MemoryEvent / segment summary。
```

它不是单纯的“添加 memory”，而是会改写历史 payload，因此需要比 add memory 更谨慎。

### 1. Cache 已经冷了

如果距离上一次请求已经超过 `flush_ttl`，provider prompt cache 大概率已经不能继续命中。此时进行 replacement 的成本较低。

```text
if now - last_request_time >= cache_flush_ttl_s:
    replacement_allowed = true
    reason = cache_cold
```

这是最理想的 replacement 时机：反正 cache 已经冷了，可以顺便把旧 full turns 替换成 stable summaries。

### 2. 上下文已经接近硬上限

如果当前 outbound payload 已经超过 hard threshold，即使 cache 仍然是 warm，也应该强制 replacement。

```text
if outbound_tokens > context_window * hard_threshold:
    replacement_allowed = true
    reason = hard_budget_force_flush
```

此时优先级是：

```text
provider correctness / context budget > cache reuse
```

也就是说，可以接受一次 cache miss，但不能让请求因为上下文过大而失败。

### 3. 这段历史已经被稳定 flush 过

如果某段历史之前已经被替换成 summary，并且本轮继续使用同一个 summary，那么它不会造成新的 cache break。

```text
T1 full + T2 full + T3 full
  -> E1 summary

下一轮继续使用同一个 E1 summary
```

真正危险的是每轮重新生成不同 summary，导致 stable prefix 一直变化。因此 closed event 的 summary 应尽量稳定；如果必须更新，应记录 summary version，并把它视为一次明确的 cache break。

### 4. MemoryEvent 已闭合，且不在 recent full window 内

replacement 应该只处理闭合事件中的旧历史。open event 仍在变化，不适合被压缩成稳定 summary。

同时，最近若干 turn 应保持 full，以保证对话连续性：

```text
E1 contains T1, T2, T3, T4
current = T5
recent_full_turns = 2

replacement result:
  E1 summary
  T3 full
  T4 full
  T5 current
```

这里 `T3` 和 `T4` 虽然属于 closed event，但因为落在 recent full window 中，仍然保留 full。recent full window 优先级高于 event compression。

### 5. 有可靠的恢复路径

replacement 会移除 full turns，所以 summary 必须能追溯到原文：

```text
E1 summary
refs:
  event_id
  turn_ids
tools:
  open event full
  open turn full
```

如果模型需要具体细节，可以通过工具 page in full detail。没有 refs / tool recovery 的 replacement，本质上是不可恢复的信息丢失。

### 简化判断

可以把 replacement 的允许条件简化成一句话：

```text
MemoryEvent 已闭合，
summary 稳定，
旧 turns 不在 recent full window，
并且 cache 已冷 / token 压力很大 / 这段 summary 已经 flush 过，
同时 full detail 可以通过 refs + tools 恢复。
```

不建议 replacement 的情况：

```text
cache 还热，且只是刚产生了新的 closed event
MemoryEvent 还没有闭合
summary 还不稳定或会频繁刷新
replacement 会覆盖最近 N 个 full turns
没有 refs / tools 能恢复原文
replacement 后没有 token 收益，且也没有上下文压力
```

## Tool Paging 让压缩变得可接受

压缩旧历史会丢失细节，所以 `virtual-context` 不只提供 summary，还给模型提供恢复工具：

- `vc_expand_topic`：按 topic 展开完整原文或 segment。
- `vc_find_quote`：按字面量搜索 raw turns，适合日期、数字、名字、版本号。
- `vc_search_summaries`：搜索压缩后的 summaries / segments。
- `vc_restore_tool`：恢复被 stub 的 tool call / tool output。

工具定义在：

- `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context/virtual_context/core/tool_loop.py`

这套机制背后的原则是：

```text
默认上下文提供压缩视图；
需要细节时，由模型主动 page in 原文；
压缩文本必须携带可追溯引用。
```

这和 ctxpress 里的渐进式打开 MemoryEvent / turn full 是同一种方向。

## Tag Stability

`virtual-context` 还强调 compaction 后 tag 不变：

- `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/virtual-context/docs/design.md`
- “Tag Preservation Through Compaction”

segment 被压缩成 summary 后，原有 tag 会被继承；deep compaction 后 tag 仍继续继承。这样 retrieval 不依赖 raw text 是否还在当前 prompt 中。

抽象成一句话：

```text
raw text 可以被压缩，索引锚点不能漂移。
```

这对 ctxpress 很重要：MemoryEvent 闭合后，event summary 可以替代旧 turn full，但 event id、turn refs、facts、source refs、embedding / keyword index 应该稳定保留。

## 对 ctxpress 的启发

ctxpress 现在讨论的策略可以拆成两个独立动作：

### 1. Event Compaction

当 `MemoryEvent` 闭合时：

```text
MemoryEvent closed
  -> 生成 stable event summary
  -> 保留 raw event / turn refs
  -> 标记该 event 已具备 compression-ready 状态
```

这一步只是“准备压缩资产”，不等于本轮 request 一定改 forwarded payload。

### 2. Event Flush / Materialization

每轮 request 决定是否把 closed event 的 full turns 替换为 event summary：

```text
if event 已闭合
and event 在 protected recent window 之外
and cache flush gate 允许:
    用 event summary 替换旧 full turns
else:
    保留 raw full turns
```

如果 event 和 recent full window 有重叠，应当拆开处理：

```text
E1 contains T1, T2, T3, T4
current = T5
recent_full_turns = 2

payload:
  E1 summary
  T3 full
  T4 full
  T5 current
```

recent full window 永远优先于压缩。

## 建议的 ctxpress 状态字段

可以考虑引入类似水位线，但按 ctxpress 的语义命名：

```text
event_compacted_through_turn_index
event_flushed_through_turn_index
last_request_time
cache_flush_ttl_s
protected_recent_full_turns
```

或者更 MemoryEvent 化：

```text
closed_event_ids
compression_ready_event_ids
flushed_event_ids
pending_flush_event_ids
```

两种方式的差别：

- turn-index 水位线更接近 provider payload mutation，适合替换历史 messages。
- event-id 集合更贴合 MemoryEvent，但处理 event 与 recent window 重叠时更复杂。

一个折中方案是：

```text
每个 MemoryEvent 记录:
  event_id
  status: open | closed
  summary_version
  first_turn_index
  last_turn_index
  compression_ready_at
  flushed_at_request_id | null

session 记录:
  flushed_through_turn_index
  last_request_time
```

## 建议的 ctxpress Flush Gate

可先实现一个保守版本：

```text
if cache_defer_enabled is false:
    allow_event_compression = true

else if raw_tokens > context_window * hard_threshold:
    allow_event_compression = true
    reason = hard_budget_force_flush

else if now - last_request_time >= cache_flush_ttl_s:
    allow_event_compression = true
    reason = cache_cold

else if pending_closed_events_need_flush:
    allow_event_compression = false
    reason = cache_warm_defer

else:
    allow_event_compression = true
    reason = already_flushed
```

TUI 可以把这件事展示成用户能理解的状态：

```text
Context compression
  ready: 3 closed events
  applied: 2 events
  pending: 1 event deferred for warm cache
```

## Add Memory 与 Compression 要分开

ctxpress 当前 context assembly 同时承担两件事：

1. 用 memory 压缩旧上下文。
2. 从历史 memory 中额外召回相关 cards。

这两件事的 cache 影响不同：

- Compression 会改写历史前缀，最容易破坏 cache。
- Add memory 更像 late mutable suffix，天然更适合每轮变化。

因此建议后续 materializer 明确分层：

```text
stable prompt prefix
compressed closed events, only when flush gate allows
recent full turns
retrieved memory cards, thresholded and inserted late
current user turn
```

对于 add memory，先加 relevance threshold：

```text
if card.score >= memory_card_relevance_threshold:
    allow greedy fill
else:
    reject from context window, log as low relevance
```

这样可以避免“低相关但排进 top-k 的 card 仍被塞入上下文”。

## 重要限制

1. Cache miss 不能完全避免。第一次把压缩结果真正 flush 到 payload 时，旧 prefix 必然变化。
2. 不能每轮重写 summary。closed event 的 summary 应保持稳定；如果必须更新，应版本化并视为明确 cache break。
3. 动态 retrieved memory 仍会每轮变化，所以应放在 late mutable block，而不是 system prompt 或历史前缀中。
4. 如果 provider payload 已超硬阈值，cache 保护必须让位于 context budget。
5. Tool paging 必须可靠，否则压缩旧 full turns 会让模型无法恢复细节。

## 可迁移原则

可以把 `virtual-context` 的 cache 保护总结成五条原则：

1. **Prepare early, mutate late**：压缩资产可以早准备，payload 改写要晚应用。
2. **Separate compacted from flushed**：状态已压缩和 payload 已应用必须分开记录。
3. **Protect the recent window**：最近若干 turn 始终 full，保证对话连贯性。
4. **Make compression recoverable**：summary 必须带 refs，并配合工具打开 full detail。
5. **Prefer stable summaries**：闭合事件的压缩表示应尽量稳定，避免每轮造成 cache break。

## 对 ctxpress 下一步方案的建议

短期可以先做三件事：

1. 为 add memory 增加 `memory_card_relevance_threshold`，只让高相关 card 进入 greedy assembly。
2. 将 closed MemoryEvent 的 summary replacement 从现有 replacement materializer 中独立成 compression layer。
3. 引入 cache-aware flush gate，先支持 `cache_warm_defer` 和 `hard_budget_force_flush` 两种原因即可。

中期再补：

1. TUI 展示 compression ready / applied / deferred。
2. materialized payload metadata 记录每个 compressed event 的 refs、summary_version、overlap_recent_turn_ids。
3. detail tool 支持从 event summary 追溯打开 event full / turn full。

最终目标是：

```text
MemoryEvent 闭合后，语义上可以被压缩；
但只有在 cache-friendly 或 budget 必要的时机，才进入真实 payload；
进入 payload 后保持稳定，并允许模型通过工具恢复细节。
```
