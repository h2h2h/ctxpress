# RFC 0001: Phase 1 — Proxy 拦截 + TUI 监控

| 字段 | 值 |
|---|---|
| 状态 | Draft |
| 作者 | ctxpress contributors |
| 创建日期 | 2026-05-02 |
| 目标里程碑 | v0.1.0 |
| 关联文档 | [00-vision](../00-vision.md), [01-architecture](../01-architecture.md) |

---

## 1. 摘要

实现 ctxpress 的最小可用版本（MVP）：一个**透明、不修改请求**的 HTTP 代理，
配合一个**实时显示上下文构成**的 TUI。本阶段的产出**不做任何压缩或上下文
注入**——纯观察者。

成功标准：

- ✅ Claude Code 用户设置 `ANTHROPIC_BASE_URL=http://127.0.0.1:5757` 后，
  使用体验与直连 Anthropic 完全一致（性能、流式、tool use 全部不打折）；
- ✅ OpenCode 用户设置对应 `OPENAI_BASE_URL`（或客户端 config）后亦然；
- ✅ TUI 启动后 < 1 秒内能看到第一个请求出现，能看到 system / tools /
  history / current message 各占多少 token 以及 prompt cache 命中情况。

---

## 2. 动机

> 见 [`00-vision.md` § 二、ctxpress 的定位](../00-vision.md)。

为什么 Phase 1 必须先做"看清"而不是直接做"压缩"？

1. **没有度量就没有改进**：在不知道用户上下文构成的情况下做压缩，本质是盲改。
2. **可观测性本身有价值**：很多用户连"我这一轮花了多少 token 在 system
   prompt 上"都说不清。仅仅展示这一点就有非trivial 的产品价值。
3. **建立技术地基**：Proxy + 多格式适配 + 流式 SSE 转发是后续所有功能的
   公共底座，先把这块打稳。
4. **降低 Phase 2 风险**：先用 Phase 1 跑一段时间收集真实数据，让 Phase 2
   的压缩策略有真实样本可用。

---

## 3. 范围

### 3.1 In Scope

| # | 功能 | 说明 |
|---|---|---|
| F1 | Anthropic Messages API 透明代理 | 适配 Claude Code |
| F2 | OpenAI Chat Completions API 透明代理 | 适配 OpenCode 及多数 OpenAI 兼容客户端 |
| F3 | 流式 SSE 字节级透传 | Raw-byte 转发，不做解码/重编码 |
| F4 | Payload 旁路分析 | 提取 system / tools / messages / cache_control 的 token 构成 |
| F5 | 会话识别 | 基于 system prompt hash 识别同一会话的多轮请求 |
| F6 | TUI 主视图 | 当前会话上下文水位、构成饼图、历史轮列表 |
| F7 | TUI Inspector | 单轮请求的逐条消息深度查看 |
| F8 | CLI | `ctxpress`（默认 proxy+tui）/ `ctxpress proxy` / `ctxpress version` |
| F9 | YAML 配置 + 零配置启动 | 不传 `-c` 时用合理默认值 |
| F10 | 结构化日志 | rich console handler，错误可读性强 |

### 3.2 Out of Scope（Phase 1 明确不做）

- ❌ 任何形式的上下文注入、过滤、压缩；
- ❌ 工具拦截（virtual-context 的 vc_expand_topic 等）；
- ❌ Embedding / 向量检索；
- ❌ 多 worker / 分布式 / Redis；
- ❌ Web Dashboard；
- ❌ Gemini / OpenAI Responses API（v0.2 再加）；
- ❌ 跨进程的 `ctxpress monitor` attach 模式（Phase 2）；
- ❌ 媒体压缩（图片）；
- ❌ 任何形式的对话历史持久化超过运行时（Phase 1 末期可选 SQLite）。

### 3.3 Non-Goals（项目级永不做）

- ❌ 成为 Agent 框架（不与 Letta、LangGraph 竞争）；
- ❌ 提供托管/SaaS（让 virtual-context cloud 干这事）；
- ❌ 跨会话的事实图谱（让 mem0 干这事）。

---

## 4. 架构与设计

### 4.1 高层流程

