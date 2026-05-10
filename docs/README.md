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
| [`phase2-beta-release-notes.md`](phase2-beta-release-notes.md) | Phase 2 v0.2.0 beta 交付说明、边界、真实客户端 smoke 状态与手动验证清单 |
| [`phase3-v0.3.0-release-notes.md`](phase3-v0.3.0-release-notes.md) | Phase 3 v0.3.0 release notes、100K+ synthetic benchmark、真实客户端 smoke evidence |
| [`product-function-guide.md`](product-function-guide.md) | 当前产品功能详解、UI 区域说明、HITL/L2/Compare/Inspector 手测指南与反馈模板 |
| [`phase3-kickoff-review.md`](phase3-kickoff-review.md) | Phase 3 开工前方向审阅、风险收口、M0-M12 施工切分与待拍板问题 |
| [`hitl-rewrite-visibility-fix-plan.md`](hitl-rewrite-visibility-fix-plan.md) | HITL release 后 Original / Rewritten context 可视化缺口的修复方案 |
| [`phase1.5-retro-release-checklist.md`](phase1.5-retro-release-checklist.md) | Phase 1.5 收官复盘、当前能力、启动体验路径、release checklist |
| [`phase1.5-polish-plan.md`](phase1.5-polish-plan.md) | Phase 1.5 收尾 M9-M14：token 准确性、完整 Inspector、UI 地基、session 修复、UI polish、conversation grouping、subagent lineage 与删除 conversation |

### RFC 文档

| RFC | 状态 | 主题 |
|---|---|---|
| [`rfc/0001-phase1-proxy-monitor.md`](rfc/0001-phase1-proxy-monitor.md) | ✅ 已交付 | Phase 1：proxy 拦截 + TUI 监控 |
| [`rfc/0002-phase1.5-web-ui-transition.md`](rfc/0002-phase1.5-web-ui-transition.md) | ✅ 已交付 | Phase 1.5：TUI → Web UI + SQLite 持久化 |
| [`rfc/0003-phase2-context-recipe-foundation.md`](rfc/0003-phase2-context-recipe-foundation.md) | ✅ Beta delivered | Phase 2：recipe 抽象 + 块分组 + HITL beta |
| [`rfc/0004-phase3-multilevel-hitl-ga.md`](rfc/0004-phase3-multilevel-hitl-ga.md) | 🚧 RC implemented | Phase 3：多 level + LLM 摘要 + cache 可视化（**产品发布版**）|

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
4. `phase2-beta-release-notes.md` — 当前 v0.2.0 能做到什么、哪些真实 smoke 尚需手动触发
5. `phase1.5-retro-release-checklist.md` — v0.1.5 收官复盘与迁移背景
6. `rfc/0003-phase2-context-recipe-foundation.md` — Phase 2 设计与已落地边界
7. （按需）`rfc/0002-phase1.5-web-ui-transition.md` — Web UI 切换设计细节与 M9-M14 收尾里程碑

### 实施 agent 第一次读

1. `AGENT_HANDOVER.md` — 角色定位、铁律、工作流（**必读，跳过会出事**）
2. `00-vision.md` § 三、§ 六 — 项目级铁律与不变量
3. `roadmap.md` — 当前阶段
4. `phase2-beta-release-notes.md` — 当前 release 状态、边界与 smoke 记录
5. `rfc/0003-phase2-context-recipe-foundation.md` — Phase 2 已落地设计与剩余边界
6. `phase1.5-retro-release-checklist.md` — v0.1.5 收官复盘与迁移背景
7. `01-architecture.md` — 模块边界
8. 按 `AGENT_HANDOVER.md` 的工作流推进，不要自动跨入 Phase 3

### 想理解 HITL 差异化点

0. `product-function-guide.md`（当前产品功能、UI 操作与手动验证路径）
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
- **Phase 1.5 v0.1.5** ✅ M9-M14 与 release verification 已完成——TUI 移除、Web UI 接入、SQLite 持久化（opt-in）、token/Inspector/UI polish、session 串台修复、conversation grouping、subagent lineage 与删除 conversation
- **Phase 2 v0.2.0** ✅ beta delivered——recipe 抽象、atoms/compact view、HITL hold/release、streaming keepalive、rewrite persistence 与 release docs 已完成；真实付费客户端 smoke 需用户显式触发
- **Phase 3 v0.3.0** ✅ release-ready——L2 summary、semantic segments、cache warning、auto with L2、HITL GA editor polish、100K+ synthetic benchmark 与用户授权 DeepSeek/OpenCode 真实 smoke 已完成
