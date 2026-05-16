# ctxpress 产品功能详解

> 状态：Phase 3 v0.3.0 release-ready 使用手册
> 读者：实际手测用户、产品 reviewer、后续实施 agent
> 目标：解释当前产品能做什么、每个 UI 区域是什么意思、如何验证功能是否符合预期，以及反馈时应该带哪些信息。
>
> **Architecture/TUI baseline note, 2026-05-16**：本文描述的是当前已交付的
> Web UI 行为和 legacy `L0`-`L4` level 语义。新的实现契约以
> [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md)
> 和 [`01-architecture.md`](01-architecture.md) 为准；新架构优先使用
> `metadata` / `preview` / `summary` / `full` / `stub` / `omit` depth。
> 后续 agent 可以用本文理解兼容行为，但不要把它当成新的 contract source。
> 当前 Rich TUI 已实现 core block-by-block “搭积木”编辑器；episode-level、
> semantic feedback 与 staged/cache planner 增强见
> [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md)。

ctxpress 是一个本地 LLM 上下文管理代理。它运行在 Claude Code、OpenCode
等客户端和上游模型 provider 之间。默认情况下，它只观察和可视化请求，不改
payload；当你显式开启 `auto` 或 `hitl` 后，它才会基于 context recipe
重组请求上下文。

当前阶段可以把 ctxpress 理解成一个“上下文 IDE”：

- 看清真实客户端每次发给模型的上下文；
- 把上下文拆成可审阅、可压缩的 atoms；
- 用五档 level 描述每个 atom 该如何进入上游请求；
- 在 HITL 中暂停下一条请求，让人手动改 recipe 后再放行；
- 在 release 前后都能看到 Original / Rewritten 差异；
- 用 L2 summary cache 和 semantic segments 支撑 100K+ 大上下文使用。

## 1. 核心概念

### 1.1 Proxy

客户端不再直接请求上游 provider，而是请求 ctxpress：

```text
OpenCode / Claude Code
  -> http://127.0.0.1:5757
  -> ctxpress proxy
  -> Anthropic / OpenAI-compatible / DeepSeek / 其他上游
```

这一层 proxy 是 ctxpress 的核心接入方式。你通常只需要修改客户端的
`base_url` / `BASE_URL`，不用改 agent 代码。

注意：客户端当前选择的 provider 必须和 `ctxpress.yaml` 里的
`upstream.url` 对齐。比如 OpenCode 用的是 MiMo/Xiaomi provider，但
ctxpress 转发到 DeepSeek，就会出现“UI 能看到消息，但上游鉴权失败”的情况。

### 1.2 Layer 0 原始请求

Layer 0 是客户端发给 ctxpress 的原始 request payload。它是所有 Inspector
审计、rewrite 可视化、recipe replay 的基础。

只有启用 SQLite persistence 后，Layer 0 才会持久保存：

```yaml
observe:
  persist:
    enabled: true
    path: ~/.ctxpress/store.db
    scrub_secrets: true
```

`auto` 和 `hitl` rewrite 都要求 persistence。如果没开，ctxpress 会启动报错，
不会悄悄降级。

### 1.3 Atom

Atom 是 recipe 能操作的最小稳定单元。常见 atom 包括：

- `SYSTEM_PROMPT`
- `TOOLS_DEF`
- `USER_MSG`
- `ASSISTANT_MSG`
- `TOOL_USE_CLUSTER`
- `FILE_READ_CLUSTER`
- `GREP_CLUSTER`
- `OTHER`

重要不变量：recipe 的 `block_levels` 永远以 `atom_id` 为 key，不以 segment
为 key。

### 1.4 Segment

Segment 是 UI 展示层的语义分组。它用于让长上下文更容易浏览，比如把一批
用户消息、文件读取、工具调用和 assistant 回复归成“auth bug investigation”。

Segment 失败不影响 rewrite，因为 rewrite 只依赖 atom。

当前 UI 有两类 segment view：

