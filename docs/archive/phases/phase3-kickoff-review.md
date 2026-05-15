# Phase 3 Kickoff Review & Construction Plan

> 日期：2026-05-10
> 状态：Phase 3 开工前方向审阅 + 施工切分
> 基线提交：`c8b6881 fix(hitl): show applied rewrites in inspector`

---

## 1. 当前状态判断

Phase 2 的方向没有跑偏。当前 `main` 已经具备 Phase 3 需要的承重地基：

- 默认 transparent 路径仍是 byte-identical；
- auto / HITL rewrite 已由 persistence gate 保护，缺 SQLite 时启动报错；
- recipe 的承重单位仍是 `atom_id`，不是 compact group 或未来的 segment；
- `L2_SUMMARY` 已在模型里预留，但当前 apply/preview 路径明确拒绝它；
- manual hold-next、streaming keepalive、release/timeout/cancel、recipe persistence、
  Inspector Original/Rewritten 可见性已经落地；
- Phase 2 compact view 只是 Phase 3 LLM segments 的占位视图，未污染 recipe 模型。

也就是说，Phase 3 不需要重写 Phase 2 的抽象。它应该沿着同一条线补上：

1. L2 summary 的生成、缓存、应用；
2. LLM-derived segments 的展示层；
3. cache 破坏风险的可观测性；
4. HITL editor 的 GA 交互 polish。

## 2. 需要收口的偏差与风险

### 2.1 RFC0004 对 reorder/drop 的表述不一致

RFC0004 一处说 Phase 3 HITL editor 只暴露 `SET_LEVEL`，另一处又说 Phase 3
会把 reorder/drop 开放给 auto 模式。这会把实施方向带偏。

**收口决定**：Phase 3 只实现 `SET_LEVEL` + pin / reset / undo 这类围绕 level
的操作。`RecipeOp.REORDER` / `DROP` 仍只是模型预留，不在 Phase 3 UI 或 auto
proposal 中启用。用户手动合并/拆分 segment、reorder/drop、recipe 模板统一留
给 Phase 4。

### 2.2 L0 / L4 当前区分度偏弱

Phase 2 里：

- L0 = `[ctxpress metadata: atom=..., kind=..., tokens=..., hash=...]`
- L4 = `[ctxpress stub: atom=..., tokens=..., hash=...]`

二者都不保留正文，实际差异主要是 `kind` 与文案。Phase 3 引入 L2 时，应顺手把
level 心智模型固定下来：

| Level | Phase 3 产品语义 |
|---|---|
| L0 | 结构化 metadata：kind、token、hash，以及可零成本提取的工具名/路径/计数 |
| L1 | preview：L0 + 截断预览 / L1 rule summary |
| L2 | LLM summary：稳定缓存的语义摘要 |
| L3 | full：Layer 0 原文 |
| L4 | tombstone stub：只保留可审计占位 |

**收口决定**：M1/M4 设计 L2 apply 时同步明确 L0/L4 replacement contract，
但不要为了美化 L0 引入 LLM 调用。

### 2.3 Python LOC 已超过历史 5K 红线

当前 `ctxpress/**/*.py` 粗略统计约 6.8K 行。用户已在 Phase 2 明确“以完成完整功能为主，
暂且先不考虑代码数量”，因此这不是 Phase 3 的启动阻塞项。

但 Phase 3 不能继续无限扩张。后续 milestone 要遵守：

- 不新增重依赖；
- LLM provider 走已有 `httpx`；
- 新模块优先纯函数、可单测；
- 每个 milestone 都记录净增文件与风险；
- Phase 3 release 前做一次 code size review，决定是否拆分 `web/routes.py`、
  `proxy/server.py`、`store/sqlite.py`。

### 2.4 Summary cache 不宜默认拆成第二个 SQLite

RFC0004 outline 曾写 `cache_path: ~/.ctxpress/summaries.db`。Phase 2 已经把
rewrite safety 建在 `~/.ctxpress/store.db` 上，再引入第二个数据库会增加备份、
迁移、锁和配置复杂度。

