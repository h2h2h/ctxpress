# ctxpress 架构总览

> 本文描述 ctxpress 端到端的高层架构。具体子系统的详细设计见各 RFC 文档。
>
> **2026-05-04 修订**：反映 Web UI 转正、`context recipe` 核心抽象、
> 双模式（auto + HITL）、多 level 块、Layer 0 持久化等结构性调整。
> 原 Phase 1 架构已交付（见 [`rfc/0001-phase1-proxy-monitor.md`](rfc/0001-phase1-proxy-monitor.md)），
> 本文同时描述当前 v0.2.0 beta 状态和 Phase 3 的目标状态。
>
> **2026-05-15 基线说明**：新的 architecture/TUI 工作以
> [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md)
> 和 [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md)
> 为当前 contract。本文仍是高层背景，后续实现落地后应继续同步更新。

---

## 一、系统形态

ctxpress 是一个**单进程、三角色**的轻量服务：

```
┌──────────────────────────────────────────────────────────────────────┐
│                          ctxpress process                             │
│                                                                       │
│   ┌────────────────┐         ┌────────────────────────┐               │
│   │  Proxy Server  │────────▶│      Event Bus         │               │
│   │  (FastAPI)     │  events │  (in-process asyncio)  │               │
│   │                │         └────────────┬───────────┘               │
│   │  + Recipe      │                      │                            │
│   │    Apply       │                      ▼                            │
│   └────────┬───────┘         ┌────────────────────────┐               │
│            │                 │  Session State Store    │               │
│            │   request held  │  (in-mem index +        │               │
│            │   waiting for   │   SQLite Layer 0 +      │               │
│            │   recipe?       │   Layer 1 cache)        │               │
│            │                 └────────────┬───────────┘               │
│            │                              │                            │
│            │     ┌────────────────────────┘                            │
│            │     │                                                     │
│            ▼     ▼                                                     │
│   ┌──────────────────────┐         ┌────────────────────────┐         │
│   │   HITL Coordinator   │◀───────▶│       Web UI           │         │
│   │  (await asyncio.     │   WS    │   (FastAPI static +    │         │
│   │   Event for recipe)  │         │    React SPA)          │         │
│   └──────────────────────┘         └────────────────────────┘         │
└──────────────┬────────────────────────────────────────────────────────┘
               │
               ▼
   ┌────────────────────────┐
   │ Upstream LLM Provider  │
   │ Anthropic / OpenAI     │
   └────────────────────────┘
```

**部署模式**：

| 模式 | 命令 | 说明 |
|---|---|---|
| `proxy` only | `ctxpress proxy` | 仅启动代理 + Web UI 后端，无浏览器（适合服务器） |
| `proxy + status` | `ctxpress proxy --status` | 同上，附 60 行文字状态行（终端可见） |
| `default` | `ctxpress` | 启动代理 + Web UI 后端，自动打开浏览器到 `/_ui` |

> Phase 1 的 `proxy + tui` 模式已废弃。Phase 1.5 起 TUI 不再存在。

---

## 二、模块划分（目标状态：Phase 3 完成时）

