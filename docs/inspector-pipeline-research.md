# Inspector Pipeline 调研文档

> 基于 `ctxpress.full.yaml` 配置启动，围绕 `2 inspector pipeline` 中 `canonicalization`、`memory`、`retrieval`、`add memory`、`assembly`、`materialization` 六个阶段的完整分析。

---

## 0. 总体时间线

整个 ctxpress 有两条独立的时间线：

| 时间线 | 性质 | 触发方式 |
|--------|------|----------|
| **请求路径 (Hot Path)** | 同步（每个请求必经） | 客户端请求到达 proxy 时同步执行 |
| **后台记忆构建 (Background)** | 异步（请求完成后离线） | `RequestEnd` 事件触发 `MemoryEventScheduler` |

**Inspector Pipeline** 是第一条时间线的**事后回顾视图**——它读取存储中持久化的各阶段数据，为每个 stage 构造 trace，并通过 `GET /_api/turns/{turn_id}/inspector` 暴露。

### 请求路径时间线

```
客户端请求到达 proxy
 │
 ├─[1] 解析 JSON body、检测 provider format
 ├─[2] 分析 payload (token 计数等)
 ├─[3] canonicalization ─── 提取 CanonicalTurn
 ├─[4] 同步 visible history (若 memory.enabled)
 ├─[5] HITL hold 检查
 │
 ├─[auto 模式分支]
 │  ├─ 状态决策: choose_auto_context_state()
 │  ├─ 等待 MemoryEventScheduler idle
 │  ├─ memory 最小索引检查
 │  ├─ compression plan
 │  ├─ retrieval ─── MemoryRetrievalService.retrieve()
 │  ├─ add_memory ─── 低相关度过滤 → 上下文覆盖度过滤
 │  ├─ assembly ─── GreedyAssemblyPlanner.plan_candidate_set()
 │  ├─ materialization ─── materialize_memory_assembly_plan()
 │  └─ 转发改写后的 payload → upstream
 │
 └─[fallback] 透明转发原始 payload → upstream
```

### 后台记忆构建时间线

```
RequestEnd 事件
 │
 └─ MemoryEventScheduler.handle_event()
    │
    ├─ 收集 RequestStart 配对
    ├─ 过滤辅助请求、错误请求
    ├─ 调度后台 asyncio task
    │
    └─ MemoryEventBuilder.process_session()
       ├─ 获取 closed canonical turns
       ├─ 提取 topic signals (LLM / fallback deterministic)
       ├─ 决定边界候选人 (MI + keyword hybrid score)
       ├─ LLM 边界细化
       ├─ 分组 turns → MemoryEvents
       ├─ 生成 event summaries (LLM)
       ├─ 生成 boundary anchors (LLM)
       ├─ 写入 raw context refs
       ├─ 固化 event facts (LLM + fallback)
       └─ 检测 event relations
```

---

## 1. Canonicalization

### 触发条件

**触发时机**: 每个请求到达 proxy 时立即执行。

**触发条件**:
- `body_bytes` 非空
- Content-Type 包含 `json` 或 body 看起来像 JSON
- 能成功 `json.loads`

### 执行时机

在 `_dispatch()` 中 (约第 270-291 行):

```python
# ctxpress/proxy/server.py:270-288
if body_bytes:
    ctype = request.headers.get("content-type", "").lower()
    if "json" in ctype or _looks_like_json(body_bytes):
        parsed = json.loads(body_bytes)
        fmt = detect_format(parsed, path)
        analysis = analyzer.analyze(parsed, fmt)
```

### 核心逻辑

调用 `canonical_turn_from_request()` (`ctxpress/memory/canonical_turns.py:19-58`):

1. 从 raw body 中提取 `messages` 列表
2. 找到**当前 user turn** 的文本 (`user_intent_text`)
3. 提取 tool_outline（所有 tool_use/tool_result/tool_calls 的描述行）
4. 计算 `source_refs`（基于 payload 路径的可引用 ID）
5. 生成 `content_hash`（user_text + assistant_text + tool_outline + source_refs 的 SHA256）
6. 返回 `CanonicalTurn` dataclass

### 数据来源

- **写时**（存储）: 当请求完成后，`RequestEnd` 事件触发写入 `canonical_turns` 表 + assistant_text 回填
- **读时**（Inspector）: 从 `store.list_canonical_turns(session_id)` 查找。若存储中无记录，则从 raw body **reconstruct**；若 raw body 也不可用 → `status: "unavailable"`, `reason: "raw_request_unavailable"`

