# ctxpress 观测层、压缩层、组装层架构设计

> Status: architecture design with implementation notes, updated 2026-05-16.
> Related: [`archive/design/context-assembly-vision.md`](archive/design/context-assembly-vision.md),
> [`01-architecture.md`](01-architecture.md),
> [`assembly-lego-editor-design.md`](assembly-lego-editor-design.md),
> [`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md),
> [`rfc/0004-phase3-multilevel-hitl-ga.md`](rfc/0004-phase3-multilevel-hitl-ga.md)
>
> Purpose: 将“像搭乐高一样组装上下文”的产品愿景落成一套可实施的三层架构：
> 观测层负责记录真实发生了什么，压缩层负责生产可理解的上下文积木，组装层
> 负责在 auto 与 HITL 两种模式下把积木确定性编译成 provider payload。

---

## 1. 设计结论

ctxpress 的上下文系统可以收束成三层：

```text
Observation Layer   观测层
  记录原始请求、响应、工具活动、token 构成、cache hint、provider 形态。
  它只观察，不解释长期语义，也不决定如何压缩。

Compression Layer   压缩层
  把 Layer 0 原始事件加工成可追溯、可展示、可缓存的 Context Blocks。
  它负责生产积木，不决定这次请求最终带哪些积木。

Assembly Layer      组装层
  根据当前请求、token budget、cache 状态、policy、recipe 和 block store，
  选择 block + depth，并确定性 materialize 为上游 payload。
```

核心边界：

```text
观测层不改 payload。
压缩层不替当前请求做最终选择。
组装层不临时发明语义事实。
Materializer/compiler 不调用 LLM。
请求热路径默认 0 次额外 LLM 调用。
```

HITL 和非 HITL 不是两套系统。它们共享：

```text
Canonical Events
Context Blocks
Summary Cache
AssemblyPlan
Materializer
Cache Planner
```

区别只有一点：

```text
Auto mode: 系统生成 AssemblyPlan 并直接执行。
HITL mode: 系统生成 draft AssemblyPlan，human 修改/确认后执行。
```

当前实现状态需要诚实区分：

```text
已实现：core HITL Assembly Lego Editor
  用户可以看 block、看 detail、看 summary/cache/preview 状态，
  可以逐块改变 depth、pin/unpin、omit/restore、reset，
  可以预览整份 draft plan，并 release edited draft body。

未完成：higher-level Assembly workflow
  episode-level 批量编辑、human semantic feedback、summary editing、
  save/stage reusable recipe、cache planner staged decisions 仍是后续增强。
  其中 M6 contract 见 RFC0006。
```

本文描述的是三层架构目标模型；真正“搭积木”的 UI/实现规格见
[`assembly-lego-editor-design.md`](assembly-lego-editor-design.md)。

---

## 2. 总体架构

```mermaid
flowchart LR
  Client["Client<br/>Claude Code / OpenCode"] --> Proxy["ctxpress Proxy"]

  Proxy --> Obs["Observation Layer"]
  Obs --> EventStore["Layer 0 Store<br/>raw events + payload analysis"]

  EventStore --> Comp["Compression Layer"]
  Comp --> BlockStore["Context Block Store<br/>blocks + descriptors + summaries + indexes"]

  BlockStore --> Asm["Assembly Layer"]
  Asm --> Plan["AssemblyPlan"]
  Plan --> Mat["Materializer<br/>provider-specific compiler"]
  Mat --> Upstream["Upstream LLM"]

  Upstream --> Proxy
  Proxy --> Obs
```

数据流上有一个重要的“只向前写、可回放”原则：

```text
raw event 永远保留原始事实；
block 永远能追溯到 raw event/span；
summary 永远能追溯到 block/content_hash；
assembly plan 永远能解释为什么选择某个 block/depth；
materialized payload 永远能和原始 payload 做 diff。
```

---

## 3. 当前实现与目标模型的对应关系

当前 ctxpress 已经具备一部分地基：

| 当前概念 | 位置 | 目标架构中的位置 |
|---|---|---|
| `RequestStart` / `RequestEnd` | `ctxpress/observe/events.py` | 观测层 canonical request events |
| `PayloadAnalyzer` | `ctxpress/observe/analyzer.py` | 观测层 payload static analysis |
| SQLite Layer 0 raw body | `ctxpress/store/sqlite.py` | 观测层持久化事实源 |
| `Atom` | `ctxpress/blocks/model.py` | 压缩层的 deterministic atomic block |
| `CompactGroup` | `ctxpress/blocks/model.py` | 压缩层的 deterministic episode/fallback view |
| `Segment` | `ctxpress/blocks/model.py` | 压缩层的 derived semantic view |
| `summary_cache` | `ctxpress/store/sqlite.py` | 压缩层的 semantic artifact cache |
| `Recipe` | `ctxpress/recipe/model.py` | AssemblyPlan 的当前子集 |
| `propose_recipe` | `ctxpress/recipe/propose.py` | auto mode 的初版组装策略 |
| `apply_recipe` | `ctxpress/recipe/apply.py` | materializer 的当前落地形式 |

这份文档不会推翻当前 `Atom/Segment/Recipe` 模型，而是把它扩展成更清晰的三层模型：

```text
当前 Atom          -> 目标 Atomic ContextBlock
当前 CompactGroup  -> 目标 Episode ContextBlock
当前 Segment       -> 目标 Semantic/Episode view
当前 Recipe        -> 目标 AssemblyPlan 的最小实现
```

---

## 4. 术语

### 4.1 Canonical Event

观测层记录的原始事实单位。

例子：

```text
request received
request forwarded
response completed
stream chunk received
tool_use message observed
tool_result message observed
HITL recipe approved
summary generated
```

Canonical Event 只描述真实发生过的事情，不表达长期语义判断。

### 4.2 Source Span

指向 Layer 0 原始内容的一段稳定引用。

```text
source_ref:
  request_id: req_123
  json_path: /messages/12/content/0/text
  span_start: 0
  span_end: 1832
  content_hash: ...
```

Source Span 是去重、删除级联、摘要失效、payload diff 的基础。

### 4.3 Atomic Block

压缩层从 canonical events/source spans 确定性生成的最小可追溯 block。

当前实现里的 `Atom` 就是 Atomic Block 的落地形态。

### 4.4 Episode Block

由多个 atomic blocks 组成的用户可理解操作单元。

例子：

```text
3 次 rg/sed/nl 组成“定位 HITL streaming 代码”
2 次 apply_patch/sed 组成“修改 server.py”
3 次 pytest/ruff/mypy 组成“验证实现”
```

Episode Block 是 HITL 默认展示和操作的主单位。

### 4.5 Semantic Block

对历史内容的语义提炼，包括 summary、topic、issue、decision、constraint、fact 等。

Semantic Block 可以由 LLM 生成、人确认、或规则候选生成。它必须带 provenance、
confidence 和 freshness 状态。

### 4.6 AssemblyPlan

逻辑组装计划，描述这次请求应该带哪些 block、用什么 depth、放在哪里、为什么。

当前 `Recipe` 是 AssemblyPlan 的最小子集：

```text
Recipe:
  atom_id -> Level

AssemblyPlan:
  block_id -> depth + placement + rationale + cache policy + fallback
```

### 4.7 MaterializedPayload

AssemblyPlan 被 provider-specific compiler 编译后的实际上游 payload。

MaterializedPayload 是物理层结果，不应该被 human 直接长期编辑；human 应该编辑逻辑 plan。

---

## 5. 观测层

### 5.1 职责

观测层回答的问题是：

```text
发生了什么？
请求长什么样？
每部分大概多少 token？
provider 格式是什么？
cache_control 在哪里？
上游返回了什么？
这次是否发生 rewrite / HITL / fallback？
```

它不回答：

```text
哪些内容长期重要？
哪些内容应该被摘要？
这次请求应该带哪些历史？
某句话是不是一个设计决策？
```

### 5.2 输入

```text
HTTP request metadata
raw request body
provider format detection result
streaming / non-streaming flag
upstream response status / usage
SSE chunks / final response preview
HITL hold/release/fallback events
recipe apply result
```

### 5.3 输出

```text
RequestStart
RequestEnd
PayloadAnalysis
TokenUsage
CacheHint
RawBodyRef
CanonicalEvent
```

当前实现中，`RequestStart` 已经携带：

```text
request_id
timestamp
session_id
upstream_url
format
model
is_streaming
payload_analysis
raw_body
```

这已经足够支撑第一版压缩层。

### 5.4 Turn Context Inspector

观测层必须支持选中任意 turn 后，完整看见这一次请求的上下文组成。

这里的“完整”首先指 wire-level completeness：

```text
客户端当时实际提交给 ctxpress 的 provider payload 长什么样，
ctxpress 就应该能按 provider 结构完整还原出来。
```

最低视图应该包括：

```text
System
  top-level system 或 role=system messages；
  支持多 system block；
  显示 token、cache_control、raw block。

Tools
  tools/tool definitions；
  显示 name、token、MCP/tool 类型、cache_control、raw schema。

Messages
  所有 history messages；
  当前 user message；
  role、index、tokens、preview、content blocks、raw message。

Request Metadata
  request_id、session_id、model、format、stream、timestamp、upstream。

Raw Request
  完整 Layer 0 raw JSON，作为审计和恢复入口。
```

如果该 turn 发生过 auto/HITL rewrite，还必须支持同一个 Inspector 中切换：

```text
Original
  Layer 0 原始请求；永远不被覆盖。

Rewritten
  实际发给 upstream 的重写 payload；
  包含 rewritten token estimate、changed atoms、per-atom diff。

Fallback Original
  apply 失败或 fallback_transparent 时，明确说明 upstream 收到的是 original。
```

这意味着观测层 Inspector 至少应该提供三种互补视角：

```text
Wire View
  provider 原始结构：system / tools / messages / raw JSON。
  目标是回答“这次请求到底发了什么”。

Composition View
  token 构成：system、tools、history、current、cache hint、usage/cache read。
  目标是回答“上下文预算花在哪里”。

Block Overlay
  将压缩层的 atoms/episodes/segments 叠加到 wire view 上。
  目标是回答“这段原始上下文会被压缩层识别成哪些积木”。
```

注意边界：

```text
Turn Context Inspector 属于观测层；
Block Overlay 读取压缩层结果，但不改变观测层事实；
Rewrite View 读取组装层结果，但不覆盖 Layer 0 原文。
```

如果没有启用 persistence，或 Layer 0 raw request 不可用，Inspector 只能退化为：

```text
PayloadAnalysis summary
token estimates
request metadata
usage/cache usage
```

这种退化态必须显式标记为 `raw_request_unavailable`，不能让用户误以为自己看见了完整上下文。

推荐第一版 API 形态：

```text
GET /_api/turns/{turn_id}/messages
  metadata
  system
  tools
  messages
  current_message_index
  raw_request
  applied_recipe?
  rewrite_diff?
  rewritten_view?

GET /_api/turns/{turn_id}/atoms
  atoms
  compact_groups
  segments
  summary_status
  totals
```

TUI/Web UI 可以在此基础上提供同一套 Inspector：

```text
Wire      完整 provider payload 组成
Blocks    atom/episode/segment overlay
Rewrite   original vs rewritten diff
Raw       raw JSON
```

这个能力是后续 HITL 和 auto 模式可信的前提。用户必须能在任何时候回答：

```text
模型这一轮到底看见了什么？
ctxpress 改写前后差异是什么？
哪些原始片段对应哪些可组装 block？
```

### 5.5 观测层不变量

```text
1. 不修改 request body。
2. 不依赖 LLM。
3. 可在 transparent 模式下独立运行。
4. raw body 持久化受配置控制，且必须 scrub secrets。
5. 每个观测事件都有 request_id/session_id。
6. token 估算允许近似，但必须稳定、可解释。
7. 任何 rewrite/fallback 都必须记录为事件，而不是只体现在 UI 状态里。
8. 选中 turn 时，完整上下文组成必须可审计；raw 不可用时必须显式降级。
```

### 5.6 建议数据模型

```python
@dataclass(frozen=True)
class CanonicalEvent:
    event_id: str
    event_type: str
    request_id: str
    session_id: str
    conversation_id: str | None
    timestamp: float
    sequence_index: int
    payload_ref: RawPayloadRef | None
    metadata: dict[str, object]


@dataclass(frozen=True)
class SourceSpan:
    source_id: str
    event_id: str
    request_id: str
    json_path: str
    span_start: int | None
    span_end: int | None
    content_hash: str
    tokens: int
```

`SourceSpan` 可以先以 `request_id + json_path + content_hash` 落地；精确字符
span 可以后续补齐。

### 5.7 实现建议

第一阶段不必引入过重的 event sourcing。可以沿用当前结构：

```text
RequestStart.raw_body -> SQLite Layer 0
PayloadAnalysis       -> sessions/turn inspector
group_atoms(raw_body) -> deterministic blocks
```

需要补强的是：

```text
1. raw spans/source_refs 从 block 侧显式建模。
2. RequestEnd/usage/error 与 RequestStart 的关联保持完整。
3. HITL approve/reject/fallback 作为 canonical events 入库。
4. rewrite diff/cache impact 作为可查询 artifact 入库。
```

---

## 6. 压缩层

### 6.1 职责

压缩层回答的问题是：

```text
这些原始事件可以被整理成哪些可组装的积木？
每块积木来自哪里？
每块积木有什么可读描述？
每块积木有哪些可用 depth？
每个 depth 大概花多少 token？
摘要是否存在、是否过期、是否可信？
哪些 block 是同一主题/同一 episode 的不同视图？
```

它不回答：

```text
这次请求最终应该带哪些 block？
为了 cache 是否应该牺牲某块内容？
某个用户编辑是否应该立刻 materialize？
```

### 6.2 两个子层

压缩层必须拆成两部分：

```text
Deterministic Extraction
  必跑、无 LLM、可回放、结果稳定。

Semantic Enrichment
  可选、异步、可缓存、可关闭、可被 human 覆盖。
```

#### 6.2.1 Deterministic Extraction

稳定产出：

```text
Message / Turn atomic blocks
Tool atomic blocks or tool clusters
Artifact/diff/file-path related blocks
Manifest blocks
L0 label
L1 preview
token estimates
source refs
```

当前 `group_atoms()` 已经做了这件事的第一版：

```text
SYSTEM_PROMPT
TOOLS_DEF
USER_MSG
ASSISTANT_MSG
TOOL_USE_CLUSTER
FILE_READ_CLUSTER
GREP_CLUSTER
OTHER
```

#### 6.2.2 Semantic Enrichment

可选产出：

```text
L2/L3 semantic summary
topic label
issue candidate
decision candidate
constraint candidate
fact/memory candidate
semantic segment
```

这些产物必须带：

```text
source_refs
content_hash
prompt_version
model
generated_at
confidence
status: candidate | confirmed | stale | rejected
```

### 6.3 Block 分层

为了同时满足保真与 HITL 可操作性，Block 不应该只有一种粒度。

```text
Canonical Event     原始事件，负责事实与回放
Atomic Block        最小稳定 block，负责保真和 recipe 精确引用
Episode Block       用户默认操作单元，负责可理解和可组装
Semantic Block      长期语义资产，负责摘要、决策、约束、主题
```

这解决了一个关键矛盾：

```text
一 call 一 block 适合内部保真；
但 HITL 不应该让用户面对几十上百个 tool call 卡片。
```

### 6.4 Block 形成策略

#### 6.4.1 原始事件与 raw span 不重叠

Layer 0 中的事实源应该尽量不重叠：

```text
一条 message body 是一个 source span；
一个 tool_result content 是一个 source span；
一个 system block 是一个 source span；
一个 tools definition array 是一个 source span。
```

不重叠的事实源负责：

```text
隐私删除
原文恢复
摘要失效
payload diff
去重
```

#### 6.4.2 Atomic Block 尽量不重叠

Atomic Block 应该尽量一一覆盖 source spans，不复制内容。

例子：

```text
USER_MSG         -> /messages/18
ASSISTANT_MSG    -> /messages/19
TOOL_USE         -> /messages/20/content/tool_use
TOOL_RESULT      -> /messages/21/content/tool_result
TOOLS_DEF        -> /tools
SYSTEM_PROMPT    -> /system
```

当前实现里 tool 相关 atom 可能把连续 tool messages 合并成
`TOOL_USE_CLUSTER` / `FILE_READ_CLUSTER` / `GREP_CLUSTER`。这是可接受的
Phase 2 简化，但目标形态应显式保留 children/source refs：

```text
ToolEpisodeBlock:
  children: [ToolCallBlock, ToolResultBlock, ...]
  source_refs: [...]
```

#### 6.4.3 Episode Block 可以覆盖多个 atomic blocks

Episode Block 是 derived view。它可以覆盖多个 atomic blocks，但不拥有新原文。

确定性分组信号：

```text
时间连续性：相邻 block，属于同一 request/turn 区间
工具类别：search / read / edit / test / run / inspect
文件路径：围绕同一批 path/symbol
结果边界：失败、测试完成、patch 应用、用户新问题
规模阈值：超过 N calls 或 M tokens 强制切开
保护边界：system/tools/current user/recent protected blocks 不跨越
```

例子：

```text
rg + sed + nl
  -> ToolEpisode: "定位相关代码"

apply_patch + sed
  -> ToolEpisode: "修改并检查文件"

pytest + ruff + mypy
  -> ToolEpisode: "验证实现"
```

这些标题可以先由规则生成，不需要 LLM。

#### 6.4.4 Semantic Block 可以重叠，但必须显式溯源

同一段原文可以同时支撑：

```text
ToolEpisodeBlock
IssueCandidateBlock
TopicBlock
SummaryBlock
DecisionBlock
```

这类重叠是允许的，因为它们是不同视角的派生物。但它们必须只引用
`source_refs` / `children`，不能各自复制原文。

组装层必须处理重复来源：

```text
如果 full ToolEpisode 已进入上下文，
同源 IssueBlock 默认只放 ref/summary，
避免同一段日志被贴两遍。
```

### 6.5 Tool Block 的具体策略

不要把“当前 turn 所有 tool call”无脑合并成一个 block。

推荐目标：

```text
ToolCallBlock:
  一次 tool invocation + 对应 result，保留精确时序。

ToolEpisodeBlock:
  连续相关 ToolCallBlock 的 deterministic 聚合视图，作为 HITL 默认操作单位。
```

如果当前 provider payload 里无法准确恢复单次调用与结果的配对，可以退化成：

```text
ToolMessageBlock:
  一个 assistant tool_use message 或一个 user/tool_result message。

ToolRunBlock:
  连续 tool messages 的有序聚合。
```

重要的是保留：

```text
sequence_index
tool_name
args preview
status / exit code / error
stdout/stderr preview
touched_files
token_cost
source_refs
```

HITL UI 默认展示 `ToolEpisodeBlock`，需要时展开 `ToolCallBlock`。

### 6.6 Block 类型

目标系统可以支持这些类型，但不是每种都必须由 no-LLM 模式精确生成。

| Block 类型 | 来源 | no-LLM 可靠度 | 说明 |
|---|---|---:|---|
| Turn Block | message/event envelope | 高 | 一轮交互目录，不复制全部内容 |
| Message Block | raw message | 高 | user/assistant/system 消息 |
| ToolCall Block | tool_use/tool_result | 中高 | 取决于 provider 是否能配对 |
| ToolEpisode Block | 连续 tool blocks | 高 | 规则聚合，HITL 默认操作单位 |
| Artifact Block | file/diff/path/patch | 中高 | path/diff 可规则识别 |
| Summary Block | block coverage | 中 | deterministic preview 必有，semantic summary 可选 |
| Issue Block | error/test/review evidence | 中 | 明确失败可规则生成，其余为 candidate |
| Decision Block | human/LLM/规则候选 | 低 | 需要确认，不能轻易自动升格 |
| Constraint Block | human/LLM/规则候选 | 低 | 风险更高，默认 candidate |
| Topic Block | segment/index 聚合 | 中 | 可由路径/关键词/embedding/LLM 生成 |
| Fact/Memory Block | stable facts | 低 | 必须强 provenance，默认保守 |
| Recipe Block | saved plan/policy | 高 | 结构化保存的组装策略 |
| Manifest Block | block/index directory | 高 | 完全可规则生成 |

v1 必须优先做好：

```text
Message Block
ToolEpisode Block
Artifact Block
Summary/Preview Block
Issue Candidate Block
Decision/Constraint confirmed by human
Manifest Block
```

### 6.7 Block Descriptor

HITL 能否成立，关键不是“有没有 LLM 摘要”，而是每个 block 是否有稳定可读的
descriptor。

每个 block 都应该提供：

```text
title           一句话标题
kind            block 类型
gist            human / LLM / deterministic 摘要
source          来源 request/turn/event/file/tool
coverage        覆盖哪些 child blocks 或 source spans
tokens          full / preview / summary 的 token 成本
status          fresh / stale / partial / failed
confidence      hard / candidate / confirmed
provenance      可追溯证据
available_depths
actions         expand / include / exclude / change depth / edit summary
```

无 LLM 的 deterministic descriptor 示例：

```text
title: 运行 pytest 验证 ctxpress proxy
gist: 3 次工具调用；1 次失败；涉及 tests/test_proxy.py、ctxpress/proxy/server.py
tokens:
  full: 18200
  preview: 420
  summary: unavailable
status: summary_missing
```

LLM summary 到达后，只是替换/补充 `gist`，不改变 block identity。

### 6.8 Depth

同一个 block 可以用不同深度进入上下文。

当前系统已有五档 level：

```text
L0_METADATA
L1_PREVIEW
L2_SUMMARY
L3_FULL
L4_STUB
```

建议在 UI 上表达为：

```text
Metadata
Preview
Summary
Full
Stub
```

组装层选择的是：

```text
(block_id, depth)
```

而不是简单选择 block 是否存在。

### 6.9 LLM 使用边界

压缩层可以使用 LLM，但只限于异步增强：

```text
semantic summary
topic label
issue/decision/constraint candidate
natural-language recipe draft
```

不允许：

```text
请求热路径等待 LLM 摘要；
materializer 调用 LLM；
把 LLM candidate 自动当成 confirmed constraint；
LLM 失败导致请求无法转发。
```

默认策略：

```text
L0/L1 同步规则生成。
L2/L3 后台或按需生成。
summary_cache 按 content_hash + prompt_version + model 命中。
超预算、超时、无 key 时降级为 preview/stub/full。
human-edited summary 优先于 LLM summary。
```

---

## 7. 组装层

### 7.1 职责

组装层回答的问题是：

```text
当前请求需要哪些上下文？
候选 block 和当前请求有多相关？
哪些内容必须 full，哪些可以 summary/preview/stub？
token budget 如何分配？
cache frontier 如何保护？
用户 pin/recipe/constraint 如何影响选择？
最终 payload 如何保持 provider 合法？
```

它不回答：

```text
某段历史真正是什么意思？
某句话是否可以凭空升格为事实？
缺失 summary 时是否临时调用 LLM 生成？
```

### 7.2 模块

```text
Request Analyzer
  从当前 request 中提取显式引用、路径、topic hint、tool activity、current user intent。

Candidate Retriever
  从 block store 按 recency、conversation、path、topic、embedding、keywords 找候选。

Scorer / Ranker
  给候选 block 打分，生成可解释 rationale。

Budget Allocator
  分配 system/tools/current/recent/history/topic/summary 的 token budget。

Depth Resolver
  为每个候选选择 L0/L1/L2/L3/L4。

Cache Planner
  选择 cache-safe/balanced/freeform，估算 cache break risk。

Materializer
  provider-specific deterministic compiler。
```

### 7.3 AssemblyPlan

```python
@dataclass(frozen=True)
class AssemblyPlan:
    plan_id: str
    request_id: str
    base_request_id: str
    session_id: str
    conversation_id: str | None
    mode: Literal["cache_safe", "balanced", "freeform"]
    status: Literal["draft", "staged", "approved", "applied", "fallback"]
    budget: AssemblyBudget
    cache_policy: CachePolicy
    items: tuple[AssemblyItem, ...]
    generated_by: Literal["auto", "hitl_user", "hitl_fallback", "dry_run"]
    created_at: float


@dataclass(frozen=True)
class AssemblyItem:
    block_id: str
    source_refs: tuple[SourceSpan, ...]
    depth: Literal["metadata", "preview", "summary", "full", "stub", "omit"]
    placement: Literal["original", "prepend", "appendix", "omit"]
    pinned: bool
    token_estimate: int
    cache_risk: Literal["safe", "breaking", "unknown"]
    rationale: str
```

当前 `Recipe` 可作为兼容层：

```text
Recipe.block_levels[atom_id] = Level

等价于：

AssemblyItem:
  block_id = atom_id
  depth = map(Level)
  placement = original
```

### 7.4 评分模型

第一版不需要复杂 ML。确定性加权足够：

```text
score =
  relevance_to_current_request
  + recency
  + explicit_reference_bonus
  + path_overlap_bonus
  + unresolved_issue_bonus
  + confirmed_decision_bonus
  + confirmed_constraint_bonus
  + user_pin_bonus
  + working_set_bonus
  - token_cost_penalty
  - cache_break_penalty
  - stale_summary_penalty
  - low_confidence_penalty
```

每个加分/扣分都要能解释给 UI：

```text
Included full because the current request mentions ctxpress/proxy/server.py.
Collapsed to summary because it is old, large, and has a fresh L2 summary.
Kept as stub because it is low relevance and inside a cache-sensitive zone.
```

### 7.5 Budget

建议将 budget 拆成桶，而不是一个全局数：

```text
protected_budget
  system prompt, tools, current user, required provider structure

recent_budget
  最近 N 轮，默认偏 full

active_topic_budget
  当前 topic / files / issue 相关内容

long_term_budget
  confirmed decisions, constraints, facts, summaries

manifest_budget
  可恢复目录和 omitted context hint
```

当超预算时，降级顺序应是：

```text
low relevance full -> summary
summary unavailable -> preview
preview too large -> stub
stub too many -> omit from payload but keep in manifest
```

### 7.6 Cache Planner

cache 模式属于组装层，不属于压缩层。

```text
cache-safe
  尽量保持可缓存前缀 byte/logical stable。
  只在 mutable zone 后追加或降级。

balanced
  默认模式。小收益保护 cache，大收益允许重编译。

freeform
  最大化上下文质量，不优先保护 cache。
```

Auto 默认应使用 `balanced`，但在高 cache 命中价值且未超过 hard threshold 时偏
`cache-safe`。

HITL 中 human 可以 override，但 UI 必须展示：

```text
estimated_invalidated_cached_tokens
estimated_extra_cost
which blocks cross cache frontier
stage/apply-now choices
```

### 7.7 Materializer

Materializer 是确定性 compiler。它的输入是 `AssemblyPlan + raw payload`，
输出是 provider-specific `MaterializedPayload`。

不变量：

```text
1. 不调用 LLM。
2. 不读取 UI 状态。
3. 不做语义判断。
4. provider-specific validation 必须在发送前完成。
5. 失败时可 fallback transparent，并记录原因。
```

Anthropic 重点：

```text
preserve system/tools/current user where protected
respect cache_control blocks
avoid invalid tool_use/tool_result sequence
inject summary/stub with clear ctxpress marker
```

OpenAI-compatible 重点：

```text
preserve role/tool_call semantics
avoid orphan tool messages
developer/system injection must follow provider capability
```

输出需要包含：

```python
@dataclass(frozen=True)
class MaterializedPayload:
    provider_format: str
    payload: dict
    token_estimate: int
    plan_hash: str
    cache_prefix_hash: str | None
    changed_paths: tuple[str, ...]
    omitted_refs: tuple[str, ...]
    validation_status: Literal["ok", "fallback"]
    validation_errors: tuple[str, ...]
```

---

## 8. 非 HITL 自动流程

非 HITL 模式下，ctxpress 是无人值守的上下文调度器。

```mermaid
sequenceDiagram
  participant Client
  participant Proxy
  participant Obs as Observation
  participant Comp as Compression
  participant Store as BlockStore
  participant Asm as Assembly
  participant Up as Upstream

  Client->>Proxy: request
  Proxy->>Obs: record RequestStart + analysis
  Obs->>Comp: deterministic extraction from raw body
  Comp->>Store: upsert atomic/episode blocks
  Proxy->>Asm: build auto AssemblyPlan
  Asm->>Store: retrieve candidates
  Store-->>Asm: blocks/summaries/indexes
  Asm->>Asm: score + budget + depth + cache plan
  Asm-->>Proxy: AssemblyPlan
  Proxy->>Proxy: materialize deterministically
  Proxy->>Up: rewritten or original payload
  Up-->>Proxy: response
  Proxy-->>Client: response
  Proxy->>Obs: record RequestEnd
  Obs->>Comp: enqueue async semantic enrichment
```

关键原则：

```text
自动模式只使用已经存在的 summary/index。
它不等待未来可能生成的 LLM 摘要。
```

缺 summary 时：

```text
token 足够 -> full
token 不够 -> preview
preview 仍太大 -> stub
必要时 -> omit + manifest
```

自动模式的压缩层和组装层分工：

```text
压缩层：
  更新 block store、preview、summary status、indexes。

组装层：
  当前请求到来时，从已有物料里选择并编译。
```

---

## 9. HITL 流程

HITL 是 human 接管 AssemblyPlan，而不是直接编辑最终 payload。

```mermaid
sequenceDiagram
  participant Client
  participant Proxy
  participant Obs as Observation
  participant Comp as Compression
  participant Store as BlockStore
  participant Asm as Assembly
  participant UI as HITL UI
  participant Up as Upstream

  Client->>Proxy: request
  Proxy->>Obs: record RequestStart
  Obs->>Comp: deterministic extraction
  Comp->>Store: upsert blocks/descriptors
  Proxy->>Asm: build draft AssemblyPlan
  Asm->>Store: retrieve blocks/descriptors/summaries
  Asm-->>Proxy: draft plan
  Proxy->>UI: hold + display draft
  UI->>UI: human edits block depth/pin/omit/reset
  UI-->>Proxy: approved AssemblyPlan
  Proxy->>Proxy: validate + materialize
  Proxy->>Up: provider payload
  Up-->>Proxy: response
  Proxy-->>Client: response
  Proxy->>Obs: record RequestEnd + HITL approval event
  Obs->>Comp: persist HITL approval facts; future semantic feedback can enrich blocks
```

### 9.1 当前 Editor 流程

当前 TUI 已实现 core HITL Assembly Lego Editor：

```text
request facts
-> deterministic extraction
-> assembly builds proposed recipe/plan
-> TUI displays block list + selected block detail
-> TUI creates local AssemblyDraft
-> human changes block-level depth/pin/omit/reset
-> TUI previews whole draft plan
-> human chooses an action:
     release edited draft body
     use auto
     fallback transparent
```

这条路径已经解决最小“搭积木”闭环：看懂 block、选择 block、修改 depth/pin/omit、
预览 draft、提交 edited plan。它仍缺少更高阶的组装工作流：

```text
episode-level bulk editing
edit human summary
confirm/reject semantic candidate
save reusable recipe
stage/apply cache planner decision
```

因此文档和 UI 可以把当前能力称作 core Assembly Editor，但不应暗示 episode/semantic
workflow 已完成。

### 9.2 完整 Editor 目标流程

完整 HITL Assembly Editor 在 core draft editing 之上继续增加 episode 与 semantic
feedback：

```text
backend proposed plan
-> TUI creates local AssemblyDraft
-> human changes block depth/pin/omit
-> TUI previews whole draft plan
-> human confirms release
-> TUI submits draft as block_levels/pinned_atoms/operations
-> materializer validates and sends provider-valid payload
-> optional: human edits summary / confirms candidate / saves recipe
```

关键点：

```text
用户编辑的是 AssemblyDraft，不是 raw payload。
每个 UI 操作必须能翻译成 AssemblyPlan patch。
release body 必须携带用户编辑后的 block_levels/pinned_atoms/operations。
不可用 depth、protected block、unsafe omit 必须在 preview/release 两处都被验证。
```

HITL UI 默认展示：

```text
Episode/Segment level cards
  可展开到 atomic blocks

每张卡显示：
  title
  gist
  tokens by depth
  source/provenance
  cache impact
  summary status
  confidence/status
```

human 的操作应该写回逻辑资产：

```text
pin block
change depth
edit summary
confirm decision
reject candidate
save recipe
stage plan
apply now
```

这些操作分两批落地：

```text
第一批必须实现：
  change depth
  pin/unpin
  omit/restore
  preview draft
  release edited draft

第二批可以后续实现：
  edit summary
  confirm decision
  reject candidate
  save recipe
  stage plan
```

这些操作反哺压缩层：

```text
human-edited summary -> trusted SummaryArtifact
confirmed decision   -> DecisionBlock
confirmed constraint -> ConstraintBlock
saved recipe         -> RecipeBlock
rejected candidate   -> candidate suppression
```

M6 的具体 artifact、状态机、endpoint、TUI DTO 与验收测试以
[`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md)
为准。本文只保留三层架构中的职责边界。

