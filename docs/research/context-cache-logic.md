# CtxPress UI: Context Window, Composition & Cache Token 逻辑调研

## 项目概览

**ctxpress** 是一个轻量级、透明的 HTTP 代理，用于 LLM 代理（Claude Code、OpenCode 等），拦截请求并分析上下文窗口组成，通过 Web UI 实时展示。

- **版本**: 0.1.5 (pre-alpha, Phase 1.5)
- **后端**: Python 3.11+, FastAPI, uvicorn, httpx (HTTP/2), Pydantic, tiktoken
- **前端**: React 19, Zustand (状态管理), Tailwind CSS 4, TypeScript, Vite
- **通信**: REST API + WebSocket 实时更新

---

## 1. Context Window（上下文窗口）

### 1.1 前端展示

**组件**: `frontend/src/components/BudgetBar.tsx`

- 渲染一个进度条，显示 `used / total` 的百分比
- 当前**硬编码 200,000** token 预算（line 7: `const total = 200_000`）
- 数据来源: `turnDetail.analysis.total_tokens`

### 1.2 后端预算解析

**文件**: `ctxpress/budget.py`

`used_tokens()` 函数（line 51）优先使用上游 provider 报告的实际 usage：

```python
def used_tokens(turn, analysis):
    usage = turn.usage
    if usage and (usage.input_tokens or usage.cache_creation_input_tokens or usage.cache_read_input_tokens):
        return usage.input_tokens + usage.cache_creation_input_tokens + usage.cache_read_input_tokens
    if analysis:
        return analysis.total_tokens
    return 0
```

**关键点**: 优先使用上游真实数据（input + cache_creation + cache_read），而非 tiktoken 估算值（可能有 5-15% 偏差）。

### 1.3 窗口大小解析

**文件**: `ctxpress/budget.py`, `context_window()` 函数（line 68）

优先级：
1. 用户配置的 per-model prefix（`ctxpress.yaml` 的 `context_window.per_model_prefix`）
2. 内置启发式表（`_BUILTIN_DEFAULTS`，lines 17-48）：
   - Claude: 200,000
   - GPT-5: 400,000; GPT-4.1: 1,000,000; GPT-4o: 128,000
   - Gemini 2.5: 2,000,000; Gemini 2.0/1.5: 1,000,000
3. 配置默认值（`context_window.default`，默认 200,000）
4. 硬兜底: 200,000

**注意**: 前端目前硬编码 200,000，尚未接入后端的模型感知预算解析。

---

## 2. Composition（上下文组成，四部分）

### 2.1 前端展示

**组件**: `frontend/src/components/CompositionPanel.tsx`

渲染四行水平条形图，每行显示标签、比例条和 token 数。

### 2.2 四部分定义

| # | 标签 | 数据字段 | 说明 |
|---|------|---------|------|
| 1 | **System prompt** | `system_tokens` | 所有系统级指令。Anthropic: 顶层 `system` 数组；OpenAI: 所有 `role: "system"` 消息合并 |
| 2 | **Tool definitions** | `tool_definitions_tokens` | 所有工具/函数定义的 token 数。每个工具的 JSON payload（name + description + schema）序列化后计数 |
| 3 | **History** | `history_messages_tokens` + `history_message_count` | 除最后一条用户消息外的所有消息。包括 assistant 响应、tool_use/tool_result 块、system-reminder 注入 |
| 4 | **Current message** | `current_message_tokens` | 对话中最后一条用户消息（从后向前扫描 `role == "user"`） |

### 2.3 后端分析流水线

**Step 1: 格式检测** — `ctxpress/proxy/formats/detector.py`
- `AnthropicFormat`: 检测顶层 `system` + `messages`，或 `claude` 前缀模型
- `OpenAIChatFormat`: 检测 `messages` 列表（无顶层 `system`）

**Step 2: Token 计数** — `ctxpress/observe/tokens.py`
- `TiktokenCounter`: 使用 `cl100k_base` 编码（懒加载 tiktoken）
- `EstimateCounter`: `len(text) // 4` 粗略估算（tiktoken 出错时回退）

**Step 3: Payload 分析** — `ctxpress/observe/analyzer.py`, `PayloadAnalyzer.analyze()`
1. 提取 system blocks，逐块计数 token
2. 遍历所有 tool definitions，序列化为 JSON 后计数
3. 遍历所有消息，`message_to_text()` 展平后计数，检测 `<system-reminder>` 注入
4. 找到最后一条用户消息索引（`_last_user_index`），拆分 current vs history
5. 统计 `cache_control` 断点数量
6. 返回 `PayloadAnalysis` 对象

**Step 4: 数据流到前端**
```
analyzer.analyze() → PayloadAnalysis
    → EventBus.emit(RequestStart)
    → MemoryStore → TurnRecord
    → REST API /_api/turns/{turn_id}
    → Frontend CompositionPanel 渲染
```

---

## 3. Cache Token 计算逻辑

### 3.1 上游 Usage（真实数据）

**文件**: `ctxpress/proxy/sse.py`, `UsageAccumulator` 类