**建议收口**：Phase 3 M1 使用同一个 SQLite store，做 schema v3：

- `summary_cache`
- `segments`
- `segment_atoms`
- 后续如确有跨项目共享需求，再加可选外部 cache path。

### 2.5 “开 HITL 后 <2s 每个 atom 都有摘要”需要现实化

真实 LLM 调用受网络、provider、预算影响。更可验收的标准是：

- 已 warm 的 summary 在 <2s 内展示；
- 未 warm 的 atom 显示 loading/queued/error；
- 用户不必等待所有 L2 生成完成也能 release；
- 对缺 summary 的 atom，L2 选项禁用或 release 前被明确降级；
- LLM 不可用时完整退化为 Phase 2 的 L0/L1/L3/L4。

## 3. Phase 3 产品合同

Phase 3 的用户体验目标不是“自动替用户压缩”，而是：

> 用户在 100K+ 上下文里打开 HITL 后，能快速看懂历史内容的语义结构，选择哪些保留、
> 哪些摘要、哪些 stub，并清楚知道这些选择对 token 和 prompt cache 的影响。

### 必须成立

- Original Layer 0 永远可恢复；
- summary / segment 都是派生数据，失败时不影响原始请求与 recipe；
- recipe 仍然只引用 atom；
- L2 是 opt-in 成本能力，默认不悄悄花钱；
- auto 模式默认只做 cache-friendly 的 safe 操作；
- cache warning 是可观测能力，不是阻塞用户的强制策略；
- cache warning 需要覆盖 Anthropic 与 OpenAI-compatible/DeepSeek：Anthropic
  用 `cache_control` 做高置信度判断，OpenAI-compatible 用 provider usage /
  historical cache-hit 信号做 best-effort 提示，并在 UI 标明置信度。

### Phase 3 不做

- 不做跨会话检索 / memory；
- 不做用户手动编辑 segment 边界；
- 不启用 reorder/drop；
- 不引入 embedding、torch、PostgreSQL、Redis；
- 不要求客户端 SDK 或插件改代码。

## 4. Milestone 切分

### M0 — Contract Lock + Schema/Config Plan

目标：把 Phase 3 的接口、配置、迁移和失败语义写死，避免后续 Agent 自由发挥。

交付：

- 更新 RFC0004 状态与 milestone；
- 明确 summary/segment 使用同一个 SQLite store schema v3；
- 明确 L2 缺 summary 时的 API 行为；
- 明确 provider 配置字段；
- 明确 cache warning 只针对实际会破坏 prompt cache 的 SET_LEVEL；
- 不写 runtime feature。

验收：

- 文档能直接给实施 Agent 生成 M1 prompt；
- 不需要新增依赖；
- `git status` 清楚，docs link 正确。

### M1 — Summary Cache Schema + Domain Model

目标：先有可持久化、可测试、零网络的 L2 summary 地基。

交付：

- SQLite schema v3：`summary_cache`；
- store API：`get_summary(content_hash, model_key)`、`write_summary(...)`；
- summary domain model；
- fake/static summary provider 用于测试；
- config skeleton：`blocks.summary.*`；
- 不接真实 LLM，不改 proxy hot path。

验收：

- migration 从旧 `store.db` 无损升级；
- same content hash 命中 cache；
- budget/config validation 有单测；
- transparent mode 行为不变。

### M2 — Real Summary Provider + Budget Guard

目标：接入真实 LLM summary，但严格隔离成本和失败。

交付：

- provider protocol；
- Anthropic 与 OpenAI-compatible/DeepSeek 两类真实 provider 实现，使用现有
  `httpx`，不引入 provider SDK；
- env API key 读取；
- timeout、concurrency、daily budget；
- provider 失败时写可观测 event/log，不影响请求；
- summary prompt templates。

验收：

