# RFC 0004: Phase 3 — 多 Level 块 + LLM 摘要 + Cache 可视化（**产品发布版**）

| 字段 | 值 |
|---|---|
| 状态 | Ready for Phase 3 M0/M1 implementation planning |
| 作者 | ctxpress contributors |
| 创建日期 | 2026-05-04 |
| 目标里程碑 | v0.3.0 — **公开宣发 / HackerNews / Reddit 锚定版本** |
| 关联文档 | [00-vision](../00-vision.md), [01-architecture](../01-architecture.md), [roadmap](../roadmap.md), [RFC 0003](0003-phase2-context-recipe-foundation.md) |

> 本 RFC 已在 Phase 2 v0.2.0 beta foundation 落地后重新细化。Phase 3
> 施工时同时参考 [`phase3-kickoff-review.md`](../archive/phases/phase3-kickoff-review.md)。
> 若本文与 kickoff review 冲突，以 kickoff review 的 M0 收口决定为准。

---

## 1. 摘要

让 HITL 模式在真实 100K+ 大上下文下"好用"——这是 ctxpress 的产品发布
会版本。**四**个核心能力凑齐：

1. **L2 LLM 摘要**：用户 API key 上的 eager 后台摘要生成，让大 atom 也能
   被人快速理解；
2. **LLM 语义分段（Segments）**：把 atoms 增量聚合为有主题标签的语义段，
   解决 Phase 2 compact view "只能合并同类型"的局限——能识别用户跳转
   话题、跨类型聚合（user msg + 后续 file reads + assistant 回复都进
   "调研 auth"段）；
3. **多 level 块 UI**：每个 atom 可在 L0/L1/L2/L3/L4 五档间切换；
4. **Cache 经济学可视化**：显式标出会破坏 prompt cache 的操作 + 预估
   $ 损失。

Phase 2 的"工程地基"+ Phase 3 的"用户价值"= 完整故事。

### 成功标准

- ✅ 一次完整的 100K+ 上下文 CC 会话能通过 HITL 编辑组装出有意义的
  recipe 并完成请求；
- ✅ L2 摘要默认开启时，已 warm 的 atom 在用户打开 HITL 编辑器后 < 2s 内
  有可读摘要；未 warm 的 atom 有明确 queued/loading/error 状态，用户仍可
  release；
- ✅ LLM segments 默认开启时，HITL 编辑器按 segment 折叠展示（替换
  Phase 2 compact view），50 轮会话产出 ~5–15 个有标签的语义段；
- ✅ LLM 不可用 / API key 未配置时，UI 优雅退化为 Phase 2 compact view
  （recipe 编辑功能完全不受影响）；
- ✅ Cache 破坏型操作在 UI 中实时高亮 + $ 估算；前缀保留型操作无视觉提示；
- ✅ Auto 模式可选启用 L2 摘要替代 L4 stub；
- ✅ Phase 3 release 前完成 code size review；当前 Phase 2 已因功能完整性
  临时越过历史 5K LOC 红线，Phase 3 不再无限扩张；
- ✅ HITL 编辑器有 undo/redo、键盘快捷键、基础无障碍。

---

## 2. L2 LLM 摘要

### 2.1 触发策略：Eager 混合

> 由用户 2026-05-04 决定：eager 生成。

```
窗口占用 < 50%  →  不生成（节省成本）
窗口占用 ≥ 50%  →  后台 eager 生成所有"已关闭"块的 L2 摘要
                   优先压最旧、cache 已 miss 的块
                   生成后永久 cache（content_hash → summary）
用户首次开 HITL 编辑器  →  按需补齐尚未生成的块（带 loading 态）
```

**已关闭块**：定义为"非最近 6 块"——最近的对话还可能继续追加 turn，
不是稳定单元，不预生成摘要。

### 2.2 缓存模型

