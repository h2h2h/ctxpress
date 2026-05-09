# HITL Rewrite Visibility Fix Plan

> 日期：2026-05-09
> 状态：已实现（随本次 HITL Rewrite Visibility 修复落地）
> 背景样例：request `b912a6ea346d` 已 `hitl_user / applied`，但 Inspector 仍展示完整原始 messages，用户无法直观看到实际发给 upstream 的 rewritten context。

---

## 1. 问题定义

Phase 2 已经能通过 HITL release 把用户编辑后的 recipe apply 到请求 payload，并转发
rewritten body 给 upstream。但当前 Web UI 的 Turn / Inspector 仍读取
`canonical_turns.raw_request_json`，这份数据是在 `RequestStart` 阶段写入的
Layer 0 原始请求。

这符合“原始上下文可恢复”的项目不变量，但对用户体验有明显误导：

- 用户在 Pending Review 里把某些 atom 改成 `L0_METADATA` / `L1_PREVIEW` /
  `L4_STUB`；
- release 后，upstream 实际收到的是 rewritten payload；
- 但 latest Turns / Inspector 仍显示完整原始消息；
- 用户会误以为 HITL 没有生效。

因此需要把 UI 语义从“只展示原始请求”升级为：

> 一条 turn 同时拥有 Original Layer 0 Context 与 Applied / Rewritten Context。
> 用户必须能清晰感知：哪些 atom 被改写、改写成什么 level、实际发给 upstream 的
> context 长什么样。

---

## 2. 设计目标

### 必须做到

1. **保留 Layer 0 原始请求。** 不覆盖 `canonical_turns.raw_request_json`。
2. **Turn 层可见 applied recipe。** 用户在列表或 Inspector 入口处能看到
   `HITL applied` / `auto fallback` / `fallback transparent` 等状态。
3. **Inspector 可切换 Original / Rewritten。** 默认仍可看原始上下文，但
   rewritten context 必须能一键查看。
4. **Message 级别标记变化。** 被 recipe 改写的 message / tool result 应有明显
   标记：`L0_METADATA`、`L1_PREVIEW`、`L4_STUB`。
5. **显示 token delta。** 至少展示 `original_tokens`、`rewritten_tokens`、
   `estimated_tokens_saved`。
6. **失败路径清晰。** apply fallback 时，UI 必须显示
   `fallback transparent`，并说明 upstream 收到的是 original payload。

### 不在本修复范围

- 不引入 L2 summary。
- 不做 drag-and-drop 编辑器。
- 不改变 recipe 模型只引用 atom_id 的不变量。
- 不把 rewritten payload 当成新的 Layer 0 原文覆盖保存。

---

## 3. 用户体验方案

### 3.1 Turn List / Timeline

在每条 turn 上新增一个小状态标记：

| 状态 | UI 文案 | 含义 |
|---|---|---|
| 无 recipe | 无标记 | transparent observe-only |
| `source=hitl_user`, `apply_status=applied` | `HITL applied` | 用户编辑 recipe 后成功 rewrite 并转发 |
| `source=hitl_fallback`, `apply_status=applied` | `timeout auto` | HITL timeout 后使用 auto proposal |
| `source=auto`, `apply_status=applied` | `auto applied` | auto proposal 被 use-auto 或后续 auto hot path 使用 |
| `apply_status=fallback_transparent` | `fallback original` | apply 失败，实际转发 original payload |

hover / tooltip 展示：

```text
Recipe: hitl_user · applied
Tokens: 23,996 → 23,258 (-738)
Changed atoms: 2
```

### 3.2 Inspector 顶部 Banner

当 turn 有 applied recipe 时，在 Inspector 顶部增加 banner：

```text
HITL applied · 2 atoms changed · 23,996 → 23,258 tokens (-738)
[Original Layer 0] [Rewritten Sent Upstream]
```

默认建议：

- 如果无 recipe：只显示当前原始 Inspector。
- 如果有 `apply_status=applied`：默认打开 `Rewritten Sent Upstream`，旁边可切回
  `Original Layer 0`。