- 单测用 mock transport，不打真实网络；
- API key 缺失时不报 fatal，L2 只显示 unavailable；
- eager path 不超过配置 budget；daily budget 超限后停止 eager，但允许用户
  在 HITL 中显式 on-demand 触发；
- on-demand HITL 可以触发补齐，但不会阻塞 release。

### M3 — Eager + On-demand Summary Scheduler

目标：让 summary 进入真实生命周期，但仍不应用到 rewritten payload。

交付：

- RequestEnd 后按 window ratio 判断是否排队；
- 最近 N 个 protected atoms 不 eager；
- HITL pending 打开时按需补齐；
- pending detail API 返回 per-atom summary status；
- websocket 推送 summary status update。

验收：

- summary job 不重复排队；
- ctxpress 重启后 cache 命中；
- provider timeout 后 UI 显示 error/unavailable；
- release 不等待 summary job。

### M4 — L2 Apply + Preview API

目标：让 L2 成为 recipe 可用 level。

交付：

- `apply_recipe()` 支持 `Level.L2_SUMMARY`；
- 对有 summary 的 atom 输出 `[ctxpress summary: ...]` + summary text；
- 对无 summary 的 L2 请求返回 validation error，不静默降级；
- `available_levels` 根据 summary availability/config 返回；
- preview/apply diff 计算 L2 rewritten tokens；
- HITL release 持久化真实 L2 apply result。

验收：

- Anthropic/OpenAI rewritten payload synthetic tests；
- protected atoms 仍不能降级；
- missing summary 行为有 API/UI 测试；
- fallback transparent 不伪装为 applied。

### M5 — Segment Schema + Deterministic Fallback Segments

目标：为 LLM segments 建持久化和 API 形状，先用确定性 fallback 填通 UI。

交付：

- SQLite schema v3：`segments`、`segment_atoms`；
- Segment domain model；
- workspace/pending API 返回 `view_mode=compact|segment`；
- fallback segments 从 CompactGroup 派生；
- recipe 仍只提交 atom levels。

验收：

- segment 重算不改变 saved recipe；
- compact fallback 与 Phase 2 UI 能力等价；
- API tests 覆盖 no segment / stale segment。

### M6 — LLM Segmenter

目标：在不影响 recipe 的前提下提供主题化 segments。

交付：

- full segmentation；
- incremental segmentation；
- HITL 触发时补齐；
- label 稳定策略：默认不重命名 existing label；
- parse/validation/fallback。

验收：

- LLM 输出缺 atom / 重复 atom 时安全回退；
- 每个 atom 最多属于一个 segment；
- current user atom 自成 protected segment；
- provider 不可用时回到 compact。

### M7 — HITL Editor Segment View + Five-level Controls

目标：把 Phase 3 的可理解性带到 UI。

交付：

- Pending editor 默认按 segment 展示；
- L0/L1/L2/L3/L4 五档控制；
- L2 loading/disabled/error 状态；
- Show original / Compare with original；
- segment unavailable info banner；
- 小屏响应式布局。

验收：

- 100K+ synthetic pending 不因 DOM 过多卡死；
- keyboard/focus 基础可用；
- Original/Rewritten Inspector 仍正确。

### M8 — Cache Frontier Analyzer

目标：先算清楚哪些操作会破坏 cache，再做 UI。

交付：

- `recipe/cache.py`；
- 从 raw payload + cache_control + atom positions 推导 cache frontier；
- 对 `SET_LEVEL` 分类 safe / breaking / unknown；
- Anthropic：基于 `cache_control` / cache breakpoint 做高置信度判断；
- OpenAI-compatible/DeepSeek：基于已有 usage cache fields、同 conversation
  最近 cache-hit 记录、atom token position 做 best-effort 判断；
- model price registry 初版；
- 估算 invalidated cached tokens 和增量成本，并返回 confidence：
  `high | medium | low | unknown`。

验收：

- Anthropic cache_control system/tools/messages cases；
- OpenAI-compatible/DeepSeek cache-hit history cases；没有任何 cache 信号时才返回
  unknown，不乱报高置信度 warning；
