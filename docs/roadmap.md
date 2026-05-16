# ctxpress Roadmap

> 滚动更新。每个 Phase 完成时回顾，按真实使用数据调整下一阶段。
>
> **2026-05-04 重大修订**：基于 Phase 1 落地体验，把产品形态从"自动压缩
> 工具"演化为"上下文 IDE"。原 anti-roadmap 中的"❌ Web Dashboard"作废，
> Web UI 转为正式形态；新增 HITL（人在回路）模式作为差异化点；多 level
> 块抽象前置进入 Phase 3。原 Phase 2/3/4 全部重新洗牌。修订理由详见
> [`00-vision.md` § 二](00-vision.md)。
>
> **2026-05-16 TUI/Assembly note**：当前 Rich TUI 已具备 core block-by-block
> Assembly Editor：depth、pin/unpin、omit/restore、draft preview、edited release
> 已落地。Phase 4 之后的主线应转向 episode-level 编辑、semantic feedback、
> save/stage recipe 与 cache planner workflow，详见
> [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md)。

---

## Phase 1 · v0.1.0 ✅ — Proxy 拦截 + TUI 监控（已交付）

**主题**：先看清，不改动。

- ✅ Anthropic + OpenAI Chat 透明代理
- ✅ 流式 SSE 字节级透传
- ✅ 多会话识别
- ✅ TUI 实时展示当前轮上下文构成、cache 命中、历史轮列表
- ✅ Inspector 深度查看

**交付状态**：~2.8K LOC，9 commits。详见
[`rfc/0001-phase1-proxy-monitor.md`](rfc/0001-phase1-proxy-monitor.md)。

**Phase 1 暴露的痛点**（驱动 Phase 1.5 的修订）：

- TUI 的 widget 生命周期 bug 反复出现（5 个 commit 都在修），且 Textual
  做不出"按 token 数大小可视化的可拖拽块"——后续 HITL 必需的 2D 鼠标
  交互在终端里没有合理实现路径；
- 用户主诉"对每轮完整上下文的展示不够清晰"，可视化清晰度优先级高于
  原"TUI 优先"原则。

---

## Phase 1.5 · v0.1.5 ✅ Delivered — TUI → Web UI 切换 + SQLite 持久化

**主题**：把可视化基座从 TUI 换成 Web UI，**不引入新功能**。

- 移除 `ctxpress/tui/`（1.2K LOC），保留一个 60 行的 `--status` 文字
  状态行作为 `ctxpress proxy` 子命令的可选输出（仅显示监听端口、活跃
  会话数、上一轮 token 数）；
- 在 FastAPI 上加 `/_ui/*` 静态文件路由 + `/_api/*` REST + `/_ws/events`
  WebSocket；前端预构建静态文件随 wheel 发布（用户**不需要 Node**）；
- 前端栈：**React + TypeScript + Vite + Tailwind + Zustand**
  （dnd-kit 留给 Phase 2+ 拖拽编辑器；技术决策记录见
  [`rfc/0002-phase1.5-web-ui-transition.md`](rfc/0002-phase1.5-web-ui-transition.md)）；
- 前端 read-only 重现 Phase 1 TUI 的全部信息：budget bar、composition
  4 段、turn list、inspector 模态；
- **SQLite 持久化**全部事件 + Layer 0 原始内容（messages + tool outputs），
  opt-in 启用后跨重启可恢复。

**详见** [`rfc/0002-phase1.5-web-ui-transition.md`](rfc/0002-phase1.5-web-ui-transition.md)。

**交付状态**：v0.1.5 M9-M14 已完成；观测准确性、UI 地基刷新、session
collision 修复、Inspector polish、conversation grouping、subagent lineage 与
delete conversation 已落地；release-grade verification 已完成。Phase 2 开工前
只保留文档签收与必要 bugfix。发布级收尾详见
[`archive/releases/phase1.5-retro-release-checklist.md`](archive/releases/phase1.5-retro-release-checklist.md)。

**进入 Phase 2 前已完成的收尾工作**：

- **M9: Observability Accuracy + Full Context Inspector** — 彻底校准
  context-window、usage/cache token 语义，修正 OpenAI-compatible / DeepSeek
  cache hit/miss 计算，Inspector 必须无遗漏展示完整 system、tools、
  messages、raw JSON。
