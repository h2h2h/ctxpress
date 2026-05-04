# 客户端集成调研：Claude Code / OpenCode

> Phase 1 必须正确适配这两个客户端。本文记录它们的 API 行为、接入方式、
> 已知坑点。

---

## 一、Claude Code (CC)

### 1.1 接入方式

```bash
export ANTHROPIC_BASE_URL=http://127.0.0.1:5757
claude
```

或永久化：

```bash
alias claudevc='ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude'
```

也支持其他 Anthropic 标准环境变量：

| 变量 | 用途 |
|---|---|
| `ANTHROPIC_BASE_URL` | 改 base URL |
| `ANTHROPIC_API_KEY` | API key（透传到上游）|
| `ANTHROPIC_AUTH_TOKEN` | 部分版本支持的 OAuth token |

### 1.2 API 格式

CC 走 **Anthropic Messages API**：

- `POST /v1/messages`
- 请求体顶层 keys：`model`, `system`, `messages`, `tools`, `stream`,
  `max_tokens`, `metadata`, `tool_choice`, `betas` 等；
- `system` 是字符串或 `[{type:"text", text:"...", cache_control:{...}}]` 列表；
- `tools` 是 `[{name, description, input_schema}]`；
- `messages` 中 `content` 可以是字符串，也可以是 block 数组（含
  `text`/`tool_use`/`tool_result`/`image`/`thinking` 等 type）。

### 1.3 关键行为

- **Prompt cache 极度依赖**：CC 的 system prompt + tool definitions 极
  长（~15K token），靠 `cache_control: {type: "ephemeral"}` 复用。
  **任何破坏前缀字节序的 mutation 都会让 cache miss，反而省 token**。
- **流式默认开启**：`stream: true`，SSE 事件类型多（`message_start`,
  `content_block_start`, `content_block_delta`, `content_block_stop`,
  `message_delta`, `message_stop`, `ping`）。
- **Tool use 链很长**：一次会话 50+ tool calls 是常态，每个 tool result
  会作为新的 user message 加入历史。
- **`/compact` 命令**：CC 自带的客户端侧压缩。压缩后 system prompt 可能
  会变（包含一段"前面对话的摘要"）—— **会话识别需要鲁棒**。

### 1.4 已知踩坑（来自 virtual-context 经验）

- Node.js Anthropic SDK 对 SSE 字节级敏感——代理**绝对不能**解码再重编码。
- CC 在 tool use 期间可能发起 `interrupted` 状态的请求，需要正确处理
  非流式 / 错误路径。
- `metadata.user_id` 字段对会话识别**不稳定**——CC 不一定每次都带。

---

## 二、OpenCode (OC)

### 2.1 项目背景