---

## 10. Block 可理解性模板

为了让 HITL 可用，每类 block 都需要稳定描述。

### 10.1 Turn Block

```text
title: 第 42 轮对话
gist: 用户讨论 Block 形成策略，包含 6 个 tool calls、2 个 decision candidates
coverage: user message + assistant response + child episodes
default_depth: preview
```

### 10.2 ToolEpisode Block

```text
title: 定位并验证 HITL streaming 错误处理
gist: 5 次工具调用；读取 server.py；运行相关测试；最终 1 个测试失败
coverage: ToolCallBlock A-E
tokens: full 18k / preview 420 / summary 120
default_depth: summary when available, else preview
```

### 10.3 Artifact Block

```text
title: 修改 ctxpress/proxy/server.py
gist: 3 个 hunk；+42/-18；涉及 streaming upstream error handling
coverage: diff/source spans
default_depth: full if current task touches same path, otherwise summary
```

### 10.4 Summary Block

```text
title: 上下文组装架构讨论摘要
gist: 覆盖观测层、压缩层、组装层、HITL/auto 流程
coverage: turns 31-45
freshness: ready / stale
source: human / llm / deterministic
```

### 10.5 Issue Block

```text
title: HITL streaming 上游失败被包装成 HTTP 200
gist: StreamingResponse 过早提交 200，真实错误只能进入 SSE body
evidence: file refs / test failure / review finding
confidence: confirmed or candidate
```