- 如果 `fallback_transparent`：默认打开 `Original Layer 0`，banner 明确说明
  rewritten apply failed。

### 3.3 Messages 视图

在 rewritten 模式下：

- 被改写的 message 展示 replacement 内容，例如：

```text
[ctxpress metadata: atom=atom:d0c..., kind=ASSISTANT_MSG, tokens=523, hash=...]
```

- message header 标记：

```text
Message 7 · assistant · L0_METADATA · 523t → 31t
```

- 未改写的 message 标记 `L3_FULL` 或不加标记。

在 original 模式下：

- 仍展示完整原文；
- 对被改写过的 message 增加轻量提示：

```text
Applied as L0_METADATA in upstream request
```

这样用户同时理解“这里是原始可恢复内容”和“上游实际看到的不是这段全文”。

### 3.4 Raw JSON 视图

Inspector raw 区域改为双 tab：

- `Original request JSON`
- `Rewritten request JSON`

如果 `fallback_transparent`，第二个 tab 可以显示 disabled 状态：

```text
No rewritten payload was sent; apply failed and ctxpress forwarded the original request.
```

---

## 4. 后端 API 方案

### 4.1 新增 Recipe 查询能力

在 store 层补：

```python
get_recipe_for_request(request_id: str) -> RecipeRecord | None
```

从 `recipes` 表按 `request_id` 查最新一条 finalized recipe。Phase 2 当前每个
request 理论上只有一条 applied recipe，但查询仍按 `finalized_at DESC` 取最新，
为后续多次 preview / retry 留余地。

### 4.2 Inspector Response 扩展

扩展现有 `GET /_api/turns/{turn_id}/inspector`，新增字段：

```json
{
  "applied_recipe": {
    "recipe_id": "recipe:hitl_user:b912...",
    "source": "hitl_user",
    "apply_status": "applied",
    "estimated_tokens_in": 23258,
    "estimated_tokens_saved": 738,
    "changed_atoms": ["atom:...", "atom:..."]
  },
  "context_views": {
    "original": { "...": "现有 inspector 结构" },
    "rewritten": { "...": "按 rewritten payload 生成的 inspector 结构" }
  }
}
```

为了减小前端改动，第一版也可以保持现有字段为 original，并额外追加：

```json
{
  "applied_recipe": { ... },
  "rewritten_request": { ... },
  "rewrite_diff": {
    "original_tokens": 23996,
    "rewritten_tokens": 23258,
    "estimated_tokens_saved": 738,
    "per_atom_diff": [...]
  }
}
```

前端再复用现有 Inspector 渲染逻辑，基于 `rewritten_request` 构造 rewritten
message view。

### 4.3 Rewritten Payload 的来源

有两种实现策略：

#### A. 最小版：按需重建

读取：

- `canonical_turns.raw_request_json`
- `recipes.recipe_json`

然后重新执行：

```python
atoms = group_atoms(raw, fmt, request_id, session_id, counter)
result = apply_recipe(raw, fmt, atoms, recipe.block_levels, recipe.pinned_atoms, counter)
```

优点：

- 无 schema migration；
- 不重复存一份大 JSON；
- 最快落地。

缺点：

- 如果未来 `apply_recipe` 或 `group_atoms` 行为变化，历史 rewritten view 可能与当时
  实际发送的 payload 有细微漂移。

#### B. 强审计版：持久化 exact rewritten snapshot

升级 SQLite schema v3，在 `recipes` 表增加：

```sql
rewritten_request_json TEXT
fallback_reason TEXT
```

或新增表：

```sql
CREATE TABLE applied_payloads (
    request_id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL,
    rewritten_request_json TEXT,
    forwarded_original INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
```

优点：

- 精确审计“当时实际发给 upstream 的 payload”；
- 未来 apply 逻辑变化不影响历史 Inspector。

缺点：

- 多存一份可能很大的 JSON；
- schema migration 与 scrub 策略要更谨慎。