```sql
CREATE TABLE summary_cache (
    content_hash  TEXT PRIMARY KEY,    -- sha256(block 内容)
    block_kind    TEXT NOT NULL,
    summary_text  TEXT NOT NULL,
    tokens        INTEGER NOT NULL,    -- 摘要本身的 token 数
    provider      TEXT NOT NULL,       -- "anthropic" | "openai"
    model         TEXT NOT NULL,
    generated_at  REAL NOT NULL
);
```

**缓存命中条件**：完全相同的块内容（同一文件多次 read 的同一结果）会
命中已有摘要，不再调 LLM。这在长会话里能省 30–60% 的摘要成本。

**存储位置收口**：Phase 3 M1 默认把 `summary_cache` 建在现有
`~/.ctxpress/store.db` 中，随 SQLite store schema v3 迁移。单独的
`summaries.db` 作为 Phase 4+ 的跨项目共享候选，不作为 Phase 3 默认路径。

### 2.3 Provider 抽象

```python
# ctxpress/blocks/summarizer.py

class SummaryProvider(Protocol):
    async def summarize(self, block: Block, context_hint: str) -> str: ...

class AnthropicSummaryProvider:
    """用 Haiku 模型做摘要——快、便宜。"""
    model: str = "claude-haiku-4-5"

    async def summarize(self, block, hint):
        # ~50 input tokens prompt + block content
        # ~100 output tokens summary
        # Haiku 价格：~$0.25/M input, $1.25/M output
        # 一个 8K 块 ≈ $0.002 + $0.000125 ≈ ¥0.015
```

**Provider 范围收口（2026-05-10）**：Phase 3 第一版真实 summarizer provider
必须同时支持 Anthropic 与 OpenAI-compatible/DeepSeek。实现保持
provider-agnostic protocol，真实 HTTP 走已有 `httpx`，不引入官方 SDK；测试使用
mock transport，不打真实网络。

**配置**：

```yaml
blocks:
  summarizer:
    provider: anthropic
    model: claude-haiku-4-5
    api_key_env: ANTHROPIC_API_KEY
    eager_threshold: 0.50
    max_concurrent: 3        # 并发上限，防止突发烧钱
    cache_scope: store       # 默认写入 observe.persist.path 指向的 SQLite
    daily_budget_usd: 1.0    # eager 软预算；超限后停止 eager，允许手动触发
```

### 2.4 摘要 Prompt 模板

针对不同 block kind 用不同模板，举例：

**FILE_READ_CLUSTER**：

```
You are summarizing a cluster of {N} file-read tool calls. List which files
were read, in what order, and what the agent appeared to be investigating.
Output ≤ 50 words.

Files read:
{file_list_with_excerpts}
```

**TOOL_USE_CLUSTER**（混合工具）：

```
You are summarizing a cluster of {N} tool calls. Produce a one-sentence
description of what the agent was attempting. Output ≤ 30 words.

Tool calls:
{tool_calls}
```

模板可热替换（配置文件指定路径）。

---

## 3. LLM 语义分段（Segments）

