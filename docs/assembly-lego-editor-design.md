# ctxpress 组装层搭积木编辑器设计

> Status: product/implementation design, updated 2026-05-16.
>
> Related:
> [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md),
> [`tui-user-guide.md`](tui-user-guide.md),
> [`abtop-tui-style-guide.md`](abtop-tui-style-guide.md),
> [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md),
> [`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md)
>
> Purpose: 记录 HITL Assembly Editor 的设计意图，以及已落地的 core Lego
> editing、episode-level editing、semantic feedback 与 staged plan workflow。
>
> Implementation note: core block-level Lego editing 已在
> `ca029da implement hitl assembly lego editor` 中落地：depth、pin/unpin、
> omit/restore、reset、aggregate preview、edited draft release 均已可用。
> M5 episode-level editing 已落地：HITL 默认显示 episode/group rows，
> `e`/arrow 展开 child atoms，episode depth/pin/omit/reset 会展开成
> atom-keyed draft body。M6 semantic feedback 与 staged plan workflow 也已落地：
> `E/C/R/W/S/A/D` 分别支持 summary edit、candidate confirm/reject、save recipe、
> stage/apply/discard staged plan。
>
> Compatibility note: HITL Context IDE V1 now sits above this block-level editor.
> Users can edit a logical draft made of Fact, Segment, ToolCluster, and
> SourceSpan cards, compile it into a cache-safe Context Manifest payload, and
> release that compiled payload. The block-level Lego editor remains available as
> a compatibility surface during the migration.

---

## 1. 结论

当前 TUI 的 HITL Assembly Editor 已经能做到：

```text
看见 pending request
看见 block list
看见 selected block detail
看见 summary/cache/action-preview 状态
整体 release 当前 proposed plan 或 edited draft
整体 use-auto
整体 fallback transparent
对选中 block 改 depth
pin/unpin block
include/omit/restore 单个 block
维护本地 draft plan
预览整份 draft plan 的 token/cache/rewrite 结果
release 用户编辑后的 draft plan
```

因此，当前能力应该被命名为：

```text
HITL Assembly Editor (core block-level editing)
```

新增高阶能力应该被命名为：

```text
Higher-level Assembly Workflow
  human semantic feedback
  summary editing
  reusable/staged recipe workflow
```

“搭积木”的最小闭环不是拖拽 UI，而是这四步：

```text
1. block 可理解：每块都有 title/gist/source/tokens/status。
2. block 可选择：用户可以选择一块或一组 block。
3. block 可改档：用户可以改变 depth/pin/omit。
4. plan 可提交：用户看到 draft preview 后 release edited plan。
```

---

## 2. 产品定义

### 2.1 什么是“积木”

在 UI 里，一块积木不是 raw message，也不是最终 provider JSON 片段。

它应该是：

```text
BlockDescriptor
  + selected_depth
  + available_depths
  + token_cost_by_depth
  + source_refs
  + cache_risk
  + summary_status
  + rationale
```

用户应该看见的是“可理解的上下文单元”：

```text
title: 修改 ctxpress/tui/state.py 的 HITL 导航
gist: 2 个 hunk；让 HITL screen 下 j/k 移动 block；补 tests/test_tui.py
source: req_abc messages 18-22
tokens: full 6.2k / preview 180 / summary 120 / stub 28 / omit 0
status: summary_ready
cache: safe
depth: preview
```

### 2.2 什么是“组装”

组装不是编辑 payload 字符串，而是编辑逻辑 plan：

```text
AssemblyDraft:
  block_id -> depth
  block_id -> pinned
  block_id -> omitted/restored
  operation log
```

然后由 deterministic materializer 编译成：

```text
provider-valid payload
```

用户永远不应该直接维护 provider JSON。provider JSON 只是编译产物。

### 2.3 什么是“自由”

ctxpress 应该给用户足够自由，但自由必须落在安全边界内：

| 用户自由 | 系统边界 |
|---|---|
| 可以把普通历史从 full 改成 summary/preview/stub/omit | `available_depths` 必须允许 |
| 可以 pin 某块保持 full | pin 必须进入 draft plan 并影响 budget |
| 可以尝试 omit | materializer 必须验证 provider schema，不安全则拒绝 |
| 可以接受 cache break | 必须显示 invalidated tokens 和确认 overlay |
| 可以 fallback original | 必须记录 `fallback_transparent` |
| 可以编辑 summary | human summary 必须带 provenance 和 freshness |

“像搭乐高”不等于任意改 raw JSON；它等于在一套清晰可见的 block/depth 语言里
自由组合。

---

## 3. 当前差距与已关闭差距

### 3.1 UI 差距

当前 HITL block list 已经是 editable。下表保留最初差距，用于说明哪些 core
能力已经关闭、哪些仍是下一阶段增强。

| 能力 | 当前状态 | 目标状态 |
|---|---|---|
| 选择 block | 已有 | 保留 |
| 看 block detail | 已有 | 保留并增强 source/depth/rationale |
| 看单块 omit/depth preview | 已有 | 保留并继续扩展 warning 解释 |
| 改 block depth | 已实现 | `Space` cycle、快捷键直设 |
| pin/unpin | 已实现 | `p` toggle pin |
| omit/restore | 已实现 | `o` toggle omit，带 schema validation |
| 本地 draft changes | 已实现 | 显示 dirty count 和 change list |
| 整体 draft preview | 已实现 | token/cache/materialization preview |
| release edited plan | 已实现 | release body 带 draft `block_levels/pinned_atoms/operations` |
| episode bulk edit | 已实现 | episode 操作展开到 child atoms，展开后仍可编辑 atom |
| summary/semantic feedback | 已实现 | edit summary、confirm/reject candidate |
| save/stage workflow | 已实现 | save recipe、stage/apply/discard cache planner decision |

### 3.2 API 差距

当前后端已有一部分可用地基：

```text
GET  /_api/tui/hitl-review/{request_id}
GET  /_api/tui/blocks/{block_id}
POST /_api/tui/action-preview
POST /_api/hitl/{request_id}/preview
POST /_api/hitl/{request_id}/release
POST /_api/hitl/{request_id}/use-auto
POST /_api/hitl/{request_id}/cancel
PUT  /_api/tui/blocks/{block_id}/summary
POST /_api/tui/semantic-candidates/{candidate_id}/confirm
POST /_api/tui/semantic-candidates/{candidate_id}/reject
POST /_api/tui/recipes
POST /_api/hitl/{request_id}/stage
POST /_api/tui/staged-plans/{staged_plan_id}/apply
DEL  /_api/tui/staged-plans/{staged_plan_id}
```

TUI 现在已经把这些能力组合成 editor：

```text
有 local draft state
有 block/episode action reducer
有 aggregate preview refresh
release() 提交 edited atom-keyed draft body
```

### 3.3 数据契约

为了让 TUI 不猜字段，HITL review DTO 稳定提供：

```text
block_id
resolved_atom_ids
selected_depth
available_depths
token_cost_by_depth
summary_status
summary_error
protected
cache_risk
title
gist
rationale
source_refs
```

如果 block 是 episode/semantic block，还必须能落回 atom：

```text
resolved_atom_ids: ["atom:...", "atom:..."]
```

因为当前兼容层的 release body 仍然是 atom-keyed：

```json
{
  "block_levels": {
    "atom:abc": "L2_SUMMARY"
  },
  "pinned_atoms": ["atom:def"],
  "operations": []
}
```

---

## 4. HITL Assembly Editor 交互

### 4.1 推荐主界面

```text
╭─ HITL Assembly Editor ─ req_a18f · draft dirty:3 · preview ok ─────────────╮
│ budget 128k/200k  saved 42k  cache safe  invalidated 0  summaries 8/11 ready│
├─────────────────────────────────────────────────────────────────────────────┤
│   DEPTH  PIN  TOKENS  SUMMARY       CACHE  BLOCK                            │
│ > FULL   *      1.8k  unavailable   safe   System prompt                    │
│   PREV          620   ready         safe   阅读 abtop TUI 布局              │
│   SUM           140   ready         safe   架构三层设计讨论                 │
│   STUB           28   missing       safe   旧 pytest 输出                   │
│   OMIT            0   n/a           risk   过期 release checklist           │
├─────────────────────────────────────────────────────────────────────────────┤
│ selected: 架构三层设计讨论                                                  │
│ gist: 讨论 Observation/Compression/Assembly 分层与 materializer 确定性。     │
│ costs: full 4.2k · summary 140 · preview 320 · stub 28 · omit 0              │
│ rationale: relevant to current architecture follow-up; summary is ready.     │
╰─────────────────────────────────────────────────────────────────────────────╯
 ↑↓ select  Space cycle  f full  s summary  v preview  m metadata  t stub
o omit/restore  p pin  r reset  P preview plan  Enter release  x original
E summary  C confirm  R reject  W save recipe  S stage  A apply  D discard
```

### 4.2 基本操作

| Key | Action | 行为 |
|---|---|---|
| `j/k` or `↑/↓` | select block | 移动选中 block |
| `Space` | cycle depth | 在 safe available depths 中循环 |
| `f` | set full | 设为 full，protected block 默认保持 full |
| `s` | set summary | 只有 summary ready/stale 且 policy 允许时可用 |
| `v` | set preview | 设为 deterministic preview |
| `m` | set metadata | 设为结构化 metadata |
| `t` | set stub | 设为 recoverable stub |
| `o` | omit/restore | 尝试 omit；不安全时显示 rejected reason |
| `p` | pin/unpin | pin 后强制 full 或至少不低于当前 depth |
| `r` | reset block | 还原该 block 到 backend proposed depth |
| `P` | preview plan | 刷新整份 draft preview |
| `E` | edit summary | 保存 human summary，必须带 content hash freshness guard |
| `C` | confirm candidate | candidate -> human_confirmed semantic block |
| `R` | reject candidate | candidate -> rejected |
| `W` | save recipe | 保存 inactive recipe，默认 conversation scope |
| `S` | stage plan | 保存 staged plan，不释放 pending request |
| `A` | apply staged | 重新校验 staged plan 后 release |
| `D` | discard staged | 丢弃 staged plan，不改变 held request |
| `Enter` | release draft | 提交当前 draft plan，需要确认 |
| `u` | use auto | 丢弃本地 draft，使用 auto/proposed plan |
| `x` | original | cancel HITL，透明转发 original |

快捷键可以后续调整，但必须遵守一个原则：

```text
footer 显示的动作必须是真实可执行动作。
不可用动作必须 disabled/rejected，不能静默假装成功。
```

### 4.3 Draft 状态

TUI 需要维护本地 draft，而不是每按一次键就 release：

```python
@dataclass
class HitlDraftState:
    request_id: str
    base_plan_id: str
    depth_overrides: dict[str, str]       # block_id or atom_id -> depth
    pinned_blocks: set[str]
    omitted_blocks: set[str]
    operations: list[dict]
    dirty: bool
    last_preview: dict | None
```

本地 draft 的作用：

```text
用户可以连续改多块；
UI 可以即时显示 dirty delta；
后端 preview 可以节流调用；
确认 release 前能显示最终 token/cache 结果。
```

### 4.4 Preview Loop

每次改 block 后，UI 应该先做本地轻量反馈：

```text
depth badge 改变
tokens delta 估算改变
dirty count +1
selected block rationale 更新
```

然后异步或按 `P` 调用整体 preview：

```http
POST /_api/hitl/{request_id}/preview
Content-Type: application/json

{
  "block_levels": {
    "atom:abc": "L2_SUMMARY",
    "atom:def": "L4_STUB"
  },
  "pinned_atoms": ["atom:sys"],
  "operations": [
    {"op": "set_depth", "block_id": "blk_topic_arch", "depth": "summary"}
  ]
}
```

preview 返回后更新：

```text
total_original_tokens
total_rewritten_tokens
estimated_tokens_saved
changed_atoms
warnings/errors
cache risk
validation/fallback status
```

### 4.5 Release Loop

`Enter` release 的 body 必须来自当前 draft：

```http
POST /_api/hitl/{request_id}/release
Content-Type: application/json

{
  "block_levels": {
    "atom:abc": "L2_SUMMARY",
    "atom:def": "L1_PREVIEW"
  },
  "pinned_atoms": ["atom:sys"],
  "operations": [
    {"op": "set_depth", "block_id": "blk_episode_1", "depth": "summary"},
    {"op": "pin", "block_id": "blk_current_user"}
  ]
}
```

release 前必须确认：

```text
如果 preview status ok 且 cache safe：普通确认。
如果 cache breaking：cache break overlay。
如果 summary_missing/omit_schema_uncertain/protected_atom：阻止或解释 fallback。
如果没有 preview：提示用户 release 未预览 draft。
```

---

## 5. Depth 规则

### 5.1 Depth 与 legacy level

| UI depth | Legacy level | 说明 |
|---|---|---|
| `full` | `L3_FULL` | 原文完整进入 payload |
| `summary` | `L2_SUMMARY` | LLM/human summary，必须 ready 或可接受 stale |
| `preview` | `L1_PREVIEW` | deterministic gist/preview |
| `metadata` | `L0_METADATA` | 结构 marker |
| `stub` | `L4_STUB` | 最小可恢复占位 |
| `omit` | native omit | 不进入 payload，但进入 manifest/audit |

注意：

```text
omit 不能再伪装成 stub。
preview/action-preview/release/materializer 必须对 omit 使用同一套 safety validator。
```

### 5.2 Depth 可用性

每个 block 的 depth 不是固定全可用。

```text
summary_missing       -> summary disabled
summary_error         -> summary disabled，显示 error
protected_atom        -> 禁止降级或 omit
omit_schema_uncertain -> omit disabled
raw_request_unavailable -> full 可能 disabled
```

TUI 必须把不可用状态直接显示给用户：

```text
SUM disabled · summary_missing
OMIT rejected · omit_schema_uncertain
FULL disabled · raw_request_unavailable
```

### 5.3 自动 fallback

当用户选择不可用 depth 时，系统不应该悄悄假装成功。

推荐行为：

```text
1. action-preview 返回 rejected/degraded。
2. UI 保持原 depth，显示原因。
3. 用户可以选择其他 depth。
4. release 阶段仍由 materializer 最终验证。
```

只有用户明确接受 fallback 时，才进入 fallback plan：

```text
summary -> preview
omit -> stub/full
rewrite -> fallback_transparent
```

---

## 6. 与三层架构的关系

### 6.1 Observation

Observation 提供：

```text
raw request
wire view
source refs/spans
rewrite/fallback events
```

Assembly Editor 不修改这些事实。

### 6.2 Compression

Compression 提供积木：

```text
ContextBlock
BlockDescriptor
summary status/error
available depths
token cost by depth
source refs
```

Editor 可以把 human 编辑写回 compression artifact：

```text
human summary
confirmed decision
confirmed constraint
rejected candidate
```

但第一版可以先只实现 depth/pin/omit，不实现 summary editing。

### 6.3 Assembly

Assembly 拥有：

```text
draft plan
plan preview
cache planner
validation
materialized payload
fallback behavior
```

Editor 的每个操作最终都应该表现为：

```text
AssemblyPlan patch
```

而不是 UI 私有状态或 raw payload patch。

---

## 7. 实现路线

### M1: Honest Baseline Surface ✅

目标：TUI 如实表达早期只检查、只放行的边界。该阶段已被后续 core editor
覆盖，历史要求仅保留为设计背景。

```text
当时的文档说明只检查/只放行的边界。
当时的 UI 不暗示尚未落地的 Space depth/pin/stage。
selected block detail 清楚显示 available/unavailable depth。
```

### M2: Local Draft Editor ✅

目标（历史阶段）：TUI 支持本地修改，先不自动 release；后续 M4 已补齐 release。

```text
TuiState 增加 HitlDraftState。
按键支持 set_depth / pin / omit / reset。
block list 显示 draft depth、dirty marker、pin marker。
release 前 body 由 draft 生成。
```

### M3: Aggregate Preview ✅

目标（已完成）：整份 draft plan 可以预览。

```text
接入 POST /_api/hitl/{request_id}/preview。
preview 结果更新 budget/cache/rewrite warnings。
summary_missing/protected/omit unsafe 明确阻止。
```

### M4: Edited Plan Release ✅

目标（已完成）：用户真的可以 release edited plan。

```text
Enter 提交当前 draft body。
确认 overlay 展示 draft delta。
成功后记录 status 并刷新 pending queue。
失败时保留 draft，不丢用户修改。
```

### M5: Episode-Level Editing

目标：用户默认操作 episode block，而不是 atom 噪音。当前已实现。

```text
DTO 默认提供 episode/group rows，并保留 atom_blocks/children。
episode depth/pin/omit/reset 操作展开到 atom block_levels/pinned_atoms/omitted_atoms。
支持展开 episode 查看并直接编辑 child atoms。
preview/release body 保持 atom-keyed；TUI 不从私有 episode state materialize payload。
```

### M6: Human Semantic Feedback

目标：用户操作反哺压缩层，并让 plan 可以被 stage/save。当前已实现；
contract 见
[`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md)。

