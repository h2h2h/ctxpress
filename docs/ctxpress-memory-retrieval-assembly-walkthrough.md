# ctxpress Memory Retrieval + Context Assembly 机制实例走读：宏观与微观

> 实例分析文档 · 2026-05
> 基于 `ctxpress.full.yaml` 配置，沿 TUI 链路分析 memory retrieval、auto assembly、HITL assembly 三条路径

---

## 场景设定

**用户**：通过 OpenCode（TUI 模式）开发一个 Python Web 应用，ctxpress 作为透明代理运行在 `127.0.0.1:5757`。

**配置** (`ctxpress.full.yaml`)：

```yaml
listen:
  host: 127.0.0.1
  port: 5757

upstream:
  url: https://token-plan-cn.xiaomimimo.com/v1   # 上游 LLM provider
  timeout_s: 600

observe:
  persist:
    enabled: true
    path: ~/.ctxpress/ctxpress-full.db
    scrub_secrets: true

context_window:
  default: 1000000         # 1M token 物理窗口
  per_model_prefix:
    deepseek-v4-flash: 200000

# ── Memory Pipeline ──
memory:
  enabled: true
  run_after_turns: 2      # 积累 2 个新 turn 才触发 MemoryEvent 构建
  embedding:
    provider: sentence-transformers
    model: bge-m3
    device: mps           # Apple Silicon GPU 加速
    normalize: true
  llm:
    provider: deepseek
    model: deepseek-v4-flash
    api_key_env: DEEPSEEK_API_KEY
    base_url: https://api.deepseek.com
    max_concurrent: 2
  segmentation:
    mi_quantile: 0.35     # 前 35% 的 MI 边界候选进入 LLM 验证
    boundary_threshold: 0.75
    max_prompt_chars: 6000
  retrieval:
    anchor_top_k: 10      # 粗检索召回 top-10 boundary anchors
    expansion_window: 3   # anchor 两边各展开 3 个 event
    fusion_alpha: 0.70    # summary 分数权重, context 分数权重 = 0.30
    event_top_k: 10       # 最终返回 top-10 events
    turn_rerank_enabled: true

# ── Auto Assembly ──
auto:
  enabled: true
  threshold_soft: 0.70
  threshold_hard: 0.85
  memory_retrieval_enabled: true
  memory_retrieval_timeout_s: 30
  memory_assembly_max_tokens: 8192
  memory_assembly_safety_margin_tokens: 1024
  memory_recent_full_turns: 4    # 最近 4 轮永不 evict

# ── HITL Assembly ──
hitl:
  enabled: true
  trigger:
    threshold: 0.70      # 当 payload tokens >= 70% 窗口时触发 hold
    manual_hold_next: true
  hold_timeout_seconds: 300
  ping_interval_seconds: 30

mode:
  default: auto
```

**对话时间线**：

| Turn | 用户话题 | 关键 action |
|------|---------|-------------|
| 1 | 搭建 FastAPI 项目 + JWT 认证 | 生成 project structure |
| 2 | 设计 User 模型 (SQLAlchemy) | `Edit models.py` |
| 3 | 实现 JWT middleware | `Write auth.py` |
| 4 | 设计 Post 模型 (外键到 User) | `Edit models.py` |
| 5 | REST API 路由设计 | `Write routers.py` |
| 6 | 错误处理中间件 | `Edit middleware.py` |
| 7 | refresh token 轮换实现 | `Write token_manager.py` |
| 8 | pytest 测试框架搭建 | `Write test_auth.py` |
| 9 | Alembic 数据库迁移 | shell: `alembic init` |
| 10 | Docker 部署配置 | `Write Dockerfile` |

**当每个 turn 到达时，ctxpress 同时运行两条路径**：
1. **同步路径**：透明转发到上游 LLM，流式回传 bytes（0 额外延迟）
2. **异步路径**（后台）：记忆构建（Event Segmentation）→ 等待下一个请求时触发 Auto Memory Assembly

---

## 1. 总览：三条路径一条链路

ctxpress 的 memory retrieval + context assembly 的核心设计理念：

```
Memory Pipeline（后台异步）
  CanonicalTurn → Topic Signal → Boundary Detection → MemoryEvent → Embedding + Summary + Anchor

Retrieval Pipeline（请求同步）
  当前 Query → Embedding → Anchor Scan → Expansion → Rerank → Turn Rerank → CandidateSet

Assembly Pipeline（请求同步，在 retrieve 之后）
  CandidateSet → Card Projection → Greedy Planner → Manifest → Materialization → Forward

HITL Path（请求同步，当 hold 触发时）
  Hold → Build Review → Wait for Draft → Compile → Materialize → Forward
```

三条路径**共享同一个 `AssemblyPlan`** 数据结构。Auto 模式自动填充它；HITL 模式先让 Auto 模式生成基础版本，然后用户在 TUI 上编辑同一个 plan。

---

## 2. 记忆管线：Turn → MemoryEvent

> 核心思想：不仅存储原始对话，还要把对话按话题边界切割成可检索的 MemoryEvent，每个 Event 携带 summary、anchor、facts 和原始文本引用。

### 2.1 CanonicalTurn 构造

当 LLM 响应返回后，`on_turn_complete` 后台线程触发 `memory_scheduler`：