```
┌─────────┐  HTTP    ┌──────────────────────────────┐  HTTP   ┌─────────┐
│ Client  │ ───────▶ │            Proxy             │ ──────▶ │ Upstream│
│ (CC/OC) │ ◀─────── │ (FastAPI, raw-byte forward)  │ ◀────── │ (Anth/  │
└─────────┘  SSE     └──────────────┬───────────────┘  SSE    │  OAI)   │
                                    │                          └─────────┘
                                    │ events
                                    ▼
                          ┌─────────────────────┐
                          │     Event Bus       │
                          │   (asyncio.Queue)   │
                          └──────────┬──────────┘
                                     │
                                     ▼
                          ┌─────────────────────┐
                          │    Session Store    │
                          │      (memory)       │
                          └──────────┬──────────┘
                                     │
                                     ▼
                          ┌─────────────────────┐
                          │       TUI App       │
                          │     (textual)       │
                          └─────────────────────┘
```

### 4.2 Proxy 子系统设计

#### 4.2.1 入口与路由

参考 virtual-context 的 `catch_all` 万能路由模式：

```python
# 伪代码
app = FastAPI(lifespan=lifespan)

@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH"])
async def catch_all(path: str, request: Request):
    return await dispatch(request, path)
```

`dispatch` 内部：

1. **读取 body**：异步流式读取（不一次性加载到内存上限以上）；
2. **JSON 检查**：非 JSON 直接 passthrough（如 `/v1/models` GET）；
3. **格式检测**：`detect_format(body, path) -> Format`；
4. **会话识别**：`identify_session(body) -> session_id`；
5. **发出 RequestStart 事件**；
6. **流式/非流式分流**：依据 `body.get("stream") is True`；
7. **转发**：`httpx.AsyncClient.stream` 或 `.send`；
8. **响应处理**：raw-byte yield + 旁路解析；
9. **发出 RequestEnd 事件**。

#### 4.2.2 流式 SSE：raw-byte 转发 + 旁路解析

> **核心不变量**：发往客户端的字节 == 上游返回的字节，**byte-identical**。

```python
async def stream_response(upstream_resp, on_event):
    parser = SSEParser()
    async for chunk in upstream_resp.aiter_raw():
        yield chunk                  # 给客户端
        for event in parser.feed(chunk):
            on_event(event)          # 仅做旁路统计
```

`SSEParser` 是一个零拷贝的纯解析器（不修改输入），只做：
- 累积上游返回的 `usage` 字段（cache 命中、output tokens）；
- 累积响应文本长度（不存全文）；
- 在流结束时触发 `RequestEnd`。

**为什么不能解码再重编码？** virtual-context 的踩坑经验：Node.js 的
Anthropic SDK 对 SSE 字节级敏感，重编码后的 `\r\n` 顺序差异会导致客户端解析
失败。Anthropic 还可能引入新的事件类型（thinking blocks 等），盲解析风险高。

#### 4.2.3 多格式适配：极简版 Strategy

```python
class PayloadFormat(Protocol):
    name: str

    def detect(self, body: dict, path: str) -> bool: ...
    def extract_system(self, body: dict) -> str: ...
    def extract_tools(self, body: dict) -> list[dict]: ...
    def extract_messages(self, body: dict) -> list[dict]: ...
    def extract_model(self, body: dict) -> str: ...
    def extract_stream(self, body: dict) -> bool: ...

class AnthropicFormat:
    name = "anthropic"
    def detect(self, body, path):
        return ("system" in body and "messages" in body) or \
               body.get("model", "").startswith("claude")
    # ...

class OpenAIChatFormat:
    name = "openai-chat"
    def detect(self, body, path):
        msgs = body.get("messages")
        return isinstance(msgs, list) and not (
            "system" in body or "contents" in body
        )
    # ...
```

Phase 1 的 `PayloadFormat` 比 virtual-context 的少 60%（只读，不写）。

#### 4.2.4 会话识别

```python
def identify_session(body: dict, fmt: PayloadFormat) -> str:
    system = fmt.extract_system(body) or ""
    if system:
        return f"sys:{sha256(system)[:16]}"
    msgs = fmt.extract_messages(body)
    if msgs:
        first = msgs[0].get("content", "")
        return f"first:{sha256(first)[:16]}"
    return f"anon:{uuid4().hex[:16]}"
```

**注意**：`identify_session` 是确定性的，**不写状态**。同一个 session_id
可能在 store 中已存在，也可能不存在；store 层负责 `get_or_create`。

### 4.3 Observe 子系统

#### 4.3.1 PayloadAnalyzer