```
ctxpress/
├── __init__.py
├── cli.py                  # argparse 入口（proxy / version）
├── config.py               # YAML + env 配置加载与校验
├── version.py
│
├── proxy/                  # 透明 HTTP 代理 + recipe 应用
│   ├── server.py           # FastAPI 应用工厂、catch-all 路由
│   ├── upstream.py         # httpx 客户端、SSE 转发
│   ├── sse.py              # SSE 解析器 + ping 心跳生成
│   ├── formats/            # 多格式 wire-level 适配
│   │   ├── base.py         # PayloadFormat ABC（read + write）
│   │   ├── anthropic.py    # Anthropic Messages API
│   │   ├── openai_chat.py  # OpenAI Chat Completions
│   │   └── detector.py     # 格式自动检测
│   ├── session.py          # 会话识别（system prompt hash）
│   └── hold.py             # HITL hold-and-release 协调器（Phase 2+）
│
├── observe/                # 观测核心
│   ├── events.py           # 事件类型定义
│   ├── bus.py              # in-process pub/sub
│   ├── analyzer.py         # 从原始 payload 计算上下文构成
│   └── tokens.py           # tiktoken / 启发式 token 估算
│
├── blocks/                 # 块抽象（Phase 2+，双层：atom + segment）
│   ├── model.py            # Atom + Segment 数据模型 + level 定义
│   ├── grouper.py          # Atom 规则分组：tool / role / content-fingerprint
│   ├── compact.py          # Compact view：连续同类 atoms 视觉折叠（Phase 2，无 LLM）
│   ├── segmenter.py        # LLM 语义分段（Phase 3+，每 5 turn 增量 + HITL 触发补齐）
│   └── summarizer.py       # L2 LLM 摘要生成器（Phase 3+，eager 后台）
│
├── recipe/                 # 核心抽象：context recipe（Phase 2+）
│   ├── model.py            # Recipe 数据结构（仅引用 atom_id，不引用 segment_id）
│   ├── apply.py            # apply(payload, recipe) → rewritten_payload
│   ├── propose.py          # auto 模式的 recipe 提议算法
│   └── cache.py            # cache breakpoint 分析（Phase 3+）
│
├── store/                  # 持久化
│   ├── memory.py           # in-mem 索引（hot path）
│   └── sqlite.py           # SQLite：events + Layer 0 raw + L2 摘要 cache
│
├── web/                    # Web UI 后端（Phase 1.5+）
│   ├── routes.py           # /_api/* REST 路由
│   ├── ws.py               # /_ws/events WebSocket 推送
│   ├── notify.py           # 浏览器 Notification 触发
│   └── static/             # 前端预构建产物（dist/，由 wheel 打包）
│
├── status_line.py          # 60 行 --status 文字状态行（替代原 TUI）
└── _logging.py             # 结构化日志
```

**模块边界原则**：
- `proxy` 不知道 `web` 的存在——所有 UI 状态通过 `observe.bus` 流转；
- `recipe` 是纯函数式模块——`apply` / `propose` 都是 stateless 计算；
- `blocks/summarizer.py` 与 `blocks/segmenter.py` 是**仅有的**调用外部
  LLM API 的模块；
- `store/sqlite.py` 是唯一持久化模块——任何需要跨重启的状态都走它；
- **atoms vs segments 边界**：atom 由规则确定性生成、内容哈希作 ID、
  跨重启稳定；segment 由 LLM 派生、可重算、是 atoms 的导出视图。
  recipe 仅引用 `atom_id`——segment 重算永远不影响已保存的 recipe。

---

## 三、核心抽象：`Context Recipe`

`Recipe` 是 ctxpress 演化的**核心枢纽**——auto 模式和 HITL 模式都基于它。

### 3.1 块的双层模型：atom + segment

```
session
├── segment "Auth flow investigation"     ← LLM 派生，UI 展示用
│   ├── atom: file_reads(auth/*)           ← 规则生成，recipe 引用单位
│   ├── atom: grep "jwt"
│   └── atom: assistant analysis
├── segment "Implementing rate limiting"
│   ├── atom: user request
│   ├── atom: file_writes
│   └── ...
└── segment "Debugging test" (current, 受保护)
```

| 维度 | atom | segment |
|---|---|---|
| 生成方式 | 规则（tool/role/content-fingerprint）| LLM 增量分段（每 5 turn + HITL 触发补齐）|
| 稳定性 | 内容哈希作 ID，跨重启永远稳定 | 可重算，边界可能变 |
| recipe 引用 | **是 recipe 的最小单位**（`atom_id`）| **不被 recipe 引用** |
| 可用性 | 永远可用（规则免费）| 依赖 LLM API key，不可用时 UI 退化为 atom 列表 |
| 阶段 | Phase 2 起 | Phase 3 起；Phase 2 用规则版 compact view 占位 |