**Anthropic 流式**:
- `message_start` 事件: 提取 `usage.input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`
- `message_delta` 事件: 更新 `output_tokens`

**OpenAI 流式**:
- `prompt_tokens` → `input_tokens`
- `prompt_tokens_details.cached_tokens` → `cache_read_input_tokens`
- OpenAI 无 `cache_creation_input_tokens`（保持为 0）

返回 `TokenUsage` 数据类：
```python
TokenUsage(
    input_tokens=...,
    output_tokens=...,
    cache_creation_input_tokens=...,
    cache_read_input_tokens=...,
)
```

### 3.2 Cache Hit Ratio 计算

**文件**: `ctxpress/observe/events.py`, lines 19-24

```python
@property
def cache_hit_ratio(self) -> float:
    total = self.cache_creation_input_tokens + self.cache_read_input_tokens
    if total <= 0:
        return 0.0
    return self.cache_read_input_tokens / total
```

**含义**: 在所有可缓存 token 中（刚创建缓存 + 从缓存读取），cache hit 的比例。分母**不包含** fresh `input_tokens`。

### 3.3 前端 Cache 展示

**组件**: `frontend/src/components/CachePanel.tsx`

从 `turnDetail.usage` 计算三个值：
- **Hit**（绿色）: `cache_read_input_tokens` — 从 provider prompt cache 命中的 token
- **Create**（黄色）: `cache_creation_input_tokens` — 首次写入缓存的 token
- **Fresh**（红色）: `input_tokens` — 未缓存的 input token（全价计费）
- **命中率**: `hit / (hit + create + fresh) * 100` — 注意分母包含 fresh tokens，与后端 `cache_hit_ratio` 不同

### 3.4 Cache Hint（请求分析）

**文件**: `ctxpress/observe/analyzer.py`, `_scan_cache_hint()` (line 264)

统计请求体中 `cache_control` 断点数量（跨 system blocks、tool definitions、messages），生成 `CacheHint`：
- `breakpoints`: 整数计数
- `expects_cache`: `True` 如果存在任何断点

这是**客户端提示** — 告诉 UI 客户端（如 Claude Code）是否请求了缓存行为，与上游实际 cache usage 是独立的。

---

## 4. 完整数据流

```
Agent (Claude Code)
    │
    ▼ POST /v1/messages
┌─────────────────────────────────────────────────────┐
│  ctxpress proxy (server.py _dispatch)               │
│                                                     │
│  1. Parse body → detect_format → PayloadFormat      │
│  2. analyzer.analyze() → PayloadAnalysis            │
│     (system_tokens, tool_definitions_tokens,         │
│      history_messages_tokens, current_message_tokens)│
│  3. identify_session() → session_id                 │
│  4. bus.emit(RequestStart(analysis=...))            │
│  5. Forward to upstream (streaming or buffered)      │
│  6. UsageAccumulator 解析响应 SSE                    │
│     → TokenUsage (input, output, cache_create,       │
│        cache_read)                                   │
│  7. bus.emit(RequestEnd(usage=...))                 │
└─────────────────┬───────────────────────────────────┘
                  │
     EventBus.emit()
     ├── MemoryStore.handle() → TurnRecord (analysis + usage)
     ├── WebSocketBroadcaster.broadcast() → WS clients
     │
     ▼  REST API /_api/turns/{id}
  Frontend (Zustand store)
     ├── BudgetBar ← used_tokens() 优先使用上游 usage
     ├── CompositionPanel ← analysis 的四部分
     ├── CachePanel ← usage 的 cache_read/cache_create/input
     └── Inspector ← /_api/turns/{id}/messages（原始消息分解）
```

---

## 5. 关键文件索引

| 组件 | 文件路径 |
|------|---------|
| 前端入口 | `frontend/src/App.tsx` |
| BudgetBar | `frontend/src/components/BudgetBar.tsx` |
| CompositionPanel | `frontend/src/components/CompositionPanel.tsx` |
| CachePanel | `frontend/src/components/CachePanel.tsx` |
| Inspector | `frontend/src/components/Inspector.tsx` |
| Zustand store | `frontend/src/store/sessions.ts` |
| TypeScript 类型 | `frontend/src/api/types.ts` |
| WebSocket 客户端 | `frontend/src/api/ws.ts` |
| 预算计算 | `ctxpress/budget.py` |
| Payload 分析器 | `ctxpress/observe/analyzer.py` |
| Token 计数 | `ctxpress/observe/tokens.py` |
| 事件类型 | `ctxpress/observe/events.py` |
| 事件总线 | `ctxpress/observe/bus.py` |
| 内存存储 | `ctxpress/store/memory.py` |
| 代理服务器 | `ctxpress/proxy/server.py` |
| SSE 解析 + usage 累积 | `ctxpress/proxy/sse.py` |
| Anthropic 格式适配 | `ctxpress/proxy/formats/anthropic.py` |
| OpenAI 格式适配 | `ctxpress/proxy/formats/openai_chat.py` |
| REST API 路由 | `ctxpress/web/routes.py` |
| WebSocket 广播 | `ctxpress/web/notify.py` |
| 配置模型 | `ctxpress/config.py` |