- **M10: UI Foundation Refresh** — 基于 [`archive/design/DESIGN-x.ai.md`](archive/design/DESIGN-x.ai.md)
  的暗色工程美学重构 Web UI 信息架构和视觉地基，让当前完整上下文信息清晰、
  直观、美观地呈现，并为 Phase 2 recipe workspace 留出位置。
- **M11: Session Classification + Auxiliary Request Collision Fix** — 修复
  OpenCode/DeepSeek no-tools multi-user 辅助请求因固定第一条 user 模板导致的
  session collision，确保 turn 归属正确。
- **M12: Inspector + Context Metrics UI Polish** — SYSTEM/TOOLS 默认折叠与展开、
  移除 Inspector Cache、补充 REQUEST metadata、session 开始时间与
  Composition/Cache tooltip。
- **M13: Conversation Grouping + Session Rail Cleanup** — 保留底层 sessions，
  但在 UI 层把同一次 OpenCode/DeepSeek 对话的 main-answer session 与
  title/meta auxiliary sessions 归成一个 conversation，左侧列表默认不再平铺
  title/meta session。
- **M14: Conversation Lineage + Delete Conversation** — 识别 OpenCode/DeepSeek
  `task` / subagent 派生关系，把 child sessions 归入 parent conversation；
  同时提供删除本地 conversation 观测记录的能力，避免测试数据长期堆积。

详见 [`archive/phases/phase1.5-polish-plan.md`](archive/phases/phase1.5-polish-plan.md)。Phase 1.5 已完成
release verification 与 checklist 签收，并作为 Phase 2 的持久化地基。

---

## Phase 2 · v0.2.0 ✅ Beta Delivered — Context Recipe 抽象 + 语义块分组 + HITL beta

**主题**：把"recipe"作为核心抽象立起来，HITL 模式跑通最小闭环。

> **重要警告**：v0.2.0 是工程地基版本，**不要**对外宣发"HITL 上线"——
> 没有 LLM 摘要（L2）支持，HITL 在 100K+ 大上下文下不可用。真正的
> 产品发布会在 Phase 3 v0.3.0。v0.2.0 的目标受众是早期反馈用户。

**交付状态（2026-05-09）**：M1-M9 已完成，当前作为 v0.2.0 beta foundation。
本阶段完成了 recipe/atom/compact view、preview/apply/auto proposal、HITL
hold-next/editor/release、buffered + streaming rewrite E2E、recipe persistence、
timeout/fallback/upstream error/client disconnect cleanup 与 beta release notes。
Codex 已完成本地非消耗式客户端检测；真实 OpenCode/DeepSeek 与 Claude Code
付费 API smoke 需要用户显式授权后手动执行。详见
[`archive/releases/phase2-beta-release-notes.md`](archive/releases/phase2-beta-release-notes.md)。

### 核心交付