### Inspector 展示

`_canonicalization_trace()` (`ctxpress/inspector/pipeline.py:53-87`):

```json
{
  "status": "available" | "unavailable",
  "source": "store" | "reconstructed" | "unavailable",
  "turn_id": "...",
  "content_hash": "sha256:...",
  "provider_format": "openai_chat",
  "user_text_preview": "...",
  "assistant_text_available": true,
  "tool_outline_available": true,
  "source_refs": ["..."]
}
```

---

## 2. Memory

### 概述

Memory 阶段在 **查看上下文** 的意义上分为两部分：

| 子阶段 | 路径 | 说明 |
|--------|------|------|
| **索引状态检查** | 请求 hot path | 检查是否存在 ready MemoryEvents（有 summary + raw_context_ref） |
| **历史同步** | 请求 hot path | `sync_visible_history()` 提取 payload 中已有的历史对话 turns |
| **后台构建** | 异步 background | `MemoryEventBuilder.process_session()` 构建 MemoryEvent 索引 |

### 2.1 历史同步 (Hot Path)

**触发条件** (`_sync_visible_memory_history()`, `server.py:1619-1697`):

- `config.memory.enabled == True`
- `store != None`
- 请求不是 `auxiliary` 类型

**触发时机**: 在 `RequestStart` 事件发射前，同一请求的 hot path 中 (约第 330-340 行)

**核心逻辑**:
1. 调用 `sync_visible_history()` 从当前 payload 的 messages 中提取**已闭合的历史 user/assistant turns**
2. 写入新的 CanonicalTurn 到 store（`history_sync=True` 标记）
3. 如果有新写入的 turns，调用 `memory_scheduler.schedule_session()` 触发后台 MemoryEvent 构建
4. 返回 `visible_history_turn_ids` 供后续阶段使用

### 2.2 背景 MemoryEvent 构建

**触发条件** (`MemoryEventScheduler.handle_event()`, `scheduler.py:22-57`):

- 接收到 `RequestEnd` 事件
- 请求不是 auxiliary 类型
- 请求没有 error（status_code < 400）

**核心逻辑** (`MemoryEventBuilder.process_session()`, `segmentation.py:156-230`):

1. 获取 session 下所有 closed canonical turns
2. 对每个 turn 提取 `TurnTopicSignal`（LLM → fallback deterministic）
3. 计算相邻 turn 的 MI (mutual information) + keyword overlap → hybrid boundary score
4. 取 top quantile 的 candidate boundaries，发送给 LLM 确认
5. 将 turns 分组为 `MemoryEvent`s（每个 event 是一组连续 turns）
6. 为每个 event 生成:
   - **EventSummary**: LLM 摘要 (800 chars max) + 关键词 + embedding
   - **BoundaryAnchor**: 相邻 event 之间的边界描述 (400 chars max)
   - **RawEventContextRef**: 指向原始 canonical turns 的引用
   - **Fact consolidation**: 对 closed events 固化事实 (LLM → fallback)
7. 检测 event 之间的 relations

### 2.3 最小索引检查 (Hot Path 决策用)

**触发条件** (`_memory_minimum_index_ready()`, `server.py:1857-1876`):

- Auto 模式启用
- `decision.state == "context_assembly"`

**核心逻辑**: 检查是否存在至少一个 active + closed 的 MemoryEvent 且同时具备:
- `summary_id` 不为空且对应的 `EventSummary` 存在
- `raw_context_ref_id` 不为空且对应的 `RawEventContextRef` 存在

### Inspector 展示

`_memory_pipeline_trace()` (`inspector/pipeline.py:90-164`):

```json
{
  "status": "available" | "index_missing" | "disabled",
  "enabled": true,
  "completed_turn_count": 12,
  "auto_trigger": "token_pressure",
  "assembly_threshold": 0.5,
  "run_after_turns_compat": 2,
  "event_count": 3,
  "ready_event_count": 2,
  "events": [
    {
      "event_id": "...",
      "status": "closed",
      "lifecycle_state": "active",
      "summary": { "text_preview": "...", "keywords": [...] },
      "boundary_anchor": { "text_preview": "..." },
      "raw_context": { "canonical_turn_ids": [...] },
      "facts": [...],
      "turns": [{ "turn_id": "...", "user_text_preview": "..." }]
    }
  ]
}
```

