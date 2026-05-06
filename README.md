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

🚧 **Pre-alpha (v0.1.5)**。Phase 1.5 已完成——透明代理 + Web UI 监控 + SQLite 持久化（opt-in）。
不做任何上下文修改。

详细路线图见 [`docs/roadmap.md`](docs/roadmap.md)。

## Phase 1.5 功能

- **Web UI 监控**：浏览器实时查看 sessions、turns、budget bar、composition、cache 命中率
- **Inspector**：点击任意 turn 查看逐条消息展开/折叠
- **透明代理**：拦截请求但不修改任何 payload，客户端体验完全不变
- **SQLite 持久化**（opt-in）：启用后进程重启可恢复历史数据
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
- [`docs/rfc/0001-phase1-proxy-monitor.md`](docs/rfc/0001-phase1-proxy-monitor.md) — Phase 1 RFC
- [`docs/rfc/0002-phase1.5-web-ui-transition.md`](docs/rfc/0002-phase1.5-web-ui-transition.md) — Phase 1.5 RFC
- [`docs/roadmap.md`](docs/roadmap.md) — 路线图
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
| 代码量目标 | ~70K 行 | n/a | **< 5K 行（核心 < 3K）** |
| 必装依赖 | 14 个（含 torch） | 多个云服务 | **< 8 个，纯 Python** |
| Phase 1 焦点 | 完整 OS 虚拟内存 | 记忆提取 | **拦截 + 可视化** |

## License

MIT
