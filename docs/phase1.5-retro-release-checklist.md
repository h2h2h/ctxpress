# Phase 1.5 收官复盘 + Release Checklist

> 复审日期：2026-05-07
> 基线：M14 commit `ceef675` 之后的 `main`
> 版本：`ctxpress 0.1.5`

Phase 1.5 的核心切换已经完成：项目已经从终端 TUI 监控切换到随 wheel 打包
发布的浏览器 Web UI，同时保留 Phase 1 的核心不变量：默认只观察并透传请求，
不修改 request / response payload。M9-M14 已完成 token 语义校准、完整
Inspector API、UI 地基刷新、session collision 修复、Inspector / metrics
polish、conversation grouping、subagent lineage 与 delete conversation。当前
Phase 1.5 release verification 已完成；进入 Phase 2 前只做文档签收与必要
bugfix，不再扩功能。

## 一句话结论

- `ctxpress` 默认启动透明 proxy + Web UI 后端。
- 主界面是 `http://127.0.0.1:5757/_ui/`。
- 旧的 `ctxpress/tui/` 包和 `textual` 依赖已经移除。
- `ctxpress proxy --status` 保留一个很小的 ANSI 终端状态行。
- wheel 内含 React SPA 构建产物，终端用户不需要安装 Node。
- SQLite 持久化已具备，但默认关闭，需要用户显式 opt-in。
- Phase 2 尚未开始；v0.1.5 不包含 recipe、HITL、拖拽编辑、压缩、payload
  rewrite 或 LLM 摘要。

## 当前能达到的效果

用户通过打包安装后，可以运行 `ctxpress`，让 Anthropic 或 OpenAI-compatible
客户端走本地 proxy，然后在浏览器中实时查看每一轮请求的上下文构成。

Web UI 当前能展示：

- conversation-first 列表与底层 session 元数据；
- turn timeline，包括模型、token、cache、耗时等信息；
- context window gauge，使用后端返回的 context-window；
- composition strip，拆分 system / tools / history / current message；
- cache bar，区分 cache hit、cache create、fresh input；
- per-turn Inspector drawer，可查看完整 system、tools、messages 与 raw request；
- 通过 `/_ws/events` 实时刷新，并在事件到达后用 REST 精准拉取最新数据；
- 没有流量时也能看到完整布局骨架和 empty state。

这些入口已经跑通。M11 已修复 no-tools + multi-user 辅助请求因为固定第一条
user 模板而互相碰撞的问题；M12 已完成 Inspector 长文本折叠、TOOLS 展开、
Cache 信息边界、session 开始时间和 tooltip；M13 已将 main-answer session 与
title/meta auxiliary sessions 归成 conversation；M14 已将 `task` / subagent
派生的 child sessions 归入 parent conversation，并补充删除本地 conversation
记录的能力。

Proxy 当前能提供：

- Anthropic `/v1/messages` 透明转发；
- OpenAI-compatible `/chat/completions` 透明转发；
- streaming SSE 透传；
- request / session 识别与 token 分析；
- `/_api/*` REST API；
- `/_ws/events` WebSocket；
- `/_ui/*` SPA 静态文件路由。

SQLite 持久化显式启用后，会保存 events、sessions 和 canonical turn payload，
用于进程重启后的 UI warmup。

## 当前明确不能做到的事

这些能力都不是 Phase 1.5 范围：

- payload 压缩、重写、过滤、注入或重排；
- context recipe 数据模型或 recipe application engine；
- HITL hold-and-release；
- 拖拽式上下文编辑；
- LLM 摘要或语义 segment；
- 跨会话搜索、标签或记忆抽取；
- Web UI 认证、HTTPS 或远程多用户访问；
- `ctxpress prune`、`--db`、`--no-web` CLI flags。

## 如何启动体验

### 打包用户路径

这是最接近真实发布包的体验路径，不需要 Node。

```bash
pip install ctxpress
ctxpress
```

浏览器访问：

```text
http://127.0.0.1:5757/_ui/
```

