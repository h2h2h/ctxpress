# ctxpress 架构总览

> 本文描述 ctxpress 端到端的高层架构。具体子系统的详细设计见各 RFC 文档。

---

## 一、系统形态

ctxpress 是一个**单进程、双角色**的轻量服务：

```
┌─────────────────────────────────────────────────────────────────┐
│                         ctxpress process                         │
│                                                                  │
│   ┌─────────────────┐         ┌──────────────────────────┐      │
│   │  Proxy Server   │ ───────▶│      Event Bus           │      │
│   │  (FastAPI)      │  events │  (in-process asyncio)    │      │
│   └─────────────────┘         └──────────────────────────┘      │
│           ▲                              │                       │
│           │                              ▼                       │
│           │                   ┌──────────────────────┐          │
│           │                   │  Session State Store  │          │
│           │                   │  (in-memory + SQLite) │          │
│           │                   └──────────────────────┘          │
│           │                              │                       │
│           │                              ▼                       │
│           │                   ┌──────────────────────┐          │
│           │                   │       TUI App         │          │
│           │                   │   (Textual, opt-in)   │          │
│           │                   └──────────────────────┘          │
└───────────┼─────────────────────────────────────────────────────┘
            │
            ▼
   ┌────────────────────────┐
   │ Upstream LLM Provider  │
   │ Anthropic / OpenAI     │
   └────────────────────────┘
```

**两种部署模式**：

| 模式 | 命令 | 说明 |
|---|---|---|
| `proxy` only | `ctxpress proxy` | 仅启动代理，无 UI（适合后台守护） |
| `proxy + tui` | `ctxpress` (默认) | 同进程内启动代理 + TUI |
| `tui` attach | `ctxpress monitor` | 仅启动 TUI，连接到一个已运行的 proxy |

> Phase 1 重点交付 `proxy + tui` 一体化模式。`monitor` 远程模式留 Phase 2。

---

## 二、模块划分

```
ctxpress/
├── __init__.py
├── cli.py                  # argparse 入口（proxy / monitor / version）
├── config.py               # YAML + env 配置加载与校验
├── version.py
│
├── proxy/                  # 透明 HTTP 代理
│   ├── server.py           # FastAPI 应用工厂、catch-all 路由
│   ├── upstream.py         # httpx 客户端、SSE 转发
│   ├── formats/            # 多格式 wire-level 适配
│   │   ├── base.py         # PayloadFormat ABC
│   │   ├── anthropic.py    # Anthropic Messages API（CC）
│   │   ├── openai_chat.py  # OpenAI Chat Completions（OC + 多数 OpenAI 兼容客户端）
│   │   └── detector.py     # 格式自动检测
│   └── session.py          # 会话识别（system prompt hash、turn marker）
│
├── observe/                # 观测核心
│   ├── events.py           # 事件类型定义（RequestStart, RequestEnd, …）
│   ├── bus.py              # in-process pub/sub（asyncio.Queue 多订阅者）
│   ├── analyzer.py         # 从原始 payload 计算上下文构成
│   └── tokens.py           # tiktoken / 启发式 token 估算
│
├── store/                  # 会话与历史持久化
│   ├── memory.py           # in-memory store
│   └── sqlite.py           # SQLite 持久化（可选，Phase 1 末期接入）
│
├── tui/                    # Textual 监控界面
│   ├── app.py              # MonitorApp 主类
│   ├── widgets/
│   │   ├── header.py       # 顶部状态条
│   │   ├── session_list.py # 左侧会话列表
│   │   ├── budget_bar.py   # 当前轮上下文构成可视化
│   │   ├── turn_table.py   # 历史轮次表格
│   │   └── cache_panel.py  # cache 命中统计
│   └── modals/
│       └── inspector.py    # 单轮深度检视（消息逐条展开）
│
└── _logging.py             # 结构化日志（rich-handler）
```

每个子目录都对应一个清晰的边界——`proxy` 不知道 `tui` 的存在，`tui` 也不
直接调用 `proxy`，它们只通过 `observe.bus` 通信。

---

## 三、核心数据流

### 3.1 一次请求的生命周期（Phase 1）

```mermaid
sequenceDiagram
    participant CC as Claude Code
    participant Px as Proxy
    participant Ev as Event Bus
    participant Up as Upstream
    participant TUI

    CC->>Px: POST /v1/messages (stream=true)
    Px->>Px: detect_format → AnthropicFormat
    Px->>Px: identify_session(payload)
    Px->>Ev: emit RequestStart(payload, analysis)
    Ev->>TUI: notify (异步)
    Px->>Up: 转发请求（不修改！）
    Up-->>Px: SSE chunks (raw bytes)
    Px-->>CC: 透传 SSE chunks
    Px->>Px: 旁路解析 usage / response text
    Up-->>Px: stream end
    Px->>Ev: emit RequestEnd(usage, response_text, latency)
    Ev->>TUI: notify (异步)
```

**关键不变量**：
- 转发到上游的字节流和接收的字节流是**完全未修改的副本**——任何分析都走旁路。
- TUI 永远是被动的——它只订阅事件，从不影响请求路径。

### 3.2 Event 类型（Phase 1）

