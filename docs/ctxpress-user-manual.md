# ctxpress TUI 完整中文使用说明书

> 适用状态：`codex/tui-full` 分支。
>
> ctxpress 当前产品重心已经转向 Rich TUI：代理后端负责观察、持久化、
> 压缩、组装和 HITL 协调；TUI 是主要的人机操作界面。本文围绕 TUI
> 及其实现的功能讲解。

## 1. ctxpress 是什么

ctxpress 是一个本地 LLM 上下文管理代理。它运行在 Claude Code、OpenCode
等 Agent 客户端和上游模型 provider 之间：

```text
Claude Code / OpenCode / other agent
  -> http://127.0.0.1:5757
  -> ctxpress proxy
  -> Anthropic / OpenAI-compatible / DeepSeek / other upstream
```

TUI 是你与 ctxpress 交互的主界面。它让你在终端里完成这些事情：

- 观察请求、会话、token、cache 和上游错误；
- 查看单轮请求的 wire、blocks、rewrite、raw payload；
- 在 HITL 中暂停请求并编辑上下文组装方案；
- 按 episode 或 atom 调整 depth；
- pin/unpin、omit/restore、preview draft、release edited draft；
- 编辑 human summary；
- 确认或拒绝 semantic candidate；
- 保存 inactive recipe；
- stage/apply/discard staged plan；
- 在不改变客户端 SDK 的前提下审计上游实际收到的 payload。

默认模式是 `transparent`。也就是说，ctxpress 默认只观察和转发，不改变
request/response payload。只有你显式开启 `auto` 或 `hitl` 后，ctxpress
才会改写请求。

## 2. 推荐运行方式

最清晰的使用方式是开三个终端：

```text
Terminal A: ctxpress proxy 后端
Terminal B: ctxpress tui 终端界面
Terminal C: Claude Code / OpenCode 客户端
```

### 2.1 启动 proxy 后端

Anthropic 上游：

```bash
ctxpress proxy \
  --listen 127.0.0.1:5757 \
  --upstream https://api.anthropic.com
```

OpenAI 上游：

```bash
ctxpress proxy \
  --listen 127.0.0.1:5757 \
  --upstream https://api.openai.com
```

OpenAI-compatible 或 DeepSeek：

```bash
ctxpress proxy \
  --listen 127.0.0.1:5757 \
  --upstream https://api.deepseek.com
```

如果你使用自定义 provider，`--upstream` 必须指向该 provider 的真实 base URL。
ctxpress 不会把一个 provider 的鉴权、路径或协议自动转换成另一个 provider。

### 2.2 启动 TUI

连接本地后端：

```bash
ctxpress tui --base-url http://127.0.0.1:5757 --interval 1
```

如果使用配置文件：

```bash
ctxpress tui -c ctxpress.yaml
```

只看界面效果，不连接后端：

```bash
ctxpress tui --demo
```

渲染一帧后退出，适合 smoke test 或截图比对：

```bash
ctxpress tui --demo --once --size 120x32
```

### 2.3 让客户端经过 ctxpress

Claude Code：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude
```

OpenCode Anthropic provider：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 opencode
```

OpenCode OpenAI provider：

```bash
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

如果 OpenCode 通过配置文件设置 provider，把 provider 的 `baseURL` 指向
ctxpress：

```jsonc
{
  "provider": {
    "anthropic": {
      "options": {
        "baseURL": "http://127.0.0.1:5757"
      }
    }
  }
}
```

## 3. 最小配置

ctxpress 不需要配置文件也能运行。需要 HITL、auto rewrite 或持久审计时，
建议创建 `ctxpress.yaml`。

### 3.1 透明观察配置

```yaml
listen:
  host: 127.0.0.1
  port: 5757

upstream:
  url: https://api.anthropic.com

mode:
  default: transparent
```

适合第一次接入。上游收到的 payload 应与客户端原始 payload 保持一致。

### 3.2 HITL 配置

```yaml
observe:
  persist:
    enabled: true
    path: ~/.ctxpress/store.db
    scrub_secrets: true

hitl:
  enabled: true
  trigger:
    manual_hold_next: true
  hold_timeout_seconds: 180
  ping_interval_seconds: 30