- semantic segment：由 LLM 生成的主题分段；
- compact fallback：规则生成的保底分组。

### 1.5 Context Recipe

Context recipe 描述“每个 atom 在上游请求里应该以什么形式出现”。

当前有五档 level：

| Level | 名称 | 上游收到什么 | 典型用途 |
|---|---|---|---|
| L0 | `L0_METADATA` | 只保留 metadata marker | 保留来源和 hash，移除内容 |
| L1 | `L1_PREVIEW` | 短预览文本 | 保留可读线索 |
| L2 | `L2_SUMMARY` | LLM 生成并缓存的摘要 | 保留语义，减少 token |
| L3 | `L3_FULL` | 完整原文 | 当前任务、近期上下文、重要内容 |
| L4 | `L4_STUB` | 极短 stub marker | 最大压缩，只保留“此处有 atom” |

L0 和 L4 的区别：

- L0 更像“结构化元信息”，强调 atom 类型、token、hash；
- L4 更像“删除占位符”，强调原内容已被 stub 掉但可通过 atom/hash 审计；
- 两者都比 L1/L2 更激进，但语义表达不同；
- Compare 视图里应能直接看到两者 rewritten text 不同。

## 2. 产品模式

### 2.1 Transparent 模式

默认模式。ctxpress 只观察、记录、展示，不修改任何 request / response。

适合：

- 第一次接入 OpenCode / Claude Code；
- 排查 provider 鉴权；
- 只想看上下文构成；
- 不想把原始请求写入 SQLite。

预期：

- 客户端表现和直连 provider 一致；
- UI 能看到 session、turn、token、Inspector；
- 上游收到 byte-identical payload；
- 不会出现 applied recipe。

### 2.2 HITL 模式

HITL 是 human-in-the-loop。ctxpress 暂停下一条请求，等待你在 Web UI 中
检查 atoms、调整 level、查看 Compare，然后 release。

最低配置：

```yaml
observe:
  persist:
    enabled: true

hitl:
  enabled: true
  trigger:
    manual_hold_next: true
  hold_timeout_seconds: 180
  ping_interval_seconds: 30
```

手测路径：

1. 启动 ctxpress。
2. 打开 Web UI。
3. 点击 `HOLD NEXT`。
4. 在 OpenCode / Claude Code 里发送一条消息。
5. UI 进入 Pending Review。
6. 修改一个或多个 atom level。
7. 打开 Compare，确认前后内容差异。
8. 点击 `RELEASE WITH THIS RECIPE`。
9. 客户端继续收到上游响应。
10. 打开该 turn 的 Inspector，确认 Rewritten view。

Streaming 请求也支持 HITL。hold 期间 ctxpress 会发送 provider format-aware
keepalive，避免客户端连接看起来像断开。

### 2.3 Auto 模式

Auto 模式会在上下文超过阈值时自动应用 recipe。

最低配置：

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

行为：

- 低于 soft threshold：只观察；
- 高于 soft threshold：可后台准备 L2 summary；
- 高于 hard threshold：应用 cache-safe auto recipe；
- apply 失败：透明转发原始 body，并记录 fallback 状态。

Auto 是保守能力，不应该改 protected atoms，也不应该 silent downgrade。

## 3. 启动与接入

### 3.1 启动后端

```bash
ctxpress -c ctxpress.yaml --no-open
```

默认监听：

```text
http://127.0.0.1:5757
```

Web UI：

```text
http://127.0.0.1:5757/_ui/
```

### 3.2 启动前端开发服务器

源码开发时：

```bash
cd frontend
npm run dev
```

### 3.3 OpenCode 接入

OpenCode provider 的 `baseURL` 应该指向 ctxpress：

```text
http://127.0.0.1:5757
```

ctxpress 再通过 `upstream.url` 指向真实 provider：

```yaml
upstream:
  url: https://api.deepseek.com
```

