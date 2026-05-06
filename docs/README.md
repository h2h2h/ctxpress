# ctxpress · docs

> **2026-05-04 重大修订**：项目形态从"自动压缩工具"演化为"上下文 IDE"。
> Web UI 转正、引入 HITL（人在回路）模式、`context recipe` 成为核心抽象。
> 详见 [`00-vision.md` § 二](00-vision.md) 与 [`roadmap.md`](roadmap.md)。

## 文档导航

### 🤖 AI agent 必读

> 不同角色的 agent 有不同的工作章程，**先读对应那份**：
>
> | 文档 | 适用角色 | 用途 |
> |---|---|---|
> | [`AGENT_HANDOVER.md`](AGENT_HANDOVER.md) | 实施 agent（Sonnet 4.6 等） | 必读顺序、铁律、工作流、何时升级、反模式 |
> | [`REVIEWER_HANDOVER.md`](REVIEWER_HANDOVER.md) | 设计审阅 agent（Opus / 后继 reviewer） | 项目理解、当前进度、与 Sonnet 协作模式、review 流程、累积教训 |

### 顶层文档

| 文档 | 用途 |
|---|---|
| [`00-vision.md`](00-vision.md) | 项目愿景、定位、设计哲学、双模式产品形态、不变量 |
| [`01-architecture.md`](01-architecture.md) | 整体架构、模块划分、`context recipe` pipeline、关键技术决策 |
| [`roadmap.md`](roadmap.md) | 路线图（Phase 1 ✅ → Phase 1.5 → 2 → 3 → 4 → 5）+ 永不做清单 |

### RFC 文档

| RFC | 状态 | 主题 |
|---|---|---|
| [`rfc/0001-phase1-proxy-monitor.md`](rfc/0001-phase1-proxy-monitor.md) | ✅ 已交付 | Phase 1：proxy 拦截 + TUI 监控 |
| [`rfc/0002-phase1.5-web-ui-transition.md`](rfc/0002-phase1.5-web-ui-transition.md) | ✅ 已交付 | Phase 1.5：TUI → Web UI + SQLite 持久化 |
| [`rfc/0003-phase2-context-recipe-foundation.md`](rfc/0003-phase2-context-recipe-foundation.md) | 📝 Draft outline | Phase 2：recipe 抽象 + 块分组 + HITL beta |
| [`rfc/0004-phase3-multilevel-hitl-ga.md`](rfc/0004-phase3-multilevel-hitl-ga.md) | 📝 Draft outline | Phase 3：多 level + LLM 摘要 + cache 可视化（**产品发布版**）|

### 调研笔记

| 文档 | 内容 |
|---|---|
| [`research/virtual-context-comparison.md`](research/virtual-context-comparison.md) | 与 virtual-context 的对照笔记 |
| [`research/client-integration.md`](research/client-integration.md) | Claude Code / OpenCode 接入调研 |

> 完整 virtual-context 调研资料在 `~/repo-analyses/virtual-context-20260430/`。

---

## 阅读路径

### 新贡献者第一次读

1. `00-vision.md` — 这个项目想解决什么问题、为什么是 Proxy + 双模式
2. `roadmap.md` — 整体节奏；当前在哪一阶段
3. `01-architecture.md` — 全局架构与模块边界
4. `rfc/0002-phase1.5-web-ui-transition.md` — 下一步具体在做什么
5. （按需）`rfc/0001-phase1-proxy-monitor.md` — 已交付 Phase 1 的细节

### 实施 agent 第一次读

1. `AGENT_HANDOVER.md` — 角色定位、铁律、工作流（**必读，跳过会出事**）
2. `00-vision.md` § 三、§ 六 — 项目级铁律与不变量
3. `roadmap.md` — 当前阶段
4. `rfc/0002-phase1.5-web-ui-transition.md` — 当前要实施的 RFC（含每个 milestone 的"完成定义"）
5. `01-architecture.md` — 模块边界
6. 按 `AGENT_HANDOVER.md` 的工作流 + RFC 0002 的 milestone 顺序推进

### 想理解 HITL 差异化点

1. `00-vision.md` § 二（双模式产品形态、多 level 块）
2. `01-architecture.md` § 三（`context recipe` 抽象）
3. `rfc/0003-phase2-context-recipe-foundation.md`（HITL hold-and-release）
4. `rfc/0004-phase3-multilevel-hitl-ga.md`（多 level + cache 经济学）

### 想理解项目的"边界 / 永不做"

1. `00-vision.md` § 三（铁律 + 反铁律）
2. `00-vision.md` § 六（项目级不变量）
3. `roadmap.md` § 永远不做（Anti-Roadmap）

### 想做技术对照

1. `research/virtual-context-comparison.md`
2. `01-architecture.md` § 七（与 virtual-context 的架构差异）
3. `rfc/0004-phase3-multilevel-hitl-ga.md` § 1（产品发布对照）

---

## 当前状态速览

- **Phase 1 v0.1.0** ✅ 已交付（~2.8K LOC，9 commits，Phase 1 RFC 全部成功标准达成）
- **Phase 1.5 v0.1.5** ✅ 已交付——TUI 移除、Web UI 接入、SQLite 持久化（opt-in）
- **Phase 2 v0.2.0** 📐 outline 已锁定——recipe 抽象 + HITL beta（尚未开始）
- **Phase 3 v0.3.0** 📐 outline 已锁定——产品发布版（尚未开始）