**关键不变量**：`recipe.block_levels` 的 key 永远是 `AtomId`。这意味着
LLM segmentation 的边界变化、segment 重算、甚至 LLM 完全不可用，
都不会让用户已保存的 recipe 失效。segment 是导出视图，atom 才是承重墙。

### 3.2 数据模型（Phase 2 落地）

```python
@dataclass(frozen=True)
class Recipe:
    """声明式的"这一轮请求该装什么"配方。"""
    recipe_id: str
    request_id: str
    conversation_id: str | None
    session_id: str
    base_request_id: str                # HITL 基于 RequestStart raw payload，不等 turn 完成
    block_levels: dict[AtomId, Level]   # 每个 atom 用什么 level 渲染
    pinned_atoms: set[AtomId]           # 用户显式 pin（永不降级）
    operations: list[RecipeOp]          # 显式操作（Phase 2 仅 SET_LEVEL）
    metadata: RecipeMetadata


class Level(IntEnum):
    L0_METADATA = 0
    L1_PREVIEW = 1
    L2_SUMMARY = 2     # Phase 3 起可用
    L3_FULL = 3
    L4_STUB = 4


@dataclass(frozen=True)
class RecipeOp:
    """recipe 中的显式操作。Phase 2 仅 SET_LEVEL；Phase 3+ 才考虑 REORDER。"""
    op: Literal["SET_LEVEL", "REORDER", "DROP"]
    atom_id: AtomId
    args: dict


# Atom：规则确定性生成
@dataclass(frozen=True)
class Atom:
    atom_id: AtomId                  # sha256(request_id + json_paths + content_hash)[:16]
    content_hash: str                # 跨 request 可比较；recipe 不引用它
    request_id: str
    conversation_id: str | None
    session_id: str
    position: int                    # payload 内稳定顺序
    json_paths: list[str]
    kind: AtomKind                   # SYSTEM_PROMPT | TOOLS_DEF | USER_MSG | ...
    tokens: int
    available_levels: set[Level]
    summary_l1: str
    raw_ref: RawRequestRef           # → SQLite Layer 0
    protected: bool                  # system/tools/current user/recent protected atoms


# Segment：LLM 派生（Phase 3+），可重算
@dataclass(frozen=True)
class Segment:
    segment_id: SegmentId            # 不稳定 ID，每次重算可能变
    session_id: str
    atom_ids: list[AtomId]           # 拥有的 atoms，按顺序
    label: str                       # LLM 生成的主题标签
    label_generated_at: float
    tokens: int                      # = sum(atom.tokens for atom in atoms)
```

### 3.3 共享 pipeline

```
请求 in
   │
   ▼
analyze(payload)                  ← 解析为 atoms + token 构成
   │
   ▼
group_atoms(payload)              ← 规则原子分组（永远可用）
   │
   ▼
maybe_resegment()                 ← Phase 3+：每 5 turn 或 HITL 触发时增量补齐
   │                                  失败/未配置 → 跳过，UI 退化为 compact view
   ▼
propose_recipe(atoms)             ← auto 模式的提议算法（cache-friendly）
   │
   ▼
mode == HITL?
   ├── yes → push to Web UI (含 segments + atoms), await user_recipe
   │           ↓                  (timeout 180s, fallback to proposed)
   │       send SSE ping every 30s to keep client alive
   │           ↓
   │       user submits edited recipe（仅含 atom_id → level 映射）
   ├── no  → use proposed recipe directly
   │
   ▼
apply(payload, recipe) → rewritten_payload
   │
   ▼
forward to upstream
```

**三个不变量**：
1. **transparency mode（默认）**：`mode == TRANSPARENT` 时跳过整个 pipeline，
   payload 字节级未修改转发（Phase 1 行为）；
