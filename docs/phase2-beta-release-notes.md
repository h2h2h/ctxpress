# Phase 2 Beta Release Notes · v0.2.0

> 日期：2026-05-09

v0.2.0 是 Phase 2 的工程地基 beta。它把 ctxpress 从 observe-only proxy
推进到 opt-in 的 `context recipe` 与 HITL rewrite prototype，同时保持默认路径
仍然 transparent。

这不是对外宣发“生产级 HITL 上线”的版本。真正面向 100K+ 大上下文的产品发布版
仍然是 Phase 3：L2 摘要、LLM 语义分段、cache 成本可视化都还没有进入 v0.2.0。

---

## 已交付

- **默认 transparent 路径不变。** 未启用 `auto` 或 `hitl` 时，ctxpress 只观察
  并转发请求，不修改 payload。
- **SQLite Layer 0 persistence 成为 rewrite safety gate。** `auto` / `hitl`
  启动时必须满足 `observe.persist.enabled=true`，因为原始 raw payload 必须可恢复。
- **Context recipe 地基。** Recipe 记录每个 atom 的 level，并在 apply 成功或
  fallback 后持久化。
- **规则版 atoms 与 compact groups。** 请求上下文可被拆成稳定 atom，再在 UI
  中按 compact group 折叠审阅。
- **Recipe preview 与 auto proposal。** 第一版 auto 策略不调用 LLM：
  保护 system/tools/current user，只对旧的可降级 atom 做 stub。
- **HITL beta 闭环。** Web UI hold-next 暂停下一条请求，pending editor 允许用户
  release edited recipe 或 use-auto，然后 proxy apply 并转发 rewritten payload。
- **Streaming hold 路径。** Anthropic 与 OpenAI 风格 streaming 请求在 hold 期间
  会收到 format-aware SSE keepalive，release 或 timeout 后继续转发上游 SSE。
- **失败回退。** apply 失败回到 transparent；hold timeout 回到 auto proposal；
  upstream error 产生可观测 502 RequestEnd；streaming client disconnect 会清理
  pending 状态。

---

## 边界

- Rewrite 是**显式 opt-in**；默认 `mode.default=transparent`。
- Persistent mode 会把原始对话 payload 写入 SQLite。建议保持
  `scrub_secrets=true`，并在共享机器上谨慎设置 DB 路径。
- v0.2.0 面向小上下文 beta，建议粗略控制在 30K input tokens 以下。
- 本版本没有 L2 LLM summary、没有真正的 LLM semantic segments、没有 cache
  breakpoint 成本可视化。
- 真实 100K+ HITL 工作流仍属于 Phase 3。
- Phase 2 施工中已按用户决策优先保证完整功能，暂缓原始 LOC budget；Phase 3
  开工前应重新审视核心 Python 代码量与可裁剪点。

---

## 本地 Smoke 状态

2026-05-09 在本 workspace 完成了非消耗式客户端检测：

| 检查项 | 结果 |
|---|---|
| `opencode` binary | `/opt/homebrew/bin/opencode` |
| `opencode --version` | `1.14.41` |
| `claude` binary | `/Users/huangzhenghao/.nvm/versions/node/v22.20.0/bin/claude` |
| `claude --version` | `2.1.128 (Claude Code)` |
| `ANTHROPIC_API_KEY` | 当前 Codex 进程环境中不存在 |
| `OPENAI_API_KEY` | 当前 Codex 进程环境中不存在 |
| `DEEPSEEK_API_KEY` | 当前 Codex 进程环境中不存在 |

Codex 没有擅自执行真实 OpenCode/DeepSeek 或 Claude Code 付费 API smoke，因为那会
发送真实模型请求并消耗用户凭据。synthetic suite 已覆盖 Anthropic/OpenAI buffered
与 streaming 的 hold、release、timeout、fallback、recipe persistence、upstream
error 与 disconnect cleanup。

---

## 手动付费 Smoke Checklist

仅在你明确愿意消耗真实 provider token 时执行。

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

3. 打开 `http://127.0.0.1:5757/_ui/`，点击 **hold next**。

4. 让一个真实客户端经过 ctxpress：

```bash
# Claude Code / Anthropic
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 claude

# OpenCode / OpenAI-compatible provider，例如 DeepSeek
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

5. 验证：

- Web UI 出现 1 条 pending request；
- streaming client 在 hold 期间保持连接；
- release edited recipe 后 upstream 正常完成；
- use-auto 与 timeout 都能转发合法请求；
- `recipes` 表写入 `source`、`apply_status`、`estimated_tokens_in` 与
  `estimated_tokens_saved`。

---

## 验证记录

2026-05-09 已验证：

| 命令 | 结果 |
|---|---|
| `.venv/bin/ruff check ctxpress/ tests/` | passed |
| `.venv/bin/ruff format --check ctxpress/ tests/` | passed，62 files already formatted |
| `.venv/bin/pytest -q` | passed，422 tests，2 个既有 websockets deprecation warnings |
| `cd frontend && npm run typecheck` | passed |
| `cd frontend && npm run build` | passed |
| `.venv/bin/python -m ctxpress.cli version` | `ctxpress 0.2.0` |
| `.venv/bin/hatch build` | 生成 `dist/ctxpress-0.2.0.tar.gz` 与 `dist/ctxpress-0.2.0-py3-none-any.whl` |
| wheel static asset check | wheel 包含 `ctxpress/web/static/dist/index.html`、JS 与 CSS |

每个 release candidate 都应刷新这组检查：

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
cd frontend && npm run typecheck
cd frontend && npm run build
.venv/bin/hatch build
```