[OpenCode](https://github.com/sst/opencode) 是 SST 团队仿 Claude Code 的
开源 CLI Agent。**支持多 provider**，默认走 Anthropic 但可配置 OpenAI、
Gemini、本地模型等。

> 注意：本文档中的 "OpenCode" 指 sst/opencode，不是 [virtual-context 仓库
> 里的 openclaw 插件](../../projects/virtual-context/virtual_context/openclaw/)。

### 2.2 接入方式

OpenCode 的 provider 配置在 `opencode.json` / `opencode.jsonc`：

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

或环境变量（与 Anthropic SDK 一致）：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 opencode
```

如果用户用 OpenAI provider：

```bash
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

### 2.3 API 格式

取决于 provider。Phase 1 重点支持：

- **Anthropic provider** → 同 § 1.2；
- **OpenAI provider** → OpenAI Chat Completions：
  - `POST /v1/chat/completions`
  - 顶层：`model`, `messages`, `tools`, `stream`, `temperature` 等；
  - `messages` 包含 `system` / `user` / `assistant` / `tool` 角色；
  - 工具调用通过 `assistant.tool_calls` 字段返回；
  - 流式 SSE 事件结构与 Anthropic 不同（OpenAI 是 `data: {...}\n\n`，
    内容增量在 `choices[0].delta.content`）。

### 2.4 关键行为

- 兼容 OpenAI 标准的客户端众多（如 [LiteLLM](https://litellm.ai/)
  路由后的请求）—— Phase 1 的 OpenAI Chat 适配应能直接服务这一大类用户。
- OpenCode 也支持 **OpenAI Responses API**（`/v1/responses`）—— Phase 1
  暂不适配，后续按需。

### 2.5 已知问题

- OpenCode 的 prompt cache 实现取决于上游 provider。我们仅做透传，让
  上游处理。
- OpenCode 的 system prompt 不一定每轮都相同（用户可能 `/init` 重置）—
  会话识别需要兜底策略。

### 2.6.1 关于"零客户端配置"——CC 与 OpenCode 的本质差异

CC 走 ctxpress 不需要改任何配置文件，是因为 CC 自己读取
`ANTHROPIC_BASE_URL` 环境变量。"走代理 vs 不走"是 CC 启动时的事，跟代理
本身无关：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude    # 走代理
                                          claude    # 直连 Anthropic
```

OpenCode 的等效能力**取决于具体 provider 插件**：

| Provider | env 覆盖 baseURL | 备注 |
|---|---|---|
| 原生 Anthropic | ✅ `ANTHROPIC_BASE_URL` | 与 CC 等同 |
| 原生 OpenAI | ✅ `OPENAI_BASE_URL` | |
| `@ai-sdk/openai-compatible`（GLM/DeepSeek/etc.）| ❌ 无 | baseURL 只能写在 opencode.json 里 |

也就是说，对**自定义 baseURL 的 provider**，无法做到"不改 opencode.json
也能选择是否走代理"——这是 OpenCode 插件层的限制，ctxpress 单边解决不了。

### 2.6.2 OpenCode + 自定义 baseURL provider（GLM / DeepSeek / Bedrock 等）

OpenCode 通过 `~/.config/opencode/opencode.json`（或项目根
`opencode.json`）声明 provider，调到 ctxpress 的关键是**让 provider 的
`baseURL` 指向 ctxpress，而 ctxpress 的 `upstream` 指向真实 provider 的
完整端点（含路径前缀）**。

#### 推荐配置（以 GLM Coding Plan 为例）

GLM 官方端点：`https://open.bigmodel.cn/api/coding/paas/v4`

**步骤 1**：启动 ctxpress 时把上游设为 GLM 完整 URL：

```bash
ctxpress --upstream https://open.bigmodel.cn/api/coding/paas/v4
```

或者写到 `ctxpress.yaml`：

```yaml
upstream:
  url: https://open.bigmodel.cn/api/coding/paas/v4
```

**步骤 2**：让 OpenCode 把 GLM provider 的 `baseURL` 指向 ctxpress：

```jsonc
// ~/.config/opencode/opencode.json
{
  "provider": {
    "glm": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "GLM",
      "options": {
        "baseURL": "http://127.0.0.1:5757"
      },
      "models": { "glm-4.6": {} }
    }
  }
}
```

效果链路：

```
OpenCode → POST http://127.0.0.1:5757/chat/completions
         ↓ ctxpress forwards
         → POST https://open.bigmodel.cn/api/coding/paas/v4/chat/completions
```

#### 易踩的坑

- **不要在两端同时带路径前缀**。如果 OpenCode 的 `baseURL` 写
  `http://127.0.0.1:5757/api/coding/paas/v4`，那么 ctxpress 的 `upstream`
  必须只到 `https://open.bigmodel.cn`，否则会拼成
  `.../api/coding/paas/v4/api/coding/paas/v4/...` 双重前缀。一致地把
  路径前缀放在**ctxpress 的 upstream**这一侧最简单。
- **不要让 OpenCode 自动追加 `/v1`**。原生 OpenAI provider 在某些 SDK 里
  会把 `/v1` 加到 baseURL 后面，但 GLM 路径里没有 `/v1`。`@ai-sdk/openai-compatible`
  默认不追加 `/v1`，所以推荐用它（而不是 OpenAI 原生 provider）。
- **环境变量 `OPENAI_BASE_URL` 优先级低于 opencode.json**。如果你既改了
  环境变量又改了配置文件，配置文件赢。

#### 快速自检

启动 ctxpress 之后，TUI 顶部状态栏会显示 `Requests: N`：

| 现象 | 含义 |
|---|---|
| 黄色 `○ ctxpress`，`Requests: 0` 长时间不变 | OpenCode **没有**走 ctxpress。检查 baseURL 是否正确，是否需要重启 OpenCode 让配置生效 |
| `Requests: N (N untracked)` | 流量到了 ctxpress 但格式没识别。把 `ctxpress proxy` 单跑一次（不开 TUI），看 info 日志的 `[unknown]` 标记和路径，可能是 CORS 预检、`/models` 列表请求等 |
| `Requests: N`、`Sessions: M` 都在涨 | 一切正常 |

`ctxpress proxy --log-level info` 模式下每个请求都会打一行日志：

```
INFO  → POST /chat/completions [openai-chat] model=glm-4.6 stream=y body=4231B
```

这是确认"是否进入代理"的最快方法。

### 2.6.3 三条务实路径

由于 OpenCode 自定义 provider 不读 env，opencode.json 一旦指向
`http://127.0.0.1:5757`，**ctxpress 不在跑就用不了 OpenCode**。三种解法：

**A. ctxpress 后台常驻（推荐）**

opencode.json 永久写好，ctxpress 用系统服务管理器保活；崩了自动重启。

macOS（launchd）：

```xml
<!-- ~/Library/LaunchAgents/dev.ctxpress.proxy.plist -->
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
  "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>dev.ctxpress.proxy</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/local/bin/ctxpress</string>
    <string>proxy</string>
    <string>--upstream</string>
    <string>https://open.bigmodel.cn/api/coding/paas/v4</string>
    <string>--listen</string>
    <string>127.0.0.1:5757</string>
    <string>--pid-file</string>
    <string>/tmp/ctxpress.pid</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>/tmp/ctxpress.log</string>
  <key>StandardErrorPath</key><string>/tmp/ctxpress.log</string>
</dict>
</plist>
```

```bash
launchctl load -w ~/Library/LaunchAgents/dev.ctxpress.proxy.plist
# 之后想看 TUI：
ctxpress monitor   # （Phase 2 计划支持远程 attach；Phase 1 可重启 ctxpress 一并开 TUI）
```

Linux（systemd user unit）：

```ini
# ~/.config/systemd/user/ctxpress.service
[Unit]
Description=ctxpress LLM proxy
After=network.target

[Service]
ExecStart=/usr/local/bin/ctxpress proxy --upstream https://open.bigmodel.cn/api/coding/paas/v4 --listen 127.0.0.1:5757 --pid-file %t/ctxpress.pid
PIDFile=%t/ctxpress.pid
Restart=on-failure
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
```

```bash
systemctl --user daemon-reload
systemctl --user enable --now ctxpress
journalctl --user -u ctxpress -f   # 实时看日志
```

**B. 用原生 OpenAI provider 把 GLM 配进去（曲线救国）**

把 GLM 当成"baseURL 不一样的 OpenAI 服务"：

```jsonc
{
  "provider": {
    "openai": {
      "options": { "baseURL": "https://open.bigmodel.cn/api/coding/paas/v4" },
      "models": { "glm-4.6": {} }
    }
  }
}
```

然后 ctxpress 想插就插，不插就直连：

```bash
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode   # 走代理
opencode                                          # 直连 GLM
```

⚠️ 前提：OpenCode 的原生 OpenAI provider 把 `OPENAI_BASE_URL` env 优先
级调高于 `options.baseURL`。需要你跑一次实测（启动 ctxpress、设 env、
启动 opencode、看 ctxpress 头部 `Requests:` 是否在涨）。

**C. shell 别名手动切换**

两份 opencode.json，一份 `opencode.json`（直连）一份
`opencode.json.via-ctxpress`（指向代理），用 `ln -sf` 或脚本切换。粗暴但
完全可控。

---

## 三、其他可被 Phase 1 覆盖到的客户端

由于 Phase 1 适配的是**协议**而非"具体客户端"，理论上所有走 Anthropic
Messages 或 OpenAI Chat 协议的客户端都能开箱即用：

| 客户端 | 协议 | 接入方式 |
|---|---|---|
| Cursor | OpenAI Chat（部分版本支持自定义 endpoint） | OPENAI_BASE_URL（受 Cursor 限制） |
| Cline | 多 provider | 在 Cline 设置里改 base URL |
| Continue.dev | 多 provider | 在 config.json 改 endpoint |
| 直接用 anthropic-py / openai-py 的脚本 | 标准 SDK | 改 SDK 的 `base_url` 参数 |
| LiteLLM proxy | OpenAI Chat | 把 LiteLLM 的上游指向 ctxpress |

不在 Phase 1 范围（但会自然兼容）：
- Aider（Anthropic / OpenAI / 其他）
- Plandex（OpenAI）

---

## 四、Phase 1 验证清单

启动 ctxpress proxy 后，按下表逐项验证：

| 客户端 | 验证项 | 预期 |
|---|---|---|
| `curl` 直发 Anthropic 格式 | 字节相等转发 | 无差异 |
| `curl` 直发 OpenAI 格式 | 字节相等转发 | 无差异 |
| 真实 CC 会话（5 分钟）| 完整 5+ tool calls 不出错 | 行为完全一致；TUI 看到事件 |
| 真实 OC 会话（Anthropic provider）| 同上 | 同上 |
| 真实 OC 会话（OpenAI provider）| 同上 | 同上 |
| CC `/compact` 后继续 | 会话能继续（即使 session_id 漂移）| 不阻断对话 |
| CC `/init` 后开新会话 | TUI 看到第二个会话 | session 列表 +1 |

---

## 五、未解问题（Phase 1 启动前需要确认）

- [ ] OpenCode 默认 provider 在最新版本里是 Anthropic 还是别的？
- [ ] OpenCode 是否会带 `User-Agent` 标识自己？这能用来辅助会话识别。
- [ ] CC 的 betas / extended-thinking header 行为是否需要透传？默认应
      该原样转发。
- [ ] Anthropic 最新的 prompt caching v2（多 breakpoint）我们的 cache_hint
      analyzer 是否能识别？

这些问题在 RFC 实施 M1（Hello Proxy）阶段通过实测确认。