如果你使用 MiMo/Xiaomi、OpenAI-compatible 或其他 provider，`upstream.url`
必须换成对应 provider 的真实 endpoint。不要把一个 provider 的 API key 发给
另一个 provider。

### 3.4 Claude Code 接入

Anthropic 路径：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude
```

对应 ctxpress：

```yaml
upstream:
  url: https://api.anthropic.com
```

## 4. Web UI 区域说明

### 4.1 Header

Header 用于显示整体状态和 HITL 入口。

你会看到：

- 当前页面；
- pending request 提示；
- `HOLD NEXT` 按钮。

`HOLD NEXT` 是一次性的 global latch。点击后，下一条 eligible 请求会被 hold；
命中后 latch 被消耗。

如果点击后没有 pending：

- 检查客户端 base URL 是否真的是 ctxpress；
- 检查 `hitl.enabled=true`；
- 检查 `manual_hold_next=true`；
- 检查请求是不是支持的 JSON 格式；
- 检查后端是否重启加载了最新配置。

### 4.2 Session Rail

Session Rail 展示已观察到的客户端 session。

用于回答：

- 当前有哪些会话？
- 哪个 session 最近有请求？
- 这个 session 用了什么模型/格式？
- 我刚才那条消息进了哪个会话？

### 4.3 Turn Timeline

Turn Timeline 展示某个 conversation/session 下的请求历史。

通常包含：

- request id；
- model；
- input/output token；
- cache read/write 信息；
- status；
- duration；
- recipe applied 状态。

点击 turn 可以打开 Inspector。

### 4.4 Workspace

Workspace 是当前上下文组成视图。

你可以在这里看：

- 当前上下文由哪些 atoms/groups/segments 组成；
- 哪些 atom token 很大；
- 当前 auto proposal 是怎么压缩的；
- dry-run 修改 level 后 token 估算如何变化。

Workspace 中的编辑主要是 preview/dry-run。真正影响上游请求的是 HITL release
或 Auto rewrite。

### 4.5 Token Gauge / Composition

用于看上下文压力：

- 当前 prompt token；
- context window 占用比例；
- 不同 atom 类型的组成；
- provider usage/cache 命中信息。

如果 token 数看起来不对，优先检查：

- `context_window.default` / `per_model_prefix`；
- token counter 是 `tiktoken` 还是 `estimate`；
- provider 是否返回准确 usage。

## 5. Pending Review 详解

Pending Review 是 HITL 的主工作区。

### 5.1 LOADING PENDING REQUEST 在等什么

这段 loading 等的是：

```text
GET /_api/hitl/pending/{request_id}
```

它会收集：

- atoms；
- proposed recipe；
- raw request；
- segment/compact view；
- summary status；
- cache warning；
- pending timeout 状态；
- initial preview。

当前实现中，semantic segmentation refresh 不应该阻塞初始加载。UI 会先返回
已有 segment 或 compact fallback，segmentation 在后台刷新。

如果这里仍然明显慢，优先反馈：

- request id；
- `/_api/hitl/pending/{id}` 耗时；
- raw request 是否特别大；
- 是否开启 summarizer/segmenter；
- 后端日志中是否有 store/provider warning。

### 5.2 Segments 视图

这是默认编辑视图。

状态可能是：

- `segment`：使用当前语义 segment；
- `compact`：使用规则 fallback；
- `stale`：已有 segment 但未覆盖当前 atoms；
- `store_error`：读取 segment store 失败。

Segment 只是 UI 分组。你对 segment 做 group level 操作时，最终仍会展开成
atom-level recipe。

### 5.3 Level 控件

每个可编辑 atom 都有 level 控件。

预期：

- protected atom 控件 disabled 或固定 L3；
- 可编辑 atom 能切换 L0/L1/L2/L3/L4；
- L2 只有 summary ready 时才应可用；
- 改 level 后 Compare 能实时更新。

### 5.4 Cache Warning

当你的 SET_LEVEL 操作可能破坏 prompt cache 时，UI 会显示 warning。

应关注：

- risk 是 safe / breaking / unknown；
- confidence 是 high / medium / low / unknown；
- invalidated cached tokens；
- estimated extra cost。

Anthropic cache warning 精度最高；OpenAI-compatible/DeepSeek 当前是 best-effort。

### 5.5 Original 视图

Original 显示 Layer 0 raw request。

用于检查：

- 客户端到底发来了什么；
- message 顺序是否符合预期；
- 工具结果、文件读取是否在 payload 中；
- provider format 是 Anthropic 还是 OpenAI-compatible。

### 5.6 Compare 视图

Compare 显示当前编辑 recipe 的效果。

它应包含：

- original token；
- rewritten token；
- saved token；
- per-atom level；
- per-atom token delta；
- changed 标记；
- changed atom 的 Original / Rewritten 内容片段。

当你修改 level 后，前端会请求：

```text
POST /_api/hitl/{request_id}/preview
```

用 Compare 验证：

- L0 是否变成 metadata marker；
- L1 是否变成 preview marker + summary_l1；
- L2 是否变成 summary marker + cached summary；
- L4 是否变成 stub marker；
- token savings 是否合理；
- protected atoms 是否没有被改写。

### 5.7 Undo / Redo / Reset / Pin

当前 Pending Editor 支持：

- undo；
- redo；
- reset proposed；
- pin atom 到 L3；
- 本地 draft autosave。

页面刷新后，只要 request 仍 pending，draft 应能恢复。release 成功后 draft
会清理。

### 5.8 Release

`RELEASE WITH THIS RECIPE` 使用当前编辑 recipe。

`USE AUTO PROPOSAL` 使用系统最初给出的 auto proposal。

超时行为：

- 用户未 release：走 timeout fallback；
- cancelled：透明转发原始 body；
- apply 失败：透明转发原始 body，并记录 fallback。

## 6. Inspector 详解

Inspector 是 release 后的审计界面。

它回答：

- 客户端原始请求是什么？
- ctxpress 实际发给上游的请求是什么？
- 哪个 recipe 被应用？
- 哪些 atom/message 被改了？
- 上游响应是否成功？
- token/cache usage 是什么？

### 6.1 Applied Banner

可能看到：

- `HITL applied`
- `timeout auto`
- `auto applied`
- `fallback original`

如果是 applied，默认应显示 Rewritten view，并允许切回 Original。

如果是 fallback original，UI 不应该暗示上游收到了 rewritten payload。

### 6.2 Original / Rewritten 切换

Original：

- Layer 0 原始请求；
- 应保留完整原文；
- 如果某 message 被 rewrite，Original 中应提示它在上游请求中被应用为何种 level。

Rewritten：

- ctxpress apply recipe 后的请求；
- 被改写 message 应显示 marker/summary/stub；
- token count 应基于 rewritten payload，而不是原始 token。

### 6.3 Message 展开

展开 message 后可以看：

- content blocks；
- tool_use / tool_result；
- raw JSON；
- tokens；
- cache marker；
- applied level marker。

手测 HITL 后，Inspector 是判断“上游到底收到什么”的最终产品证据。

## 7. L2 Summary

L2 是当前最重要的语义压缩能力。它把 atom 内容替换为 LLM 生成并缓存的摘要。

### 7.1 Provider

当前支持：

- `static`：测试/开发；
- `anthropic`；
- `openai-compatible`；
- `deepseek`。

Anthropic 示例：

```yaml
blocks:
  summarizer:
    enabled: true
    provider: anthropic
    model: claude-haiku-4-5
    api_key_env: ANTHROPIC_API_KEY
    daily_budget_usd: 1.0
