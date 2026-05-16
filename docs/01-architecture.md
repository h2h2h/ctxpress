# ctxpress 架构总览

> Status: architecture/TUI baseline, updated 2026-05-16.
>
> 本文是 ctxpress 的高层架构地图。冻结的实现契约见
> [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md)；
> 三层架构的详细设计见
> [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md)。
> 组装层“搭积木”编辑器的目标规格见
> [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md)。
> M6 semantic feedback / staged plan contract 见
> [`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md)。
>
> Phase 1-3 RFC 仍可作为历史参考；当它们和 RFC0005 或本文冲突时，以 RFC0005
> 和本文为准。

---

## 1. 产品形态

ctxpress 是一个本地轻量 proxy，用于观测、压缩、组装，并在用户显式开启时
重写 LLM context payload。

它在运行时有三类职责：

```text
Proxy
  接收 Anthropic / OpenAI-compatible 请求，默认保持 transparent 行为，
  并把 provider-valid payload 转发给上游。

Context Engine
  记录 Layer 0 事实，派生可读 context blocks，构建 AssemblyPlan，
  在 rewrite 启用时确定性 materialize rewritten payload。

UI Surfaces
  Web UI 和 TUI 消费同一套 contract。它们不拥有原始事实、block 语义，
  也不负责编译 provider payload。
```

战略架构：

```mermaid
flowchart LR
  Client["Client<br/>Claude Code / OpenCode"] --> Proxy["Proxy Server"]
  Proxy --> Obs["Observation Layer"]
  Obs --> Store["Layer 0 Store<br/>raw payloads + events"]
  Store --> Comp["Compression Layer"]
  Comp --> Blocks["Context Blocks<br/>descriptors + summaries"]
  Blocks --> Asm["Assembly Layer"]
  Asm --> Plan["AssemblyPlan"]
  Plan --> Mat["Materializer"]
  Mat --> Upstream["Upstream LLM Provider"]
  Upstream --> Proxy

  Store --> Api["Read APIs / DTOs"]
  Blocks --> Api
  Plan --> Api
  Api --> Web["Web UI"]
  Api --> Tui["abtop-style TUI"]
```

## 2. 当前模块与目标角色

当前代码已经具备 Phase 2/3 的地基。下一阶段的核心不是推翻现有实现，而是把
模块边界、数据契约和 UI DTO 稳定下来。

```text
ctxpress/
├── proxy/                 # FastAPI proxy, upstream forwarding, SSE, HITL hold
├── observe/               # events, event bus, payload analysis, token estimates
├── blocks/                # 当前 Atom/Segment；目标 ContextBlock/Descriptor
├── recipe/                # Recipe 兼容层，apply/propose/cache
├── store/                 # in-memory index + SQLite Layer 0 / summaries
├── web/                   # 当前 Web UI 的 REST/WS API
├── status_line.py         # legacy 轻量终端状态面板
└── tui/                   # abtop-style Rich TUI + HITL Assembly Editor

frontend/
└── src/                   # 当前 React Web UI
```

| 区域 | 当前实现 | 目标角色 |
|---|---|---|
| `proxy/*` | 请求/响应转发、格式识别、hold-and-release | 只负责 transport 和 orchestration，不拥有 UI 状态。 |
| `observe/*` | Request events、payload analysis、token composition | Observation layer；创建 inspector facts 和 source refs。 |
| `blocks/*` | `Atom`、`CompactGroup`、`Segment`、summaries | Compression layer；创建 ContextBlocks 和 BlockDescriptors。 |
| `recipe/*` | `Recipe`、`apply_recipe`、`propose_recipe`、cache analyzer | Assembly 兼容层；逐步演化到 AssemblyPlan/materializer。 |
| `store/*` | Memory index 和 SQLite | 拥有 Layer 0 raw facts 与 derived artifact storage。 |
| `web/*` | 当前 Web UI 的 REST/WS API | 暴露稳定 DTO，供 Web UI 和 TUI 共用。 |
| `frontend/*` | 当前浏览器 UI | Rich inspection 与 editing surface。 |
| `ctxpress/tui/*` | 尚未存在 | Dense terminal dashboard/review surface，只消费 DTO。 |

## 3. 三层所有权

ctxpress 的上下文系统收束为三层。Auto 和 HITL 共享这三层；区别只在于 human
是否在 materialization 前编辑 draft plan。

### 3.1 Observation

Observation 记录真实发生了什么。

它拥有：

```text
request_id / turn_id / session_id / conversation_id
provider format and model
raw request body and raw response facts
payload composition and token estimates
provider usage and cache hints
SourceRef / SourceSpan
TurnContextInspector 的 wire/composition views
```

Observation 不决定哪些上下文应该压缩或省略。缺失原始数据时，必须显式给出
`raw_request_unavailable`。

### 3.2 Compression

Compression 把 Layer 0 事实变成可读、可追溯的上下文积木。

目标 block 类型：

```text
Atomic Block
  最小稳定 block。尽量贴近 raw source spans，负责保真和 deterministic identity。

Episode Block
  按顺序聚合多个 atomic blocks 的 human-friendly 视图。
  这是 HITL 默认操作单位。

Semantic Block
  摘要、决策、问题、约束、主题等派生语义资产。
  可以和 episode blocks 重叠，但必须保留明确 source refs。
```

Compression 拥有：

```text
ContextBlock
BlockDescriptor
token_cost_by_depth
available_depths
summary_status
provenance and confidence
```

LLM 只能用于可选、预算受控、异步的 semantic enrichment。Deterministic
extraction 必须在没有 LLM 的情况下工作。

### 3.3 Assembly

Assembly 决定一次请求中放入哪些 block，以及每个 block 使用什么 depth。

它拥有：

```text
AssemblyPlan
AssemblyItem
cache policy and cache risk
depth selection
explanation traces
MaterializedPayload
fallback_transparent behavior
```

Materializer 是从 `AssemblyPlan + raw payload` 到 provider-specific payload
的确定性 compiler。它绝不调用 LLM。

## 4. 兼容模型

现有 `Recipe` 保持为兼容层，同时逐步引入 `AssemblyPlan`。

```text
AssemblyPlan
  逻辑层；human-editable；可以引用 episode/semantic 等高层单位。

Recipe
  当前兼容输出；仍然以 atom_id 为 key。

MaterializedPayload
  物理层结果；由 deterministic materializer 编译出的 provider payload。
```

当前不变量：

```text
Recipe.block_levels 的 key 仍然是 atom_id。
```

这意味着 episode/semantic plan 可以面向用户，但在输出 Recipe-compatible 映射
之前，必须解析为 atomic IDs。

## 5. Depth 与 Legacy Level

目标架构优先使用 depth 名称：

| Depth | 含义 | 生成方式 |
|---|---|---|
| `metadata` | 结构化 marker，包含类型、token、hash、source | 规则生成 |
| `preview` | 短预览或 gist | 规则生成 |
| `summary` | 语义摘要 | 可选异步 LLM |
| `full` | 原始完整内容 | Layer 0 raw 恢复 |
| `stub` | 最小可恢复占位符 | 规则生成 |
| `omit` | 本轮不进入 payload | Assembly policy 或用户选择 |

Legacy `Level` 名称继续作为当前 Recipe 兼容层存在：

| Legacy level | Target depth |
|---|---|
| `L0_METADATA` | `metadata` |
| `L1_PREVIEW` | `preview` |
| `L2_SUMMARY` | `summary` |
| `L3_FULL` | `full` |
| `L4_STUB` | `stub` |

`omit` 是目标 AssemblyPlan 的 depth/policy 状态。在兼容层明确支持之前，它不
需要编码成 legacy Recipe level。

## 6. UI Surfaces

ctxpress 可以有多个 UI surface，但后端 contract 只有一套。

### 6.1 Web UI

Web UI 是浏览器 rich surface。它仍然最适合大段 raw context inspection、
复杂 diff 和精细编辑。

### 6.2 TUI

新的 TUI 不是 Phase 1.5 删除的旧 Textual dashboard。它是 abtop-inspired
operational surface，用于监控、快速检查和轻量 HITL 决策。

TUI 规则：

```text
TUI 消费 DTO，不依赖内部 Python dataclasses。
TUI draw/render code 不执行 I/O。
TUI 可以先基于 fixture/demo DTO 开发，再接入 live backend。
TUI 必须显式展示 unavailable/fallback states。
```

当前 TUI 已实现监控、Inspector、episode-level HITL Assembly Editor，以及 M6
semantic feedback/staged plan workflow：用户可以逐块或按 episode 改变 depth、
pin/unpin、omit/restore、预览 draft、编辑 human summary、确认/拒绝 semantic
candidate、保存 recipe、stage/apply/discard staged plan，并 release edited draft plan。

### 6.3 Status Line

`status_line.py` 保留为轻量终端状态辅助。它不是目标 TUI 架构。

## 7. 冻结契约

RFC0005 冻结了 architecture 和 TUI 并行开发需要共享的边界契约：

| Contract | Owner | Purpose |
|---|---|---|
| `TurnContextInspector` | Observation + overlays | 单 turn 的 wire/composition/block/rewrite read model。 |
| `SourceRef` / `SourceSpan` | Observation | 指向 Layer 0 raw material 的可恢复引用。 |
| `ContextBlock` | Compression | 可追溯的 domain block。 |
| `BlockDescriptor` | Compression/Assembly | 面向 UI/DTO 的 block read face。 |
| `AssemblyPlan` / `AssemblyItem` | Assembly | 位于 Recipe 之上的逻辑 plan。 |
| `MaterializedPayload` | Assembly | 确定性物理 payload + validation/diff metadata。 |
| TUI DTOs | API/UI boundary | terminal rendering 的稳定 read shapes。 |

高风险 fallback 字符串也是契约的一部分：

```text
raw_request_unavailable
summary_missing
summary_stale
rewrite_unavailable
fallback_transparent
cache_risk_unknown
```

## 8. 运行流程

### 8.1 Transparent Mode

```text
client request
-> proxy detects provider format
-> observation records request facts
-> proxy forwards original bytes/payload upstream
-> response streams back unchanged
-> observation records response usage/facts
```

Transparent mode 是默认模式。除非用户显式开启 auto 或 HITL rewrite，否则上游请求
必须保持 byte-identical。

### 8.2 Auto Mode

```text
request facts
-> deterministic extraction
-> optional cached semantic enrichment if already available
-> assembly builds plan from policy/budget/cache state
-> materializer emits provider-valid payload
-> proxy forwards materialized payload
```

Auto mode 默认不能在 proxy request hot path 上新增 LLM 调用。缺失 summary 时，
必须显式表示并交给 policy 处理，不能假装 fresh summary 已存在。

### 8.3 HITL Mode

```text
request facts
-> deterministic extraction
-> assembly builds draft plan
-> UI receives draft DTO
-> human edits or accepts plan
-> materializer emits provider-valid payload
-> proxy forwards materialized payload
```

HITL 中 human 编辑的是逻辑 plan，不是最终 provider payload。超时或失败时，
必须回退到有记录的 plan 或 transparent 行为，并在适用时使用
`fallback_transparent` 语义。

### 8.4 Read-Only UI Flow

```text
store/block/plan state
-> API adapter builds DTOs
-> Web UI or TUI renders DTOs
```

渲染代码不能直接查 SQLite、调用 provider API 或触发 LLM job。

## 9. 持久化与隐私

Layer 0 raw material 是 `full` depth 的恢复源。任何 derived artifact 都不能覆盖它。

存储职责：

| Data | Storage owner | Notes |
|---|---|---|
| Raw request/response facts | SQLite Layer 0 | 恢复与审计所需。 |
| Events and turn indexes | Memory + SQLite | Hot path 可用 memory；persistence 支持重启恢复。 |
| Source refs/spans | Observation/store | 必须支持 raw-unavailable states。 |
| Blocks/descriptors | Compression/store | Deterministic 部分可以重算。 |
| Summaries | Summary cache | 以 content hash 为 key，source 改变时失效。 |
| Plans/materialized payload metadata | Assembly/store | 存 explanation/diff metadata；不替代 raw。 |

删除与隐私必须覆盖 summaries、descriptors 等 derived data，不能只删除 raw events。

## 10. 配置边界

配置应保留这些默认行为：

```text
transparent mode by default
rewrite modes opt-in
persistence required for auto/HITL rewrite
LLM semantic enrichment optional and budgeted
TUI demo mode independent of a running proxy
```

新增配置字段应严格校验，尤其是 HITL、auto、persist、scrub、provider key 等
高风险选项，避免拼错字段制造假安全感。

## 11. 当前实现映射

目标模型与当前代码的对应关系：

| 当前概念 | 目标概念 |
|---|---|
| `RequestStart` / `RequestEnd` | Canonical observation events |
| `PayloadAnalysis` | Turn composition 和 cache hint predecessor |
| SQLite raw request body | Layer 0 source material |
| `Atom` | Atomic ContextBlock predecessor |
| `CompactGroup` | Episode Block predecessor |
| `Segment` | Semantic/Episode derived view predecessor |
| summary cache | Semantic artifact cache |
| `Recipe` | AssemblyPlan compatibility subset |
| `propose_recipe` | 初版 auto planner |
| `apply_recipe` | 当前 materializer predecessor |
| pending HITL routes | Draft/approved plan flow predecessor |
| current Web API types | DTO predecessors |

## 12. 实施顺序

按 RFC0005 的 migration order 推进：

1. 增加 `SourceRef`、`BlockDescriptor` 和 TUI DTO 的 shared schema/test fixtures。
   不改变 runtime behavior。
2. 在当前 turn messages API 之上增加 `TurnContextInspector` adapter。
3. 在当前 `Recipe` 之上增加 `AssemblyPlan` domain model，并输出 `recipe_compat`。
4. 增加返回 `MaterializedPayload` 的 deterministic materializer wrapper。
5. TUI 先读取 DTO fixture JSON，再切到 live endpoints。

这个顺序允许 backend architecture 和 TUI foundation 并行推进，而不互相猜字段。

## 13. 不变量

```text
Transparent mode stays byte-identical unless rewrite is explicitly enabled.
Original Layer 0 raw material remains recoverable.
Raw unavailable states are explicit.
Recipe compatibility remains atom_id keyed.
Materializer/compiler never calls an LLM.
Proxy hot path defaults to 0 additional LLM calls.
Missing summaries are explicit.
Cache warnings are visible policy signals, not hidden blockers.
TUI render code performs no I/O.
No client SDK/plugin changes are required.
```

## 14. 相关文档

当前 source of truth：

- [`00-vision.md`](00-vision.md)
- [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md)
- [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md)
- [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md)
- [`abtop-tui-style-guide.md`](abtop-tui-style-guide.md)
- [`agents/architecture-agent.md`](agents/architecture-agent.md)
- [`agents/tui-agent.md`](agents/tui-agent.md)

历史参考：

- [`rfc/0003-phase2-context-recipe-foundation.md`](rfc/0003-phase2-context-recipe-foundation.md)
- [`rfc/0004-phase3-multilevel-hitl-ga.md`](rfc/0004-phase3-multilevel-hitl-ga.md)
- [`archive/`](archive/)