```

HITL 必须开启持久化。原因是 TUI 需要可恢复的 Layer 0 原始 payload 才能
安全 preview、release 和 fallback。

### 3.3 Auto 配置

```yaml
observe:
  persist:
    enabled: true

auto:
  enabled: true
  threshold_soft: 0.70
  threshold_hard: 0.85
  allow_l2_summary: false
```

Auto 模式会在上下文压力达到阈值后自动应用保守 recipe。它仍然遵守 protected
atom、cache safety 和 deterministic materializer 约束。

### 3.4 Summary 配置

```yaml
blocks:
  summarizer:
    enabled: true
    provider: anthropic
    model: claude-3-5-haiku-latest
    api_key_env: ANTHROPIC_API_KEY
    eager_threshold: 0.50
    max_concurrent: 3
    daily_budget_usd: 1.0
    timeout_s: 30.0
```

L2 summary 是可选能力。未开启 summarizer 时，TUI 仍能使用 full、preview、
metadata、stub 和 omit 等 depth，只是不能把缺失摘要的 block 安全降到 summary。

### 3.5 日志配置

ctxpress 默认把控制台应用日志同时写入本地文件，方便排查 provider 响应、
HITL enrichment、JSON parse fallback 等问题：

```yaml
logging:
  file_enabled: true
  file_path: ~/.ctxpress/logs/ctxpress.log
  file_max_bytes: 5000000
  file_backup_count: 3