```

DeepSeek 示例：

```yaml
blocks:
  summarizer:
    enabled: true
    provider: deepseek
    model: deepseek-v4-flash
    api_key_env: DEEPSEEK_API_KEY
    base_url: https://api.deepseek.com
    daily_budget_usd: 1.0
```

OpenAI-compatible 示例：

```yaml
blocks:
  summarizer:
    enabled: true
    provider: openai-compatible
    model: provider-summary-model
    api_key_env: PROVIDER_API_KEY
    base_url: https://provider.example.com
```

### 7.2 Eager 与 On-demand

Eager：

- context usage 超过 `eager_threshold` 后后台生成；
- 跳过最近 protected window；
- 受 `daily_budget_usd` 限制；
- 预算超限后停止 eager。

On-demand：

- 打开 Pending Review 时触发；
- 即使 eager budget 超限也允许；
- UI 显示 queued/running/ready/error/unavailable。

### 7.3 L2 预期体验

Ready 时：

- atom 的 available levels 包含 `L2_SUMMARY`；
- Compare 中 rewritten text 含 `[ctxpress summary: ...]`；
- release 后 Inspector Rewritten 中能看到 summary。

Not ready 时：

- L2 不应可用，或后端返回 `missing_summary`；
- 不应静默降级成 L1/L3/L4。

## 8. Semantic Segments

Semantic segments 用 LLM 给 atoms 做主题分组，让 50+ turn 的长会话更像几个可读章节。

例子：

- auth bug investigation；
- config setup；
- failing tests；
- provider routing；
- release checklist。

失败处理：

- log warning；
- UI 退回 compact fallback；
- recipe 编辑和 release 不受影响。

当前 Pending Review 为了响应速度，初始加载不等待 segmentation 完成。

## 9. Cache Warning

Cache warning 的价值是让你在 release 前知道“这个 rewrite 可能会让 provider
prompt cache 失效”。

它不是精确账单系统，而是风险提示系统。

重点看：

- 是否在 cache frontier 之前修改；
- invalidated cached tokens；
- estimated extra cost；
- confidence。

手测建议：

1. 用带 cache-control 的 Anthropic 请求。
2. Hold next。
3. 修改 cache frontier 前的 atom。
4. 确认 warning 出现。
5. Undo 或 pin。
6. 确认 warning 更新。

## 10. 持久化与审计

SQLite 会记录：

- request start/end；
- raw request；
- sessions/turns；
- summary cache；
- semantic segments；
- recipes；
- applied/fallback 状态。

一次 HITL release 后，应该能审计：

- recipe id；
- recipe source；
- apply status；
- estimated rewritten tokens；
- estimated saved tokens；
- recipe JSON；
- Inspector Original/Rewritten。

## 11. 手动测试清单

### 11.1 Transparent Smoke

- transparent 模式启动。
- 客户端 base URL 指向 ctxpress。
- 发送小请求。
- 客户端正常收到响应。
- UI 出现 session/turn。
- Inspector 能看到原始请求。
- 没有 applied recipe。

### 11.2 HITL 基础

- 开启 persistence + HITL。
- 点击 `HOLD NEXT`。
- 发送包含历史消息的请求。
- 进入 Pending Review。
- 把一个非 protected atom 改为 `L1_PREVIEW`。
- 打开 Compare。
- 确认 Original / Rewritten 不同。
- Release。
- 客户端继续响应。
- Inspector 默认显示 Rewritten。

### 11.3 L0 / L4 区分度

- Hold 一条包含历史 message 的请求。
- 把同一个 atom 改为 L0，观察 Compare。
- 改为 L4，观察 Compare。
- 确认 rewritten text 明显不同。
- Release 后在 Inspector 再确认。

### 11.4 L2 Summary

- 开启 summarizer。
- 确认 backend 进程能读到对应 API key env。
- 发送足够长的历史上下文。
- Hold next。
- 等 summary status 到 ready，或触发 on-demand。
- 将旧 atom 改为 L2。
- Compare 中确认 summary text。
- Release。
- Inspector Rewritten 中确认 summary。

### 11.5 Streaming HITL

- 使用 streaming 客户端请求。
- 发送前点击 `HOLD NEXT`。
- 确认客户端连接在 hold 期间没有立刻失败。
- Release 后确认 SSE 响应继续转发。

### 11.6 Timeout

- 设置较短 `hold_timeout_seconds`。
- Hold next 后不 release。
- 等待 timeout。
- pending 清空。
- 客户端继续收到 fallback 请求的响应。
- Inspector 显示 timeout/fallback 信息。

### 11.7 Upstream Error

- 配置不可达 upstream。
- Hold 并 release。
- 客户端收到 502 或 stream error。
- RequestEnd 记录 502。

## 12. 常见问题

### 12.1 UI 能看到消息，但客户端报 API key invalid

通常是 provider/upstream 不匹配。

检查：

- OpenCode/Claude 当前 provider；
- 客户端 base URL 是否指向 ctxpress；
- `ctxpress.yaml upstream.url` 是否是同一家 provider；
- API key 是否属于该 provider。

### 12.2 Pending Review 不出现

检查：

- `hitl.enabled=true`；
- `manual_hold_next=true`；
- 已点击 `HOLD NEXT`；
- 请求真的经过 `127.0.0.1:5757`；
- request 是支持格式；
- persistence 已启用；
- 后端已重启。

### 12.3 Compare 看不出变化

检查：

- 是否真的改了非 protected atom；
- 是否仍是 `L3_FULL`；
- Compare 是否显示 changed；
- 是否有 Original / Rewritten 两列；
- 后端是否重启到包含 preview API 的版本；
- 前端是否刷新。

### 12.4 L2 不能选

检查：

- summarizer enabled；
- provider/model/base_url/api_key_env；
- env var 是否在 backend 进程里；
- summary status；
- atom 是否 protected；
- eager budget 只限制 eager，不应阻止 manual on-demand。

### 12.5 Inspector Original 和 Rewritten 一样

检查：

- apply status 是否 `applied`；
- changed atoms 是否非空；
- 是否在看 Rewritten tab；
- release 的 recipe 是否真的改了 atom；
- 是否 fallback transparent。

## 13. 当前边界

v0.3.0 还不包括：

- 拖拽式搭 recipe；
- reorder/drop 操作；
- 手动 merge/split segment；
- recipe templates；
- 跨 session memory/search；
- embeddings/vector search；
- PostgreSQL/Redis；
- provider 官方 SDK；
- OpenAI-compatible cache 精确计费。

这些是后续阶段候选，不是当前版本 bug。

## 14. 反馈模板

你边用边反馈时，建议按这个格式：

```text
Area:
  Dashboard / Pending Review / Compare / Inspector / L2 / Auto / Client setup