### 推荐

Phase 2 beta 修复先做 **A. 按需重建**，因为当前核心问题是 UI 误导；
同时在文档中记录 B 作为 Phase 3 前的审计增强候选。

如果用户明确把“审计精确性”优先级提高，再直接做 B。

---

## 5. 前端实现方案

### 5.1 类型扩展

在 `frontend/src/api/types.ts` 增加：

```ts
interface AppliedRecipeRef {
  recipe_id: string;
  source: "auto" | "hitl_user" | "hitl_fallback";
  apply_status: "applied" | "fallback_transparent";
  estimated_tokens_in: number;
  estimated_tokens_saved: number;
  changed_atoms: string[];
}

interface RewriteDiff {
  original_tokens: number;
  rewritten_tokens: number;
  estimated_tokens_saved: number;
  per_atom_diff: Array<{
    atom_id: string;
    level: string;
    original_tokens: number;
    rewritten_tokens: number;
    changed: boolean;
  }>;
}
```

### 5.2 Inspector State

在 Inspector drawer 内部增加：

```ts
const [contextView, setContextView] =
  useState<"original" | "rewritten">("rewritten");
```

当没有 applied recipe 时强制 `original`。

### 5.3 Message Diff 标记

建立 `atom_id -> diff` 与 `json_path -> atom_id` 映射。后端可以直接返回
message-level diff，减少前端重新推导：

```json
{
  "message_diffs": [
    {
      "message_index": 6,
      "atom_id": "atom:d0c...",
      "level": "L0_METADATA",
      "changed": true,
      "original_tokens": 523,
      "rewritten_tokens": 31
    }
  ]
}
```

前端按 `message_index` 给 header 加 badge。

---

## 6. 测试计划

### 后端

新增/更新测试：

1. `test_inspector_includes_applied_recipe_ref`
   - 构造 raw turn + recipe row；
   - 请求 Inspector；
   - 断言返回 `applied_recipe.source=hitl_user`、`apply_status=applied`。

2. `test_inspector_rewritten_request_reflects_applied_recipe`
   - 对 message 6 / 8 设置 `L0_METADATA`；
   - 断言 rewritten request 对应 message content 是 `[ctxpress metadata: ...]`。

3. `test_inspector_fallback_transparent_marks_original_forwarded`
   - recipe `apply_status=fallback_transparent`；
   - 断言 UI API 不声称 rewritten sent upstream。

4. `test_inspector_without_recipe_remains_original_only`
   - 普通 observe-only turn；
   - 兼容现有 Inspector。

### 前端

新增/更新测试或手测 checklist：

1. 有 applied recipe 的 turn 打开 Inspector，顶部出现 `HITL applied`。
2. 默认能看到 rewritten context。
3. 切换到 Original Layer 0 后看到完整原文。
4. changed message header 显示 `L0_METADATA` / token delta。
5. `fallback original` 状态不会误导用户。

### 真实手测

使用类似 `b912a6ea346d` 的流程：

1. 点击 `hold next`；
2. 发送 OpenCode / DeepSeek 请求；
3. Pending Review 中把 1-based Message 7 与 Message 9 改成 `L0_METADATA`；
4. release；
5. 打开该 turn Inspector；
6. 确认：
   - banner 显示 `HITL applied`；
   - rewritten view 中 Message 7 / 9 是 `[ctxpress metadata: ...]`；
   - original view 中 Message 7 / 9 保留完整原文；
   - token delta 与 recipes 表一致。

---

## 7. 验收标准

修复完成后，用户必须能回答三个问题：

1. **这条请求有没有经过 HITL rewrite？**
   - Turn / Inspector 明确显示。

2. **上游实际看到了什么上下文？**
   - Rewritten view 明确展示。

3. **原始完整上下文还能不能恢复？**
   - Original Layer 0 view 明确展示。

只要 Inspector 仍然只展示完整原文，而没有 applied/rewrite 标识，就不能算修复完成。