另开终端，让客户端走 proxy：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude
```

OpenCode 示例：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 opencode
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

常用启动方式：

```bash
ctxpress
ctxpress --no-open
ctxpress proxy
ctxpress proxy --status
ctxpress --listen 127.0.0.1:5757
ctxpress --upstream https://api.openai.com
ctxpress version
```

### 源码开发路径

源码树不会提交 `ctxpress/web/static/dist/`。如果要验证“安装后用户看到的
真实 Web UI”，推荐先构建并安装 wheel：

```bash
.venv/bin/hatch build
python -m venv /tmp/ctxpress-demo
/tmp/ctxpress-demo/bin/pip install dist/ctxpress-0.1.5-py3-none-any.whl
/tmp/ctxpress-demo/bin/ctxpress --no-open
```

如果是在开发前端，后端和 Vite 分开跑：

```bash
.venv/bin/ctxpress proxy
cd frontend
npm ci
npm run dev
```

然后打开：

```text
http://127.0.0.1:5173/_ui/
```

### 启用持久化

持久化默认关闭。创建 `ctxpress.yaml`：

```yaml
observe:
  persist:
    enabled: true
    path: ~/.ctxpress/store.db
    scrub_secrets: true
    warmup_events: 1000
```

启动：

```bash
ctxpress -c ctxpress.yaml
```

Layer 0 持久化可能包含原始对话内容。共享机器上不建议随手开启。

## Release 验证结果

本轮复审已在本机验证：

| 检查项 | 结果 |
|---|---|
| `git status --short --branch` | 本轮文档修改前 `main` 干净 |
| `.venv/bin/python -m ctxpress.cli version` | `ctxpress 0.1.5` |
| `.venv/bin/python -m ctxpress.cli --help` | 与文档中的 CLI 一致 |
| `.venv/bin/python -m ctxpress.cli proxy --help` | 暴露 `--status` |
| `.venv/bin/pytest -q` | M10 后为 116 passed，2 个依赖 deprecation warnings |
| `npm run typecheck` | 通过 |
| `npm run build` | 通过，JS gzip 约 66 KB |
| `.venv/bin/hatch build` | wheel 约 116 KB，sdist 约 176 KB |
| wheel static smoke | 从解包 wheel 启动后，`/_ui/`、JS、CSS 都返回 200 |
| Python 源码规模 | `ctxpress/` 约 3.3K LOC |
| 前端源码规模 | `frontend/src/` 约 0.9K LOC |

wheel 中包含：

- `ctxpress/web/static/dist/index.html`；
- `ctxpress/web/static/dist/assets/index-*.js`；
- `ctxpress/web/static/dist/assets/index-*.css`。

生成的 HTML 使用 `/_ui/assets/...` 路径，这是 SPA 挂载在 `/_ui/` 下的必要条件。

## 复盘

### 做得好的地方

- milestone 拆分有效：M1 persistence、M2 web backend、M3/M4 frontend、
  M5 Inspector、M6 TUI removal、M7 packaging、M8 docs 都能独立 review。
- review 在发布前挡住了几类真实用户会撞到的问题：分页、空状态布局、
  cache token 语义、Inspector 长文本换行、build artifact 清理、Vite asset
  base path。
- 移除 Textual 后，Python 源码规模回到 5K 红线以下。
- 打包链路已经符合产品承诺：用户安装 Python 包，而不是安装一个 Node 项目。

### 暴露出的摩擦

- cache 语义容易算错：`input_tokens`、`cache_read_input_tokens`、
  `cache_creation_input_tokens` 是三个并列字段。
- `/_ui/` 返回 200 不代表 SPA 真能加载，必须同时验证 `/_ui/assets/*`。
- 源码开发体验和 wheel 运行体验不同：源码树不保留静态构建产物，wheel 才包含。
- RFC 中曾有少量前瞻性 CLI 设计（`--db`、`--no-web`、`prune`）没有随
  v0.1.5 交付，需要在文档里明确标注为未交付。

## 公开发布前剩余事项

- 如发布前需要，再单独执行一次真实外部 `opencode + deepseek` 付费 API smoke；
  当前本地 synthetic proxy smoke 已覆盖 main / subagent conversation lineage 与
  delete conversation，且用户本机真实体验反馈“基本没有大的问题”。
- 将 `pyproject.toml` 中的 placeholder repository / issue tracker URL
  改成真实地址。
- 决定 PyPI description 是否继续使用 "compression and management"；
  v0.1.5 当前严格是 observe-only。
- 增加 CI：Python tests、frontend typecheck/build、`hatch build`。
- 考虑补一条自动化 browser smoke test，专门验证 packaged `/_ui/` asset
  loading。
- Phase 2 M1 已锁定：HITL / auto rewrite 缺 SQLite persistence 时启动时报错，
  不做 warn 后降级 transparent。
- Phase 2 M6 已锁定：第一版 "hold next" 接受 global one-shot；实现必须保留
  `HoldTarget` 抽象，后续可升级为 conversation-scoped。
- Phase 2 M7 已锁定：HITL beta 先用 level toggles / segmented controls 跑通
  闭环；Atom/CompactGroup 数据模型与组件边界必须支持后续拖拽式“搭积木”交互。
- 在 canonical turn 存储增长到真实使用规模前，补一条数据清理策略。

## 2026-05-07 Release Verification 结果

- ✅ `ruff check ctxpress/ tests/`：通过。
- ✅ `pytest -q`：151 passed，2 条 websockets/uvicorn deprecation warnings。
- ✅ `frontend` `npm run typecheck`：通过。
- ✅ `frontend` `npm run build`：通过，JS gzip 约 68KB。
- ✅ `hatch build`：生成 `ctxpress-0.1.5-py3-none-any.whl` 与 sdist。
- ✅ wheel size：约 119KB，低于 5MB；wheel 内含 `ctxpress/web/static/dist`
  的 HTML / JS / CSS。
- ✅ sdist：不包含 `frontend/node_modules`、`frontend/dist`、
  `ctxpress/web/static/dist`。
- ✅ 干净临时 venv 安装 wheel：通过，`ctxpress version` 返回 `0.1.5`。
- ✅ packaged HTTP routes：安装后启动 `ctxpress proxy`，`/_api/health`、
  `/_ui/`、`/_ui/assets/*.js`、`/_ui/assets/*.css` 均返回 200；`/` 返回
  到 `/_ui/` 的 redirect。
- ✅ packaged synthetic proxy smoke：通过安装后的 proxy 投递 parent `task`
  request + child request，`/_api/conversations` 返回同一个 conversation；
  `DELETE /_api/conversations/{id}` 后列表为空。
- ✅ build cleanup：`hatch build` 后源码树没有残留 `ctxpress/web/static/dist/`。
- ⚠️ 真实外部 `opencode + deepseek` 付费 API smoke：本次未由 verification
  agent 消耗 API key 执行；用户本机已重新启动并反馈基本无大问题。

## Phase 2 开工条件

不要直接跨入 Phase 2。开工前至少确认：

- 项目作者接受本 release checklist；
- M9 已证明 token / cache / context-window 计算准确，且真实
  `opencode + deepseek-v4-flash` 请求可打开完整 Inspector；
- M10 已完成 Web UI 地基刷新，当前完整上下文信息在首屏与详情层都足够清晰；
- M11 已证明 OpenCode/DeepSeek 的 no-tools multi-user 辅助请求不会跨 session
  碰撞；
- M12 已完成 Inspector / tooltip / session start time 的最后一轮 polish；
- M13 已完成 conversation grouping，左侧列表不再因 title/meta auxiliary
  requests 刷出多个主项；
- M14 已完成 subagent / task lineage grouping，左侧列表不再因 child agent
  requests 刷出多个主项；
- M14 已完成删除 conversation 能力，用户可以清理本地测试观测数据；
- Phase 2 prompt 明确重复 recipe 不变量：recipe key 是 `atom_id`，绝不是
  `segment_id`；
- 所有 payload rewrite 仍然 opt-in，默认 proxy 保持 byte-identical；
- Phase 2 第一个 milestone 先做窄范围数据模型，不先做 UI 拖拽或
  hold-and-release。
