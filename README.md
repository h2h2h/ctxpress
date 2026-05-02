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
                      │  TUI 监控   │  ← 实时展示窗口占用、每轮构成、token 流向
                      └────────────┘
```

---

## 项目状态

🚧 **Pre-alpha**。Phase 1 正在开发中——只实现"拦截 + 监控"，不做任何上下文修改。

详细路线图见 [`docs/roadmap.md`](docs/roadmap.md)。

## Phase 1 目标

1. **Proxy 拦截**：起码适配 Claude Code（Anthropic API）和 OpenCode（OpenAI 兼容 API）。
2. **TUI 监控**：清晰展示当前会话上下文使用率、每一轮请求的上下文构成（System / Tools / History / Current Message / Cache 命中）。
3. **零修改透传**：Phase 1 不做任何注入、过滤、压缩——保证客户端体验完全不变。

## 设计文档

- [`docs/00-vision.md`](docs/00-vision.md) — 项目愿景与定位
- [`docs/01-architecture.md`](docs/01-architecture.md) — 整体架构
- [`docs/rfc/0001-phase1-proxy-monitor.md`](docs/rfc/0001-phase1-proxy-monitor.md) — **Phase 1 RFC**：Proxy 拦截 + TUI 监控
- [`docs/roadmap.md`](docs/roadmap.md) — 路线图
- [`docs/research/`](docs/research/) — 调研笔记（virtual-context、客户端集成方式）

## 快速开始（设计中）

```bash
# 启动代理（默认 127.0.0.1:5757，上游为 Anthropic）
ctxpress proxy --upstream https://api.anthropic.com

# 让 Claude Code 走代理
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude

# 另开一个终端，启动 TUI 监控
ctxpress monitor
```

> 上述命令是 Phase 1 设计目标，尚未实现。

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

详见 [`docs/research/virtual-context-comparison.md`](docs/research/virtual-context-comparison.md)。

## License

MIT