> 双层块模型背景见 [`01-architecture.md` § 3.1](../01-architecture.md#31-块的双层模型atom--segment)。
> 关键不变量：**recipe 仅引用 `atom_id`**——segments 是导出视图，
> 重算 / 失败 / 不可用都不影响已保存的 recipe。

### 3.1 增量分段策略

> 由用户 2026-05-04 决定：**每 5 turn 增量 + HITL 触发时补齐**；
> segment 数量由 LLM 自由发挥（不在 prompt 里硬约束）。

```
冷启动：
  当 window > 50% 且尚未有 segments 时
  → 跑全量 segmentation（1 次 LLM 调用，~10K input + ~500 output tokens）

增量：
  每 5 个新 turn 进入后
  → 跑 incremental segmentation
  → 输入：现有 segments 的标签 + 最近 5 turn 的 atoms
  → 输出：每个新 atom 的 segment 归属（join 现有 / 开新 segment）
  → ~500 input + ~100 output tokens

HITL 触发补齐：
  HITL 命中时，如果最后一次 segment 早于 N 个 turn 前
  → 同步补齐到当前 turn（最多增加 ~1s 编辑器加载时间）
  → 这是同步路径，但只在 HITL 命中时发生，频率低

失败处理：
  LLM 调用异常 / 超时 / API key 无效
  → log warn，segments 不更新
  → UI 退化为 Phase 2 的 compact view（永远可用）
```

**成本估算（50 轮 CC 会话）**：

| 阶段 | 调用次数 | 累计 token | Haiku 价格 |
|---|---|---|---|
| 冷启动（1 次全量） | 1 | ~10K in + 500 out | $0.003 |
| 增量（每 5 turn） | 10 | ~5K in + 1K out | $0.0025 |
| HITL 补齐（每次 HITL） | ~3 | ~1.5K in + 300 out | $0.0008 |
| **合计** | | | **~$0.006** |

可接受。比 L2 摘要（~$0.05）便宜一个数量级。

### 3.2 Segmenter 模块

```python
# ctxpress/blocks/segmenter.py

class Segmenter:
    def __init__(self, provider: SummaryProvider, store: SqliteStore):
        self.provider = provider
        self.store = store

    async def segment_full(self, atoms: list[Atom]) -> list[Segment]:
        """冷启动：全量分段。"""
        prompt = render_full_segmentation_prompt(atoms)
        result = await self.provider.complete(prompt)
        segments = parse_segments(result, atoms)
        self.store.put_segments(segments)
        return segments

    async def segment_incremental(
        self, existing: list[Segment], new_atoms: list[Atom]
    ) -> list[Segment]:
        """增量：判断 new_atoms 加入哪些 existing 还是开新段。"""
        prompt = render_incremental_prompt(existing, new_atoms)
        result = await self.provider.complete(prompt)
        return merge_or_extend(existing, new_atoms, result)

    async def maybe_resegment(self, session_id: str, atoms: list[Atom]) -> list[Segment]:
        """统一入口：根据条件决定全量 / 增量 / 跳过。失败时返回缓存或空。"""
        try:
            existing = self.store.get_segments(session_id)
            if not existing:
                if usage_ratio(atoms) > 0.50:
                    return await self.segment_full(atoms)
                return []
            if turns_since(existing[-1]) >= 5:
                return await self.segment_incremental(existing, untagged_atoms(existing, atoms))
            return existing
        except (LLMError, asyncio.TimeoutError) as e:
            log.warning("segmentation failed, falling back to cache", exc_info=e)
            return self.store.get_segments(session_id) or []
```

### 3.3 全量分段 Prompt

```
You are organizing an LLM agent conversation into topical segments.
Each segment should have a clear theme that makes sense to a human user
who wants to manage their context window manually.

Conversation atoms (chronological):
{atom_list_with_kind_tokens_and_l1_preview}

Output JSON:
{
  "segments": [
    {
      "label": "<short topic, ≤ 6 words>",
      "atom_ids": ["...", "...", ...]
    },
    ...
  ]
}

Rules:
- Cover all atoms; every atom must belong to exactly one segment.
- Order segments chronologically.
- Don't constrain the number of segments. Let the natural topic structure decide.
- The current (last) USER_MSG atom must be its own segment.
```

**注意**：prompt 里**不**约束 segment 数量上限——由 LLM 根据对话自然
结构决定。一次密集 debug 可能产出 3 个 segments；一次跨主题的长会话
可能产出 15 个。这是用户的明确决定（让 LLM 自由发挥）。

### 3.4 增量分段 Prompt

```
You are extending an existing segmentation with new atoms.

Existing segments (chronological):
{existing_segments_with_labels_and_atom_summaries}

New atoms (chronological, untagged):
{new_atoms_with_kind_and_l1_preview}

For each new atom, decide:
- "extend:<segment_label>" if it continues an existing segment
- "new:<short topic, ≤ 6 words>" if it starts a new segment

Output JSON:
{ "decisions": [{ "atom_id": "...", "decision": "extend:..." | "new:..." }, ...] }
```

### 3.5 Segment 持久化

```sql
CREATE TABLE segments (
    segment_id    TEXT PRIMARY KEY,    -- 不稳定 ID，每次分段重算可能变
    session_id    TEXT NOT NULL,
    label         TEXT NOT NULL,
    seq_index     INTEGER NOT NULL,    -- 在 session 内的顺序
    generated_at  REAL NOT NULL,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL
);

CREATE TABLE segment_atoms (
    segment_id    TEXT NOT NULL,
    atom_id       TEXT NOT NULL,
    seq_index     INTEGER NOT NULL,
    PRIMARY KEY (segment_id, atom_id),
    FOREIGN KEY (segment_id) REFERENCES segments(segment_id)
);
CREATE INDEX idx_segment_atoms_atom ON segment_atoms(atom_id);
```

每次 `segment_full` 触发时清空该 session 的旧 segments 重写；
`segment_incremental` 仅 insert 新 segments 或 extend 现有 segments
的 atom 列表。

### 3.6 UI 中的 segment 展示

Phase 3 编辑器**默认按 segment 折叠**——替换 Phase 2 的 CompactGroup：

```
┌─ HITL Editor · Turn #24 ─ session-A · 240s remaining ─────────┐
│  Context Window  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░ 168K / 200K  84%             │
│                                                                 │
│  Segments (LLM-derived)                Window Composition       │
│  ┌──────────────────────────────────┐                           │
│  │ ▾ Auth flow investigation 24K·L3 │  ← LLM-generated label   │
│  │   ├ atom: file_reads(auth/*)     │                           │
│  │   ├ atom: grep "jwt"             │                           │
│  │   └ atom: assistant analysis     │                           │
│  │ ▸ Implementing rate limiting 18K │                           │
│  │ ▸ Debugging test failure  12K·L3 │  ← current (受保护)        │
│  └──────────────────────────────────┘                           │
└─────────────────────────────────────────────────────────────────┘
```

**降级路径**：若 segments 不可用（API key 未配置 / 调用失败），UI
自动回退到 Phase 2 的 CompactGroup 视图。用户能感知差异（label 从
LLM 生成的语义标签变成 `kind` 字段名），但编辑功能完全不受影响。

### 3.7 Phase 4 留口子

Phase 3 **不开放**用户手动合并/拆分 segment。理由：

- 先看 LLM 自动分段的真实质量（用户反馈 + segment 标签点击率指标）；
- 避免 Phase 3 引入太多 UX 变量混淆评估；
- Phase 4 加 segment 编辑命令时再设计完整的"用户编辑会触发何时重算"
  流程，避免现在仓促下结论。

但持久化层为 Phase 4 留好接口：`segments` 表加 `manual_locked` 字段
（默认 false），将来 Phase 4 标记为 true 的 segment 不会被自动重算
覆盖。

---

## 4. 多 Level UI 控制

### 4.1 编辑器升级

Phase 2 的简化两态切换升级为五档控制：

```
┌─ Block: file_reads (12) ─ 8.4K tokens ──────────────────────────┐
│                                                                  │
│  Level:                                                          │
│   ○ L0 metadata    ▏  120 tokens                                 │
│   ○ L1 preview     ▎  450 tokens                                 │
│   ● L2 summary     ▎  280 tokens   ← currently selected          │
│   ○ L3 full        ████ 8,400 tokens                             │
│   ○ L4 stub        ▏   50 tokens                                 │
│                                                                  │
│  Preview: "Investigation of auth flow: 12 file reads in          │
│  src/auth/, mostly checking JWT validation. Hit middleware.py    │
│  twice."                                                         │
│                                                                  │
│  [📌 Pin] [👁 Show full] [↪ Reset to proposed]                  │
└──────────────────────────────────────────────────────────────────┘
```

每个块独立切换；token 总数实时计算并校验是否超容量。

### 4.2 默认 level 决策

| Block kind | Phase 3 默认建议 level |
|---|---|
| SYSTEM_PROMPT | L3（永远完整） |
| TOOLS_DEF | L3（永远完整） |
| 当前 USER_MSG | L3（永远完整，受保护） |
| 最近 6 turn 的所有块 | L3（受保护） |
| FILE_READ_CLUSTER（旧） | L2（如有） / L4（无 L2） |
| GREP_CLUSTER（旧） | L1 / L4 |
| TOOL_USE_CLUSTER（旧） | L2 |
| ASSISTANT_MSG / USER_MSG（旧） | L3 → L2（如开 LLM） |

---

## 5. Cache 经济学可视化

### 5.1 操作分类

> 由用户 2026-05-04 决定：**只标"会破坏 cache 的操作"**。前缀保留型
> 不警告。

```python
class OpKind(Enum):
    PREFIX_PRESERVING = "safe"   # 只动后段、不影响 cache 前缀
    CACHE_BREAKING    = "warn"   # 会让上游重新计算 cache_creation
```

具体规则（Anthropic prompt cache 模型）：

| 操作 | 分类 |
|---|---|
| 把后段（受保护窗口外）某块从 L3 → L4/L2/L1/L0 | **safe**（前缀不变）|
| 把已处于 provider cache 前缀内的早期块从 L3 → L4/L2/L1/L0 | **breaking** |
| 修改 system prompt / tools | **breaking**（最严重，Phase 3 UI 不暴露）|
| reorder / drop / insert | **Phase 4 范围**；模型预留但 Phase 3 不启用 |

> 实际上 Phase 3 的 HITL 编辑器**只暴露 SET_LEVEL 一种操作**，所以
> Phase 3 内 cache 警告只在"把已 cache 的早期块 SET_LEVEL"时触发——
> 这是 cache 模型的边缘情况但仍要标注。`RecipeOp.REORDER` / `DROP`
> 继续作为模型预留，不进入 Phase 3 auto 或 UI。

### 5.2 UI 表现

操作分类决定 UI 反馈：

- **safe 操作**：无视觉额外提示。块平滑切换 level，token 数更新；
- **breaking 操作**：
  - 切换 level 时块边框变橙；
  - 顶部出现一条 banner：`⚠ This change will invalidate 142,000 cached
    tokens (~$0.42 extra on next request)`；
  - banner 上有 `Acknowledge` 按钮——点了之后操作完成，banner 关闭；
  - 不强制阻止——尊重用户选择。

### 5.3 估算公式

```
cost_breaking = invalidated_cached_tokens × cache_creation_unit_price
             - invalidated_cached_tokens × cache_read_unit_price

# Anthropic（Sonnet 4 示意，实际从 model registry 取）：
#   cache_creation: $3.75/M
#   cache_read:     $0.30/M
# 所以 invalidate 142K cached tokens 的 *增量* 成本：
#   142K × ($3.75 - $0.30) / 1M ≈ $0.49
```

需要一个 `model_registry.py` 维护各模型的 cache 价格——这是新增的
轻量数据文件。

**Provider 范围收口（2026-05-10）**：cache warning 第一版同时覆盖
Anthropic 与 OpenAI-compatible/DeepSeek。

- Anthropic：基于 `cache_control` / cache breakpoint 做高置信度提示；
- OpenAI-compatible/DeepSeek：基于 provider usage cache fields、同
  conversation 最近 cache-hit 记录和 atom token position 做 best-effort
  提示；
- UI 必须显示 confidence（`high | medium | low | unknown`），不能把
  heuristic 伪装成确定事实。

### 5.4 Auto 提议算法升级

Phase 2 的提议算法保留"前缀保留型"约束，**Phase 3 不放松**——auto
模式永远不主动做 breaking 操作。这保证启用 auto 的用户绝不被静默
扣 cache 钱。

如果未来用户希望 auto 更激进（含 reorder / drop），需要显式 opt-in；
Phase 3 不实现该能力，只保留配置命名空间：

```yaml
auto:
  allow_cache_breaking: false   # 默认 false
```

---

## 6. HITL GA 体验

### 6.1 编辑器交互升级

- **Undo/redo**：栈式记录每次 SET_LEVEL，`Ctrl-Z` / `Ctrl-Shift-Z`；
- **键盘快捷键**：方向键导航块，`0`–`4` 切 level，`P` toggle pin，
  `Enter` 放行，`Esc` 取消（取消即等同 timeout fallback）；
- **草稿保存**：编辑过程中 5 秒一次自动写到 `localStorage`，避免
  浏览器刷新丢失（不持久化到服务端）；
- **Reset to proposed**：一键回到 auto 提议状态；
- **Compare with original**：toggle 显示原始 vs 当前 recipe 的 diff。

### 6.2 无障碍

- 所有 level / pin / release / cancel 操作有键盘等价；
- 块面板有合理的 ARIA labels；
- 警告 banner 用 `role="alert"`；
- 颜色提示永远配合形状/文字（色盲友好）。

### 6.3 Auto 模式默认行为升级

```yaml
auto:
  enabled: true
  policy:
    threshold_soft: 0.70
    threshold_hard: 0.85
    allow_l2_summary: true     # Phase 3 新增；用户提供 API key 时可开
    allow_cache_breaking: false
    protected_recent_blocks: 6
```

行为：
- 70% 触发后台预压（不阻塞当前请求）；
- 85% 触发同步压缩（阻塞 < 3s，由 LLM 摘要时间决定，可被请求 LLM
  响应时间掩盖）；
- 永远只做 safe 操作。

---

## 7. 关键技术权衡

### 7.1 为什么 Phase 3 才暴露 cache 经济学

Phase 2 只支持 SET_LEVEL，且没有 L2 摘要，用户对 cache 影响的主动操作
很少。Phase 3 仍不启用 reorder/drop，但 L2 会让用户更频繁地对历史块做
SET_LEVEL；如果这些块位于 provider cache 前缀内，就可能把本来可复用的
cache 变成 cache_creation。把 cache 经济学在 Phase 3 一起上线，可以让用户
第一次真正使用 HITL GA 时就看到完整成本反馈。

### 7.2 LLM 摘要质量监控

Eager 摘要可能生成质量差的内容（尤其是规模大、内容杂乱的块）。机制：
- 每个摘要存生成时间 + token 数；
- 用户在 UI 上点摘要 → "Show original" 反向展示 raw → 这个动作 emit
  事件计入"摘要不满意"指标；
- Phase 4 可以基于这个指标自动重生成或换 prompt。

### 7.3 Code Size Review

Phase 2 为了功能完整性已经临时越过历史 5K Python LOC 红线。Phase 3
不因此停工，但每个 milestone 都要控制新增面，并在 v0.3.0 release 前做
一次 code size review。优先检查：
- `formats/` 的 OpenAI Responses API 不在路线，可不加；
- `web/routes.py`、`proxy/server.py`、`store/sqlite.py` 是否需要按职责拆分；
- LLM provider 只用已有 `httpx`，不新增 SDK 依赖；
- Segment 是导出视图，不为它引入复杂状态机。

如果 Phase 4 的跨会话检索撞红线，会启动"砍 50 行才能加 50 行"的强
约束。

---

## 8. 实施计划（高层）

| Milestone | 内容 |
|---|---|
| M0 | Contract lock：schema/config/fallback 语义收口，更新 roadmap / handover；不写 runtime feature |
| M1 | Summary cache schema v3 + domain model + fake provider；零网络、零 hot path 改动 |
| M2 | Real summary providers：Anthropic + OpenAI-compatible/DeepSeek；budget/concurrency/timeout guard；mock transport 单测，不打真实网络 |
| M3 | Eager + on-demand summary scheduler：RequestEnd 后排队，HITL 打开时补齐，release 不等待 |
| M4 | L2 apply + preview API：`apply_recipe()` 支持 L2，缺 summary 行为固定并测试 |
| M5 | Segment schema + deterministic fallback segments：API 先返回 compact-derived segment view |
| M6 | LLM Segmenter：full + incremental segmentation，失败退化为 compact |
| M7 | HITL editor segment view + five-level controls：L2 loading/disabled/error，segment unavailable banner |
| M8 | Cache frontier analyzer + model price registry：Anthropic high-confidence + OpenAI-compatible best-effort；分类 safe/breaking/unknown + confidence，先无 UI |
| M9 | Cache warning UI：对 breaking SET_LEVEL 显示 cost banner、confidence label + acknowledge |
| M10 | Auto mode with L2：`allow_l2_summary` opt-in，缺 summary/timeout 回到 Phase 2 行为 |
| M11 | HITL GA polish：undo/redo、快捷键、draft autosave、reset to proposed、基础无障碍 |
| M12 | Real client smoke + release docs：100K+ synthetic benchmark、OpenCode/Claude Code checklist、v0.3.0 notes |

每个 milestone 的详细验收见
[`phase3-kickoff-review.md` § 4](../archive/phases/phase3-kickoff-review.md#4-milestone-切分)。

---

## 9. 开放问题

1. **OpenAI cache 模型**：已决定第一版也做提示。OpenAI-compatible/DeepSeek
   使用 best-effort heuristic，并在 UI 标注 confidence；无 cache 信号时返回
   unknown，不乱报高置信度 warning。
2. **第一版真实 summarizer provider**：已决定 Anthropic 与
   OpenAI-compatible/DeepSeek 都支持。接口保持 provider-agnostic，M2 用 mock
   transport 覆盖两类协议。
3. **L2 摘要的 fallback**：用户没配 API key 时怎么办？倾向：
   `available_levels` 不含 L2，UI 上 L2 选项灰掉，hover 提示
   "需要在配置中设置 summarizer.api_key_env"。
4. **L2 release 时缺 summary 的语义**：倾向：UI 禁用缺 summary 的 L2；
   后端收到非法 L2 时返回 validation error，不静默降级。
5. **Daily budget 触发后行为**：已决定停止 eager，但允许用户在 HITL 中显式
   on-demand 触发。
6. **跨 ctxpress 实例的 summary cache 共享**：Phase 3 默认写同一个
   `store.db`；全局 `summaries.db` 留给 Phase 4+。
7. **HITL 编辑器在小屏（笔记本）上的布局**：左右两栏可能挤。倾向
   响应式布局：< 1280px 时改为上下分栏。
8. **LLM segment 标签的稳定性**：增量分段时同一 segment 的 label 应保持
   不变还是允许 LLM 修订？倾向：保持不变（用 existing label 作为 prompt
   输入），避免用户每次刷新看到标签漂移。
9. **Segmentation 失败时的 UI 提示**：是否显示"LLM 暂时不可用，已退化为
   规则视图"的明确提示？倾向：在编辑器顶部显示一行轻量 info banner，
   不阻塞操作。

---

## 10. 发布与定位

v0.3.0 是**公开发布锚点**，需要配套：

- 一篇博客文章："Why we built ctxpress: human-in-the-loop context for
  LLM agents"；
- 一个 90 秒 demo 视频：CC 会话满到 70% → ctxpress 暂停 → 用户按 segment
  调 level → 节省上下文且看到 cache 风险提示；
- HackerNews / Reddit `r/LocalLLaMA` / Twitter 同步发；
- 与 mem0、virtual-context 的对照表（强调差异化点不挑衅）；
- 至少 3 个真实用户案例（Phase 2 beta 期收集）。

宣发节奏由 Phase 2 v0.2.0 → Phase 3 v0.3.0 之间的 6–8 周用户反馈决定。