2. **failure isolation**：recipe apply 抛异常时回退到 transparency 模式，
   不让 ctxpress bug 阻塞用户的请求；
3. **atom-canonical recipe**：recipe 永远只引用 `atom_id`。
   `maybe_resegment` 失败 / API key 未配置 / segments 重算导致边界变化，
   都不会让已保存的 recipe 失效。LLM 是 segments 的辅助，不是 recipes 的依赖。

---

## 四、核心数据流

### 4.1 一次请求的生命周期（Phase 1 ✅ 已交付）

```
CC ─POST /v1/messages─▶ Proxy
                          │
                          ├─ detect_format
                          ├─ identify_session
                          ├─ emit RequestStart → EventBus → Web UI
                          │
                          ├─ 转发请求（不修改）→ Upstream
                          │
                          ◀─ SSE chunks (raw bytes) ─
                          │
              CC ◀──── 透传 SSE chunks ────
                          │
                          ├─ 旁路解析 usage / response text
                          └─ emit RequestEnd → EventBus → Web UI
```

### 4.2 HITL 模式的请求生命周期（Phase 2+ 已落地，Phase 3 继续增强）

```mermaid
sequenceDiagram
    autonumber
    participant CC as Client (CC / OC)
    participant Px as Proxy
    participant Hd as HoldCoordinator
    participant Up as Upstream LLM
    participant Web as Web UI (browser)

    CC->>Px: POST /v1/messages (stream=true)

    Note over Px: 解析 · 分组 · 提议
    Px->>Px: detect_format / identify_session
    Px->>Px: group_blocks(payload) → blocks
    Px->>Px: propose_recipe (cache-friendly：保护 system/tools 前缀，不 reorder)
    Px-->>Web: WS push: RequestStart + proposal

    alt 不命中 HITL（transparent / auto）
        Note right of Px: recipe = transparent 或 auto-proposed
    else 命中 HITL（阈值 ≥70% 或 hold_next 触发）
        Px-->>CC: SSE 注入一行<br/>[ctxpress] held → /_ui/pending/<id>
        Px-->>Web: WS: HitlPending(req_id, proposal)
        Web->>Web: 浏览器 Notification 弹出

        Px->>Hd: await hold(req_id, proposal, 180s)
        Note over Px,CC: hold 期间每 30s 发 SSE event: ping<br/>防止 SDK 读超时

        alt 用户在 180s 内提交
            Note over Web: 用户按 segment/atom 切 level（拖拽式编辑留给后续）
            Web->>Px: POST /_api/hitl/{id}/release {recipe}
            Px->>Hd: coordinator.release(req_id, recipe)
            Hd-->>Px: recipe = user_recipe
        else 超时（180s 无响应）
            Hd-->>Px: TimeoutError → recipe = proposal (fallback)
        end
    end

    Px->>Px: apply(payload, recipe) → rewritten
    Px->>Up: 转发 rewritten payload
    Up-->>Px: SSE chunks
    Px-->>CC: 透传 SSE chunks（字节级）

    Up-->>Px: stream end
    Px->>Px: persist Layer 0 → SQLite
    Px-->>Web: WS: RequestEnd + applied_recipe
```

**关键阶段说明**：

| 阶段 | 行为 | 不变量 |
|---|---|---|
| 提议（步骤 2–5）| 解析 + 分组 + 生成 proposal | proposal 保护 system/tools 前缀，不 reorder；历史降级仍可能造成局部 cache miss |
| HITL hold（步骤 6–14）| 暂停 proxy 协程等待 Web UI 提交 | hold 期间每 30s 发 SSE ping 保活客户端连接 |
| 超时回退（步骤 14 else）| 180s 无响应自动放行 | recipe 元数据标记 `hitl_fallback`，metrics 可追踪 |
| 重写（步骤 15–16）| `apply(payload, recipe)` 重写 messages | 异常时回退到 transparent，不阻塞用户请求 |
| 透传（步骤 17–18）| Upstream SSE 字节级转发到客户端 | response 永远不修改，只在 hold 阶段注入过提示行 |