```python
# ctxpress/proxy/server.py — _dispatch() 返回后
# memory_scheduler 监听 RequestEnd 事件
scheduler = MemoryEventScheduler(
    store=store,
    embedding_provider=embedding_provider,
    llm_provider=memory_llm_provider,
    config=memory_config,
)
```

**CanonicalTurn 存储**（`ctxpress/memory/canonical_turns.py`）：

```python
CanonicalTurn(
    turn_id="turn:abc123:1",
    session_id="sess:xyz789",
    turn_index=1,
    timestamp=1717000000.0,
    request_id="req-001",
    user_text="帮我搭建一个 FastAPI 项目，需要 JWT 认证和 SQLAlchemy 数据库",
    assistant_text="好的，我们来搭建 FastAPI 项目...",
    tool_outline="",        # 工具调用摘要（如果有 tool_use）
    source_refs=("src/main.py", "src/auth.py", "src/models.py"),
    content_hash="sha256:abcdef...",
)
```

`run_after_turns: 2` 配置意味着：当有 2 个 **新的 closed turn** 积累后，`MemoryEventBuilder.process_session()` 才被触发。

### 2.2 Topic Signal 提取

`MemoryEventBuilder.process_session()` 对每个 CanonicalTurn 调用 `_extract_topic_signal()`：

```
Step 1: LLM 提取（如果 MemoryLLMProvider 可用）
  输入: turn 的 user_text + assistant_text（截断到 max_prompt_chars=6000）
  Prompt: "Extract a compact retrieval topic and durable fact candidates..."
  LLM 返回:
    {
      "topic": "FastAPI project initialization with JWT and SQLAlchemy",
      "keywords": ["fastapi", "jwt", "sqlalchemy", "auth", "project-setup"],
      "facts": [
        {"subject":"FastAPI","verb":"chosen as","object":"web framework",...},
        {"subject":"JWT","verb":"used for","object":"authentication",...}
      ]
    }

Step 2: 如果 LLM 失败或返回空 → deterministic fallback
  用 keyword extraction 从 turn text 中提取实体

Step 3: 生成 TurnTopicSignal
  TurnTopicSignal(
      signal_id="signal:turn:abc123:1",
      turn_id="turn:abc123:1",
      topic="FastAPI project initialization...",
      keywords=("fastapi", "jwt", "sqlalchemy", "auth"),
      topic_text="FastAPI project initialization with JWT and SQLAlchemy fastapi jwt sqlalchemy auth",
      embedding_ref="emb:bge-m3:...",  // bge-m3 embedding of topic_text
  )
```

### 2.3 Boundary Detection（边界检测）

这是 ctxpress 的 ES-Mem 分段核心。对相邻 turn pair（Turn i 和 Turn i+1），判断它们是否应该分到不同的 MemoryEvent。

```
双信号混合边界评分:

1. Gaussian Mutual Information (MI) — 语义发散度
   - 用相邻 turn 的 embedding 向量计算 MI
   - MI 越低 → 话题越不同 → 越可能是边界
   - 标准化到 [0,1]: mi_boundary_score = (MI - min) / (max - min)

2. Keyword Overlap — 词汇重叠
   - 提取两个 turn 中的关键词
   - 比较关键词交集: 重叠越少 → 越可能是边界
   - boundary_score = 1.0 - overlap

3. 混合边界分数 (Hybrid Boundary Score):
   hybrid = (mi_boundary_score * 0.70 + keyword_boundary_score * 0.30) / 1.0
```

**代码路径**（`ctxpress/memory/segmentation.py:873-929`）：

```python
def _boundary_edge_scores(mi_scores, signals, segmentation):
    mi_boundary_scores = _mi_boundary_scores(mi_scores)
    hybrid_boundary_score = (
        (mi_boundary_scores[i] * 0.70) + (keyword_boundary_score * 0.30)
    ) / 1.0
    return _BoundaryEdgeScore(..., hybrid_boundary_score=hybrid_boundary_score)
```

**Top-fraction 筛选**（`mi_quantile: 0.35`）：
只把 hybrid 分数**最高的 35%** 边界候选送给 LLM 做精细化验证，避免全量 LLM 调用。

```python
def _top_hybrid_boundary_candidate_ids(..., top_fraction=0.35):
    selected_count = max(1, ceil(len(scored_edges) * 0.35))
    selected = sorted(by_hybrid_score)[:selected_count]
    # 只有这些候选进入 LLM 验证
```

**LLM 边界验证**（`ctxpress/memory/segmentation.py:346-433`）：

给每个候选发送 prompt：

```
"Decide whether the right turn begins a new MemoryEvent.
 Use Topic_Shift/New_Task/Different_Topic for boundaries,
 Same_Topic/Direct_Resp/Continuation for continuations.
 
 Left topic: "FastAPI project setup..."
 Right topic: "Design User model with SQLAlchemy"
 
 Return JSON: {high_label, high_prob, low_label, low_prob, boundary_probability}"
```

如果 `boundary_probability >= 0.75`（`boundary_threshold`），接受该边界。

**Sticky accepted boundaries**（`_sticky_accepted_boundaries`）：

之前已标记为 accepted 的边界在后续 reprocessing 中**自动接受**，不重新调用 LLM。只有不再匹配当前 turn 序列的边界才会被 supersede。

### 2.4 Event 形成

根据 accepted boundaries 将 turns 分组为 MemoryEvent：