- auto proposal 默认只选 safe 操作。

### M9 — Cache Warning UI

目标：把 M8 的风险变成用户能看懂的反馈。

交付：

- Pending editor 中 breaking 操作 banner；
- cost estimate；
- confidence label；OpenAI-compatible/DeepSeek best-effort 提示必须明确标注
  estimate / lower-confidence；
- acknowledge flow；
- safe 操作无额外提示；
- unknown 状态轻量显示，不吓用户。

验收：

- 用户切 L2/L4 时能看到是否破坏 cache；
- Anthropic 与 OpenAI-compatible/DeepSeek 都有提示路径；
- release payload 不因 warning 逻辑改变；
- warning 状态有前端测试。

### M10 — Auto Mode With L2

目标：让 auto 模式可选使用 summary，但仍保持保守。

交付：

- `auto.allow_l2_summary` 生效；
- soft threshold 只排队预压；
- hard threshold 可用已缓存 L2，同步等待有严格 timeout；
- L2 不可用时回到 L4/L1；
- auto 永不做 cache-breaking 操作。

验收：

- 无 API key 时 auto 行为与 Phase 2 兼容；
- 有 cached summary 时 auto rewritten body 使用 L2；
- timeout 不阻塞用户请求。

### M11 — HITL GA UX Polish

目标：把编辑器从 beta 控件打磨到发布体验。

交付：

- undo/redo；
- keyboard shortcuts；
- draft autosave；
- reset to proposed；
- accessible labels；
- notification polish。

验收：

- 键盘可完成基本编辑与 release；
- 刷新页面不丢本地 draft；
- cancel/timeout/release 状态清晰。

### M12 — Real Client Smoke + Release Docs

目标：v0.3.0 发布候选。

交付：

- OpenCode/DeepSeek 手动 smoke checklist；
- Claude Code / Anthropic 手动 smoke checklist；
- 100K+ synthetic benchmark；
- release notes；
- README / quickstart 更新；
- demo script 草案。

验收：

- full pytest/typecheck/build；
- 至少一条真实用户授权 smoke；
- 文档明确成本、隐私、fallback 和 opt-in rewrite 边界。

## 5. 当前需要用户拍板的问题

这些问题不阻塞 M0/M1，但会阻塞 M2/M4 之后的真实功能：

1. **第一版真实 summarizer provider**
   决定：Anthropic 与 OpenAI-compatible/DeepSeek 都支持。接口仍保持
   provider-agnostic，M2 使用 mock transport 覆盖两类协议，不打真实网络。

2. **daily budget 超限行为**
   决定：停止 eager，但 HITL on-demand 允许用户显式触发。

3. **L2 release 时缺 summary 的语义**
   选项：release 失败、自动降级 L1、自动降级 L4。
   建议：UI 禁用缺 summary 的 L2；后端若收到非法 L2 则返回 validation error，
   不静默降级，避免用户误以为发出了 summary。

4. **summary cache 是否跨项目共享**
   选项：默认同 `store.db`、默认全局 `summaries.db`、可配置双模式。
   建议：Phase 3 默认同 `store.db`；跨项目共享留给后续。

5. **cache warning 的 provider 范围**
   决定：Anthropic 与 OpenAI-compatible/DeepSeek 第一版都做提示。Anthropic
   基于 `cache_control` 做高置信度提示；OpenAI-compatible/DeepSeek 基于
   provider usage cache fields / historical cache-hit 信号做 best-effort 提示，
   UI 必须标明置信度，不能把 heuristic 伪装成确定事实。

## 6. 建议下一步

先执行 Phase 3 M0：把 RFC0004、roadmap、handover 和 config/schema contract
整理到“可直接发给实施 Agent”的状态。M0 完成后，再把 M1 交给新 Agent 实施：
summary cache schema + domain model + fake provider，仍然不碰真实 LLM 调用。