- **`context recipe` 数据模型**：声明式的"这一轮该装什么"配方
  （`{atom_id: level}` 映射 + 操作类型）；recipe 仅引用 `atom_id`
  ——这是承重墙，详见 [`01-architecture.md` § 3.1](01-architecture.md#31-块的双层模型atom--segment)；
- **`apply(payload, recipe) → rewritten_payload`** 函数：两模式共享的
  payload 重写引擎；
- **Atom 规则分组**：基于 tool 名 / role / 内容指纹将连续 turns 归为
  `atom`，每个 atom 有 request-local 稳定 ID 与跨 request 可比的内容哈希；
- **Compact view（伪 segments）**：规则版视觉折叠层，把连续同类型
  atoms 合并展示，0 LLM 成本——给 Phase 2 beta 用户从"30 个 atom 刷屏"
  降到"~10 个折叠组"。Phase 3 会用真 LLM segments 替换；
- **L0 / L1 / L4 三级 level**（暂不含 LLM 摘要 L2，留给 Phase 3）；
- **HITL hold-and-release 机制**：proxy 暂停请求，Anthropic / OpenAI
  SSE `ping` 事件保活客户端连接；用户在 Web UI 拖拽编辑后放行；超时
  （默认 180s，可配置 `hitl.hold_timeout_seconds`）回退到 auto 模式
  自动放行；
- **Persistence gate**：HITL / auto rewrite 必须要求 SQLite persistence 启用，
  以满足原始 Layer 0 可恢复；transparent / read-only atoms 仍可在 memory-only
  模式下运行；
- **HITL 触发**：双轨——阈值（默认 ≥70% 窗口占用）+ Web UI 上"hold next"
  一键按钮；
- **CC 端通知**：双轨——浏览器 Notification API（主）+ SSE 流头部插入
  一行文本（保底，仅 HITL 命中时）；
- **Auto 模式（最小版）**：仅做 cache-friendly 重写——保护 system/tools
  稳定前缀，不 reorder，超过阈值时把较旧的历史 atom 降级为 L4 stub，完全
  不调 LLM，0 用户成本。

**详见** [`rfc/0003-phase2-context-recipe-foundation.md`](rfc/0003-phase2-context-recipe-foundation.md)。

**施工顺序修订**：Phase 2 第一个 milestone 只做 config/schema/model skeleton
与 persistence gate；随后先做 read-only atoms / compact view / recipe dry-run，
再接 proxy hold 和 HITL editor。不要一上来做拖拽或 payload rewrite。

**已锁定施工约束（2026-05-07）**：

- HITL / auto rewrite 缺 SQLite persistence 时启动时报错；
- M6 第一版 "hold next" 使用 global one-shot，但后端必须保留 `HoldTarget`
  抽象，后续可升级为 conversation-scoped；
- M7 先用 level toggles / segmented controls 跑通 HITL 闭环，但
  Atom/CompactGroup 数据模型与组件边界必须支持后续拖拽式“搭积木”交互。

**代码量记录**：Phase 2 施工中用户已明确“以完成完整功能为主，暂且先不考虑
代码数量”。LOC budget 作为 Phase 3 开工前的整理债务保留，不阻塞 v0.2.0 beta。

### Phase 2 不做的事

- ❌ LLM 摘要（L2）→ Phase 3；
- ❌ LLM 语义分段（真正的 segments）→ Phase 3；Phase 2 只用规则版
  compact view 占位；
- ❌ cache breakpoint 可视化 → Phase 3；
- ❌ 跨会话标签 / 检索 → Phase 4；
- ❌ recipe 模板库 / 复用 → Phase 4；
- ❌ 用户手动合并/拆分 segment → Phase 4（先看 LLM 自动分段质量）。

---

## Phase 3 · v0.3.0 — 多 level 块 + LLM 摘要 + LLM 语义分段 + Cache 可视化（**产品发布版**）

**主题**：让 HITL 在真实 100K+ 大会话下"好用"——这是 ctxpress 的产品
发布会版本，HackerNews / Reddit 公开宣发以此为锚。

**当前状态（2026-05-10）**：Phase 3 M0-M12 已施工到 v0.3.0 release-ready。
L2 summary、LLM semantic segments、cache warning、auto with cached L2 与
legacy Web UI HITL editor polish 已完成；100K+ synthetic benchmark 与用户授权的
OpenCode/DeepSeek 真实付费 smoke 已通过。

### 核心交付

- **L2 摘要（LLM）**：在用户提供的 API key 上做语义摘要；策略 = **eager
  混合**：window > 50% 时后台预生成关闭 atom 的摘要；用户首次开 HITL 时
  如未生成完则按需补；结果**永久缓存**（content hash → summary）；
  优先压最旧、cache 已 miss 的 atom 以省成本；
- **LLM 语义分段（Segments）**：把 atoms 增量聚合为有主题标签的语义段；
  策略 = **每 5 turn 增量 + HITL 触发时同步补齐**；segment 数量由 LLM
  自由发挥（不硬约束 N）；持久化到 SQLite；LLM 不可用时**优雅退化为
  Phase 2 compact view**——recipe 编辑功能完全不受影响；
- **多 level UI 控制（legacy Web UI）**：每个 atom 带 L0/L1/L2/L3/L4
  五档切换器；HITL 编辑器按 segment 折叠展示，逐 atom 调 level；
- **Cache 经济学可视化**：**只标"会破坏 cache 的操作"**——把 recipe
  操作分为前缀保留型（safe）和前缀破坏型（warning）；前者无视觉提示，
  后者在切换 level 时实时显示"这一改会 bust 142K cache，预估增加 $0.42"；
  recipe 提议算法默认仅采用前缀保留型操作；
- **Auto 模式完整版**：双阈值触发（70% soft 异步预压 / 85% hard 同步
  阻塞），可配置是否使用 L2 摘要；
- **HITL GA UX 打磨**：编辑器 undo/redo、recipe 草稿保存、键盘快捷键、
  无障碍。

**详见** [`rfc/0004-phase3-multilevel-hitl-ga.md`](rfc/0004-phase3-multilevel-hitl-ga.md)。
开工审阅与 milestone 细节见
[`archive/phases/phase3-kickoff-review.md`](archive/phases/phase3-kickoff-review.md)，release 证据见
[`archive/releases/phase3-v0.3.0-release-notes.md`](archive/releases/phase3-v0.3.0-release-notes.md)。

**代码量复盘（2026-05-10）**：`ctxpress/**/*.py` 约 9.0K LOC。最大文件是
`web/routes.py`、`proxy/server.py`、`store/sqlite.py`。Phase 3 release
不做职责拆分；Phase 4 前应安排一次专门的 post-release
maintenance refactor。

---

## Phase 4 · v0.4.0 — Recipe 模板库 + 跨会话记忆

**主题**：让用户能复用自己的 recipe 经验，跨会话沉淀。

候选功能（按 ROI 排序，最终入选取决于 Phase 3 收集的真实数据）：

- **Recipe 模板**：用户可保存当前 recipe 为命名模板，下次相似上下文一键
  应用；
- **手动 segment 编辑**：用户可手动合并 / 拆分 / 重命名 LLM 生成的 segment；
  含 `manual_locked` 持久化标记，避免后续自动重算覆盖用户编辑；
- **跨会话标签 + 检索**：参考 virtual-context 的"标签 + 3-signal 检索"
  思路精简实现——关键词级 tagger（不引入 embedding，零 torch 依赖）+
  SQLite FTS5 全文检索 + 简化版 RRF；
- **跨会话 attach**（参考 VC 的 VCATTACH，但简化）：从历史会话 pin 关键
  atom 到当前会话；
- **Auto 模式策略库**：内置几种典型 auto 策略（e.g. "agressive-stub"
  / "conservative-stub" / "summary-only"）供用户选择。

> Embedding 增强作为可选包：`pip install ctxpress[embedding]`，使用外部
> API（OpenAI / Voyage）而非本地 torch。

---

## Phase 5 · v1.0.0 — 稳定 + 生态

**主题**：API 稳定承诺、文档、样例、benchmark。

- 稳定的 plugin 接口（custom format、custom block grouper、custom level
  generator、custom cache scorer）；
- 完整的用户文档站点；
- 与 mem0、virtual-context 的对照 benchmark；
- 第三方集成示例（Cursor、Cline、OpenInterpreter 等）。

---

## 永远不做（Anti-Roadmap）

- ~~❌ Web Dashboard~~ — **2026-05-04 该条作废**，Web UI 已转为正式形态。
- ❌ 多 worker / 分布式（让 virtual-context 干这个）
- ❌ 托管 SaaS
- ❌ 绑定特定 Agent 框架（不出 LangChain / CrewAI / Cline / Cursor 适配器）
- ❌ 引入 torch / sentence-transformers / 其他 GB 级依赖
- ❌ Slack / Discord bot 等"应用层"功能
- ❌ 记忆提取 / 事实图谱（mem0 / Zep 的赛道）
- ❌ 用户安装链路要求 Node 工具链——前端必须以预构建静态文件交付
- ❌ 同步等待 LLM 摘要在请求关键路径上（必须 eager 后台生成 + 缓存）

---

## Phase 间依赖关系图

```
1 ✅ ──→ 1.5 ──→ 2 ──→ 3 ──→ 4 ──→ 5
                  │     ↑
                  │     │
                  └─ recipe 抽象已在 2 立起来，3 把 L2 / cache 加上才完整
```

**关键依赖**：
- Phase 1.5 的 SQLite + Layer 0 持久化能力是 Phase 2 HITL 的**硬前置**。
  v0.2.0 已锁定并实现：`auto` / `hitl` rewrite 缺
  `observe.persist.enabled=true` 时拒绝启动，不做 warn 降级；
- Phase 3 的 L2 摘要是 HITL 在大上下文下的**硬前置**——v0.2.0 ↔ v0.3.0
  之间有"已发布但不可用"的间隙，是已知风险，需要在 README 中明确标注
  v0.2.0 的适用范围。