```
Session: sess:xyz789

Accepted boundaries:
  Turn 2↔3  (User model → JWT middleware)   ← 边界
  Turn 6↔7  (错误处理 → refresh token)      ← 边界
  Turn 8↔9  (pytest → Alembic migration)    ← 边界

MemoryEvent groups:
  Event 0: [Turn 1, Turn 2]           → status=closed
  Event 1: [Turn 3, 4, 5, 6]          → status=closed
  Event 2: [Turn 7, 8]                → status=closed
  Event 3: [Turn 9, 10]               → status=closed (如果后面没更多 turn 就是 open)
```

**Event Summary 生成**（每个 closed event，异步 LLM 调用）：

```json
{
  "summary": "Built FastAPI project with JWT authentication and User model using SQLAlchemy ORM.",
  "keywords": ["fastapi", "jwt", "auth", "sqlalchemy", "user-model"]
}
```

**Boundary Anchor 生成**（每个 closed event 记录"为什么这里开始新 Event"）：

```json
{
  "anchor": "Transition from authentication setup to database model design."
}
```

Anchor 被嵌入 bge-m3 → 成为粗粒度检索索引。

### 2.5 完整 MemoryEvent 存储

```
MemoryEvent(
    event_id="event:sess:xyz789:turn:abc123:2",
    session_id="sess:xyz789",
    event_index=0,
    start_turn_id="turn:abc123:1",
    end_turn_id="turn:abc123:2",
    status="closed",
    lifecycle_state="active",
    summary_id="summary:event:sess:xyz789:turn:abc123:2",
    boundary_anchor_id="anchor:event:sess:xyz789:turn:abc123:2",
    raw_context_ref_id="raw:event:sess:xyz789:turn:abc123:2",
)

EventSummary(
    summary_id="summary:event:...",
    event_id="event:...",
    text="Built FastAPI project with JWT authentication...",
    keywords=("fastapi", "jwt", "auth", ...),
    embedding_ref="emb:bge-m3:...",    // summary text → bge-m3 embedding
    summary_status="ready",
)

BoundaryAnchor(
    boundary_anchor_id="anchor:event:...",
    from_event_id=None,     // 第一个 event
    to_event_id="event:...",
    text="Session start - FastAPI project initialization",
    embedding_ref="emb:bge-m3:...",    // anchor text → bge-m3 embedding
)

RawEventContextRef(
    raw_context_ref_id="raw:event:...",
    canonical_turn_ids=("turn:abc123:1", "turn:abc123:2"),
    source_refs=("src/main.py", "src/auth.py", "src/models.py"),
)
```

**关键洞察**：每个 MemoryEvent 有**三个 embedding 向量**：
1. summary embedding → 细粒度检索（"这个 event 是什么"）
2. boundary anchor embedding → 粗粒度检索（"这个 event 从哪里开始、和上一个 event 的区别"）
3. topic signal embedding → turn 级别检索

---

## 3. 粗到细检索管线 (Coarse-to-Fine Retrieval)

> 当用户发出第 11 轮请求时，Auto 模式激活 retrieval。

### 3.1 策略决策：是否触发 Assembly

在 `_dispatch()` 中，**HITL hold 优先级高于 auto memory**。只有当 HITL 没有触发、且 auto 阈值满足时，才进入 auto memory 路径：

```python
# ctxpress/proxy/server.py — _dispatch()

# Step 1: HITL hold check (先于 auto)
should_hold = False
if config.hitl.enabled:
    manual_hold = latch.consume() is not None    # 用户手动了 "hold next"
    threshold_hold = analysis.total_tokens / context_window >= 0.70  # 70% 阈值
    should_hold = manual_hold or threshold_hold

if should_hold:
    return await _hold_and_forward(...)   # 走 HITL 路径

# Step 2: Auto memory 路径 (HITL 没触发)
decision = choose_auto_context_state(
    raw_payload_tokens=analysis.total_tokens,    # ~15,000 tokens
    context_window=200000,                       # deepseek-v4-flash 的窗口
    assembly_threshold=0.50,                     # auto 的阈值
    index_state="caught_up",                     # 记忆索引就绪
    current_turn_count=11,
    turn_threshold=2,                            # 需要至少 3 轮
)
# → decision.state = "context_assembly"
# → 触发 auto memory assembly
```

**`choose_auto_context_state` 的双重触发条件**（`ctxpress/proxy/auto_policy.py:39-140`）：

```
1. Turn threshold (turn_threshold=2):
   current_turn_count > 2 AND index is "caught_up"
   → 需要至少 3 轮对话 + 记忆索引就绪

2. Token threshold (fallback, assembly_threshold=0.50):
   raw_payload_tokens >= context_window * 0.50 AND index is "caught_up"
   → 需要 token 使用量超过 50% + 记忆索引就绪
```

### 3.2 粗检索：Anchor Scan

**Step 1: Query Embedding**

```python
# ctxpress/retrieval/service.py:52-56
query_text = "refresh token 轮换的具体实现是什么？"
query_vector = bge-m3.embed(query_text)   # 1024-dims 向量
```

**Step 2: 遍历所有 closed events 的 boundary anchors**

```python
# service.py:157-179 - _scan_anchors()
for event in closed_events:
    anchor = event.boundary_anchor    # "Transition from auth to database design"
    anchor_vector = anchor.embedding  # bge-m3 vector
    score = cosine_similarity(query_vector, anchor_vector)
    hits.append(AnchorHit(
        boundary_anchor_id=anchor.boundary_anchor_id,
        score_boundary=score
    ))

# 返回 top-10 (anchor_top_k: 10)
hits.sort(key=lambda h: -h.score_boundary)[:10]
```