```python
class PayloadAnalyzer:
    def __init__(self, counter: TokenCounter):
        self.counter = counter

    def analyze(self, body: dict, fmt: PayloadFormat) -> PayloadAnalysis:
        system_text = fmt.extract_system(body) or ""
        tools = fmt.extract_tools(body)
        messages = fmt.extract_messages(body)

        per_msg = [self._breakdown_message(m, fmt) for m in messages]
        # 把最后一条 user message 视为 "current"
        current_idx = self._last_user_index(messages)

        return PayloadAnalysis(
            system_tokens=self.counter.count_text(system_text),
            tool_definitions_tokens=sum(self._tool_tokens(t) for t in tools),
            history_messages_tokens=sum(
                m.tokens for i, m in enumerate(per_msg) if i != current_idx
            ),
            current_message_tokens=(
                per_msg[current_idx].tokens if current_idx is not None else 0
            ),
            total_tokens=...,  # sum
            per_message=per_msg,
            cache_hint=self._scan_cache_control(body, fmt),
        )
```

Token 计数：
- 默认 `tiktoken`（cl100k_base 对 Anthropic 也足够准，误差 < 5%）；
- Fallback 到字符长度 / 4 启发式。

#### 4.3.2 Event Bus

零外部依赖：

```python
class EventBus:
    def __init__(self):
        self._subscribers: list[asyncio.Queue] = []

    def subscribe(self, maxsize=256) -> asyncio.Queue:
        q = asyncio.Queue(maxsize=maxsize)
        self._subscribers.append(q)
        return q

    def emit(self, event: Event):
        for q in self._subscribers:
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass  # TUI 跟不上时丢弃
```

设计要点：
- **非阻塞**：emit 永远不会阻塞 proxy 路径；
- **背压策略**：QueueFull 时丢弃事件而不是阻塞——TUI 跟不上不能拖累代理。

#### 4.3.3 Session Store（in-memory，Phase 1）

```python
@dataclass
class SessionState:
    session_id: str
    first_seen: datetime
    last_seen: datetime
    turn_count: int
    recent_turns: deque[TurnRecord]  # maxlen=200

class MemoryStore:
    def __init__(self):
        self._sessions: dict[str, SessionState] = {}

    def record(self, ev: RequestEnd, analysis: PayloadAnalysis): ...
    def list_sessions(self) -> list[SessionState]: ...
    def get_session(self, sid: str) -> SessionState | None: ...
```

### 4.4 TUI 子系统

#### 4.4.1 主视图布局

```
┌─ ctxpress · monitor ──────────────────────────────────  [v0.1.0]┐
│  ● proxying  127.0.0.1:5757 → api.anthropic.com                 │
│  Sessions: 2 active │ Turns: 47 total │ ⏱ 1h 12m                │
├──────────────────────┬─────────────────────────────────────────┤
│  Sessions            │  Turn #23 · claude-sonnet-4              │
│  ▶ session-A (CC)    │  2026-05-02 14:23:12 · 1.42s             │
│    21 turns          │                                          │
│    session-B (OC)    │  ┌─ Context Window ────────────────────┐│
│    14 turns          │  │ 154,322 / 200,000  77.2%            ││
│                      │  │ ████████████████░░░░░░░░░░░         ││
│                      │  └─────────────────────────────────────┘│
│                      │                                          │
│                      │  ┌─ Composition ───────────────────────┐│
│                      │  │ System Prompt    ▏  3,420 ( 2.2%)   ││
│                      │  │ Tool Definitions ▎ 12,108 ( 7.8%)   ││
│                      │  │ History (22 msg) ████ 128,540 (83%)││
│                      │  │ Current Message  ▎ 10,254 ( 6.6%)   ││
│                      │  └─────────────────────────────────────┘│
│                      │                                          │
│                      │  ┌─ Cache ─────────────────────────────┐│
│                      │  │ ✓ Hit  142,000  92.0%               ││
│                      │  │ ✗ Miss  12,322   8.0%               ││
│                      │  └─────────────────────────────────────┘│
├──────────────────────┴─────────────────────────────────────────┤
│  Recent Turns                                                   │
│  # │ Time     │ Model           │ In      │ Out  │ Cache hit % │
│  23│ 14:23:12 │ claude-sonnet-4 │ 154,322 │ 1234 │ 92.0%       │
│  22│ 14:22:01 │ claude-sonnet-4 │ 152,140 │  982 │ 91.5%       │
│  ...                                                            │
├────────────────────────────────────────────────────────────────┤
│ [q] Quit  [↑↓] Nav  [Enter] Inspect  [c] Clear  [/] Filter     │
└────────────────────────────────────────────────────────────────┘
```