```python
@dataclass(frozen=True)
class RequestStart:
    request_id: str          # 唯一 ID
    timestamp: float         # epoch seconds
    session_id: str          # 会话指纹
    upstream_url: str        # 转发到哪
    format: str              # "anthropic" | "openai-chat"
    model: str
    payload_analysis: PayloadAnalysis  # 见下

@dataclass(frozen=True)
class RequestEnd:
    request_id: str
    timestamp: float
    duration_ms: float
    status_code: int
    usage: TokenUsage | None  # 上游返回的 usage
    response_text_chars: int  # 仅长度，不存全文（隐私 + 内存）

@dataclass(frozen=True)
class PayloadAnalysis:
    """对入站 payload 的 token 构成分析。"""
    total_tokens: int
    system_tokens: int
    tool_definitions_tokens: int
    history_messages_tokens: int
    current_message_tokens: int
    per_message: list[MessageBreakdown]  # 每条消息的细分
    cache_hint: CacheHint                # 哪些 block 有 cache_control

@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int
    cache_read_input_tokens: int
```

### 3.3 会话识别策略

参考 virtual-context 的三层 fallback，但简化为两层（Phase 1 不需要 alias）：

1. **System prompt 哈希**——稳定，几乎所有客户端都不会动。
2. **首条 user message 哈希**——前一层失效时的兜底（罕见）。

不识别 = 创建新会话。

---

## 四、配置模型

```yaml
# ctxpress.yaml
listen:
  host: 127.0.0.1
  port: 5757

upstream:
  # 默认上游；客户端可通过 X-Ctxpress-Upstream header 覆盖
  url: https://api.anthropic.com
  timeout_s: 600

token_counter:
  type: tiktoken              # tiktoken | estimate
  fallback: estimate          # tiktoken 不可用时的兜底

observe:
  # 事件保留策略（内存中）
  max_requests_in_memory: 1000
  # SQLite 持久化（Phase 1 可关）
  persist:
    enabled: false
    path: .ctxpress/events.db

tui:
  # 自动启动 TUI（默认 true，proxy 子命令则为 false）
  enabled: true
  refresh_hz: 10              # UI 刷新频率
```

零配置默认可用——不传 `-c` 时使用全部默认值。

---

## 五、关键技术决策

| 决策 | 选择 | 备选 | 理由 |
|---|---|---|---|
| Proxy 框架 | FastAPI + uvicorn | aiohttp / starlette 裸 | 与 virtual-context 一致；流式生态成熟 |
| HTTP 客户端 | httpx[http2] | aiohttp | virtual-context 实测 HTTP/2 解决了 OpenRouter/Cloudflare 的 chunked hang |
| TUI 框架 | textual | rich-only / urwid | 现代化、CSS 样式、widget 化、活跃维护 |
| 配置 | pyyaml + pydantic | toml / dataclass | 用户更熟悉 YAML；pydantic 校验 |
| Token 估算 | tiktoken（默认）| anthropic-tokenizer / 启发式 | tiktoken 速度快、覆盖 OpenAI；Anthropic 用启发式即可 |
| Event 总线 | asyncio.Queue（in-process） | Redis / NATS | Phase 1 单进程，零外部依赖 |
| 持久化 | SQLite（可选） | PG / 文件 | Python 内置、零依赖 |

---

## 六、与 virtual-context 的架构差异

| 维度 | virtual-context | ctxpress |
|---|---|---|
| Proxy 是否修改请求 | **修改**（上下文注入、消息过滤、工具注入） | **不修改**（Phase 1） |
| Proxy + Engine 关系 | 紧耦合（同一进程互相调用） | 解耦（事件总线） |
| TUI 角色 | 独立 chat client（自己起对话） | 监控 dashboard |
| 多格式适配 | 4 种（Anthropic / OAI Chat / OAI Responses / Gemini） | 2 种（Anthropic / OAI Chat），按需扩展 |
| 存储 | 5 协议 + 4 后端 | 1 后端（SQLite，可选） |
| 工具拦截（vc_*）| 有 | **无**（Phase 1，可能永远不做） |
| 跨重启恢复 | 复杂（Redis + lifecycle epoch） | 简单（SQLite 重读） |

差异的核心：ctxpress 把"代理 + 引擎 + UI"三件事**解耦成三个独立模块**，
通过事件总线协作。这让我们可以单独开发、测试和演化每一块——而不是像
virtual-context 那样所有东西都在 engine.py 的 2287 行里互相调用。

---

## 七、扩展性预留

虽然 Phase 1 只做监控，但架构必须为后续阶段留口子：

1. **Mutation Pipeline**（Phase 2）：`Proxy` → `Mutator[]` → `Upstream`。
   `Mutator` 是一个可插拔接口，签名是 `(payload) -> payload`。Phase 1 没有
   任何 Mutator，Phase 2 加 `LightCompressor`、`StubInjector` 等。
2. **Storage Layer**：`Store` 协议先在 `store/memory.py` 实现，Phase 2 加
   `store/sqlite.py` 时不破坏现有接口。
3. **Format 扩展**：通过 `formats/` 目录的 ABC 模式，加新格式（Gemini、
   Bedrock）不动核心代码。
4. **TUI Tab 扩展**：Phase 1 是单一监控视图，Phase 2 可以加"压缩配置"
   "历史回放"等 tab，主 App 用 `TabbedContent` 容纳。