**为什么用 anchor 而不是 summary？**

Anchor 描述的是"Event 之间的转变"，捕获的是**话题的结构变化**。
"refresh token" 的 query 匹配到 "Transition from auth to database design" 这个 anchor，说明 auth 相关的 event 被命中了。

### 3.3 扩展窗口 (Expansion Window)

找到 top-10 anchor hits 后，对每个 hit 的 `to_event_id`，向两边扩展 `expansion_window=3` 个 event：

```
Anchor hit: Event 1 (auth related events, score=0.89)

Expansion:
  Event 0  (FastAPI init)     ← event_index - 1
  Event 1  (Auth + middleware)  ← 锚点
  Event 2  (Token refresh)    ← event_index + 1
  Event 3  (Deployment)       ← event_index + 2
  Event 4  (Testing)          ← event_index + 3
```

```python
# service.py:181-228 — _expand_and_rerank()
for hit in anchor_hits:
    anchor_index = event_by_id[hit.to_event_id].event_index
    for event in events:
        distance = abs(event.event_index - anchor_index)
        if distance <= 3:  # expansion_window
            state["score_context"] = max(state["score_context"], hit.score_boundary)
            state["expansion_distance"] = min(state["expansion_distance"], distance)
```

### 3.4 Rerank（重排序）

对每个被扩展到的 event，计算**融合分数**：

```python
# service.py:251-280 — _rank_scores()
event_score = (
    0.70 * score_summary           # summary 向量相似度 × 70%
    + 0.30 * score_context         # anchor 传播的 context 分数 × 30%
)
```

`fusion_alpha=0.70`：70% 的权重给 summary 语义匹配（细粒度），30% 给 boundary anchor 传播的上下文相关度（粗粒度）。

```python
rows.sort(key=lambda row: (
    -event_score,                   # 降序
    row.expansion_distance,         # 距 anchor 更近优先
    row.event.event_index,          # 事件顺序
))
# 取 top-10 (event_top_k: 10)
```

### 3.5 Fallback: Summary Scan

如果没有任何 event 有 boundary anchor（新 session）：

```python
# service.py:93-94
scores = self._summary_scan(query_vector, events)
# 直接用 query vector vs summary vector
# 没有 context score，纯粹按 summary 语义相似度排序
```

### 3.6 Turn Rerank（Turn 级别精炼）

`turn_rerank_enabled: true` 时，在 Event 级别检索之后，再做 turn 级别精排：

```python
# service.py:98-109
retrieved_turns = await rerank_turns(
    store=store,
    embedding_provider=embedding_provider,
    query_text=query_text,
    query_vector=query_vector,
    retrieved_events=top_10_events,
)
```

`rerank_turns` 使用**三个信号**计算每个 CanonicalTurn 的分数（`ctxpress/retrieval/turn_rerank.py`）：

```python
_SIGNAL_WEIGHTS = {
    "semantic": 0.55,        # turn text embedding vs query
    "lexical": 0.30,         # BM25-style keyword matching
    "typed_evidence": 0.15,  # tool outlines, file paths, facts
}
```

**Typed evidence** 包括：
- Source file paths（`.py` 文件路径）
- Tool outlines（Bash command, Edit, Write 等）
- Memory facts 关联到此 turn

这个多信号融合确保：当 query 是 "refresh token 轮换" 时，即使 turn 文本的语义相似度一般（因为代码中不一定出现这些中文词），lexical + typed_evidence 信号可以从文件路径和 tool 指令中找到 "token_manager.py"、"refresh_token" 等证据。

### 3.7 检索完整 Pipeline 时间线

```
T+0ms       _auto_memory_assemble_and_forward 开始
T+0ms       choose_auto_context_state → "context_assembly"
T+0ms       等待 memory_scheduler 空闲 → index 就绪
T+1ms       memory_retrieval.retrieve(
              query_text="refresh token 轮换的具体实现是什么？")
T+3ms       bge-m3 embedding(query_text) → 1024-dims vector
T+5ms       _scan_anchors: 遍历所有 event anchors → top-10 hits
T+7ms       _expand_and_rerank: 扩展窗口, 混合评分 → 10 candidates
T+15ms      rerank_turns: 3-signal fusion → turn 级别精排
T+80ms      card_projection: events + turns → ProjectedCard DTOs
T+82ms      返回 CandidateSet {10 events, 15 turns, 35 cards}
```

---

## 4. 上下文组装 — Auto 模式

> 核心思想：检索结果 → 投影为 Cards → 贪心 Planner 在 token 预算内挑选 → 注入 Manifest 到 payload。

### 4.1 检索 → Card Projection

`CardProjectionService.project_candidate_set()` 将检索结果投影为 Assembly Cards（`ctxpress/assembly/projection.py:43-59`）：

```
Retrieved Events + Turns
    │
    ▼
├── Event Cards (event:xxx)
│     depth: full (raw event text) / summary (LLM summary) / preview / stub / omit
│
├── Turn Cards (turn:xxx:yyy)
│     depth: full (turn text) / summary / preview / stub / omit
│
├── Fact Cards (fact:yyy)
│     depth: full (fact text) / stub / omit
│
├── Tool Evidence Cards (tool_evidence:xxx:yyy)
│     按 tool_outline 内容
│
└── Source Span Cards (source_span:xxx)
     文件路径引用
```