### 10.6 Decision Block

```text
title: Materializer 不调用 LLM
gist: payload 编译必须确定性，LLM 只参与异步摘要或建议
evidence: human-confirmed discussion turn
confidence: confirmed
```

### 10.7 Constraint Block

```text
title: 请求热路径默认 0 次额外 LLM 调用
gist: ctxpress 代理请求时不能等待摘要模型；缺摘要时降级
scope: assembly/materializer
confidence: confirmed
```

### 10.8 Topic Block

```text
title: 上下文组装架构
gist: 包含 compression layer、assembly layer、cache planner、HITL/auto flow
children: decisions, constraints, summaries, episodes
default_depth: summary
```

### 10.9 Manifest Block

```text
title: 本会话上下文目录
gist: 8 topics, 14 issues, 6 decisions, 42 tool calls, 12 omitted blocks
default_depth: preview
```

---

## 11. 存储设计

当前 SQLite store 可以逐步扩展，不需要一次性重写。

建议目标表：

```text
canonical_events
  event_id
  request_id
  session_id
  conversation_id
  event_type
  sequence_index
  timestamp
  metadata_json

source_spans
  source_id
  event_id
  request_id
  json_path
  span_start
  span_end
  content_hash
  tokens

context_blocks
  block_id
  content_id
  occurrence_id
  kind
  session_id
  conversation_id
  position
  status
  confidence
  descriptor_json
  token_cost_json
  created_at
  updated_at

block_sources
  block_id
  source_id

block_edges
  parent_block_id
  child_block_id
  edge_type

summary_cache
  content_hash
  block_kind
  summary_text
  tokens
  provider
  model
  prompt_version
  source
  generated_at

assembly_plans
  plan_id
  request_id
  session_id
  conversation_id
  mode
  status
  generated_by
  budget_json
  cache_policy_json
  created_at
  finalized_at

assembly_items
  plan_id
  block_id
  depth
  placement
  pinned
  token_estimate
  cache_risk
  rationale
  position
```

