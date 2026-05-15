# RFC 0003: Phase 2 — Context Recipe 抽象 + 语义块分组 + HITL Beta

| 字段 | 值 |
|---|---|
| 状态 | Implemented Beta（v0.2.0，2026-05-09） |
| 作者 | ctxpress contributors |
| 创建日期 | 2026-05-04 |
| 目标里程碑 | v0.2.0 |
| 关联文档 | [00-vision](../00-vision.md), [01-architecture](../01-architecture.md), [roadmap](../roadmap.md), [RFC 0002](0002-phase1.5-web-ui-transition.md) |

> 本 RFC 已在 Phase 1.5 M14 / release verification 后重新审视，并在
> Phase 2 M1-M9 中作为 v0.2.0 beta foundation 落地。真实付费客户端 smoke
> 尚需用户显式触发；非消耗式客户端检测与完整 synthetic suite 已纳入
> [`../archive/releases/phase2-beta-release-notes.md`](../archive/releases/phase2-beta-release-notes.md)。

---

## 1. 摘要

把 `context recipe` 作为 ctxpress 的核心抽象立起来，跑通 HITL（人在
回路）模式的最小闭环。本阶段交付一个**工程地基版本**——HITL 在小上
下文（< 30K）下可用，但**不要对外宣发**："HITL 上线"的真正发布会在
Phase 3。

### 成功标准

- ✅ Web UI 上能看到当前轮的语义块分组（基于规则）；
- ✅ 触发 HITL 时（阈值 ≥70% 或 Web UI "hold next" 按钮），proxy 暂停
  请求、Web UI 弹出编辑器、用户拖动块后点"放行"，请求继续完成；
- ✅ HITL / auto rewrite 仅在 SQLite persistence 启用时允许；否则保持
  transparent/read-only observe；
- ✅ HITL 超时（默认 180s）时回退到 auto 模式提议自动放行；
- ✅ 提供 L0 / L1 / L4 三级（暂不含 LLM 摘要 L2）；
- ✅ 关键不变量保留：transparency 模式默认；recipe apply 失败时回退
  到 transparency。

### 明确不做（留 Phase 3）

- ❌ L2 LLM 摘要；
- ❌ Cache breakpoint 可视化；
- ❌ HITL 编辑器的 undo/redo / 草稿保存；
- ❌ recipe 模板库 / 命名保存。

### Phase 1.5 后的关键修订

1. **作用域从 session-first 调整为 conversation-first。** 左侧 UI 与用户心智
   已经是 conversation；底层 `session_id` 仍是请求流 ID。Phase 2 的工作区、
   hold-next 与 pending 列表应以 `conversation_id` 展示，但 recipe apply 的
   目标仍是一条 pending request 的 payload。
2. **Rewrite 模式要求 persistence。** Phase 1.5 的 SQLite 是 opt-in；Phase 2
   的 HITL / auto 会修改 payload，必须保证原始 Layer 0 可恢复。因此 rewrite
   模式应在配置校验阶段要求 `observe.persist.enabled = true`。
3. **第一批 milestone 先做 read-only block/recipe foundation。** 不要一上来
   做拖拽和 hold。先把 atomization、compact view、proposal 与 dry-run apply
   做成可观察、可测试的只读能力，再接入 proxy hold。
4. **cache 口径修正。** Phase 2 只能做到 cache-friendly：保护 system/tools
   这一大段稳定前缀，不 reorder，不修改当前 user。对历史 message/tool result
   的 stub 仍可能让该位置之后的 provider cache miss；不要再声称“cache 命中
   保持完美”。

---

## 2. 核心抽象：Context Recipe