每个 `ProjectedCard` 携带：

```python
ProjectedCard(
    card_id="event:event:sess:xyz789:turn:abc123:7",
    card_kind="event",
    origin_event_id="event:sess:xyz789:turn:abc123:7",
    title="refresh token rotating implementation",
    preview_text="Implemented refresh token rotation...",
    full_text_ref="raw:event:...",   # 指向 RawEventContextRef
    available_depths=("full", "summary", "preview", "stub", "omit"),
    token_cost_by_depth={
        "full": 1850,      # 完整 event text
        "summary": 320,    # LLM summary
        "preview": 80,     # 裁剪后预览
        "stub": 8,         # 仅标题
        "omit": 0,         # 不包含
    },
    retrieval_score=0.93,  # 来自检索的融合分数
)
```

### 4.2 预算构建

```python
# ctxpress/proxy/server.py — _memory_assembly_budget()
budget = AssemblyBudget(
    context_window=200000,                        # deepseek-v4-flash
    reserved_provider_tokens=15000,               # 当前 payload 的 tokens
    reserved_current_user_tokens=50,              # 当前用户消息
    reserved_recent_context_tokens=8000,          # 最近 4 轮 (memory_recent_full_turns=4)
    safety_margin_tokens=1024,                    # memory_assembly_safety_margin_tokens
)

available_tokens = 200000 - 15000 - 50 - 8000 - 1024
                = 175926 tokens
```

### 4.3 Greedy Assembly Planner

`GreedyAssemblyPlanner.plan_candidate_set()` 是**确定性的、无 LLM 调用**的算法（`ctxpress/assembly/greedy.py:38-143`）：

```
1. 按 retrieval_score 降序 + kind priority 排序所有 cards

2. 对每个 card（按 rank 顺序）:
   a. 检查是否与 protected_turn_ids 重叠 → 重叠则 skip (omit)
   b. 按深度优先级尝试:
        event:  full → summary → preview → stub → omit
        turn:   full → summary → preview → stub → omit
        fact:   full → stub → omit
   c. 检查深度是否可用 (available_depths)
   d. 检查 token_cost 是否 ≤ remaining
        → 是: 选中该深度，扣除 budget
        → 否: 尝试下一个更浅的深度
        → 全部超预算: 选 omit

3. 输出 AssemblyPlan
```

**Depth Order（深度优先级）**：

```python
# ctxpress/assembly/greedy.py:22-31
DEPTH_ORDER = {
    "event": ("full", "summary", "preview", "stub", "omit"),
    "turn": ("full", "summary", "preview", "stub", "omit"),
    "segment": ("full", "summary", "preview", "stub", "omit"),
    "fact": ("full", "stub", "omit"),
    "tool_cluster": ("full", "stub", "omit"),
    "tool_evidence": ("summary", "full", "stub", "omit"),
    "source_span": ("full", "preview", "stub", "omit"),
    "atom": ("full", "summary", "preview", "metadata", "stub", "omit"),
}
```

**Kind Priority（种类优先级，split同类时）**：

```python
# ctxpress/assembly/greedy.py:318-328
_KIND_ORDER = {
    "turn": 0,          # 最高优先级
    "fact": 1,
    "tool_evidence": 2,
    "tool_cluster": 2,
    "source_span": 3,
    "event": 4,
    "segment": 4,
    "atom": 5,          # 最低优先级
}
```

Turn 卡片优先级最高——因为它们代表精确的原文信息。

### 4.4 Materialization（物化）

`materialize_memory_assembly_plan()` 将 `AssemblyPlan` 编译为 provider-safe 的修改后 payload（`ctxpress/assembly/materializer.py:29-98`）：

```
AssemblyPlan → ManifestSections → ManifestPlan → ProviderGraph → MaterializedPayload

ManifestSections:
  ├── "summaries" group: Event/Turn cards (summary/preview/stub 深度)
  ├── "facts" group: Fact cards
  ├── "tools" group: Tool evidence cards
  ├── "sources" group: Source span cards
```

**插入策略**：

```python
# materializer.py:41-46
graph = build_provider_graph(raw_payload, provider_format, atoms, model)
manifest_plan = build_manifest_plan(sections, graph)
# 在 provider payload 中找到安全的 system message block
# 注入 Context Manifest 为新的 content block
```

**最终 payload 结构**（OpenAI Chat 格式）：

```json
{
  "model": "deepseek-v4-flash",
  "messages": [
    {
      "role": "system",
      "content": [
        {"type": "text", "text": "[原始 system prompt]"},
        {
          "type": "text",
          "text": "<!-- ctxpress_memory_context -->\n## Retrieved Memory\n..."
        }
      ]
    },
    {"role": "user", "content": "refresh token 轮换的具体实现？"},
    ...  // 最近完整轮次
  ]
}
```

**Context Manifest 内容示例**：

```markdown
## Retrieved Memory

Turn 7 (full): refresh token 轮换实现
User: 你之前写的那个 refresh token 轮换...
Assistant: 这是 refresh token 的轮换逻辑...
Tools: Edit token_manager.py

## Retrieved Facts

- Preference: JWT 使用 RS256 签名
- Decision: refresh token 过期时间为 7 天
- Constraint: access token 30min 过期

## Retrieved Tool Evidence

Tool evidence: Edit token_manager.py
Tools: edit src/auth/token_manager.py (added 120 lines)
```