最关键的 ID 拆分：

```text
content_id
  由 block 的 normalized content/source coverage hash 得到。
  用于 summary cache、跨 request 去重、human summary 复用。

occurrence_id
  由 request_id + json_path/source occurrence 得到。
  用于本次 payload 顺序、diff、provider materialization。

block_id
  可以先等于 occurrence_id。
  后续对 semantic block/episode block 使用独立 ID。
```

### 11.1 删除与隐私

删除会话时，必须级联删除：

```text
raw events
source spans
context blocks
block edges
summary_cache entries tied only to deleted content
assembly plans/items
semantic candidates
```

如果 summary_cache 按 content_hash 全局共享，需要维护引用关系：

```text
summary_cache_ref:
  content_hash
  session_id
  block_id
```

没有引用后才能删除摘要。否则用户删除会话后会留下派生隐私数据。

---

## 12. LLM 成本与时延策略

硬约束：

```text
proxy request hot path: 0 extra LLM calls by default
materializer/compiler: never calls LLM
```

LLM 只用于压缩层 semantic enrichment：

| 用途 | 默认 | 热路径 | 失败影响 |
|---|---|---:|---|
| L2 summary | lazy/background | 否 | 降级 preview/full/stub |
| topic label | optional | 否 | 使用规则 label |
| issue/decision candidate | optional | 否 | 不生成 candidate |
| NL to recipe draft | user-triggered | 否 | 用户手动编辑 |
| readable rationale polish | optional | 否 | 使用 deterministic rationale |