---

## 3. Retrieval

### 触发条件

**触发条件** (`_auto_memory_assemble_and_forward()`, `server.py:702-1617`):

1. Auto 模式启用 (`config.mode.default == "auto"` or `config.auto.enabled`)
2. 请求不是 auxiliary
3. `choose_auto_context_state()` 返回 `state == "context_assembly"`，意味着:
   - `turn_threshold` 模式: `current_turn_count > turn_threshold` (默认 2) **且** index_state == `"caught_up"`
   - `token_threshold` 模式: `raw_payload_tokens >= context_window * assembly_threshold` **且** index_state == `"caught_up"`
4. `_auto_memory_available()` 返回 True:
   - `config.memory.enabled`
   - `config.auto.memory_retrieval_enabled`
   - store 有 `list_canonical_turns` 和 `list_memory_events` 方法
   - `memory_retrieval` 服务不为 None
5. `_memory_minimum_index_ready()` 返回 True
6. `materialization_strategy` 不为 None (至少一种 assembly 启用)
7. `_current_user_query_text()` 非空
8. `MemoryEventScheduler.wait_idle()` 返回 True

### 核心逻辑

`MemoryRetrievalService.retrieve()` (`ctxpress/retrieval/service.py:64-161`):

```
Step 1: Embed query text → query vector
Step 2: 列出 session 的所有 MemoryEvents
        - eligible events: active + closed (同 conversation_id 优先)
        - open event turns (非 protected 的开放 event 中的 turns)
Step 3: 锚点扫描 (_scan_anchors)
        - 对每个 event 的 boundary_anchor embedding 做余弦相似度
        - 取 top anchor_top_k (默认 10)
Step 4: 区间扩展 + 重排 (_expand_and_rerank)
        - 围绕每个 anchor 的 event_index, 向 ±expansion_window (默认 3) 展开
        - 综合 score_summary (融合α) + score_context (融合1-α)
Step 5: 排名 (_rank_scores)
        - 按 event_score 降序, 取 top event_top_k (默认 10)
Step 6: 关系扩展 (_expand_related_events)
        - 对直接命中的 events, 沿 verified relations 扩展相关 events
        - 传播 score: seed.event_score × relation.confidence × type_weight
Step 7: Turn rerank (当 turn_rerank_enabled == True 或存在 open_turn_seeds)
        - 对检索出的 event turns 做逐 turn 语义重排
Step 8: Card projection
        - CardProjectionService.project_candidate_set()
        - 将检索结果投影为 ProjectedCard 对象
```

### 融合公式

```
event_score = fusion_alpha × score_summary + (1 - fusion_alpha) × score_context
```
默认 `fusion_alpha = 0.70`，优先考虑 summary 相似度。

### 降级路径 (fallback)

当以下情况发生时，不执行 retrieval，直接透明转发:

| Fallback 原因 | 条件 |
|---------------|------|
| `memory_event_index_missing` | 没有 eligible events 且没有 open turn seeds |
| `anchor_index_missing_summary_scan` | 没有 boundary anchor hits，降级为纯 summary scan |
| `retrieval_index_missing` | summary scan 也无结果 |
| `memory_retrieval_error` | retrieval 过程抛出异常 |
| `memory_retrieval_empty` | 检索到 0 张 candidate cards |

### Inspector 展示

`_retrieval_pipeline_trace()` (`inspector/pipeline.py:167-207`):

```json
{
  "status": "available" | "fallback" | "unavailable",
  "query_text_hash": "sha256:...",
  "query_embedding_model": "bge-m3",
  "candidate_card_count": 5,
  "retrieved_event_count": 3,
  "retrieved_turn_count": 2,
  "fallback_reason": null,
  "event_recall": [{ "event_id": "...", "rank": 1, "event_score": 0.85 }],
  "turn_rerank": [{ "turn_id": "...", "turn_score": 0.78 }],
  "card_projection": { "candidate_card_count": 5, "cards_by_kind": {"turn": 2, "fact": 3} },
  "top_cards": [{ "card_id": "...", "card_kind": "fact", "retrieval_score": 0.92 }]
}
```

---

## 4. Add Memory

### 概述