```

`file_max_bytes` 和 `file_backup_count` 使用 Python rotating file handler 语义。
如果只想看控制台日志，可以设置 `file_enabled: false`。

## 4. 核心概念

### 4.1 Layer 0

Layer 0 是客户端发给 ctxpress 的原始 request payload。它是审计、rewrite、
preview 和 fallback 的根数据。

启用 SQLite 持久化后，ctxpress 会保存 Layer 0。未启用持久化时，TUI 可能会显示
`raw_request_unavailable`。

### 4.2 Session、conversation、turn、request

| 名称 | 含义 |
|---|---|
| Session | ctxpress 识别到的一条客户端会话流。 |
| Conversation | 一组相关 sessions 的产品视图，例如主请求、title/meta 辅助请求、subagent 请求。 |
| Turn | 一次模型请求和响应。 |
| Request id | 单次请求 id，TUI 用它选择 Inspector 和 HITL review。 |

TUI 的左侧列表与 Web UI 一样按 conversation 展示。选中 conversation 后，
下方 turns 子列表显示该 conversation 内的单次 turn；Inspector 和 HITL screen
围绕当前选中的 turn/request id 展示状态。

### 4.3 Atom

Atom 是 recipe 真正操作的最小单元。常见类型：

| 类型 | 代表内容 |
|---|---|
| `SYSTEM_PROMPT` | system prompt。 |
| `TOOLS_DEF` | tool definitions。 |
| `USER_MSG` | 用户消息。 |
| `ASSISTANT_MSG` | assistant 回复。 |
| `TOOL_USE_CLUSTER` | tool use 相关结构。 |
| `FILE_READ_CLUSTER` | 文件读取结果。 |
| `GREP_CLUSTER` | grep/search 结果。 |
| `OTHER` | 其他内容。 |

Recipe 的 `block_levels` 始终以 `atom_id` 为 key。TUI 可以让你操作 episode，
但最终发送给后端的 draft body 仍会展开成 atom-keyed 数据。

### 4.4 Episode 和 context block

TUI 默认使用 episode/group rows 展示 HITL review。这样用户不需要直接面对
几十个 atom。

| 层级 | 用途 |
|---|---|
| Context block | 后端面向 UI 的 block DTO，包含 title、gist、token、summary、cache、source refs。 |
| Episode row | 人类可读的大块分组，通常包含多个 child atom rows。 |
| Atom row | 展开 episode 后可直接编辑的原子行。 |

Episode-level 操作会解析 `resolved_atom_ids`，并对所有 child atoms 生成确定性
draft body。如果存在 protected 或 unsafe child，TUI 会拒绝或显式降级该操作，
不会偷偷只改一部分。

### 4.5 Depth

Depth 决定一个 atom 如何进入上游 payload。

| Depth | 旧 level | 上游收到什么 |
|---|---|---|
| `full` | `L3_FULL` | 完整原文。 |
| `summary` | `L2_SUMMARY` | 缓存摘要。 |
| `preview` | `L1_PREVIEW` | 短预览。 |
| `metadata` | `L0_METADATA` | 类型、hash、source 等结构化 marker。 |
| `stub` | `L4_STUB` | 极短占位 marker。 |
| `omit` | 无旧 level | 完全省略，前提是 provider schema 安全。 |

Protected atoms 通常包括 system、tools、当前用户消息和 provider schema 敏感结构。
这些 block 不能被危险降级或 omit。

## 5. TUI 总览

TUI 使用固定 pane 布局：

```text
Header
Body: overview / inspector / hitl
Footer
```

终端宽度变化时，TUI 会隐藏低优先级列或截断文本。布局目标是稳定、密集、可扫读，
而不是装饰性页面。

### 5.1 Header

示例：

```text
ctxpress http://127.0.0.1:5757 mode=desktop screen=overview proxy=running
```

| 字段 | 含义 |
|---|---|
| `ctxpress` | 应用名。 |
| URL 或 `demo` | 当前连接的 backend，或 demo fixture。 |
| `mode` | 布局模式：`desktop`、`compact`、`narrow`。 |
| `screen` | 当前 screen：`overview`、`inspector`、`hitl`。 |
| `proxy` | 后端运行状态。 |

### 5.2 Footer

Footer 显示当前 screen 最重要的快捷键和状态。它不是完整 help，完整快捷键可按
`?` 查看。

### 5.3 全局快捷键

| 键 | 作用 |
|---|---|
| `1` 或 `o` | 进入 Overview。 |
| `2` 或 `i` | 进入 Turn Inspector。 |
| `3` | 进入 HITL Review。 |
| `h` 或 `H` | 手动 arm/disarm hold-next，用来拦截下一条可识别 LLM 请求。 |
| `j/k` | 当前列表向下/向上移动；在 Inspector blocks view 中移动 block selection。 |
| `J/K` | 从任意 screen 移动 HITL block selection。 |
| `/` | 打开 request filter。 |
| `v` | 打开 view menu。 |
| `c` | 打开 config overlay。 |
| `?` | 打开 help。 |
| `q` | 退出。 |

## 6. Overview screen

Overview 是 TUI 的操作仪表盘。它回答四个问题：

1. proxy 是否健康；
2. 当前上下文压力多大；
3. compression/assembly 是否在工作；
4. 现在选中的 request 是什么状态。

### 6.1 context/cache pane

| 字段 | 含义 |
|---|---|
| `window used/context` | 当前 payload token 与 context window。 |
| usage meter | 上下文占用比例。 |
| `growth` | 估算上下文增长速度。 |
| `cache` | cache read ratio 和风险。 |
| `P` | protected tokens。 |
| `R` | recent tokens。 |
| `A` | active-topic tokens。 |
| `M` | memory/summary tokens。 |
| `Man` | manifest/metadata tokens。 |

如果 usage ratio 持续接近 hard threshold，就适合启用 auto 或 HITL。

### 6.2 traffic pane

| 字段 | 含义 |
|---|---|
| `sessions` | 当前可见 session 数。 |
| `req/min` | 最近请求吞吐。 |
| `HITL` | pending HITL 请求数。 |
| `errors` | 最近错误数。 |

`errors` 增加时，优先看 request state 和 signals pane。

### 6.3 compression pane

| 字段 | 含义 |
|---|---|
| `workers` | summary/compression worker 是否启用。 |
| `queue` | 等待处理的 summary jobs。 |
| `run` | 正在运行的 jobs。 |
| `budget` | summary budget 状态。 |
| `summary missing/stale/error` | 当前快照中的 summary 健康状态。 |

如果你希望使用 `summary` depth，但这里长期显示 missing/error，需要检查
summarizer 配置。

### 6.4 assembly pane

| 字段 | 含义 |
|---|---|
| `req` | 当前选中 request。 |
| `plan` | assembly plan 状态。 |
| `hitl` | HITL plan id。 |
| `rw` | rewrite/materialization 状态。 |
| `prev` | action preview 状态。 |
| `saved` | 预估节省 tokens。 |

这里能快速看出一条请求是否被 rewrite、是否 fallback、是否有 staged plan。

### 6.5 health pane

| 字段 | 含义 |
|---|---|
| `status` | backend health。 |
| `version` | ctxpress version。 |
| `listen` | proxy 监听地址。 |
| `up` | upstream base URL。 |
| `store` | persistence 状态或 store path。 |

`store=memory` 表示没有 SQLite 持久化。此时 raw view、HITL rewrite、auto rewrite
会受到限制。

### 6.6 conversations / turns pane

| 列 | 含义 |
|---|---|
| `>` | 当前选中 conversation 或 turn。 |
| `conversation` | conversation 摘要或短 id。 |
| `date` | conversation 或 turn 的开始时间。 |
| `state` | conversation 状态，优先显示 `hitl_pending`、`upstream_error` 等。 |
| `turns` | conversation 内 turn 数量。 |
| `model` | conversation 主要模型。 |
| `tokens` | conversation 内 turn token 合计。 |
| `cache` | 平均 cache read ratio。 |
| `1-12/30 ^v` | 当前可见范围和滚动方向。 |

用 `j/k` 移动 conversation；用 `,` / `.` 切换当前 conversation 内的
turn。选中 turn 后可以按 `2` 看 Inspector，或按 `3` 看 HITL。

在 Inspector / HITL 的左右分屏中，左侧窄栏也会显示当前 conversation 的 turns。
如果客户端为同一次用户请求额外发起 title/meta 辅助 session，你会在 turns 子列表中
看到 `aux` turn；用 `,` / `.` 切到该 turn 后，Inspector 会展示这个 title/meta
请求自己的 wire、blocks、raw 上下文。

### 6.7 signals pane

signals 收集重要状态码和异常线索。

| 状态 | 含义 |
|---|---|
| `raw_request_unavailable` | 原始 payload 不可用。 |
| `summary_missing` | 缺少 summary。 |
| `summary_stale` | summary 可能与 source 不匹配。 |
| `rewrite_unavailable` | 无 rewritten payload。 |
| `fallback_transparent` | ctxpress 透明回退。 |
| `cache_risk_unknown` | cache 风险无法判断。 |
| `store_unavailable` | store 不可用。 |
| `upstream_error` | 上游调用失败。 |
| `omit_schema_uncertain` | omit 可能破坏 provider schema。 |
| `protected_atom` | block 受保护。 |

## 7. Turn Inspector screen

Inspector 是单轮请求的审计界面。它回答：

- 客户端原始 payload 结构是什么；
- 压缩层生成了哪些 blocks；
- 是否应用 rewrite；
- rewritten payload 与 original 有何不同；
- raw request 是否可恢复。

### 7.1 Inspector 快捷键

| 键 | 视图 |
|---|---|
| `w` | wire view。 |
| `b` | blocks view。 |
| `r` | rewrite view。 |
| `a` | raw view。 |

### 7.2 wire view

wire view 显示 provider payload 的结构。

| 列 | 含义 |
|---|---|
| `kind` | system、tool、user、assistant、tool_result 等。 |
| `id` | index、tool name 或局部 id。 |
| `tokens` | 估算 token。 |
| `preview` | 内容预览。 |

如果 provider 格式检测不对，wire view 通常最先暴露问题。

### 7.3 blocks view

blocks view 显示压缩层生成的 context blocks。

| 列 | 含义 |
|---|---|
| `block` | block id 或 title。 |
| `depth` | 当前 assembly depth。 |
| `summary` | summary 状态。 |
| `cache` | 修改该 block 的 cache 风险。 |

在 blocks view 中，`j/k` 选择 block，`e` 或 `Enter` 展开/折叠。`g` 会用小窗口打开当前 block 的完整 gist，`m` 会用小窗口打开完整
messages/source span 原始内容，`t` 会用小窗口打开完整 tree；小窗口内可用
`j/k`、上下方向键或 `PgUp/PgDn` 滚动，用 `Esc` 关闭。展开后会显示：

- `gist`：该 block 的摘要或预览；
- `atoms`：该 block 解析出的 atom id；
- `refs`：来源类型，通常是 `raw_request`；
- `tree`：当来源是结构化内容时显示树形结构，例如 `/tools` 下的每个 tool name；
  展开区只显示前几行，避免过长 tree 把 messages 顶出视野，完整 tree 用 `t` 查看；
- `messages`：具体来源位置，例如 `/system`、`/tools` 或 `/messages/12`，并附带
  token 估算和原始内容预览。

如果一个 block 覆盖多个历史消息，展开区会按 source span 列出多个
`/messages/N`。这可以帮助你判断某个压缩 block 到底包含了哪些原始消息，再决定
是否在 HITL 中降级、pin、omit 或编辑 summary。

### 7.4 rewrite view

rewrite view 显示 rewrite/materialization 结果。

| 字段 | 含义 |
|---|---|
| `state` | rewrite 状态。 |
| `plan` | applied plan id。 |
| `original` | 原始 token 估算。 |
| `rewritten` | 重写后 token 估算。 |
| `fallback` | 未应用 rewrite 的原因。 |
| `changed` | 被改动的 blocks/atoms。 |

如果 `fallback_transparent` 出现，上游收到的是原始 payload，而不是 rewritten payload。

### 7.5 raw view

raw view 显示可恢复的 Layer 0 request。TUI 会用 pretty JSON 格式化显示，
避免把完整 payload 压成难读的一行。按 `f` 或 `Enter` 可以打开完整 raw 小窗口；
小窗口内用 `j/k`、上下方向键或 `PgUp/PgDn` 滚动，用 `Home/End` 跳到开头/结尾，
用 `Esc` 关闭。

| 状态 | 含义 |
|---|---|
| JSON payload | 成功加载 raw request。 |
| `raw_request_unavailable` | raw 未保存或不可恢复。 |
| `redacted` | raw 存在但被策略隐藏。 |
| `store_unavailable` | store/API 加载失败。 |

要稳定使用 raw view，请开启 SQLite persistence。

## 8. HITL Assembly Editor screen

HITL screen 是 ctxpress 当前最重要的产品界面。它用于在请求发给上游之前，
人工编辑本轮 context assembly。

进入方式：

```text
按 3
```

如果当前没有 pending request，TUI 会显示无 pending 或相关状态。按 `h` 可以
arm 下一条请求；再次按 `h` 会 disarm。也可以继续用 API：

```bash
curl -X POST http://127.0.0.1:5757/_api/hitl/hold-next
```

然后从客户端发送下一条模型请求。

### 8.1 HITL 能做什么

当前 HITL screen 支持：

- 选择 pending HITL request；
- 默认按 episode/group rows 展示上下文；
- 展开 episode 查看 child atom rows；
- 对 episode 或 atom 改 depth；
- pin/unpin；
- omit/restore；
- reset；
- preview draft；
- release edited draft；
- use auto；
- fallback transparent；
- 编辑 human summary；
- confirm/reject semantic candidate；
- 保存 inactive recipe；
- stage plan；
- apply/discard staged plan。

### 8.2 review header

| 字段 | 含义 |
|---|---|
| `plan` | 当前 HITL plan id。 |
| `payload/context_window` | 当前 payload tokens 与窗口。 |
| `saved` | 预估节省 tokens。 |
| `cache` | plan 的 cache impact。 |
| `staged` | 当前 held request 的 staged plan 数量。 |
| `saved` | 当前 scope 的 active saved recipe 数量。 |

Saved recipe 默认是 `paused`，因此不会因为刚保存就进入 active 计数。

### 8.3 block list

| 列 | 含义 |
|---|---|
| `>` | 当前选中 block。 |
| `block` | episode 或 atom title。`+/-` 表示可展开/已展开。 |
| `flags` | dirty、pinned、omitted 等 draft 标记。 |
| `depth` | 当前 draft/effective depth。 |
| `tokens` | 当前 block token 成本估算。 |
| `status` | summary 或 action 状态。 |
| `cache` | cache risk。 |

Dirty 表示本地 draft 和后端 proposed plan 不同。Release 时会发送 dirty draft body。

### 8.4 block detail

| 字段 | 含义 |
|---|---|
| `block` | 当前 block id。 |
| `summary` | summary 状态。 |
| `cache` | cache risk。 |
| `protected` | 是否受保护。 |
| `costs` | 各 depth 的 token 成本估算。 |
| `refs` | source refs。 |
| `feedback` | summary artifacts、semantic candidates、confirmed semantic blocks 数量。 |
| rationale | 为什么可改、不可改或会降级。 |

当一个操作被拒绝时，优先看 block detail 和 status line 的 reason/code。

### 8.5 draft editing 快捷键

| 键 | 作用 |
|---|---|
| `j/k` 或方向键 | 移动 block selection。 |
| `Space` | 循环当前 block depth。 |
| `f` | 设置为 full。 |
| `s` | 设置为 summary。 |
| `v` | 设置为 preview。 |
| `m` | 设置为 metadata。 |
| `t` | 设置为 stub。 |
| `o` | omit 或 restore。 |
| `p` | pin 或 unpin。 |
| `r` | reset 当前 block。 |
| `P` | preview 整个 draft。 |
| `h` 或 `H` | arm/disarm hold-next。 |
| `Enter` | 确认后 release edited draft。 |
| `u` | 确认后 use auto。 |
| `x` | 确认后 fallback transparent。 |

Release、use auto、fallback 都会打开 confirm overlay，防止误触。

### 8.6 episode editing

| 键 | 作用 |
|---|---|
| `e` | 展开或折叠 episode。 |

对 episode 执行 depth/pin/omit/reset 时，TUI 会把操作展开到 child atoms：

```text
episode action
  -> resolved child atom ids
  -> atom-keyed draft body
  -> backend preview/release validation