Widget 列表（Textual）：

| Widget | 职责 |
|---|---|
| `Header` | 顶部状态条（监听端口、上游、运行时长） |
| `SessionList` | 左侧会话列表，可上下导航 |
| `BudgetBar` | 当前轮次的窗口占用进度条 + 颜色梯度（< 70% 绿 / 70-85% 黄 / > 85% 红） |
| `CompositionPanel` | 4 行水平条形图（system/tools/history/current） |
| `CachePanel` | hit/miss 双行 |
| `TurnTable` | 历史轮次 DataTable，支持上下选中 |
| `Footer` | 快捷键提示 |

#### 4.4.2 Inspector 模态

按下 `Enter` 时弹出全屏模态，显示选中轮的详情：

```
┌─ Inspector · Turn #23 ─────────────────────────────────────┐
│ Request:  POST /v1/messages                                │
│ Format:   anthropic                                        │
│ Model:    claude-sonnet-4-20250514                         │
│ Stream:   true                                             │
│                                                            │
│ ── System Prompt (3,420 tokens) ──────── [cache: ✓] ─────│
│ You are an interactive CLI tool that helps users...        │
│                                                            │
│ ── Tools (12,108 tokens, 14 tools) ────── [cache: ✓] ────│
│ • Bash       — Executes a given bash command...            │
│ • Read       — Reads a file from the local filesystem...   │
│ • [+12 more — press 't' to expand]                         │
│                                                            │
│ ── Messages (22 in history + 1 current) ──────────────────│
│ [01] user      ▎ 432 tokens     [cache: ✓]                │
│ [02] assistant ▎ 1,200 tokens   [cache: ✓]                │
│ ...                                                        │
│ [22] assistant ▎ 982 tokens     [cache: ✓]                │
│ [→] user       ▎ 10,254 tokens  [cache: ✗] ← current      │
│                                                            │
│  [Esc] Close  [↑↓] Scroll  [t] Toggle truncation  [c] Copy │
└────────────────────────────────────────────────────────────┘
```

**隐私 / 内存约束**：
- 默认显示每条消息的前 200 字符 + token 数；
- `t` 切换 "完整文本" / "截断"；
- 永不持久化原始消息内容（除非用户显式 `c` 复制）。

#### 4.4.3 TUI 与 Proxy 的通信

同进程 + 同 event loop：

```python
async def main():
    bus = EventBus()
    store = MemoryStore()

    # Bridge: 把 events 写入 store
    async def bridge():
        q = bus.subscribe()
        while True:
            ev = await q.get()
            store.handle(ev)
    asyncio.create_task(bridge())

    # 启动 proxy
    proxy_task = asyncio.create_task(run_proxy(bus, config))

    # 启动 TUI（订阅同一个 bus）
    app = MonitorApp(bus, store)
    await app.run_async()
```

TUI 在 Textual 的 `on_mount` 里订阅 bus，收到事件后调用 `self.refresh()`
让 widget 重绘。

### 4.5 CLI 设计

```
ctxpress             # 默认：proxy + tui 一起跑
ctxpress proxy       # 仅 proxy（守护模式，无 UI）
ctxpress version
ctxpress -c FILE     # 指定配置文件

# 常用 flags
--listen 127.0.0.1:5757
--upstream https://api.anthropic.com
--log-level debug
```

`argparse` + 子命令（不引入 click）。

---

## 5. 关键技术权衡

### 5.1 为什么不复用 virtual-context 的代码？

直接 fork virtual-context、删掉一半看似省事，但：

1. **耦合太深**：`engine.py` 2287 行调遍所有模块，删一处碎一片；
2. **依赖太重**：torch / sentence-transformers 是 virtual-context 的隐式
   假设，一删就跑不起来；
3. **架构理念不同**：我们要"代理 + 引擎解耦"，virtual-context 是"代理调
   引擎"，重写比重构成本低。

但我们**仔细学习**它的 proxy/、formats.py、handlers.py，把"踩坑经验"
抽出来用（详见 [`research/virtual-context-comparison.md`](../research/virtual-context-comparison.md)）。