"Add Memory" 是 retrieval 结果进入 assembly 之前的**过滤/把关阶段**。它的作用是判断哪些检索到的 candidate cards 真正值得"添加到上下文"。

### 触发条件

**始终在 retrieval 之后、assembly 之前执行**（如果 retrieval 返回了 candidate cards）。

### 核心逻辑

代码位于 `server.py:1225-1267`，分两阶段过滤:

#### 阶段 1: 低相关度过滤

```python
# server.py:1225-1228
candidate_cards, rejected_low_relevance = _filter_memory_candidate_cards(
    candidate_cards,
    min_score=config.auto.memory_card_min_score,
)
```

- 过滤条件: `card.retrieval_score < min_score` (默认 0.0, 即不禁用)
- 被过滤的标记为 `rejected_low_relevance`

#### 阶段 2: 上下文覆盖度过滤

```python
# server.py:1229-1245
coverage = build_context_coverage(...)
candidate_cards, rejected_context_coverage, context_coverage_decisions = \
    filter_memory_cards_by_context_coverage(
        candidate_cards,
        coverage=coverage,
        enabled=config.auto.memory_context_coverage_filter_enabled,
    )
```

`classify_card_coverage()` (`coverage.py:131-154`) 判断卡片的状态:

| 状态 | 含义 | 动作 |
|------|------|------|
| `current_turn_overlap` | 卡片的 backing_turn_ids 包含当前 turn_id | **reject** |
| `already_visible_full` | 卡片所有 backing_turn_ids 都在 visible_full_turn_ids 中且不被压缩 | **reject** |
| `visible_but_compressed` | 卡片 backing_turns 在被压缩的 turns 中 | **keep** (压缩过仍需上下文) |
| `partially_visible` | 卡片部分 backing_turns 可见 | **keep** |
| `not_visible` | 卡片对应的内容不在当前 payload 中 | **keep** |
| `unknown` | 无法判断 | **keep** (或 skip 若 filter disabled) |

**Context Coverage 构建** (`coverage.py:60-80`):
- `visible_full_turn_ids`: 当前 payload 中可见的历史 turn IDs
- `current_turn_id`: 当前请求的 turn ID
- `recent_full_turn_ids`: 最近 N 个完整 turns (默认 4)
- `protected_turn_ids`: 被保护不应被覆盖的 turn IDs 的扩展集合（通过 content_hash 匹配）
- `compressed_turn_ids`: 被压缩计划替换的 turn IDs

### 过滤结果汇总

```python
trace["add_memory"] = {
    "candidate_card_count": 10,    # 检索到的总卡片数
    "accepted_card_count": 6,      # 通过过滤的卡片数
    "rejected_low_relevance_count": 1,
    "rejected_context_coverage_count": 3,
    "rejected_already_visible_count": 2,
    "rejected_current_turn_overlap_count": 1,
    "memory_card_min_score": 0.0,
    "context_coverage_filter_enabled": true,
    "context_coverage": { ... },
    "rejected_context_coverage": [ ... ]
}
```

### Inspector 展示

`_add_memory_pipeline_trace()` (`inspector/pipeline.py:210-241`):

```json
{
  "status": "available" | "unavailable",
  "candidate_card_count": 10,
  "accepted_card_count": 6,
  "rejected_low_relevance_count": 1,
  "rejected_context_coverage_count": 3,
  "rejected_already_visible_count": 2,
  "rejected_current_turn_overlap_count": 1,
  "memory_card_min_score": 0.0,
  "context_coverage_filter_enabled": true
}
```

---

## 5. Assembly

### 触发条件

**前置条件**: Add Memory 阶段有 accepted cards (len > 0)。

**触发时机**: 在 Add Memory 过滤之后立即执行。

### 核心逻辑

`GreedyAssemblyPlanner.plan_candidate_set()` (`ctxpress/assembly/greedy.py:38-64`)

#### 预算构建

`_memory_assembly_budget()` (`server.py:1899-1930`):

```python
available = max(0,
    base_window
    - reserved_provider   # system tokens + tool definitions
    - reserved_current    # 当前 user message tokens
    - reserved_recent     # 最近 turns 的 tokens (需保护)
    - safety              # safety_margin_tokens (默认 1024)
)
```

最大可用 tokens 受 `memory_assembly_max_tokens` (默认 8192) 限制。

#### 贪心规划

对每个候选卡片，按 `retrieval_score` 降序处理:

1. **Protected turn 检查**: 如果 card 的 `backing_turn_ids` 与 `protected_turn_ids` 重叠 → `omit`
2. **深度选择** (`_choose_depth`):
   - 按 `DEPTH_ORDER` 从 richest 到 poorest 尝试:
     - `full` → `summary` → `preview` → `stub` → `omit`
   - 检查 `allowed`: 深度是否可用、是否有 token cost
   - 检查 `budget`: cost 是否 ≤ 剩余预算
   - 选第一个满足条件的深度
3. **Placement 分配**: `original`（替换原位置）、`manifest`（追加到系统消息）、`appendix`、`omit`
4. **Decision trace**: 记录每次决策的原因

**Depth Order by Card Kind**:
```
event/turn/segment: full > summary > preview > stub > omit
fact:              full > stub > omit
tool_cluster:      full > stub > omit
tool_evidence:     summary > full > stub > omit
source_span:       full > preview > stub > omit
atom:              full > summary > preview > metadata > stub > omit
```

#### 空计划处理

如果所有 items 都是 omit 且无 compression，→ fallback 透明转发。

### Inspector 展示

`_assembly_pipeline_trace()` (`inspector/pipeline.py:244-289`):

```json
{
  "status": "available" | "unavailable",
  "materialization_strategy": "legacy_manifest",
  "plan_id": "assembly:abc123def456",
  "mode": "auto",
  "budget": { "context_window": 200000, "available_tokens": 8192, ... },
  "item_count": 6,
  "selected_item_count": 4,
  "selected_tokens": 3200,
  "items": [
    {
      "card_id": "...",
      "card_kind": "fact",
      "depth": "full",
      "placement": "manifest",
      "token_cost": 200,
      "reason": "selected because retrieval_score rank=1 and full fits budget",
      "origin_event_id": "...",
      "source_refs": ["..."]
    }
  ],
  "decision_trace": [
    { "card_id": "...", "selected_depth": "full", "decision": "selected" }
  ]
}
```

---

## 6. Materialization

### 触发条件

**前置条件**: Assembly 阶段有 selected items (depth != "omit")。

### 核心逻辑

`materialize_memory_assembly_plan()` (`ctxpress/assembly/materializer.py:29-98`):

#### Step 1: 构建 Manifest Sections

`memory_manifest_sections()` (`materializer.py:145-197`):

- 按 card_kind 分组:
  - `fact` → "Retrieved Facts"
  - `turn/event/segment/atom` → "Retrieved Memory"
  - `tool_cluster/tool_evidence` → "Retrieved Tool Evidence"
  - `source_span` → "Retrieved Sources"
- 为每个 selected card 生成对应深度的文本
  - `full`: 从 store 加载原始 turn text / event raw context
  - `summary/preview/metadata`: 使用 card.preview_text
  - `stub`: preview_text + source refs 引用

#### Step 2: 构建 Provider Graph

`build_provider_graph()` 分析原始 payload 结构，确定何处可以注入 manifest。

#### Step 3: Manifest Plan → Provider-Safe Payload

`build_manifest_plan()` + `materialize_manifest_payload()`:

- Wrapper: `ctxpress_memory_context`
- 将 manifest sections 插入系统消息或追加为新的 context message
- 确保符合 provider 格式要求

#### Step 4: 返回 MaterializedPayload

```python
MaterializedPayload(
    materialized_payload_id="mat_...",
    plan_id="assembly:...",
    payload={...},           # 改写后的完整 payload
    token_estimate=45000,
    changed_paths=["/system", "/messages/-1"],
    changed_blocks=["card:abc"],
    diff_summary={
        "original_tokens": 50000,
        "materialized_tokens": 45000,
        "estimated_tokens_saved": 5000
    },
    validation={"status": "ok", "errors": []},
    fallback={"state": "none", "reason": None},
    metadata={...}
)
```

### 替换策略 (replacement materialization)

当 `materialization_strategy == "replacement"` 时:

- `materialize_replacement_assembly_plan()` 替换 payload 中已可见的 messages
- 保留 `recent_full_turns` (默认 4) 完整不做替换
- 支持 `compression_only` + `add_memory_only` 路径
- 有 token growth guard (`max_memory_growth_tokens`)

### 降级路径