```

如果 child atoms 中有 protected 或 unsafe 项，操作会被明确拒绝或降级。

### 8.7 omit 的安全边界

omit 比降级到 stub 更激进，因为它可能改变 provider message 结构。ctxpress 会用
deterministic materializer 做 safety validation。

常见拒绝原因：

| code | 含义 |
|---|---|
| `protected_atom` | 不能 omit system/tools/current user 等受保护内容。 |
| `omit_schema_uncertain` | omit 可能破坏 tool_use/tool_result 或 provider schema。 |
| `raw_request_unavailable` | 缺少可恢复原始 payload，无法安全 materialize。 |

### 8.8 preview draft

按 `P` 会调用后端 preview endpoint。TUI 会显示：

- preview status；
- token delta；
- requested depth；
- effective depth；
- warnings；
- rejected action details。

如果 preview 被拒绝，本地 draft 会保留。你可以 reset、改其他 depth，或 fallback
transparent。

### 8.9 release、use auto、fallback

| 动作 | 上游收到什么 | 何时使用 |
|---|---|---|
| Release edited draft | 当前 TUI draft materialized payload。 | 你确认编辑后的上下文合理。 |
| Use auto | 后端 proposed auto recipe。 | 你不想手调，但接受系统建议。 |
| Fallback transparent | 原始 Layer 0 payload。 | 你不想改变本轮请求，或遇到不确定风险。 |

Release 成功后，pending request 会消失，本地 draft 会清理。

## 9. M6 feedback 与 staged workflow

M6 把用户的判断持久化为 feedback artifacts，并让 draft plan 可以保存或暂存。

### 9.1 编辑 human summary

快捷键：

```text
E
```

流程：

1. 选择一个 block。
2. 按 `E` 打开 summary edit overlay。
3. 输入或修改 summary。
4. 按 Enter 保存。

写入会携带 `target_content_hash`。如果 source 内容已经变化，后端会返回
`stale_target`，防止旧 summary 污染新上下文。

Human summary 生效条件：

- content hash 匹配；
- freshness 是 fresh；
- status 是 active；
- trust level 是 human verified；
- `blocks.human_feedback.use_human_summaries=true`。

### 9.2 确认或拒绝 semantic candidate

快捷键：

| 键 | 动作 |
|---|---|
| `C` | confirm selected semantic candidate。 |
| `R` | reject selected semantic candidate。 |

Candidate 是候选语义，不等于事实。确认后才会生成 human-confirmed semantic block。

约束：

- confirm/reject 都需要 content hash freshness guard；
- `constraint` 或 `decision` 默认确认成 `guideline`；
- `requirement` 强度需要显式确认；
- rejected candidate 会被持久记录，避免反复出现同一候选。

### 9.3 保存 recipe

快捷键：

```text
W
```

保存当前 draft 为 reusable recipe。

当前默认：

- scope 是 conversation；
- status 是 `paused`；
- `auto_apply=false`；
- 不会因为保存而自动应用；
- pin-only、omit-only、level-only draft 都可以保存。

保存 recipe 更像“收藏一份人工经验”，不是“启用自动策略”。

### 9.4 Stage plan

快捷键：

```text
S
```

Stage 会保存当前 draft plan，但不会 release held request。适合先把方案存起来，
再继续比较或等待确认。

Staged plan 包含：

- staged_plan_id；
- base_request_id；
- atom-keyed recipe_compat；
- cache impact；
- created_at；
- status。

### 9.5 Apply staged plan

快捷键：

```text
A
```

Apply 会重新校验 staged plan，然后 release held request。

可能需要确认：

- cache impact requires_confirmation；
- base payload 是否仍匹配；
- protected atom 是否被危险修改；
- summary 是否 stale/missing；
- omit 是否 schema-safe；
- raw request 是否可恢复。

### 9.6 Discard staged plan

快捷键：

```text
D
```

Discard 会把 staged plan 标记为 discarded，不改变 held request，也不删除 audit
events。

## 10. Cache warning

很多 provider 会缓存 prompt 前缀。如果 rewrite 改变了稳定前缀，下一次请求可能
失去 cache，导致额外成本或延迟。ctxpress 的 cache warning 用来让你在 release
前看见这个风险。

| 字段 | 含义 |
|---|---|
| `risk=safe` | 预计不会破坏 cache。 |
| `risk=breaking` | 可能破坏已缓存前缀。 |
| `risk=unknown` | 无法可靠判断。 |
| `invalidated_cached_tokens` | 预计失效 cached tokens。 |
| `estimated_extra_cost_usd` | 预计额外成本。 |
| `confidence` | 判断可信度。 |

Cache warning 是决策信号，不是隐藏 blocker。最终是否 release 仍由后端 validation
和用户确认共同决定。

## 11. 持久化和隐私

开启 SQLite persistence 后，ctxpress 会保存：

- events；
- sessions 和 turns；
- Layer 0 raw request；
- recipes；
- source refs/source spans；
- summary cache；
- semantic segments；
- materialized payload metadata；
- feedback events；
- summary artifacts；
- semantic candidates；
- confirmed semantic blocks；
- saved recipes；
- staged plans。

`scrub_secrets=true` 会尽量移除常见 API key/header secret，但它不是完整脱敏系统。
共享机器上不要随意长期保存真实对话数据库。

删除本地观测数据时，应确保对应 session/conversation 的 derived artifacts 也被清理。
当前 store deletion 会覆盖 M6 feedback artifacts。

## 12. 常见工作流

### 12.1 透明观察一条请求

1. 启动 proxy。
2. 启动 TUI。
3. 让客户端 base URL 指向 ctxpress。
4. 发送一条模型请求。
5. 在 Overview 的 requests pane 中看到新行。
6. 按 `2` 进入 Inspector。
7. 用 `w/b/a` 查看 wire、blocks、raw。

### 12.2 HITL 编辑并 release

1. 开启 persistence 和 HITL。
2. 启动 proxy 和 TUI。
3. Arm 下一条请求：

```bash
curl -X POST http://127.0.0.1:5757/_api/hitl/hold-next
```

4. 客户端发送请求。
5. TUI 按 `3` 进入 HITL screen。
6. 用 `j/k` 选择 block。
7. 用 `e` 展开 episode。
8. 用 `f/s/v/m/t/o/p/r` 编辑 draft。
9. 按 `P` preview。
10. 按 `Enter`，再按 `y` release。
11. 按 `2` 查看 rewrite view。

### 12.3 编辑 human summary

1. 在 HITL screen 选择 block。
2. 按 `E`。
3. 输入 summary。
4. 按 Enter 保存。
5. 若返回 `stale_target`，刷新 pending review 后重试。

### 12.4 确认 semantic candidate

1. 在 block detail 中确认存在 candidate。
2. 按 `C`。
3. 确认写入。
4. 后端创建 confirmed semantic block。

如果你不认可候选语义，按 `R` reject。

### 12.5 保存并 stage draft

1. 编辑一个 draft。
2. 按 `W` 保存 inactive recipe。
3. 按 `S` stage plan。
4. 继续检查或修改。
5. 按 `A` apply staged plan，或按 `D` discard。

## 13. 常见问题排查

### 13.1 TUI 没有任何请求

检查：

- proxy 是否运行；
- TUI `--base-url` 是否指向 proxy；
- 客户端 base URL 是否指向 ctxpress；
- 客户端是否真的发出了模型请求；
- 上游 provider 是否和 API key 对齐；
- 端口是否被另一个进程占用。

### 13.2 HITL 没有 pending

检查：

- `hitl.enabled=true`；
- `observe.persist.enabled=true`；
- 是否已经 arm hold-next；
- 请求是否是支持的 JSON provider format；
- 后端日志是否显示 persistence gate error；
- 请求是否已经被 transparent 处理完。

### 13.3 raw view 不可用

可能原因：

- 没有开启 persistence；
- 请求发生在开启 persistence 之前；
- raw body 未被 store 捕获；
- store 读取失败；
- raw 被策略 redacted。

### 13.4 summary 一直 missing

检查：

- `blocks.summarizer.enabled=true`；
- provider/model/api_key_env/base_url 是否正确；
- daily budget 是否耗尽；
- summary worker 是否 queued/running/error；
- block 是否是 protected recent atom；
- provider 鉴权或网络是否失败。

### 13.5 omit 被拒绝

常见原因：

- block 是 protected；
- omit 会破坏 tool_use/tool_result 配对；
- omit 会让 provider payload schema 无效；
- raw request 不可恢复；
- episode 中某个 child atom 不安全。

### 13.6 apply staged plan 失败

| code | 含义 |
|---|---|
| `not_pending` | held request 已不存在。 |
| `stale_target` | staged plan 对应的 base request 已变。 |
| `cache_impact_confirmation_required` | 需要确认 cache breaking。 |
| `protected_atom` | 尝试危险修改 protected atom。 |
| `missing_summary` | 需要 summary，但 summary 缺失。 |
| `stale_summary` | summary 与当前 source 不匹配。 |
| `omit_schema_uncertain` | omit 可能破坏 provider schema。 |

### 13.7 上游鉴权失败

检查：

- 客户端 provider 和 ctxpress `upstream.url` 是否属于同一 provider；
- API key 是否属于真实上游；
- Anthropic 和 OpenAI-compatible 环境变量是否混用；
- upstream 是否需要 path prefix；
- provider 是否支持客户端发送的 API shape。

## 14. 使用建议

建议按这个顺序逐步启用能力：

1. 先用 transparent 模式观察请求，确认 provider 接入正确。
2. 开启 persistence，确认 raw view 可用。
3. 开启 HITL，用 TUI release 一条小请求。
4. 在 HITL 中试 depth 调整和 preview。
5. 再启用 summarizer，试 summary depth。
6. 最后开启 auto 或 staged workflow。

不要一开始就同时打开 auto、HITL、summarizer 和复杂 provider。先让链路变得可见，
再逐层开启更主动的上下文管理。

## 15. 反馈问题时应提供什么

请尽量提供：

- ctxpress commit 或 version；
- proxy 启动命令；
- TUI 启动命令；
- `ctxpress.yaml` 相关配置，隐藏 API key；
- 客户端类型：Claude Code、OpenCode 或其他；
- provider 和 model；
- request id；
- session id；
- 当前 screen 和状态码；
- Inspector 的 wire/rewrite/raw 状态；
- HITL action 和返回 code；
- 是否开启 persistence、summarizer、auto、hitl；
- 最小复现步骤。

## 16. 当前边界

当前 TUI 已经覆盖：

- overview 监控；
- request list；
- Turn Inspector；
- raw/rewrite 审计；
- HITL Assembly Editor；
- episode-level editing；
- atom-level editing；
- depth/pin/omit/reset；
- draft preview；
- edited release/use-auto/fallback；
- human summary edit；
- semantic candidate confirm/reject；
- inactive saved recipes；
- staged plan apply/discard；
- cache impact display；
- render-time no-I/O 边界。

仍属于后续路线图的能力：

- 更完整的跨会话记忆和检索；
- 手动 segment 合并、拆分、重命名的完整产品化 workflow；
- 从历史会话 attach/pin 关键 atoms；
- 更丰富的 auto 策略库；
- 稳定 plugin API；
- 完整文档站点和更多第三方集成示例。

这些后续能力不是当前使用 TUI 的前置条件。当前最推荐的入口是：

```text
transparent observe
  -> persistence
  -> HITL in TUI
  -> summary / feedback
  -> staged plan / auto
```