**保活机制**：Anthropic 和 OpenAI 的 SSE 协议都允许 `event: ping` 事件
（OpenAI 端用 `: keepalive` 注释行）。ctxpress 在 hold 期间每 30 秒
主动向客户端发送一个 ping，防止 SDK 的读超时（默认 10 分钟）触发。
配置项：`hitl.ping_interval_seconds`（默认 30）、`hitl.hold_timeout_seconds`
（默认 180）。

### 4.3 Layer 0 持久化与跨重启恢复

```
RequestStart 事件触发：
  store.sqlite.canonical_turns.insert(turn_id, raw_messages, raw_tool_outputs)

任何块的 L3 full 渲染：
  从 sqlite.canonical_turns 按 block_id → turn_ids 反查

L2 摘要 cache（Phase 3+）：
  store.sqlite.summary_cache(content_hash → summary_text)
  hash = sha256(turn 文本拼接)；同样内容的块永不重复摘要
```

### 4.4 Event 类型（修订版）

```python
@dataclass(frozen=True)
class RequestStart:
    request_id: str
    timestamp: float
    session_id: str
    upstream_url: str
    format: str                       # "anthropic" | "openai-chat"
    model: str
    payload_analysis: PayloadAnalysis
    blocks: list[BlockSummary]        # Phase 2+：分组结果

@dataclass(frozen=True)
class RequestEnd:
    request_id: str
    timestamp: float
    duration_ms: float
    status_code: int
    usage: TokenUsage | None
    response_text_chars: int
    applied_recipe: RecipeRef | None  # Phase 2+：哪个 recipe 被应用了

# Phase 2+ 新增
@dataclass(frozen=True)
class HitlPending:
    request_id: str
    proposed_recipe: Recipe
    timeout_seconds: int
    expires_at: float

@dataclass(frozen=True)
class HitlReleased:
    request_id: str
    recipe: Recipe
    source: Literal["user", "timeout_fallback"]
    duration_held_ms: float
```

---

## 五、配置模型（修订版）

```yaml
# ctxpress.yaml
listen:
  host: 127.0.0.1
  port: 5757

upstream:
  url: https://api.anthropic.com
  timeout_s: 600

token_counter:
  type: tiktoken
  fallback: estimate

observe:
  max_requests_in_memory: 1000
  persist:
    enabled: false           # 默认 opt-in；auto/hitl rewrite 要求启用
    path: ~/.ctxpress/store.db

# Web UI 随 proxy 一起服务；尚无 web: 配置和 --no-web flag。

# Phase 2+
mode:
  default: transparent       # transparent | auto | hitl

auto:
  enabled: false             # opt-in
  threshold_soft: 0.70       # 70% 触发后台预压
  threshold_hard: 0.85       # 85% 触发同步阻塞压
  use_llm_summary: false     # Phase 3+ 才有意义

hitl:
  enabled: false             # opt-in
  trigger:
    threshold: 0.70          # 阈值触发
    manual_hold_next: true   # 启用 Web UI 上的 hold next 按钮
  hold_timeout_seconds: 180  # 超时回退到 auto 提议
  ping_interval_seconds: 30  # SSE ping 心跳

# Phase 3+
blocks:
  summarizer:
    provider: anthropic      # 或 openai
    model: claude-haiku-4-5
    api_key_env: ANTHROPIC_API_KEY
    eager_threshold: 0.50    # window > 50% 时后台预生成
    cache_scope: store       # Phase 3 默认写入 observe.persist.path 指向的 SQLite
```