| 条件 | 行为 |
|------|------|
| `ReplacementMaterializationError` | fallback → transparent 转发原始 body |
| Materialization 异常 | fallback → transparent 转发原始 body |
| Manifest insertion 失败 | 使用 `fallback_memory_materialized_payload` 记录 |

### 记录持久化

- Assembly plan 写入 `assembly_plans` 表
- Materialized payload 写入 `materialized_payloads` 表
- Recipe 写入 `recipes` 表

### Inspector 展示

`_materialization_pipeline_trace()` (`inspector/pipeline.py:317-357`):

```json
{
  "status": "ok" | "fallback" | "none",
  "materialized_payload_id": "mat_abc123",
  "plan_id": "assembly:abc123",
  "provider_format": "openai_chat",
  "token_estimate": 45000,
  "diff_summary": { "original_tokens": 50000, "materialized_tokens": 45000, "estimated_tokens_saved": 5000 },
  "changed_paths": ["/system"],
  "changed_blocks": ["card:fact_001", "card:turn_007"],
  "validation": { "status": "ok", "errors": [] },
  "fallback": { "state": "none", "reason": null },
  "materialization_strategy": "legacy_manifest",
  "internal_detail_tools": { "enabled": false },
  "hitl_lineage": {},
  "payload_hash": "sha256:mat:..."
}
```

---

## 7. 关键决策节点汇总

### 是否进入 Auto Memory 路径?

```
config.mode.default == "auto" or config.auto.enabled
  AND request_kind != "auxiliary"
  AND choose_auto_context_state() == "context_assembly"
```

`choose_auto_context_state()` 决策树:

```
context_window <= 0  →  transport (context_window_unknown)
turn_threshold != None:
  current_turn_count <= turn_threshold  →  transport (below_turn_threshold)
  index_state != "caught_up"            →  transport (index_{state})
  else                                  →  context_assembly (turn_threshold_met)
token_threshold mode:
  raw_payload_tokens < threshold_tokens  →  transport (below_token_threshold)
  index_state != "caught_up"            →  transport (index_{state})
  else                                  →  context_assembly (token_threshold_met)
```

### 是否执行 Retrieval?

```
decision.state == "context_assembly"
  AND logical_turn_entry == True
  AND _auto_memory_available() == True
  AND _memory_minimum_index_ready() == True
  AND materialization_strategy != None
  AND query_text != ""
```

### 是否通过 Add Memory?

```
retrieval 成功返回 candidate_cards
  → _filter_memory_candidate_cards (min_score)
  → filter_memory_cards_by_context_coverage (enabled)
  → accepted cards > 0 OR compression_plan.has_compression
```

### 是否执行 Assembly?

```
accepted cards > 0 → GreedyAssemblyPlanner
selected items > 0 OR compression_plan.has_compression
```

### 是否执行 Materialization?

```
selected items > 0 → materialize_memory_assembly_plan()
selected items == 0 & compression → compression_only
both empty → fallback transparent forward
```

---

## 8. 相关源码索引

| 阶段 | 核心文件 | 关键函数 |
|------|---------|----------|
| canonicalization | `memory/canonical_turns.py` | `canonical_turn_from_request()`, `canonical_turn_with_response()` |
| memory (hot path) | `proxy/server.py` | `_sync_visible_memory_history()`, `_memory_minimum_index_ready()` |
| memory (background) | `memory/scheduler.py` | `MemoryEventScheduler.handle_event()` |
| memory (build) | `memory/segmentation.py` | `MemoryEventBuilder.process_session()` |
| retrieval | `retrieval/service.py` | `MemoryRetrievalService.retrieve()` |
| add_memory | `proxy/server.py` | `_filter_memory_candidate_cards()`, `filter_memory_cards_by_context_coverage()` |
| coverage | `assembly/coverage.py` | `build_context_coverage()`, `classify_card_coverage()` |
| assembly | `assembly/greedy.py` | `GreedyAssemblyPlanner.plan_candidate_set()` |
| materialization | `assembly/materializer.py` | `materialize_memory_assembly_plan()` |
| inspector pipeline | `inspector/pipeline.py` | `build_pipeline_trace_for_turn()` |
| inspector API | `web/routes.py` | `GET /_api/turns/{turn_id}/inspector` |
| auto policy | `proxy/auto_policy.py` | `choose_auto_context_state()` |
| config | `config.py` | `Config`, `AutoConfig`, `MemoryConfig` |