### 4.5 Forward（转发）

物化成功后：

```python
# ctxpress/proxy/server.py — _auto_memory_assemble_and_forward()
if is_streaming:
    await _forward_streaming(
        effective_body=materialized_body,
        forward_source="auto_memory"
    )
else:
    await _forward_buffered(
        effective_body=materialized_body,
        forward_source="auto_memory"
    )
```

**失败时 fallback**：

所有环节（检索失败、无结果、无预算、物化失败）都会走到 `_auto_memory_fallback_and_forward()`：

```python
# 回退为透明转发，forward_source 标记为 "auto_memory_fallback"
fallback = fallback_memory_materialized_payload(
    raw_payload=parsed,
    reason="retrieval returned no candidates",
)
```

**策略**：宁可透明转发（丢失记忆增强），绝不阻断用户请求。

---

## 5. 上下文组装 — HITL 模式

> 核心思想：在与 Auto 模式**共享同一个 `AssemblyPlan`** 的基础上，HITL 在 forward 之前插入一个可编辑的中断点。

### 5.1 Hold 触发

```python
# ctxpress/proxy/server.py — _dispatch()
should_hold = False
if config.hitl.enabled:
    manual_hold = latch.consume() is not None
    threshold_hold = analysis.total_tokens / context_window >= 0.70
    should_hold = manual_hold or threshold_hold
```

**双触发条件**：
- **阈值触发**：`total_tokens / context_window >= 0.70` → 上下文接近窗口上限，需要人工决策
- **手动触发**：用户通过 API 调用 `hold_next`（`manual_hold_next: true`）→ TUI 中按下 Hotkey

### 5.2 Hold 协调

```python
# ctxpress/proxy/server.py — _hold_and_forward()
# 1. Build review
review = _build_review(parsed, fmt, atoms, counter, config, store)
# review 包含: atoms, compact_view, proposed_recipe

# 2. Stream hold
outcome = await coordinator.hold_with_outcome(
    request_id=request_id,
    session_id=review.session_id,
    proposed_recipe=review.auto_recipe,  # Auto 模式的自动 plan
    timeout_s=300,                       # hold_timeout_seconds
    review=review,
)

# 3. Resolve
if outcome.status == "cancelled":
    # 透明转发（用户跳过 HITL）
    return await _forward_streaming(forward_source="hitl_cancelled")
else:
    # 应用 HITL draft 或回退为 proposed recipe
    body = _apply_draft_to_body(outcome.logical_draft, ...)
    return await _forward_streaming(forward_source="hitl")
```

流式请求期间，ctxpress 发送 SSE keepalive pings（间隔 `ping_interval_seconds=30s`）防止连接超时。

### 5.3 HITL Draft 编辑

在 TUI 中，用户看到 Auto 模式生成的 `AssemblyPlan` 投影为 Context Cards：

```
┌─────────────────────────────────────────────────────────────┐
│ HITL Context Review                      12/35 cards selected│
├───────────────┬─────────────────────────────────────────────┤
│ Facts         │ [x] JWT 使用 RS256 签名    full ▪ 12t      │
│               │ [x] refresh token 7天过期  full ▪ 8t       │
│               │ [ ] fastapi作为项目框架    omit             │
├───────────────┼─────────────────────────────────────────────┤
│ Summaries     │ [x] refresh token实现(full)  full ▪ 1850t  │
│               │ [x] JWT middleware(##)     summary ▪ 320t  │
│               │ [x] pytest测试框架(preview) preview ▪ 80t  │
│               │ [ ] Docker部署配置          omit            │
├───────────────┼─────────────────────────────────────────────┤
│ Tools         │ [x] Tool evidence(##)       summary ▪ 80t  │
│               │ [ ] File reads              omit            │
├───────────────┼─────────────────────────────────────────────┤
│ Sources       │ [x] src/auth/token_manager.py  preview ▪ 12t│
├───────────────┴─────────────────────────────────────────────┤
│ Budget: 8,192 tokens available  Selected: 2,362 tokens    │
│ [Compile] [Cancel: transparent forward]                     │
└─────────────────────────────────────────────────────────────┘
```

用户可以：
- 切换卡片深度（full → summary → preview → omit）
- 添加/移除卡片
- 点击 Compile 生成 `LogicalContextDraft`

### 5.4 Draft 编译

`compile_memory_hitl_draft()` 将用户的 `LogicalContextDraft` 编译回 `AssemblyPlan`：

```python
# ctxpress/assembly/hitl_adapter.py:176-294
def compile_memory_hitl_draft(
    *,
    raw_payload, provider_format, model, atoms,
    base_plan,       # Auto 模式生成的原始 plan
    cards,           # 所有 candidate cards
    draft,           # 用户编辑后的 LogicalContextDraft
    counter, store,
):
    # 验证
    missing = [card_id for card_id in draft.selections
               if card_id not in card_by_id]
    if missing:
        return CompileResult(status="error", ...)

    # Patch AssemblyPlan
    plan = patch_assembly_plan_from_logical_draft(base_plan, cards, draft)

    # 预算检查
    selected_tokens = sum(item.token_cost for item in plan.items)
    overflow = max(0, selected_tokens - plan.budget.available_tokens)
    if overflow > 0:
        return CompileResult(status="error", ...)

    # Materialize
    materialized = materialize_memory_assembly_plan(...)
    return CompileResult(status="ok", preview_payload=..., ...)
```