配置建议：

```yaml
summary:
  mode: off | lazy | background | eager
  llm_on_hot_path: false
  min_block_tokens: 800
  max_concurrent: 2
  timeout_ms: 3000
  daily_budget_usd: 1.0
```

降级原则：

```text
LLM 不可用 -> deterministic descriptors + compact groups。
summary missing -> preview/stub/full。
summary stale -> 降权或显示 stale，不静默使用。
budget exceeded -> 停止后台生成，不影响 proxy。
```

---

## 13. 实施路线

### M0: 术语和契约收口

```text
明确 CanonicalEvent / SourceSpan / ContextBlock / AssemblyPlan 命名。
在 docs 和代码注释中对齐 Atom/Segment/Recipe 与目标模型的关系。
```

### M1: Source Ref 和 Block Descriptor

```text
为现有 Atom 补强 descriptor。
显式暴露 source_refs、token_cost_by_depth、summary_status。
HITL UI 改为展示 descriptor，而不是只展示 raw preview。
```

### M2: Deterministic Episode Blocks

```text
在现有 CompactGroup 基础上形成 ToolEpisode/ArtifactEpisode。
默认 HITL 操作 episode，展开后才操作 atom。
保留 recipe 引用 atom_id 的不变量。
```

### M3: AssemblyPlan 作为 Recipe 的上层 IR

