# ctxpress

> **轻量 Agent 上下文压缩与管理的 mem0** — 以 Proxy 方式一行代码接入，跨框架通用。

`ctxpress` 是一个轻量级的 LLM 上下文管理代理。它以**透明 HTTP 代理**的形态运行在
你的 Agent 客户端（Claude Code、OpenCode 等）和上游模型之间，先做到**清晰可见**
（看清每一轮上下文构成），再做到**轻量压缩与管理**（只在合适的时候介入）。

```
┌──────────────┐      ┌────────────┐      ┌────────────────────────┐
│ Claude Code  │      │            │      │                        │
│ OpenCode     │ ───▶ │  ctxpress  │ ───▶ │ Anthropic / OpenAI ... │
│ ...          │      │   proxy    │      │                        │
└──────────────┘      └────────────┘      └────────────────────────┘
                            │
                            ▼
                      ┌────────────┐
                      │  Web UI    │  ← 浏览器实时展示窗口占用、每轮构成、token 流向
                      └────────────┘
```

---

## 项目状态

✅ **Phase 3 v0.3.0 release-ready**。ctxpress 已具备大上下文 HITL GA
能力：透明代理 + Web UI 监控 + SQLite Layer 0 持久化 + `context recipe` +
L2 summary cache + semantic segments + cache warning + opt-in HITL/auto rewrite。

重要边界：

- 默认仍是 **transparent**，不修改 request / response payload。
- `auto` / `hitl` rewrite 必须显式开启，并且要求
  `observe.persist.enabled=true`。
- persistent mode 会把原始对话 payload 存到 SQLite；共享机器上请谨慎开启。
- v0.3.0 已通过 synthetic 100K+ benchmark 与用户授权的 DeepSeek/OpenCode
  真实付费 smoke。

详细路线图见 [`docs/roadmap.md`](docs/roadmap.md)。

> 2026-05-16 TUI branch note: 新 Rich TUI 已包含 HITL Assembly Lego
> Editor，可逐块调整 depth、pin/unpin、omit/restore、预览 draft，并
> release edited draft body。剩余增强集中在 episode-level 编辑、
> human semantic feedback、cache/staged plan 工作流，详见
> [`docs/assembly-lego-editor-design.md`](docs/assembly-lego-editor-design.md)。

## 当前功能

- **Web UI 监控**：浏览器实时查看 sessions、turns、budget bar、composition、cache 命中率
- **Inspector**：点击任意 turn 查看逐条消息展开/折叠
- **透明代理**：默认拦截请求但不修改任何 payload，客户端体验完全不变
- **SQLite 持久化**（opt-in）：启用后进程重启可恢复历史数据，并为 rewrite 提供 Layer 0 原文
- **规则版 atoms / compact view**：把请求上下文拆成可审阅的稳定 atom 与视觉折叠组
- **L2 summary cache**：可选 Anthropic / OpenAI-compatible / DeepSeek 摘要 provider
- **Semantic segments**：LLM segments 可用时按语义段展示，不可用时退回 compact view
- **Cache warning**：对 cache-breaking SET_LEVEL 操作显示 cost/confidence 提示
- **Recipe preview / auto proposal**：cache-safe 自动建议，支持 cached L2 opt-in
- **Legacy Web HITL editor**：segment view、五档 level、Original/Compare、undo/redo、draft autosave、keyboard controls
- **Rich TUI HITL Assembly Editor**：abtop 风格监控、Inspector、block review、逐块 depth/pin/omit/reset、draft preview、edited release/use-auto/fallback
- **预构建 SPA**：wheel 内含前端产物，用户无需安装 Node

## 快速开始

```bash
# 1) 安装
pip install ctxpress

# 2) 启动（默认自动打开浏览器）
ctxpress

# 3) 让 Claude Code 走代理（另开终端）
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude

# OpenCode（Anthropic provider）：
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 opencode
# OpenCode（OpenAI provider）：
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

浏览器打开 `http://127.0.0.1:5757/_ui/` 即可看到实时监控。

## HITL beta 快速体验

HITL 会暂停下一条经过 ctxpress 的 LLM 请求，等待你在 Web UI 里调整
atom level 后再放行。它是 opt-in 功能。