### 5.5 Auto 与 HITL 的收敛点

```python
# AssemblyPlan.mode field
AssemblyPlan(
    mode="auto",    # Auto 模式自动填充
    mode="hitl",    # HITL 编辑后
)
```

关键架构设计：
- **同一个数据流**：`_dispatch()` → `_auto_memory_assemble_and_forward()` 生成 initial `AssemblyPlan`。如果 HITL 触发，这个 plan 被展示给用户编辑；如果没触发，这个 plan 被自动物化。
- **共享物化器**：`materialize_memory_assembly_plan()` 对 auto 和 hitl 都能工作。
- **回退一致**：HITL cancel → transparent forward 和 auto assembly fail → fallback 都走透明转发。

---

## 6. 完整请求时间线

```
T+0ms       POST /v1/chat/completions 到达 ctxpress
T+1ms       Parse body, detect format (openai_chat)
T+2ms       PayloadAnalysis: 15,000 tokens
T+3ms       sync_visible_history() — 记录可见 turn IDs

    ┌─────────────────────────────────────────────────────────────┐
    │ [HITL Check]  config.hitl.enabled=true                     │
    │   usage_ratio = 15,000 / 200,000 = 7.5%                   │
    │   7.5% < 70% → 不触发 threshold hold                      │
    │   manual_hold = False → 不触发                             │
    │   → should_hold = False → 跳过 HITL                       │
    └─────────────────────────────────────────────────────────────┘

    ┌─────────────────────────────────────────────────────────────┐
    │ [Auto Memory Assembly]                                     │
    │                                                             │
    │ T+4ms   choose_auto_context_state()                        │
    │         turn_count=11 > 2, index="caught_up"               │
    │         → "context_assembly"                               │
    │                                                             │
    │ T+5ms   memory_scheduler.wait_idle(timeout=30s)            │
    │         → 就绪，index 已构建                                │
    │                                                             │
    │ T+6ms   memory_retrieval.retrieve(                         │
    │           query_text="refresh token 轮换..."               │
    │         )                                                   │
    │ T+10ms    bge-m3 embedding(query) → 1024-dims              │
    │ T+15ms    _scan_anchors: 遍历 anchors → top-10             │
    │ T+20ms    _expand_and_rerank: expansion + fusion           │
    │ T+60ms    rerank_turns: semantic+lexical+evidence          │
    │ T+85ms    card_projection: 10 events + turns → 35 cards    │
    │                                                             │
    │ T+90ms   GreedyAssemblyPlanner.plan_candidate_set(         │
    │            candidate_set,                                   │
    │            budget={175,926 available tokens},               │
    │          )                                                   │
    │          ┌─────────────────────────────────────────────┐    │
    │          │ Card 1: event:refresh_token (score 0.93)   │    │
    │          │   → full (1850t) fits budget ✓              │    │
    │          │ Card 2: turn:token_manager (score 0.89)    │    │
    │          │   → full (2100t) fits budget ✓              │    │
    │          │ Card 3: fact:jwt_rs256 (score 0.87)        │    │
    │          │   → full (12t) fits budget ✓                │    │
    │          │ ...                                         │    │
    │          │ Card 15: event:deployment (score 0.35)     │    │
    │          │   → omit (不相关，节省预算)                   │    │
    │          └─────────────────────────────────────────────┘    │
    │                                                             │
    │ T+95ms   materialize_memory_assembly_plan(plan, cards)     │
    │          → ManifestSections → ManifestPlan → payload       │
    │          → 注入 <ctxpress_memory_context> 到 system prompt │
    │                                                             │
    │ T+96ms   13/35 cards selected, 4,182 tokens added         │
    │          forward_source="auto_memory"                      │
    │          转发 enriched payload 到上游                       │
    └─────────────────────────────────────────────────────────────┘

T+96ms    上游 LLM 收到 19,182-token payload（而非原来的 15,000）
          ──── 等待 LLM 响应（5-30s）────
T+5000ms  流式响应开始返回（SSE bytes → 客户端，0 额外延迟）
T+15000ms 响应完成

T+15001ms [后台] RequestEnd event → memory_scheduler 触发
          ├── CanonicalTurn 构造（当前 turn 的 user + assistant）
          ├── run_after_turns 检查 → 积累 2 个新 turn 后
          │   MemoryEventBuilder.process_session() 运行
          │   ├── _extract_topic_signal (LLM ~2s)
          │   ├── _decide_boundaries (MI + LLM ~5s)
          │   ├── _write_events (summary, anchor, facts ~8s)
          │   └── 更新 memory index
          └── 完成。MemoryEvent 已加入索引。
             下一个请求的检索将能命中这个新 event。

总用户可见延迟增加: ~96ms（retrieval + assembly + materialization）
后台处理延迟: ~15s（异步，不阻塞任何请求）
```

---

## 7. 三条路径的对比