> **关键不变量**：recipe 仅引用 `atom_id`，**不**引用 `segment_id`。
> 详见 [`01-architecture.md` § 3.1](../01-architecture.md#31-块的双层模型atom--segment)
> 的双层块模型说明。Phase 2 不引入真正的 LLM segments——本阶段所有"分组"
> 都是 atom 级别 + 规则版 compact view（见下文 § 3.3）。Phase 3 才加 LLM
> segmentation，但即使加了，recipe 数据结构依然只引用 atom——LLM 是
> segments 的辅助，不是 recipes 的依赖。

### 2.1 数据模型

```python
# ctxpress/recipe/model.py

class Level(IntEnum):
    L0_METADATA = 0   # "12 file reads · 8.4K tokens"
    L1_PREVIEW  = 1   # 文件路径 / 首 100 字符
    L2_SUMMARY  = 2   # LLM 摘要（Phase 3 才生成）
    L3_FULL     = 3   # 原始内容
    L4_STUB     = 4   # [stub: hash=abcd, 8.4K tokens]

@dataclass(frozen=True)
class Recipe:
    recipe_id: str
    request_id: str                         # 本次 recipe 应用到哪条 pending/completed request
    conversation_id: str | None             # UI 工作区归属；缺失时可回退 session 视图
    session_id: str                         # 底层请求流 ID
    base_request_id: str                    # 这个 recipe 基于哪份 raw payload 快照
    block_levels: dict[AtomId, Level]       # ← key 永远是 atom_id
    pinned_atoms: set[AtomId]               # 用户显式 pin 的 atom（永不降级）
    operations: list[RecipeOp]              # 显式操作（Phase 2 仅 SET_LEVEL）
    metadata: RecipeMetadata

@dataclass(frozen=True)
class RecipeMetadata:
    source: Literal["transparent", "auto", "hitl_user", "hitl_fallback", "dry_run"]
    proposed_at: float
    finalized_at: float | None
    estimated_tokens_in: int                # 应用 recipe 后的预估 input tokens
    estimated_tokens_saved: int             # 相对原 payload 省了多少
    apply_status: Literal["not_applied", "applied", "fallback_transparent"]
```

说明：

- `request_id` / `base_request_id` 比 `base_turn_index` 更适合 Phase 2。HITL
  发生在 upstream forward 之前，此时 turn 还没有完成，但 RequestStart 已经有
  request_id 与 raw payload。
- `conversation_id` 是 UI / 产品层归属；`session_id` 仍是底层请求流 ID。M13/M14
  已证明一个 conversation 可能包含 main、title/meta 与 subagent child sessions。
- Phase 2 不做命名 recipe 模板库；`recipe_id` 只用于记录本次 request 的
  proposal / applied result 与调试回放。

### 2.2 Persistence Gate

Phase 2 是第一次允许 ctxpress 修改 payload。为了满足“可恢复”不变量：

| 模式 | 是否要求 SQLite persistence | 行为 |
|---|---|---|
| `transparent` | 否 | 与 Phase 1.5 一样，只观察、透传 |
| read-only atoms / compact view | 否 | 当前进程可看，重启后不保证 |
| `auto` rewrite | 是 | 配置校验不通过则拒绝启动 |
| `hitl` rewrite | 是 | 配置校验不通过则拒绝启动 |

推荐实现：如果 `mode.default in {"auto", "hitl"}`、`auto.enabled=true` 或
`hitl.enabled=true`，但 `observe.persist.enabled=false`，CLI 启动时给出明确
错误：

```text
ctxpress: auto/hitl requires observe.persist.enabled=true so original Layer 0
payloads remain recoverable. Set observe.persist.enabled=true or use transparent mode.
```

已锁定决策（2026-05-07）：rewrite 模式缺 SQLite persistence 时必须作为配置
错误拒绝启动，不做 warn 后自动降级 transparent。理由是 rewrite 是高风险能力，
静默降级会让用户误以为 HITL 已经生效。

### 2.3 Apply 函数

```python
# ctxpress/recipe/apply.py

def apply(payload: dict, fmt: PayloadFormat, recipe: Recipe,
          blocks: list[Block]) -> dict:
    """把 recipe 应用到原始 payload 上，返回新的 payload dict。

    不变量：
    - 只重写 historical messages / tool results；system / tools / 当前 user
      message 永不修改；
    - 异常时上层应捕获并回退到 transparent 模式（不抛给客户端）；
    - 输入 payload 不被原地修改（深拷贝）。
    """
```

#### Apply Rewrite Contract（Phase 2 最小版）

Phase 2 只允许安全、可回退、可测试的降级，不做 reorder / drop：

- `SYSTEM_PROMPT`、`TOOLS_DEF`、当前 user message 永远保持 L3 full；
- old text message 降级为 L4 时，保留 role，content 替换为
  `[ctxpress stub: atom=<id>, tokens=<n>, hash=<content_hash>]`；
- OpenAI `tool` message 降级时，保留 `tool_call_id` 与 role，只替换 content；
- Anthropic `tool_result` block 降级时，保留 `tool_use_id`，content 替换为
  text stub；
- assistant `tool_use` block 降级时，至少保留 id/name/type，并把大参数替换为
  metadata stub；必须保证 provider schema 仍合法；
- 任意格式校验失败、token 估算失败或 provider schema 不确定时，整条 request
  fallback transparent。

这个 contract 需要在 M4 用 OpenAI / Anthropic synthetic fixtures 覆盖，不要
等 HITL 端到端才发现 schema 破坏。

### 2.4 Propose 函数（auto 提议）

```python
# ctxpress/recipe/propose.py

def propose_recipe(blocks: list[Block], analysis: PayloadAnalysis,
                   policy: AutoPolicy) -> Recipe:
    """生成一个 auto 模式的 recipe 提议。

    Phase 2 实现（minimal）：
    - 仅采用 cache-friendly 操作：保护 system/tools 前缀，不 reorder；
    - 超过 hard 阈值时把最旧的 N 个块降级为 L4 stub；
    - 不调 LLM；
    - 受保护窗口（最近 6 块）永不降级。
    """
```

---

## 3. Atom 分组（规则版）+ Compact View

### 3.1 Atom 模型

```python
# ctxpress/blocks/model.py

@dataclass(frozen=True)
class Atom:
    atom_id: AtomId            # request-local 稳定 ID（基于 request + json path + content）
    content_hash: str          # 跨 request 可比的内容 hash
    request_id: str
    conversation_id: str | None
    session_id: str
    position: int              # payload 内稳定顺序，用于 UI 和 oldest-first proposal
    json_paths: list[str]      # 指向 raw payload 中的 JSON pointer/path
    kind: AtomKind             # SYSTEM_PROMPT | TOOLS_DEF | USER_MSG |
                               # ASSISTANT_MSG | TOOL_USE_CLUSTER |
                               # FILE_READ_CLUSTER | GREP_CLUSTER | OTHER
    tokens: int
    available_levels: set[Level]   # Phase 2: {L0, L1, L3, L4}（无 L2）
    summary_l1: str            # 短预览（永远即时可用，规则截断生成）
    raw_ref: RawRequestRef     # 指向 SQLite Layer 0 的 request_id + json_paths
    protected: bool            # system/tools/current user/recent protected atoms
```

说明：

- `atom_id` 不再只靠 `turn_indices`。HITL 发生在 RequestStart 后、RequestEnd
  前，pending request 尚无稳定 turn index；因此以 `request_id + json_paths +
  kind + content_hash` 生成更贴合实际。
- `content_hash` 单独保留，供未来 Phase 4 跨会话检索/模板复用使用；recipe
  仍引用 `atom_id`。
- `protected=true` 的 atoms 在 Phase 2 不允许降级：system prompt、tools
  definition、当前 user message、最近保护窗口。

### 3.2 分组规则（rule-based）

按以下顺序应用规则，先匹配先生效：

1. **System prompt** → 单独成 atom（kind=SYSTEM_PROMPT）；
2. **Tools 定义** → 单独成 atom（kind=TOOLS_DEF）；
3. **当前 user message**（最后一条）→ 单独成 atom（kind=USER_MSG，受保护）；
4. **连续 ≥3 条 file read tool calls** → 合并为 FILE_READ_CLUSTER；
5. **连续 ≥3 条 grep tool calls** → 合并为 GREP_CLUSTER；
6. **连续 tool use 但不属于上述类别** → TOOL_USE_CLUSTER；
7. **其他单条 user/assistant 消息** → 各自成 atom。

> 这个规则集是 Phase 2 的起点，会在真实 CC 数据上迭代。

### 3.3 Compact View（规则版伪 segments）

> **设计动机**：纯规则的 atom 分组在 50 轮 CC 会话里会产生 ~30 个 atom。
> HITL 编辑器用户面对 30 个独立可拖单元会刷屏。Phase 2 引入 compact view
> 作为**0 LLM 成本的视觉折叠层**，给 beta 用户一个"勉强能看"的 UI。
> Phase 3 会用真正的 LLM segmentation 替换 compact view。

**算法**（`ctxpress/blocks/compact.py`）：

```python
def build_compact_view(atoms: list[Atom]) -> list[CompactGroup]:
    """把连续的同类型 atoms 视觉折叠成 CompactGroup。
    不调 LLM，仅看 atom.kind 和位置。"""
    groups = []
    current = None
    for atom in atoms:
        if current and _can_merge(current.kind, atom.kind):
            current.atom_ids.append(atom.atom_id)
            current.tokens += atom.tokens
        else:
            if current:
                groups.append(current)
            current = CompactGroup(
                kind=atom.kind,
                atom_ids=[atom.atom_id],
                tokens=atom.tokens,
            )
    if current:
        groups.append(current)
    return groups


_MERGEABLE_KINDS = {
    "FILE_READ_CLUSTER",
    "GREP_CLUSTER",
    "TOOL_USE_CLUSTER",
    "ASSISTANT_MSG",  # 连续 assistant 思考可合并
    "USER_MSG",       # 连续 user 提问可合并
}

def _can_merge(a: AtomKind, b: AtomKind) -> bool:
    """SYSTEM_PROMPT / TOOLS_DEF / 当前 USER_MSG 永不合并。"""
    return a == b and a in _MERGEABLE_KINDS
```

**典型效果**：50 turns 的 30 个 atoms → 8–12 个 CompactGroup。

**重要约束**：
- `CompactGroup` **不是** `Segment`——它没有语义标签，只有 `kind` 字段；
- 也**不是** recipe 的引用单位——recipe 永远引用 atom_id；
- 用户拖一个 CompactGroup = UI 替用户给 group 内每个 atom 设同样 level；
- 用户可在 UI 上"展开" CompactGroup 看其内 atoms，逐 atom 调 level；
- Phase 3 引入 `Segment` 后，CompactGroup 退役（或仅作为 LLM 不可用时
  的兜底视图保留）。

**对应 UI**：HITL 编辑器默认按 CompactGroup 渲染（折叠态），点击展开
看 atoms。这是 Phase 2 编辑器的默认导航单元。

### 3.4 Atom ID 稳定性

`atom_id = "atom:" + sha256(request_id + kind + json_paths + content_hash)[:16]`。

`content_hash = sha256(kind + normalized_content)[:24]`，用于跨 request 比较；
`atom_id` 用于 recipe 引用，必须在一条 request 内唯一且稳定。这样既避免同一
request 内重复内容碰撞，也为 Phase 4 的跨会话检索留下内容指纹。

---

## 4. HITL Hold-and-Release

> 完整的请求时序图见 [`01-architecture.md` § 4.2](../01-architecture.md#42-hitl-模式的请求生命周期phase-2-目标)。
> 本节聚焦实现细节与配置。

### 4.1 触发策略（双轨）

```yaml
hitl:
  enabled: true
  trigger:
    threshold: 0.70           # 阈值触发
    manual_hold_next: true    # 启用 Web UI 上的 hold next 按钮
```

每次请求进入时：

```python
async def should_hold(payload, analysis, web_state) -> bool:
    if web_state.hold_next_armed:
        web_state.hold_next_armed = False  # one-shot
        return True
    if config.hitl.trigger.threshold:
        usage = analysis.total_tokens / model_context_limit(payload.model)
        if usage >= config.hitl.trigger.threshold:
            return True
    return False
```

**关键**：`hold_next_armed` 是 Web UI 上一个按钮 → POST 后端的 latch
状态。one-shot 设计避免用户忘记关闭。

**Phase 1.5 后的推荐范围**：

- M5/M6 第一版已锁定为 **global one-shot hold next**，因为它最容易端到端验证，
  也不会受“新 subagent session 尚未归入 conversation”的时序影响。
- UI 文案必须明确：下一条经过 ctxpress 的 LLM request 会被 hold。
- 施工时必须保留 `HoldTarget` / pending registry 抽象，避免把 global 行为写死。
  conversation-scoped hold next 可作为 Phase 2 后续增强：当 request 已能在
  RequestStart 阶段稳定派生 conversation 时，再把 latch 限定到指定
  conversation/session_ids。
- 阈值触发只在 `hitl.enabled=true` 且 persistence gate 通过时生效。

### 4.2 Hold-and-Release 流程

```python
# ctxpress/proxy/hold.py

class HoldCoordinator:
    pending: dict[RequestId, asyncio.Future[Recipe]]

    async def hold(self, req_id, proposed: Recipe, timeout_s: float) -> Recipe:
        """暂停一个请求，等待 Web UI 提交 recipe。
        超时回退到 proposed。"""
        fut = asyncio.Future()
        self.pending[req_id] = fut
        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except asyncio.TimeoutError:
            log.warning("HITL timeout for %s, falling back to proposed", req_id)
            return proposed
        finally:
            self.pending.pop(req_id, None)

    def release(self, req_id, recipe: Recipe):
        """Web UI 提交 recipe 时调用。"""
        fut = self.pending.get(req_id)
        if fut and not fut.done():
            fut.set_result(recipe)
```

Proxy 路径：

```python
async def handle_request(request, payload, analysis):
    atoms = group_atoms(payload, analysis)            # 规则原子分组
    compact = build_compact_view(atoms)               # Phase 2 视觉折叠
    proposed = propose_recipe(atoms, analysis, config.auto.policy)

    if not await should_hold(payload, analysis, web_state):
        recipe = proposed
    else:
        emit(HitlPending(request.id, proposed, atoms, compact, timeout=180))
        notify_web_ui(request.id, proposed)
        # 启动心跳协程
        ping_task = asyncio.create_task(send_ping_until_done(client_resp, request.id))
        try:
            recipe = await coordinator.hold(request.id, proposed, timeout_s=180)
        finally:
            ping_task.cancel()
        # 若 fallback 来自 timeout，metadata 标记为 hitl_fallback

    rewritten = apply(payload, fmt, recipe, atoms)
    return await forward(rewritten, fmt)
```

### 4.3 客户端保活（SSE Ping）

Anthropic SSE 协议支持 `event: ping`。在 hold 期间每 30s 发送：

```
event: ping
data: {"type":"ping"}

```

CC 的 SDK 能识别并忽略，连接保持。配置项 `hitl.ping_interval_seconds`
默认 30。

**OpenAI Chat Completions 端**：协议没有显式 ping，但发送一个空 SSE
注释（`: keepalive\n\n`）也能保活。OpenAI Python SDK 会忽略以 `:`
开头的行。

### 4.4 客户端 UX 通知（双轨）

**主**：浏览器 Notification API。Web UI 启动时申请权限，HITL 命中时
弹通知 "ctxpress: 1 request held for review · click to open"。

**保底**：在 SSE 流头部插入一行**单行**通知文本（仅在 HITL 命中时
发生）：

- Anthropic 格式：构造一个 `text_delta` 事件，内容
  `\n[ctxpress] held → http://127.0.0.1:5757/_ui/pending/<id>\n`，
  在向客户端转发上游响应**之前**注入；
- OpenAI Chat 格式：构造一个 `chat.completion.chunk`，`choices[0].delta.content`
  字段填同样文本。

承认这违反"零侵入"——但**仅在用户已 opt-in HITL 模式且命中时发生**，
属于显式行为。文档中明确说明。

---

## 5. Web UI 编辑器（HITL Beta）

### 5.1 Pending 视图

URL：`/_ui/pending/<request_id>`

**默认按 CompactGroup 折叠展示**——避免 30 个 atoms 刷屏。点击 group
展开看其内 atoms。

```
┌─ HITL Editor · Turn #24 ─ session-A · 240s remaining ───────────┐
│                                                                  │
│  Context Window  ▓▓▓▓▓▓▓▓▓▓▓▓▓▓▓░ 168K / 200K  84%               │
│                                                                  │
│  Available (compact view)              Window Composition        │
│  ┌──────────────────────────────┐    ┌─────────────────────┐    │
│  │ ▸ system_prompt    3.4K · L3 │    │ ▸ system_prompt     │    │
│  │ ▸ tools_def       12.1K · L3 │    │ ▸ tools_def         │    │
│  │ ▾ user_msgs (3)    1.2K · L3 │    │ ▾ user_msgs (3)     │    │
│  │   ├ atom #u1                 │    │   ├ #u1             │    │
│  │   ├ atom #u2                 │    │   ├ #u2             │    │
│  │   └ atom #u3                 │    │   └ #u3             │    │
│  │ ▸ file_reads (12) 8.4K · L1  │    │ ▸ assistant (4)     │    │
│  │ ▸ grep_cluster (3) 2.1K · L1 │    │ ▸ current_user_msg  │    │
│  │ ▸ assistant (4)   3.0K · L3  │    └─────────────────────┘    │
│  └──────────────────────────────┘                                │
│                                                                  │
│  Estimated:  168K → 142K  (saved 26K)                            │
│  ⓘ Phase 2 beta: groups 是规则版折叠；Phase 3 切换为 LLM 语义段  │
│                                                                  │
│         [Release with this recipe]    [Use auto proposal]        │
└──────────────────────────────────────────────────────────────────┘
```

**导航单元**：CompactGroup（折叠/展开二态）→ atom（recipe 引用单位）。
拖动整个 group = UI 替用户给 group 内每个 atom 设同样 level。

### 5.2 交互简化（Phase 2 beta）

- atom（或 group 整体）只能在"窗口外/窗口内"两种状态间拖动
  （窗口外 = L4 stub）；
- 窗口内的 atom 右键菜单 / 点击切换 L1（preview）和 L3（full）
  ——**没有 L2**（Phase 3 加）；
- 拖入超容量时自动拒绝并提示；
- 实时显示 token 总数和与原始的 diff；
- 没有 cache 警告（Phase 3 加）；
- 没有 LLM 语义段（Phase 3 加）。

### 5.3 提交与放行

```
POST /_api/hitl/{request_id}/release
Content-Type: application/json

{
  "block_levels": { "atom_abc": "L4_STUB", "atom_def": "L3_FULL", ... },
  "pinned_atoms": ["atom_xyz"],
  "operations": []
}
```

后端验证后调用 `coordinator.release(req_id, recipe)`，proxy 协程被
唤醒继续 apply + forward。

---

## 6. Auto 模式（最小版）

Phase 2 的 auto 模式仅做 cache-friendly 重写：

```python
def propose_minimal_auto(atoms, threshold_hard=0.85):
    used = sum(a.tokens for a in atoms)
    limit = ...  # context limit
    if used / limit < threshold_hard:
        return identity_recipe(atoms)  # 不动

    # 受保护：system / tools / 当前 user msg / 最近 6 个 atoms
    protected = identify_protected(atoms)
    candidates = [a for a in atoms if a not in protected]
    candidates.sort(key=lambda a: a.position)  # 最旧优先

    levels = {a.atom_id: Level.L3_FULL for a in atoms}
    target = limit * 0.70  # 压到 70%
    for a in candidates:
        if used <= target:
            break
        levels[a.atom_id] = Level.L4_STUB
        used -= a.tokens - estimated_stub_size(a)
    return Recipe(..., block_levels=levels, ...)
```

**关键性质**：
- 只降级旧 atoms，不 reorder；system/tools 大前缀保持不变，因此 cache-friendly；
- 但一旦降级历史 message/tool result，被修改位置之后的 provider cache 仍可能
  miss。Phase 2 不展示 cache bust 经济学，只保证不破坏 system/tools 前缀；
- 不调 LLM——0 用户成本；
- 用户体感是"老的工具调用变成 stub，新的对话不动"。

Phase 3 加 L2 摘要后，这个函数会扩展为可选用 summary。

---

## 7. 关键技术权衡

### 7.1 为什么 Phase 2 不上 L2？

L2 是用户烧 API key 钱的功能，加进 Phase 2 会让"测 HITL 编辑器是否好用"
和"测 LLM 摘要质量是否好用"两件事混在一起。先把 HITL 闭环跑通，
Phase 3 再叠摘要——这是"一次只测一个变量"的工程纪律。

### 7.2 为什么 hold 默认 timeout 180s

180s 给用户：30s 注意到通知 + 切换 tab → 30s 看一眼当前块结构 →
60s 拖拽编辑 → 60s 缓冲。再长（比如 5 分钟）会让"用户离开了"和
"用户在思考"难以区分。可配置，安全的范围是 60–600s。

### 7.3 失败模式

| 失败场景 | 处理 |
|---|---|
| HITL 超时 | 回退到 auto 提议自动放行，metadata 标记 `hitl_fallback` |
| Web UI 完全没开 | 触发后端 timeout 强制等满 → fallback。日志 warn |
| 用户提交了不合法 recipe（超容量等） | API 返回 400，用户看到错误，hold 继续 |
| `apply()` 抛异常 | 回退到 transparent 模式，metadata 标记 `apply_failed`，emit 错误事件让 Web UI 显示 |
| 客户端断开连接 | 检测到 stream writer 异常时 cancel hold，释放资源 |

### 7.4 隐私敏感性升级

Phase 1 是被动观察者，Phase 2 开始**修改 payload**——这意味着如果
Layer 0 持久化在共享机器上，恶意用户读 SQLite 就能拿到 raw 内容。
Phase 1.5 的 `scrub_secrets` 必须在 Phase 2 强化为：
- 默认开 `scrub_secrets`；
- 加文档警告；
- README 顶部 banner 提示"persistent mode stores raw conversation
  content; review before use on shared machines"。

---

## 8. 实施计划（Phase 1.5 RC 后修订）

| Milestone | 内容 |
|---|---|
| M1 | Config + SQLite schema v2 + model skeleton：`mode/auto/hitl` 配置、persistence gate、`recipe/` 与 `blocks/` dataclass/enum；无行为变化 |
| M2 | Read-only atomization：`blocks/grouper.py` 支持 OpenAI/Anthropic raw payload → atoms；新增 `GET /_api/turns/{turn_id}/atoms`；前端只读展示 atoms |
| M3 | Compact view + conversation workspace：`blocks/compact.py`，`GET /_api/conversations/{id}/workspace` 返回 latest selected session 的 atoms/compact groups；UI 用 M10/M12 视觉系统展示，不可编辑 |
| M4 | Recipe dry-run + apply pure function：`recipe/apply.py`、`POST /_api/recipes/preview`，返回 rewritten token estimate / diff summary；不接 proxy rewrite |
| M5 | Auto proposal read-only：`recipe/propose.py`，latest turn / pending request 可看到 auto proposal；UI 可切 level 预览，但不会放行请求 |
| M6 | Hold backend：`proxy/hold.py`、pending registry、global one-shot hold-next、SSE keepalive synthetic tests；保留 `HoldTarget` 抽象以便后续 conversation-scoped；仍可用 test client，不先做拖拽 |
| M7 | HITL editor beta：pending drawer/page、CompactGroup 展开、level toggles、release/use-auto 按钮；先用 click/segmented controls 跑通闭环，但 Atom/CompactGroup 组件必须暴露稳定 id 与操作接口，保证后续可改为 dnd-kit 拖拽式“搭积木”交互 |
| M8 | Proxy rewrite E2E：manual hold → release recipe → apply → upstream；OpenAI/Anthropic synthetic streaming + timeout fallback + apply failure fallback |
| M9 | Real client smoke + docs：OpenCode/DeepSeek、Claude Code（如可用）验证；beta release notes 强调 persistence、opt-in rewrite、小上下文限制 |

**M9 收口（2026-05-09）**：本地已检测到 OpenCode `1.14.41` 与 Claude Code
`2.1.128`，但当前 Codex 进程没有 `ANTHROPIC_API_KEY`、`OPENAI_API_KEY` 或
`DEEPSEEK_API_KEY`，且真实 smoke 会消耗用户 API token，因此没有擅自发起
付费请求。synthetic E2E 覆盖 Anthropic/OpenAI buffered + streaming 的 release、
timeout、fallback、recipe persistence、upstream 502 与 streaming disconnect cleanup。
完整记录见 [`../archive/releases/phase2-beta-release-notes.md`](../archive/releases/phase2-beta-release-notes.md)。

### Phase 2 第一个 PR 的边界

M1 不应写任何 payload rewrite，也不应改 proxy hot path。它只做：

- 配置模型与校验；
- SQLite schema version bump / migration skeleton；
- `ctxpress/recipe/model.py`、`ctxpress/blocks/model.py`；
- Python tests 证明默认 transparent 行为不变。

这能把最大不确定性（persistence gate + 数据模型）先锁住，避免前端/hold 施工时
返工。

---

## 9. 已锁定决策与剩余开放问题

### 9.1 已锁定决策（2026-05-07）

1. **Persistence gate**：HITL / auto rewrite 缺 SQLite persistence 时启动时报错；
   不做 warn 后降级 transparent。
2. **Hold-next scope**：M6 第一版接受 global one-shot hold next；实现必须保留
   `HoldTarget` 抽象，确保后续可升级为 conversation-scoped。
3. **HITL beta 交互**：M7 先用 level toggles / segmented controls 跑通闭环；
   但 Atom/CompactGroup 数据模型与组件边界必须按后续拖拽式“搭积木”编辑设计。

### 9.2 剩余开放问题

1. **多个 HITL 同时进行**：用户开了多个 CC 实例同时撞阈值，Web UI
   要排队还是并列？倾向并列，每个 pending 一个 URL。
2. **Estimated tokens 的计算**：apply 之前用估算 vs 真实跑一遍 apply
   后 count？倾向估算（~10ms） vs 真跑（~50ms），二者都能接受，但
   真跑更准。
3. **OpenAI Chat 端的 keepalive 注释**：是否所有客户端都能正确忽略？
   需要在 OpenCode 上实测。