1. 创建 `ctxpress.yaml`：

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

2. 启动 ctxpress：

```bash
ctxpress -c ctxpress.yaml
```

3. 打开 TUI 后按 `h` arm 下一条请求，或打开
   `http://127.0.0.1:5757/_ui/` 点击 **hold next**。

4. 另开终端，让客户端走代理：

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude
# 或
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

命中后 Web UI 会出现 pending editor。你可以用 level controls 调整 atom，
然后选择 release 或 use-auto。若超时未操作，ctxpress 会使用 auto proposal
继续放行。

Auto rewrite 也需要 persistence：

```yaml
observe:
  persist:
    enabled: true

auto:
  enabled: true
```

`auto` / `hitl` 缺 persistence 时会拒绝启动，而不是静默降级。

## CLI 命令

```bash
ctxpress                        # proxy + Web UI + 自动打开浏览器
ctxpress --no-open              # proxy + Web UI，不开浏览器
ctxpress proxy                  # proxy + Web UI 后端，不开浏览器（适合服务器）
ctxpress proxy --status         # 同上，附终端文字状态行
ctxpress --upstream https://api.openai.com  # 切换上游
ctxpress version                # 显示版本
```

常用 flags：

- `-c, --config FILE` — 指定配置文件
- `--listen HOST:PORT` — 覆盖监听地址
- `--upstream URL` — 覆盖上游 URL
- `--no-open` — 不自动打开浏览器
- `--pid-file PATH` — 写入 PID 文件（适合 systemd/launchd）

## 配置

最小配置无需任何文件。完整配置见 `ctxpress.yaml.example`：

```yaml
listen:
  host: 127.0.0.1
  port: 5757

upstream:
  url: https://api.anthropic.com

# SQLite 持久化（opt-in，默认关闭）
observe:
  persist:
    enabled: true
    path: ~/.ctxpress/store.db

# HITL / auto rewrite 是 opt-in；默认不启用。
hitl:
  enabled: false

auto:
  enabled: false
  allow_l2_summary: false
```

## 开发

```bash
# 安装开发依赖
uv venv --python 3.11
uv pip install -e ".[dev]"

# 前端开发（需要 Node >= 20.19）
cd frontend && npm ci && npm run dev

# 跑测试
pytest -q

# 构建 wheel（自动构建前端）
hatch build
```

## 设计文档

- [`docs/00-vision.md`](docs/00-vision.md) — 项目愿景与定位
- [`docs/01-architecture.md`](docs/01-architecture.md) — 整体架构
- [`docs/rfc/0005-contract-freeze-architecture-tui.md`](docs/rfc/0005-contract-freeze-architecture-tui.md) — architecture/TUI contract freeze
- [`docs/context-observation-compression-assembly-design.md`](docs/context-observation-compression-assembly-design.md) — 观测层、压缩层、组装层设计
- [`docs/abtop-tui-style-guide.md`](docs/abtop-tui-style-guide.md) — abtop 风格 TUI 设计指南
- [`docs/roadmap.md`](docs/roadmap.md) — 路线图
- [`docs/README.md`](docs/README.md) — 当前文档入口与 archive 索引
- [`docs/migrations/v0.1-to-v0.1.5.md`](docs/migrations/v0.1-to-v0.1.5.md) — v0.1 → v0.1.5 迁移指南

## 灵感来源与差异化

`ctxpress` 的核心思想来自
[virtual-context](https://github.com/yursilkidwai/virtual-context)（OS 虚拟内存
式的 LLM 上下文管理，95% 准确率），但去掉了 70K 行代码、3GB 重依赖（torch 等）
和企业级特性。

| 维度 | virtual-context | mem0 | **ctxpress** |
|---|---|---|---|
| 形态 | HTTP Proxy | SDK | **HTTP Proxy（一行 base_url）** |
| 接入成本 | 改 base_url | 改代码 | **改 base_url** |
| 代码量目标 | ~70K 行 | n/a | **轻量单进程 Python，避免重依赖** |
| 必装依赖 | 14 个（含 torch） | 多个云服务 | **< 8 个，纯 Python** |
| 当前焦点 | 完整 OS 虚拟内存 | 记忆提取 | **拦截 + 可视化 + HITL beta** |

## License

MIT