| 维度 | Transparent | Auto Memory Assembly | HITL Assembly |
|------|------------|---------------------|---------------|
| **触发条件** | 默认；或 auto 阈值未满足 | turn ≥ 3 且 index 就绪 | tokens ≥ 70% 窗口 或 手动 hold_next |
| **检索** | 无 | anchor scan → expansion → rerank → turn rerank | 共享 Auto 的 retrieval 结果 |
| **Assembly** | 无 | Greedy planner (确定性，无 LLM) | 用户编辑 Greedy planner 的初始 plan |
| **物化** | 无 | ManifestPlan 注入 system prompt | 同 Auto 的 materializer |
| **用户参与** | 无 | 无 | TUI 中的 card 编辑 + compile |
| **延迟** | 0ms | ~96ms | 用户决策时间 |
| **回退** | — | 透明转发 | 透明转发 或 proposed recipe |
| **payload 修改** | byte-identical | 注入 memory context | 注入 user-curated context |
| **预算控制** | — | assembly_max_tokens=8192 | 编译时验证，超 budget 报 error |

---

## 8. 关键设计洞察

### 8.1 两条路径共享同一个物质化基础设施

Auto 和 HITL 共享：
- `AssemblyPlan` 数据结构
- `GreedyAssemblyPlanner` 规划器
- `materialize_memory_assembly_plan()` 物化器
- `CandidateSet` 和 `ProjectedCard` DTO

**HITL 只是 Auto 的可编辑中断点**，不是独立系统。

### 8.2 三层 Embedding 索引

```
Layer 2 (粗):  BoundaryAnchor embeddings
  → 快速定位"和当前 query 话题相关的 event 群"
  
Layer 1 (中):  EventSummary embeddings
  → 精确度量"这个 event 的内容与 query 的语义相似度"
  
Layer 0 (细):  TurnTopicSignal embeddings (turn_rerank)
  → 精确匹配到具体的 turn 级内容
```

对应检索的 3 个阶段：Anchor Scan → Event Rerank → Turn Rerank。

### 8.3 三段式 ESG 输入精炼

```
coarse (锚点)
  → 用 anchor embedding 快速过滤 90%+ 无关 events
  → 仅 top-K (10) 进入后续精炼

medium (扩展)
  → 给每个 anchor hit 展开 expansion_window=3 个相邻 events
  → 宁可多召回，不可遗漏上下文相关的内容

fine (Turn Rerank)
  → 用 semantic + lexical + typed evidence 三信号融合
  → typed evidence 捕获 tool calls、文件路径、内存事实
```

每一段都缩窄候选范围，避免在最后阶段生成过多低质量卡片。

### 8.4 确定性 Greedy Planner 无 LLM

```
"GreedyAssemblyPlanner" → 0 LLM calls
  depth decision = 排序 by retrieval_score → 贪心选择最贵的可用深度
  预算耗尽 → 后续卡片自动降级 (summary → preview → stub → omit)
```

这意味着 assembly 的**响应延迟可预测**（~10ms），不受 LLM 可用性和温度影响。

### 8.5 多机制失败回退统一为透明转发

```
HITL cancel / timeout          ──→ _forward_streaming("hitl_cancelled")
检索失败 (存储缺失)              ──→ _auto_memory_fallback_and_forward
检索返回空结果                  ──→ _auto_memory_fallback_and_forward
assembly 无选中的 items         ──→ _auto_memory_fallback_and_forward
物化失败                        ──→ _auto_memory_fallback_and_forward
```

**合约**：永不阻断用户请求。所有增强路径的失败都回退为 `transparent forward`，payload byte-identical。

### 8.6 流式请求的 HITL 保活

当用户被 hold 等待决策时，SSE 连接不能断开。ctxpress 使用 keepalive pings：

```python
# ctxpress/proxy/server.py — _hold_and_forward_streaming()
ping_interval = config.hitl.ping_interval_seconds  # 30s
while not resolved:
    await asyncio.sleep(1)
    if elapsed >= ping_interval:
        yield sse_ping_frame  # SSE comment line
        elapsed = 0
```

### 8.7 Sticky Boundaries 减少重复 LLM 调用

之前已被 LLM 确认的 boundary 决策在下一次 reprocessing 中**自动复用**，不再调用 LLM。只有新的 turn pair 才需要 LLM 判断：

```python
# segmentation.py:817-839
def _sticky_accepted_boundaries(session_id, turns):
    # 从存储中加载所有之前 accepted 的 boundaries
    # 只保留那些仍然匹配当前 turn 序列的
    # 跳过 LLM 验证 → 直接在 _decide_boundaries 中 accept
```

---

## 附：ctxpress 与 virtual-context 的类比

| virtual-context 概念 | ctxpress 对应 | 关键差异 |
|---|---|---|
| TurnTagIndex (页表) | MemoryEvent + BoundaryAnchor | ctxpress 按 topic boundary 分组，非按标签 |
| 3-signal RRF | Anchor scan + summary scan + turn rerank | 分层 coarse-to-fine 而非 flat fusion |
| 虚拟地址空间 (20M) | context_window=1M | ctxpress 允许配置 per-model prefix |
| Layer 0/1/2 | Event.Summary + Event.BoundaryAnchor + CanonicalTurn | 语义压缩可逆，存储原始 turn |
| Demand Paging (vc_find_quote) | full_text_ref → RawEventContextRef | ctxpress 的卡片直接携带 `full_text_ref` |
| HITL Compiler | compile_memory_hitl_draft → materialize | ctxpress HITL 与 Auto 共享同一个 AssemblyPlan |