Phase 2 约束：`auto.enabled=true`、`hitl.enabled=true` 或
`mode.default in {auto, hitl}` 时，必须要求 `observe.persist.enabled=true`。
理由是 Phase 2 开始可能修改 payload，项目不变量要求原始 Layer 0 可从 SQLite
恢复。已锁定决策（2026-05-07）：缺 persistence 时启动时报错，不做 warn 后
降级 transparent。

---

## 六、关键技术决策

| 决策 | 选择 | 备选 | 理由 |
|---|---|---|---|
| Proxy 框架 | FastAPI + uvicorn | aiohttp / starlette 裸 | 流式生态成熟、与 web 后端共用 |
| HTTP 客户端 | httpx[http2] | aiohttp | HTTP/2 解决 chunked hang |
| **UI 框架** | **React + TS + Vite + Tailwind + Zustand**（dnd-kit 留给 Phase 2+） | ~~Textual TUI~~ / Svelte / vanilla | Web 交互能力足够承载后续拖拽；预构建静态文件随 wheel 发布 |
| 配置 | pyyaml + pydantic | toml | 用户更熟悉 YAML |
| Token 估算 | tiktoken（默认）| anthropic-tokenizer | tiktoken 速度快、覆盖广 |
| Event 总线 | asyncio.Queue（in-process） | Redis / NATS | 单进程，零外部依赖 |
| 持久化 | SQLite | PG / 文件 | Python 内置、零依赖、跨重启 |
| LLM 摘要 provider | 用户自带 API key | 内嵌模型 | 不引入 torch；用户付费用户决策 |
| HITL 通信 | WebSocket | SSE / polling | 双向、低延迟 |
| HITL 客户端保活 | SSE `ping` 事件 | TCP keepalive | 应用层标准、SDK 已支持 |

---

## 七、与 virtual-context 的架构差异（修订版）

| 维度 | virtual-context | ctxpress |
|---|---|---|
| Proxy 是否修改请求 | **修改**（auto 注入） | 默认透传，opt-in 修改 |
| Proxy + Engine 关系 | 紧耦合（同一 engine.py 互相调用） | 解耦（recipe + event bus） |
| 谁管理上下文 | **LLM**（vc_expand_topic 等工具） | **人 + LLM 双轨**（HITL + auto） |
| UI 角色 | dashboard（被动展示） | **编辑器**（主动拖拽） |
| 核心抽象 | working set + segments | **context recipe** |
| 多 level 暴露给谁 | LLM（demand paging）| **人** + LLM（统一 5 档） |
| 多格式适配 | 4 种 | 2 种（按需扩展） |
| 存储 | 5 协议 + 4 后端 | 1 后端（SQLite） |
| 跨重启恢复 | 复杂（Redis + lifecycle epoch） | 简单（SQLite 重读） |
| Cache 经济学 | 不显式可视化 | **显式可视化破坏型操作** |
| 用户自带 API key | 不需要（内嵌 embedding）| 需要（L2 摘要） |

差异的核心：ctxpress 把"谁是上下文管理员"这个问题**留给了用户**——
auto 模式下是 ctxpress 自己决定，HITL 模式下是人决定。VC 把这个权力
完全交给 LLM。

---

## 八、扩展性预留

1. **Format 扩展**：通过 `formats/` 目录的 ABC 模式，加新格式（Gemini、
   Bedrock）不动核心代码；
2. **Block grouper 替换**：`blocks/grouper.py` 是规则版，将来可以替换为
   embedding 版（作为 `ctxpress[embedding]` 可选包）；
3. **Recipe 提议算法可插拔**：`recipe/propose.py` 暴露 `Proposer` 协议，
   用户可注册自定义算法；
4. **L2 摘要 provider 替换**：`blocks/summarizer.py` 通过 provider 协议
   支持 Anthropic / OpenAI / 本地 Ollama 等；
5. **Cache 模型可插拔**：`recipe/cache.py` 的 cache breakpoint 算法
   是 Anthropic-aware 版本，将来可加 OpenAI cache 模型。