```text
新增 AssemblyPlan 数据结构。
Recipe 作为兼容输出或最小 plan。
propose_recipe 逐步演化为 build_auto_plan。
apply_recipe 逐步演化为 materialize_plan。
```

### M4: Cache Planner 基础

```text
引入 cache-safe/balanced/freeform。
展示 cache frontier、invalidated cached tokens。
为后续 staged plan/apply choices 提供 cache impact DTO。
```

### M5: Episode-Level HITL Editing

```text
默认 HITL 操作 episode/group rows。
展开后仍可直接编辑 atom。
episode depth/pin/omit/reset 展开为 atom-keyed draft body。
```

### M6: Semantic Feedback And Staged Plans

```text
human summary editing。
topic/issue/decision/constraint candidate 确认/拒绝。
saved recipe。
staged plan/apply/discard。
具体 contract 见 RFC0006。
```

### M7: Auto Mode 升级

```text
从 oldest-first downgrade 升级为 score + budget + depth resolver。
引入 working set。
保留 deterministic hot path。
每次 auto plan 生成 explanation trace。
```

---

## 14. 开放问题

1. `Recipe` 是否继续只引用 `atom_id`，还是在 AssemblyPlan 层允许引用
   episode/topic，然后 materializer 展开为 atoms？

2. `ToolCallBlock` 的精确配对是否在所有 provider 形态上都可实现？如果不能，
   哪些格式使用 `ToolMessageBlock` 退化？

3. human-edited summary 的信任等级如何表达？是否默认可进入 future auto payload？

4. Decision/Constraint 的 confirmed 状态是否必须 human 确认，还是允许高置信规则确认？

5. auto mode 默认 `balanced` 是否足够稳妥，还是 should default to `cache-safe`
   until hard threshold？

6. summary_cache 是否允许跨 session 复用？如果允许，隐私删除引用表必须先完成。

---

## 15. 最终原则

这套架构的目标不是让 ctxpress 变成一个黑盒 memory agent，而是让它成为一个
可观察、可编辑、可解释的上下文编译系统。

```text
观测层保证事实完整。
压缩层保证积木可理解。
组装层保证选择可解释。
Materializer 保证 payload 合法且确定。
HITL 保证 human 可以接管。
Auto 保证无人参与时仍能稳定运行。
```

这也是 ctxpress 与纯自动上下文虚拟化系统的区别：

```text
ctxpress 不只是在省 token；
它是在让上下文变成一个人和系统都能共同操作的工程对象。
```