```text
edit summary
confirm decision/constraint
reject candidate
save recipe
stage plan
apply/discard staged plan
```

关键约束：

```text
summary/candidate writes require target_content_hash freshness guards
human summaries are effective only when content_hash matches and config allows
confirmed constraints default to guideline; requirement needs explicit confirmation
saved recipes are inactive by default and do not auto-apply
staged plan apply revalidates protected blocks, missing summaries, omit safety, and cache impact
```

---

## 8. 验收标准

core “Assembly Lego Editor Goal” 已完成，完成标准如下；后续 goal 应优先围绕
M5/M6 扩展：

```text
1. HITL screen 中选择 block 后，可以改变 depth。
2. 不可用 depth 被明确拒绝，且不会污染 draft。
3. pin/unpin 会影响 draft body 和 release body。
4. omit 使用与 materializer 一致的安全校验。
5. TUI 显示 dirty count、draft token delta、preview status。
6. POST /_api/hitl/{request_id}/preview 接收 TUI draft body 并返回 aggregate preview。
7. Enter release 提交 edited draft body，不再只是空 body/proposed plan。
8. release 失败时保留本地 draft 并显示错误。
9. protected/system/tools/current user 等安全块不能被危险降级。
10. tests 覆盖 state reducer、client body、render dirty state、backend preview/release。
```

已落地 goal 的建议测试清单：

```text
tests/test_tui.py
  set depth updates draft
  unavailable summary is rejected
  omit unsafe is rejected
  pin updates release body
  release sends draft body
  preview failure keeps draft

tests/test_web_routes.py
  preview validates full draft
  release applies block_levels from edited body
  protected/unsafe states are explicit
```

---

## 9. 用户体验目标

用户进入 HITL Assembly Editor 时，应该能在 30 秒内回答：

```text
这次请求为什么超大？
哪些块是必须保留的？
哪些块可以摘要？
哪些块只是旧日志，可以 stub/omit？
改完能省多少 token？
会不会破坏 cache？
最终上游会收到什么形态？
```

这才是 ctxpress “搭积木”的真正含义：

```text
不是把上下文变成一堆漂亮卡片；
而是让用户可以用可理解、可验证、可回退的块，亲手组装本轮模型要看的世界。
```