Request id:
  例如 B912A6EA346D

我预期：

实际发生：

是否影响上游请求：
  yes / no / unknown

看到的 UI 文案或截图：

相关配置：
  upstream.url:
  hitl.enabled:
  blocks.summarizer:
  auto:

严重程度：
  P0 阻塞使用 / P1 功能错误或强困惑 / P2 体验问题 / P3 建议
```

高价值反馈示例：

- Compare 显示 saved tokens，但 Rewritten 片段仍像完整原文。
- Pending Review 加载 8 秒，request id 是 xxx。
- L2 看起来可选，但 release 返回 missing_summary。
- HITL applied 后 Inspector 默认没有进入 Rewritten。
- Cache warning 对一个后缀安全操作误报 breaking。

## 15. 快速参考

常用 URL：

```text
http://127.0.0.1:5757/_ui/
/_api/health
/_api/hitl/pending
/_api/hitl/pending/{request_id}
/_api/hitl/{request_id}/preview
/_api/hitl/{request_id}/release
/_api/turns/{turn_id}/messages
```

常用命令：

```bash
ctxpress -c ctxpress.yaml --no-open
cd frontend && npm run dev
.venv/bin/pytest -q
cd frontend && npm run typecheck
cd frontend && npm run build
```

最重要的产品承诺：

```text
默认透明。
rewrite 必须显式开启。
Layer 0 原文可审计。
release 前能 compare。
release 后能 inspector。
fallback 必须说清楚。
```