### 5.2 为什么 Phase 1 不做任何 mutation？

> 见 [`00-vision.md` 铁律 1：先观测，再优化](../00-vision.md)。

补充：让 Phase 1 完全无侵入，意味着任何用户都可以**不带风险地试用**——
最坏的情况也只是"代理多了一跳延迟"。这极大降低了试用门槛，能更快收集
真实 payload 数据。

### 5.3 SSE 解析失败怎么办？

旁路解析允许失败——失败时 `RequestEnd` 的 `usage` 字段为 `None`，TUI
显示为 `--`。**绝不**因为解析失败而修改返回给客户端的字节。

### 5.4 性能预算

| 指标 | 预算 |
|---|---|
| 单请求额外延迟 | < 50ms |
| 内存占用（空闲）| < 50MB |
| 内存占用（1000 turns）| < 200MB |
| TUI 刷新延迟 | < 200ms |
| Proxy 吞吐 | ≥ 100 req/s（同步路径不卡） |

---

## 6. 实施计划

### 里程碑分解

| Milestone | 内容 | 验收 |
|---|---|---|
| M1: Hello Proxy | 最小可用代理：catch-all 路由、httpx 转发、流式透传 | `curl` 通过 proxy 调通 Anthropic / OpenAI |
| M2: Format + Analyzer | Anthropic + OpenAI Chat 格式、PayloadAnalyzer | 单测覆盖 token 拆分准确率 ≥ 95% |
| M3: Event Bus + Store | EventBus、MemoryStore、Session 识别 | proxy 单跑能在日志里看到结构化事件流 |
| M4: TUI 主视图 | Header、SessionList、BudgetBar、Composition、TurnTable | 真实 CC 会话能在 TUI 中实时展示 |
| M5: Inspector | 单轮深度查看模态 | 选中任意轮可查看消息细分 |
| M6: 体验打磨 | 配置、日志、错误处理、README、quickstart | 一个新用户能在 60 秒内启动并看到第一个请求 |
| M7（可选）: SQLite 持久化 | 跨重启保留历史 | restart proxy 后历史仍可见 |

### 依赖关系

```
M1 ─→ M2 ─→ M3 ─→ M4 ─→ M5 ─→ M6
                              ↘ M7 (可选)
```

### 测试策略

- **单元测试**：format 检测、token 估算、payload analyzer 拆分（用真实
  CC/OC 抓包数据作 fixture）；
- **集成测试**：起一个 mock upstream（FastAPI），让 proxy 转发，断言
  字节相等 + 事件序列正确；
- **手动测试**：用真实 CC 跑一个 30 分钟的编程会话，TUI 全程不崩、
  数据合理。

---

## 7. 开放问题

1. **Anthropic vs tiktoken 的精度**：tiktoken（cl100k_base）对 Anthropic
   实际 token 的误差有多大？M2 阶段用真实 usage 数据校准。
2. **OpenCode 的 OpenAI 兼容程度**：OpenCode 默认是 Anthropic-style 还是
   OpenAI-style？Phase 1 启动前需要先验证。
3. **TUI 刷新策略**：每事件刷新 vs 节流定时刷新？倾向定时（10Hz），但
   需要实测体感。
4. **会话识别的稳定性**：CC 会修改 system prompt 吗？长会话中 system
   prompt hash 会不会漂？需要在 M3 之前实测一次。
5. **MCP 服务器场景**：CC 用了 MCP 时 system prompt 会怎样？这影响会话
   识别。

---

## 8. 后续阶段预告

| Phase | 主题 | 是否需要本 RFC 的产出 |
|---|---|---|
| Phase 2 | 轻量压缩（基于规则的工具输出 stub、消息折叠）| ✅ 必须，Phase 2 在 Mutator pipeline 里加规则 |
| Phase 3 | 可选 LLM 摘要压缩 | ✅ 必须 |
| Phase 4 | 跨会话记忆（标签 + 检索）| ✅ 必须 + Storage 升级 |
| Phase 5 | 高级 TUI（A/B 对比、压缩前后 diff） | ✅ 必须 |

Phase 1 的所有产出都是后续阶段的**地基**——格式适配器、事件总线、TUI
框架、Store 接口都会被复用，且 Phase 1 决定的"零侵入"原则将贯穿始终。
