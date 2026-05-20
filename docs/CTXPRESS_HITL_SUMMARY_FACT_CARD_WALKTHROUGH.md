# ctxpress 组装层 HITL 实例走读：Summary Card 与 Fact Card 生成机制

> 实例分析文档 · 2026-05  
> 基于当前工作区代码，重点覆盖 HITL Context IDE 中 Summary Card / Fact Card 的生成、筛选、编译与释放路径。

---

## 阅读范围

这份文档只讨论 **HITL 模式下的组装层**，也就是用户在 TUI/Web 中编辑“可选上下文卡片”，再由编译器把选择转成 provider-valid payload 的链路。

核心源码锚点：

| 层次 | 文件 | 作用 |
|---|---|---|
| HITL 入口 | `ctxpress/proxy/server.py` | 判断是否 hold，构造 `PendingReview`，最后将用户选择后的 payload 转发到上游 |
| HITL API | `ctxpress/web/routes.py` | 暴露 `/_api/tui/hitl-context/{request_id}`、draft、compile、release 路由 |
| 语义派生 | `ctxpress/blocks/semantic_enrichment.py` | Atom -> SemanticUnit -> Segment；生成 segment summary artifact 和 structured fact |
| 摘要 fallback | `ctxpress/hitl/summary_fallback.py` | 在没有 LLM summary 时，生成确定性的 extractive summary |
| 卡片模型 | `ctxpress/hitl/cards.py` | 将 summaries / facts / tools / sources 聚合成 `ContextCardDto` |
| 编译器 | `ctxpress/hitl/compiler.py` | 将 `LogicalContextDraft` 编译为 physical recipe + Context Manifest |
| Manifest | `ctxpress/hitl/manifest.py` | 将 Summary / Fact 选择注入 provider 安全位置 |
| 持久化 | `ctxpress/store/sqlite.py`、`ctxpress/store/memory.py` | 保存 summary artifacts、semantic candidates、semantic blocks、fact records、fact links |

---

## 场景设定

**用户**：通过 Claude Code / OpenAI-compatible client 发送一个上下文较大的请求。

**ctxpress 配置**：

```yaml
hitl:
  enabled: true
  trigger:
    manual_hold_next: true
    threshold: 0.75

blocks:
  summarizer:
    enabled: true
    provider: anthropic | openai-compatible | deepseek | static

context_window:
  default: 200000
```

**一次典型请求时间线**：

| Step | 触发点 | 关键对象 |
|---|---|---|
| 1 | 请求进入 proxy | `RequestStart`、raw provider payload |
| 2 | 命中 manual hold 或 token threshold | `PendingReview` |
| 3 | TUI 打开 HITL Context IDE | `GET /_api/tui/hitl-context/{request_id}` |
| 4 | 后端构造可用卡片 | `ContextCards(collections, cards)` |
| 5 | 用户添加 Summary / Fact card | `LogicalContextDraft.selections` |
| 6 | 编译 draft | `CompileResult`、`Context Manifest` |
| 7 | release | `Recipe(materialized_payload=...)` |
| 8 | proxy 转发 | `_apply_recipe_to_body()` 直接使用 materialized payload |

---

## 总览：组装层的卡片编译模型

> 核心思想：HITL 组装层不让用户直接改 provider JSON，而是把上下文拆成可解释的卡片，再把用户选择确定性地编译成 payload。

```text
raw provider payload
  │
  ▼
group_atoms()
  │
  ├─ Atom: 可重写/可引用的最小上下文单元
  │
  ▼
semantic enrichment
  │
  ├─ SemanticUnit: 近似一轮 user/assistant/tool exchange
  ├─ Segment: 可摘要的语义片段
  ├─ SummaryArtifact: segment 级 summary
  └─ FactRecord / SemanticCandidate / SemanticBlock: 事实候选与确认结果
  │
  ▼
build_context_cards()
  │
  ├─ Fact Card      <- LLM/human structured fact only
  ├─ Summary Card   <- Segment + LLM summary 或 extractive fallback
  ├─ Tool Card
  └─ Source Card
  │
  ▼
LogicalContextDraft
  │
  └─ 用户选择：add/remove + representation(summary/full)
  │
  ▼
compile_logical_draft()
  │
  ├─ Context Manifest: Facts / Summaries / Sources
  ├─ Physical recipe: 原 payload 中哪些 atom 保留 full / 降成 metadata
  ├─ ProviderGraph: cache frontier、tool chain、安全插入点
  └─ BudgetEstimate: 是否溢出 context window
  │
  ▼
materialized payload
  │
  └─ 发给上游模型
```

**关键分工**：

| 对象 | 是否调用 LLM | 是否进入最终 payload | 说明 |
|---|---:|---:|---|
| Summary Card 生成 | 可选 | 用户选中后进入 Manifest，或 full 模式保留原文 | 当前 HITL route 自身只做 no-LLM fallback；后台 enrichment 可提前生成 LLM summary |
| Fact Card 生成 | 只接受 LLM / human 来源 | 用户选中后进入 Manifest | 规则 fallback 不会生成用户可添加的 Fact Card |
| Compiler | 否 | 是 | 编译器确定性工作，不调用 LLM |
| Manifest materializer | 否 | 是 | 只找 provider-safe 位置插入文本 |

---

## 1. HITL hold：请求如何进入可编辑组装层

### 1.1 proxy 判定是否 hold

请求进入 `ctxpress/proxy/server.py` 后，proxy 先做 provider format detection、token analysis，并发出 `RequestStart`。当满足以下任一条件时进入 HITL：

```text
manual_hold = latch armed 且当前请求可 hold
threshold_hold = analysis.total_tokens / context_window >= hitl.trigger.threshold

should_hold = manual_hold or threshold_hold
```

对应实现：`ctxpress/proxy/server.py:284-319`。

### 1.2 构造 PendingReview

HITL review 的构造在 `_build_review()`：

```text
parsed payload
  │
  ▼
group_atoms()
  │
  ├─ atoms: 每个 atom 有 atom_id、content_hash、json_paths、kind、tokens、protected
  │
  ▼
build_compact_view()
  │
  └─ compact_groups: 没有 stored segments 时的 fallback segment 来源
  │
  ▼
safe_rewrite_atom_ids()
  │
  └─ 找出 provider/cache/tool 结构上可安全改写的 atom
  │
  ▼
propose_recipe()
  │
  └─ auto proposal，供 HITL 初始 review 使用
  │
  ▼
PendingReview
```

源码锚点：`ctxpress/proxy/server.py:430-512`。

`PendingReview` 保存：

| 字段 | 用途 |
|---|---|
| `raw_body` | 原始 provider payload，不被 summary / rewrite 覆盖 |
| `atoms` | 卡片和编译器的最小物理单元 |
| `compact_groups` | 无 stored semantic segments 时的 fallback view |
| `proposed_recipe` | auto 模式给出的初始压缩建议 |
| `preview` | 原始 token、rewritten token、changed atoms 等观测信息 |

---

## 2. Summary Card 的生成：从 Atom 到 Segment Summary

> Summary Card 的本质：一个 `Segment` 的可选表达方式。它可以用 LLM 生成的 segment summary，可以拼接 atom-level L2 summary，也可以使用确定性 extractive fallback。

### 2.1 TUI 请求触发卡片构造

当 TUI 打开 HITL Context IDE：

```http
GET /_api/tui/hitl-context/{request_id}
```

后端流程：

```text
tui_hitl_context()
  │
  ├─ 确认 request 仍在 pending
  ├─ _queue_tui_on_demand_summaries_once()
  ├─ _ensure_tui_semantic_enrichment(... allow_llm=False)
  ├─ _hitl_context_saved_draft()
  └─ _hitl_context_ide_dto()
       ├─ _hitl_context_cards()
       └─ compile_logical_draft()
```

源码锚点：`ctxpress/web/routes.py:413-421`。

这里有一个非常重要的当前实现细节：

```text
HITL Context IDE 的 GET/draft/compile/release 路由都会调用
_ensure_tui_semantic_enrichment(app, review)，但 allow_llm=False。
```

也就是说，打开 pending request 的 HITL UI 时，后端不会为了 Summary Card 阻塞式调用 LLM。它会：

1. 确保有 segments；
2. 用规则/extractive fallback 生成可解释 summary；
3. 读取 store 中已经存在的 LLM/human artifacts；
4. 编译器保持纯确定性。

如果 LLM summary 已存在，通常来自：

| 来源 | 触发 |
|---|---|
| `SummaryScheduler` | on-demand/eager atom summary cache |
| `SemanticEnrichmentScheduler.handle_event()` | 请求结束后的异步 enrichment，`allow_llm=True` |
| 人工 summary edit | `PUT /_api/tui/blocks/{block_id}/summary`，主要面向 block/atom 层 |

### 2.2 Atom -> SemanticUnit

`SemanticEnrichmentScheduler.ensure_segments()` 先把 atoms 转成 semantic units：

```text
atoms sorted by position
  │
  ├─ SYSTEM_PROMPT / TOOLS_DEF: 单独 flush 成 unit
  ├─ USER_MSG: 开启新的 exchange unit
  └─ ASSISTANT / TOOL 等跟随当前 active unit
```

对应实现：`build_semantic_units()`，`ctxpress/blocks/semantic_enrichment.py:587-633`。

每个 `SemanticUnit` 包含：

| 字段 | 含义 |
|---|---|
| `unit_id` | 基于 atom content_hash 的稳定 id |
| `atom_ids` | 该 unit 覆盖的 atom |
| `kinds` | USER_MSG / ASSISTANT_MSG / TOOL_USE_CLUSTER 等组合 |
| `text` | 从 raw JSON path 解出的文本，或 atom 的 L1 preview |
| `tokens` | atom token 之和 |
| `protected` | 是否包含 protected atom，通常当前请求相关 |
| `metadata.json_paths` | 可追溯到 provider payload 的路径 |

### 2.3 SemanticUnit -> Segment

`OnlineSemanticSegmenter` 使用规则特征做在线分段，核心 boundary score：

```text
score =
  0.35 * semantic_shift_segment
+ 0.20 * semantic_shift_tail
+ 0.15 * semantic_shift_adj
+ 0.15 * intent_change
+ 0.07 * entity_shift
+ 0.05 * explicit_cue
+ 0.03 * segment_len_pressure
```

源码锚点：`ctxpress/blocks/semantic_enrichment.py:636-664`。

分段规则大意：

| 条件 | 结果 |
|---|---|
| 当前或上一段包含 setup unit | 强制边界 |
| 当前 unit 是当前请求 user message | 强制边界，通常为 provisional |
| active token 超过 hard max | 强制边界 |
| score >= theta_high | 高置信切分 |
| score >= theta_low 且有用户边界/显式 cue/长度压力 | provisional 切分 |
| 用户新 exchange 且达到 target token | provisional 切分 |
| 其他 | 延续当前 segment |

Segment 生命周期：

| 状态 | 含义 |
|---|---|
| `frozen` | 足够旧，且稳定前缀可复用 |
| `committed` | 当前可用、非 provisional |
| `provisional` | 靠近当前请求或边界不稳定 |

源码锚点：`ctxpress/blocks/semantic_enrichment.py:760-825`。

### 2.4 Segment -> SummaryArtifact

`compact_segments()` 会逐个 segment 调用 `_compact_one()`：

```text
Segment + covered atoms
  │
  ├─ content_hash = sha256(atom.content_hash...)
  ├─ 如果已有 active artifact:
  │    ├─ source != rule: 直接复用
  │    ├─ allow_llm=False: 直接复用
  │    └─ 近期 LLM 失败: 冷却期内不重试
  │
  ▼
_compact_text()
  │
  ├─ allow_llm=True 且 provider.complete 可用:
  │    ├─ render_segment_compaction_prompt()
  │    ├─ provider.complete(max_tokens=900)
  │    ├─ parse JSON: { summary, facts }
  │    └─ summary 非空则 source="llm"
  │
  └─ 否则:
       build_extractive_fallback()
       source="rule"
```

源码锚点：

| 步骤 | 文件 |
|---|---|
| `_compact_one()` 写 summary artifact | `ctxpress/blocks/semantic_enrichment.py:424-469` |
| `_compact_text()` 选择 LLM 或 fallback | `ctxpress/blocks/semantic_enrichment.py:490-537` |
| LLM compaction prompt | `ctxpress/blocks/semantic_enrichment.py:672-700` |

生成的 `SummaryArtifact`：

```text
summary_id        = "summary:segment:" + hash(segment_id, content_hash)
target_block_id   = segment.segment_id
resolved_atom_ids = segment 覆盖的 atoms
content_hash      = segment_content_hash(atoms)
summary_text      = LLM summary 或 fallback summary
source            = "llm" 或 "rule"
trust_level       = "generated"
status            = "active"
freshness         = "fresh"
source_refs       = source:{request_id}:{json_path}
```

持久化表：`summary_artifacts`，schema 位于 `ctxpress/store/sqlite.py:298-320`。

### 2.5 Extractive fallback 算法

如果没有 LLM summary，`build_extractive_fallback()` 会生成稳定、可追溯、不调用 LLM 的摘要。

输入：

```text
label
atoms
raw_body
counter
```

算法：

```text
1. 对每个 atom:
   - 从 raw_body 的 json_paths 解析文本；
   - 如果解析失败，用 atom.summary_l1；

2. 从 snippets 中抽取:
   - top paths: 匹配 *.py / *.ts / *.md / *.json 等路径；
   - top keywords: 用 regex 统计非 stopword 的高频词；

3. 选择 topic_label:
   - 优先使用 segment.label，除非是 "Segment ..." 默认名；
   - 否则用 top path；
   - 否则用 top keywords；
   - 否则用 atom.kind；

4. 生成 bullets:
   - 如果有 paths，加入 "Touches ...";
   - 如果有 keywords，加入 "High-signal terms ...";
   - 从 snippets 中取代表句，过滤低信号句；
   - 单条 clip 到 220 chars；
   - 总 token 超过 500 且已有 >= 3 条时停止；
   - 最多 6 条，不足 3 条时重复最后一条补齐；

5. 返回:
   - status = "extractive_fallback"
   - text = "- bullet\n- bullet..."
```

源码锚点：`ctxpress/hitl/summary_fallback.py:24-91`。

### 2.6 SummaryArtifact -> Summary Card

真正生成 Summary Card 的地方是 `_segment_cards()`。

输入由 `_hitl_context_cards()` 汇总：

```text
summary_statuses = _summary_statuses_for_atoms()
summaries = _summary_map_from_statuses(summary_statuses)
if not summaries:
    summaries = _summary_map_for_atoms(store, atoms, config)

segments =
  stored_segments if stored_segments cover atoms
  else fallback_segments_from_compact_groups()

segment_summary_artifacts =
  active summary_artifacts by segment_id + segment_content_hash
```

源码锚点：`ctxpress/web/routes.py:3649-3699`、`ctxpress/web/routes.py:3702-3721`。

`_segment_cards()` 的 summary 选择优先级：

```text
for segment in segments:
  segment_atoms = atoms covered by segment.atom_ids

  if no segment_atoms:
      skip

  if all atoms are SYSTEM_PROMPT / TOOLS_DEF:
      skip

  if active segment_summary_artifact exists:
      text = artifact.summary_text
      status = "llm_ready" if artifact.source == "llm" else "extractive_fallback"

  elif every segment atom has atom-level summary:
      text = join(atom summaries)
      status = "llm_ready"

  else:
      text = build_extractive_fallback()
      status = "extractive_fallback"

  emit ContextCardDto(kind="segment", collection_id="summaries")
```

源码锚点：`ctxpress/hitl/cards.py:206-292`。

生成的 Summary Card 字段：

| 字段 | 值 |
|---|---|
| `card_id` | `segment:{segment.segment_id}` |
| `collection_id` | `summaries` |
| `kind` | `segment` |
| `title` | `segment.label` |
| `text_preview` | summary text clip 到 500 chars |
| `text_full` | 完整 summary text |
| `source_refs` | 每个 atom 的 `source:{request_id}:{json_path}` |
| `backing_atom_ids` | segment 覆盖的 atom ids |
| `tokens_full` | segment atoms 的原始 token 之和 |
| `tokens_summary` | summary text token |
| `summary_status` | `llm_ready` 或 `extractive_fallback` |
| `representation_options` | `("summary", "full", "remove")` |
| `metadata.warning` | fallback 时为 `extractive_fallback` |

---

## 3. Fact Card 的生成：结构化事实，而不是规则摘要

> Fact Card 的本质：可长期复用的结构化事实。当前实现明确避免用规则 fallback 生成用户可添加的 Fact Card。

### 3.1 Fact 的上游来源

Fact Card builder 接受三类来源：

| 来源 | 进入条件 | 当前含义 |
|---|---|---|
| `FactRecord` | `status in {candidate, active, conflict}` 且 `source in {llm, human}` | 结构化事实库存 |
| `SemanticBlock` | `block_type == fact` 且 `trust_level != system_rule` | 通常来自人工确认后的 semantic candidate |
| `SemanticCandidate` | `kind == fact`、`state == candidate`、`source in {llm, human}` | 待确认事实候选 |

源码锚点：`ctxpress/hitl/cards.py:74-203`。

事实卡片的 hard rule：

```text
rule-derived facts 不直接出现在 Fact Card inventory。
```

具体表现：

```text
FactRecord.source == "rule"        -> skip
SemanticCandidate.source == "rule" -> skip
SemanticBlock.trust_level == "system_rule" -> skip
```

这和 Summary Card 很不一样：

| 卡片 | 允许规则 fallback | 原因 |
|---|---:|---|
| Summary Card | 是 | 摘要是 source-backed preview，fallback 会带 warning |
| Fact Card | 否 | 事实会被模型当作可复用记忆/约束，必须来自 LLM 结构化抽取或人工确认 |

### 3.2 LLM compactor 输出 facts

FactRecord 的主要自动来源是 segment compactor。

LLM prompt 要求返回严格 JSON：

```json
{
  "summary": "...",
  "facts": [
    {
      "subject": "user",
      "verb": "prefers",
      "object": "HITL facts",
      "what": "...",
      "fact_type": "preference",
      "confidence": 0.86,
      "importance": 0.7,
      "rationale": "..."
    }
  ]
}
```

允许的 `fact_type`：

| 类型 | 例子 |
|---|---|
| `preference` | 用户偏好 |
| `decision` | 已作出的工程决策 |
| `constraint` | 必须遵守的约束 |
| `project_state` | 项目状态 |
| `task_state` | 当前任务状态 |
| `memory` | 其他长期可复用事实 |

源码锚点：`ctxpress/blocks/semantic_enrichment.py:672-700`。

### 3.3 LLM JSON 解析与事实清洗

`_parse_compactor_json()` 对 LLM 输出做容错解析：

```text
raw text
  │
  ├─ strip markdown code fence
  ├─ extract first JSON object
  ├─ 尝试 json.loads()
  ├─ 如果失败，尝试 repair_jsonish():
  │    ├─ 删除 trailing comma
  │    └─ 给未加引号的 key 补双引号
  └─ 再失败时尝试 ast.literal_eval()
```

源码锚点：`ctxpress/blocks/semantic_enrichment.py:999-1079`。

`_coerce_structured_facts()` 做字段规整：

```text
facts must be list
  │
  ├─ dict item:
  │    ├─ what = item.what or item.text or item.fact
  │    ├─ subject default "conversation"
  │    ├─ verb default "states"
  │    ├─ object default "context"
  │    ├─ fact_type 非法时降为 "memory"
  │    ├─ confidence / importance clamp 到 0..1
  │    └─ rationale strip
  │
  ├─ non-dict item:
  │    └─ 作为 memory fact 文本处理
  │
  └─ 最多保留 12 条
```

`what` 的清洗规则：

| 条件 | 处理 |
|---|---|
| 小于 12 chars | 丢弃 |
| 大于 240 chars | 截断到 239 chars + `...` |
| 空白、项目符号 | strip |

源码锚点：`ctxpress/blocks/semantic_enrichment.py:990-996`、`ctxpress/blocks/semantic_enrichment.py:1082-1115`。

### 3.4 ExtractedFact -> FactRecord

每个 `ExtractedFact` 被转换成 `FactRecord`：

```text
fact_id =
  "fact:" + sha256(
    session_id
    + content_hash
    + subject.lower()
    + verb.lower()
    + object.lower()
    + what.lower()
  )[:16]

status = "candidate"
source = "llm"
source_segment_id = segment.segment_id
source_turn_ids = segment covered atom ids
source_refs = source:{request_id}:{json_path}
```

源码锚点：`ctxpress/blocks/semantic_enrichment.py:1158-1203`。

持久化表：`fact_records`，schema 位于 `ctxpress/store/sqlite.py:371-400`。

### 3.5 Fact lifecycle：同义、替代、冲突、相关

写入 FactRecord 前，`_write_fact_with_lifecycle()` 会和同 session 的现有事实做关系判定。

关系判定逻辑：

```text
if same source_segment_id and same content_hash:
    no relation

if (subject, verb, object, fact_type) key 相同:
    if what 归一化后相同:
        same_as
    elif existing 是 human 且存在否定冲突:
        contradicts
    elif new specificity >= existing specificity:
        supersedes
    elif 存在否定冲突:
        contradicts
    else:
        related_to

elif fact_type 相同且 object 相同:
    if 存在否定冲突:
        contradicts
    else:
        related_to
```

写入效果：

| relation | 行为 |
|---|---|
| `same_as` | 合并 confidence / importance / source_turn_ids / source_refs，保留 existing |
| `supersedes` | 将 old fact 标为 `superseded`，`superseded_by = current.fact_id` |
| `contradicts` | 将 current 标为 `conflict`，写入 fact link |
| `related_to` | 只写入 fact link |

源码锚点：`ctxpress/blocks/semantic_enrichment.py:539-584`、`ctxpress/blocks/semantic_enrichment.py:1235-1250`。

### 3.6 FactRecord -> SemanticCandidate

LLM fact 写入后，还会生成一个 `SemanticCandidate`：

```text
candidate_id = "cand:" + fact.fact_id
kind = "fact"
state = "candidate"
source = "llm"
target_block_id = fact.source_segment_id
resolved_atom_ids = fact.source_turn_ids
content_hash = fact.content_hash
source_refs = fact.source_refs
suppression_key = hash(fact.what.lower())
```

源码锚点：`ctxpress/blocks/semantic_enrichment.py:1206-1232`。

用户确认 candidate 时：

```http
POST /_api/tui/semantic-candidates/{candidate_id}/confirm
```

会创建 `SemanticBlock(block_type="fact", trust_level="human_confirmed")`。这个 confirmed semantic block 也会被 Fact Card builder 接收。

### 3.7 Fact sources -> Fact Card

`_fact_cards()` 的发射顺序：

```text
1. fact_records
2. semantic_blocks
3. semantic_candidates
```

它使用 `emitted_texts` 做大小写无关去重：

```text
if text.lower() already emitted:
    skip
```

因此同一条事实如果既有 FactRecord，又有 candidate / confirmed block，通常只显示一张卡。

Fact Card 字段：

| 字段 | 值 |
|---|---|
| `card_id` | `fact:{fact_id}` 或 `fact_candidate:{candidate_id}` |
| `collection_id` | `facts` |
| `kind` | `fact` |
| `title` | fact text clip 到 80 chars |
| `text_preview` / `text_full` | fact sentence |
| `source_refs` | fact 的 source refs |
| `backing_atom_ids` | fact 的 source turn ids / resolved atom ids |
| `tokens_full` | `max(1, len(text)//4)` |
| `representation_options` | `("add", "remove")` |
| `metadata.fact_status` | `candidate` / `active` / `conflict` |
| `metadata.warning` | conflict 时为 `fact_conflict` |

源码锚点：`ctxpress/hitl/cards.py:82-125`。

---

## 4. Card Collection：Available Context 如何组织

`build_context_cards()` 一次性构造四类卡片：

```text
build_context_cards()
  │
  ├─ _fact_cards()
  ├─ _segment_cards()
  ├─ tool_clusters_from_atoms() -> _tool_cards()
  ├─ _source_cards()
  └─ _collections()
```

源码锚点：`ctxpress/hitl/cards.py:26-71`。

集合统计在 `_collections()` 中生成：

| 字段 | 计算方式 |
|---|---|
| `count` | collection 中 card 数量 |
| `loaded_count` | 当前 draft 已选择的 card 数量 |
| `issue_count` | summary fallback / llm_failed / metadata warning 的数量 |
| `total_tokens` | `tokens_summary or tokens_full` 求和 |

源码锚点：`ctxpress/hitl/cards.py:360-380`。

这就是 TUI 左侧 Available Context 中 Facts / Summaries / Tools / Sources 的来源。

---

## 5. Draft 编译：Summary / Fact 如何进入最终 payload

> 核心思想：用户选择的是逻辑卡片，编译器负责把它们转换为两类物理表示：Context Manifest 和原始 payload 的安全改写。

### 5.1 LogicalContextDraft

用户选择卡片后，TUI 会提交：

```json
{
  "draft": {
    "draft_id": "draft:req_123",
    "request_id": "req_123",
    "mode": "cache_safe",
    "selections": [
      {
        "card_id": "segment:seg-auth",
        "card_kind": "segment",
        "action": "add",
        "representation": "summary"
      },
      {
        "card_id": "fact:fact:abc123",
        "card_kind": "fact",
        "action": "add"
      }
    ],
    "constraints": {
      "target_window": 200000,
      "preserve_cache_frontier": true
    }
  }
}
```

`DraftSelection` 规则：

| card kind | representation 默认值 | 说明 |
|---|---|---|
| `segment` | `summary` | 如果用户没指定，编译器默认以 summary 形式加入 |
| `fact` | `null` | Fact 总是 Manifest item |
| `source_span` | `null` | Source 总是 Manifest item |
| `tool_cluster` | `null` | 保持原始 tool chain chronology |

源码锚点：`ctxpress/hitl/compiler.py:270-314`。

### 5.2 Resolve card

`compile_logical_draft()` 首先把 selection 解析成 `ResolvedCard`：

```text
for selection in draft.selections:
  if action == remove:
      skip

  card = card_by_id[selection.card_id]
  if missing:
      hint unknown_card(error)

  resolved_card = _resolve_card(card, selection)
```

token 估算：

```text
if representation == "full" or kind in {tool_cluster, source_span}:
    token_estimate = tokens_full
elif tokens_summary is not None:
    token_estimate = tokens_summary
else:
    token_estimate = tokens_full
```

源码锚点：`ctxpress/hitl/compiler.py:35-67`、`ctxpress/hitl/compiler.py:289-295`。

### 5.3 Manifest section 生成

只有三类卡片进入 Manifest：

| 卡片 | Manifest section | 说明 |
|---|---|---|
| Fact Card | `Facts` | 所有 fact cards 都是 manifest item |
| Summary Card with `representation=summary` | `Summaries` | segment summary 作为压缩上下文注入 |
| Source Card | `Sources` | 用户选中的原文片段以 manifest 形式加入 |

`tool_cluster` 不进入 Manifest；它保持 provider 原始工具调用顺序。

`segment` 如果选择 `full`，也不进入 Manifest，而是通过 physical recipe 保留原文。

Manifest item 文本格式：

```text
- {card.title}: {card.text}
```

源码锚点：`ctxpress/hitl/compiler.py:317-355`。

### 5.4 Provider-safe Manifest 插入

`build_manifest_plan()` 会从 `ProviderGraph.preferred_manifest_slot()` 找插入位置：

```text
preferred slot:
  1. before_current_user
  2. prepend_current_user
  3. none
```

如果用户选了 Fact/Summary/Source，但没有安全插入点：

```text
hint no_safe_manifest_slot(error)
compile status = error
```

源码锚点：`ctxpress/hitl/compiler.py:69-82`、`ctxpress/hitl/manifest.py:27-40`。

Manifest 渲染格式：

```xml
<ctxpress_selected_context>
Facts:
- Auth changes must include regression tests.: Auth changes must include regression tests.

Summaries:
- Auth implementation context: Auth history: tests are required.

</ctxpress_selected_context>
```

源码锚点：`ctxpress/hitl/manifest.py:14-24`。

Materializer 支持两种插入：

| insertion | 行为 |
|---|---|
| `before_current_user` | 在当前 user message 前插入一个新的 user message |
| `prepend_current_user` | 将 manifest prepend 到当前 user content，字符串 content 会用 `<user_request>` 包住原请求 |

源码锚点：`ctxpress/hitl/manifest.py:43-127`。

### 5.5 Physical recipe：原 payload 中哪些 atom 保留

编译器不仅插入 Manifest，还要决定原 payload 中旧上下文如何压缩。

`_physical_recipe()` 初始规则：

```text
preserved_atom_ids =
  protected atoms
  + graph.protected_atom_ids
  + cache frontier 之前的 atoms (cache_safe 模式)

for atom in atoms:
  if atom in preserved_atom_ids:
      level = L3_FULL
  else:
      level = L0_METADATA
```

然后处理选中卡片：

| 选中卡片 | physical 行为 |
|---|---|
| Fact Card | 不把 backing atoms 自动升 full，只进入 Manifest |
| Summary Card `summary` | 不升 full；如果覆盖 protected/cache frontier atom，则 error |
| Summary Card `full` | 覆盖 atoms 升为 `L3_FULL` |
| Tool Cluster | 覆盖 atoms 升为 `L3_FULL`，并验证 tool use/result 完整 |
| Source Card | 不升 full，只进入 Manifest |

源码锚点：`ctxpress/hitl/compiler.py:358-439`、`ctxpress/hitl/compiler.py:442-454`。

这个设计让 Summary Card 真正发挥压缩作用：

```text
旧上下文原文 -> L0_METADATA
用户选中的 summary -> Context Manifest
protected / cache frontier -> L3_FULL 保持不动
```

### 5.6 BudgetEstimate：不偷偷丢卡

编译器估算：

```text
compiled_tokens = manifest_tokens + sum(atom physical replacement tokens)

minimum_safe_tokens =
  max(
    draft.minimum_safe_tokens,
    draft.minimum_safe_tokens_floor,
    preserved_atom_tokens
  )

selected_context_tokens =
  manifest_tokens + selected full atoms outside preserved frontier

required_tokens = max(compiled_tokens, minimum_safe_tokens + selected_context_tokens)

overflow_tokens = max(0, required_tokens - target_window)
```

如果超预算：

```text
hint context_window_exceeded(error)
preview_payload = None
```

它不会为了通过预算自动丢掉用户选中的 Summary / Fact。

源码锚点：`ctxpress/hitl/compiler.py:457-519`。

### 5.7 Materialized payload 与 release

当没有 error：

```text
1. materialize_recipe_payload()
   - 根据 physical_recipe 将非保留 atom 降为 L0 metadata

2. materialize_manifest_payload()
   - 将 Context Manifest 插入 provider-safe slot

3. CompileResult.preview_payload = rewritten payload

4. release route 创建 Recipe(materialized_payload=preview_payload)

5. coordinator.release()

6. proxy resume 后 _apply_recipe_to_body()
   - 如果 recipe.materialized_payload 是 dict，直接 json.dumps 后转发
```

源码锚点：

| 步骤 | 文件 |
|---|---|
| 编译 payload | `ctxpress/hitl/compiler.py:185-229` |
| release recipe | `ctxpress/web/routes.py:449-511` |
| 直接使用 materialized payload | `ctxpress/proxy/server.py:611-625` |

---

## 6. 一次完整实例：Fact + Summary 共同注入

### Turn N：请求被 HITL hold

用户请求：

```text
User: 继续改 auth 模块，并确保测试覆盖 refresh token rotation。
```

请求历史中已有：

```text
Turn 4: 读过 src/auth.py，发现 login() 只有 pass
Turn 5: 讨论过 auth 改动必须补 regression tests
Turn 6: 当前请求，要求改 auth 并覆盖 refresh token rotation
```

proxy 构造 review：

```text
atoms:
  a0 SYSTEM_PROMPT protected
  a1 USER_MSG old auth context
  a2 ASSISTANT tool_use Read(src/auth.py)
  a3 USER_MSG tool_result def login(): pass
  a4 USER_MSG current request protected

compact_groups:
  old auth exchange
  current request
```

### TUI 打开 HITL Context IDE

```http
GET /_api/tui/hitl-context/req_auth
```

后端：

```text
1. queue atom-level on-demand summaries
2. ensure semantic enrichment with allow_llm=False
3. build segments
4. read active segment summary artifacts
5. read fact records / semantic blocks / semantic candidates
6. build cards
7. compile empty draft for live preview
```

### Available Context 中出现 Summary Card

假设旧 auth exchange 被分成一个 segment：

```text
segment_id = seg:online:auth
label = "src/auth.py"
atom_ids = [a1, a2, a3]
```

如果没有 LLM summary，fallback 生成：

```text
src/auth.py
- Touches src/auth.py.
- High-signal terms: auth, login, refresh, token, tests.
- def login(): pass
```

Summary Card：

```json
{
  "card_id": "segment:seg:online:auth",
  "collection_id": "summaries",
  "kind": "segment",
  "title": "src/auth.py",
  "summary_status": "extractive_fallback",
  "representation_options": ["summary", "full", "remove"],
  "tokens_full": 1800,
  "tokens_summary": 80,
  "metadata": {
    "warning": "extractive_fallback",
    "source_summary_statuses": ["missing", "missing", "missing"]
  }
}
```

### Available Context 中出现 Fact Card

假设之前异步 LLM enrichment 已抽取：

```json
{
  "subject": "auth changes",
  "verb": "require",
  "object": "regression tests",
  "what": "Auth changes must include regression tests.",
  "fact_type": "constraint",
  "status": "candidate",
  "source": "llm"
}
```

Fact Card：

```json
{
  "card_id": "fact:fact:abc123",
  "collection_id": "facts",
  "kind": "fact",
  "title": "Auth changes must include regression tests.",
  "text_full": "Auth changes must include regression tests.",
  "representation_options": ["add", "remove"],
  "metadata": {
    "fact_status": "candidate",
    "fact_type": "constraint",
    "source": "llm",
    "confidence": 0.91,
    "importance": 0.82
  }
}
```

### 用户选择两张卡

```json
{
  "selections": [
    {
      "card_id": "segment:seg:online:auth",
      "card_kind": "segment",
      "representation": "summary"
    },
    {
      "card_id": "fact:fact:abc123",
      "card_kind": "fact"
    }
  ]
}
```

编译器解析：

```text
segment summary -> Manifest Summaries
fact            -> Manifest Facts

a1/a2/a3        -> L0_METADATA
a0/a4           -> L3_FULL，因为 protected
```

### CompileResult

```text
status: warning
hints:
  - extractive_fallback warning

physical_timeline:
  - base physical payload: chronological
  - Context Manifest: before_current_user

card_results:
  - segment:seg:online:auth -> physical_depth summary, placement manifest
  - fact:fact:abc123        -> physical_depth manifest, placement manifest
```

warning 不阻止 release；它只是提醒用户 summary 来自 deterministic extractive fallback。

### 最终 payload 形状

```text
[system / cached/protected content preserved]
[old auth exchange downgraded to metadata stubs]

User:
<ctxpress_selected_context>
Facts:
- Auth changes must include regression tests.: Auth changes must include regression tests.

Summaries:
- src/auth.py: src/auth.py
- Touches src/auth.py.
- High-signal terms: auth, login, refresh, token, tests.
- def login(): pass
</ctxpress_selected_context>

User:
继续改 auth 模块，并确保测试覆盖 refresh token rotation。
```

关键效果：

```text
模型看到：
  1. 当前请求原文；
  2. protected/cache-safe 的原始上下文；
  3. 用户明确选择的 fact；
  4. 用户明确选择的 summary；

模型不再看到：
  1. 大段旧 auth exchange 原文；
  2. 未选择的 facts / sources；
  3. 被编译器判定为 unsafe 的 tool chain 片段。
```

---

## 7. 状态与错误矩阵

### 7.1 Summary Card 状态

| 状态 | 来源 | 编译行为 |
|---|---|---|
| `llm_ready` | segment artifact `source=llm`，或 segment 每个 atom 都有 summary | 可作为 summary representation 进入 Manifest |
| `extractive_fallback` | segment artifact `source=rule`，或现场 fallback | 可进入 Manifest，但生成 warning |
| atom `missing/queued/running/error/unavailable` | `source_summary_statuses` metadata | 用于 UI 解释 atom-level summary 健康状况 |

注意：当前 `_segment_cards()` 中，segment artifact 只有 `source=="llm"` 会显示 `llm_ready`；其他 source 都映射为 `extractive_fallback`。

### 7.2 Fact Card 状态

| FactRecord status | 是否显示 | UI 影响 |
|---|---:|---|
| `candidate` | 是 | 正常可添加 |
| `active` | 是 | 正常可添加 |
| `conflict` | 是 | metadata.warning=`fact_conflict` |
| `superseded` | 否 | 被新事实替代 |
| `rejected` | 否 | 人工或系统拒绝 |

### 7.3 Compiler hints

| hint code | severity | 触发 |
|---|---|---|
| `unknown_card` | error | draft 选择的 card_id 已不存在 |
| `summary_unavailable` | error | segment 要 summary，但没有 summary token |
| `no_safe_manifest_slot` | error | Manifest 无 provider-safe 插入点 |
| `tool_cluster_unavailable` | error | tool cluster metadata 不存在 |
| `tool_cluster_incomplete` | error | tool use / result 不完整 |
| `tool_cluster_orphan_result` | error | 只选了 tool result，没有 tool use |
| `tool_cluster_orphan_use` | error | 只选了 tool use，没有 result |
| `card_atom_unavailable` | error | card 引用的 atom 不在当前 review |
| `summary_overlaps_preserved_context` | error | summary 试图覆盖 protected/cache frontier atom |
| `extractive_fallback` | warning | Summary Card 使用 fallback |
| `context_window_exceeded` | error | 编译结果超出 target window |
| `provider_validation_error` | error | materializer/provider payload 校验失败 |

---

## 8. Summary Card 与 Fact Card 的本质差异

| 维度 | Summary Card | Fact Card |
|---|---|---|
| 代表什么 | 一段上下文的压缩表达 | 可复用的结构化事实 |
| backing object | `Segment` | `FactRecord` / `SemanticBlock` / `SemanticCandidate` |
| 是否可以 rule fallback | 可以 | 不可以直接 fallback |
| source refs | segment covered atoms | fact provenance |
| 用户 representation | `summary` 或 `full` | add/remove |
| 编译结果 | summary 进 Manifest；full 保留原 atoms | 总是进 Manifest |
| 风险提示 | fallback warning、summary health | conflict warning |
| 生命周期 | freshness/content_hash | same_as/supersedes/contradicts/related_to |

一句话：

```text
Summary Card 是“这段旧上下文怎么压缩给模型看”；
Fact Card 是“哪些事实值得作为明确记忆/约束交给模型”。
```

---

## 9. 当前实现的几个关键观察

### 9.1 HITL 卡片生成路径不阻塞 LLM

`/_api/tui/hitl-context/{request_id}`、`draft`、`compile`、`release` 都会确保 semantic enrichment，但传入的是 `allow_llm=False`。因此 pending request 的 UI 刷新不会卡在 LLM 调用上。

这意味着：

```text
刚打开 HITL：
  Summary Cards 通常可立即出现，因为有 extractive fallback；
  Fact Cards 可能为空，因为规则 fallback 不生成 fact；

后台/历史已有 LLM enrichment：
  FactRecords / SemanticCandidates / LLM SummaryArtifacts 会被读取出来；
```

### 9.2 Summary fallback 是可用但带 warning 的压缩层

Summary Card fallback 不是“假装 LLM summary ready”。它以 `summary_status=extractive_fallback` 和 `metadata.warning=extractive_fallback` 明确暴露给 UI 和 compiler。

编译器会发出 warning：

```text
Summary card {title} uses deterministic extractive fallback.
Suggested action: inspect source before release
```

源码锚点：`ctxpress/hitl/compiler.py:152-162`。

### 9.3 Fact 卡片比 Summary 卡片更保守

Fact Card builder 会过滤 rule source。这是当前代码中最重要的产品语义之一：

```text
规则可以帮你看懂片段，但不能替你制造事实。
```

规则生成的 fact candidate 即便存在，也不会直接出现在 Fact collection；用户确认后的 semantic block 才能作为 Fact Card 出现。

### 9.4 FactRecord 的 human source 已被模型支持，但当前确认路径主要写 SemanticBlock

`FactRecord.source` 类型支持 `"llm"` 和 `"human"`，`_fact_cards()` 也接受 human fact records。当前 TUI confirm candidate 路径创建的是 `SemanticBlock(trust_level="human_confirmed")`，并通过 semantic block 路径进入 Fact Card。

这给未来扩展留下了空间：

```text
human-authored structured FactRecord
  -> source="human"
  -> status="active"
  -> Fact Card
```

### 9.5 Summary Card 编译为 Manifest，不使用 atom L2 替换

在 logical compiler 中，选中 segment summary 后：

```text
segment summary text -> Context Manifest
segment backing atoms -> 默认 L0_METADATA
```

这不同于老的 recipe L2 summary 替换路径。这里 summary 是一张逻辑卡片，被显式注入 `<ctxpress_selected_context>`。

### 9.6 编译器不会静默降级用户选择

如果用户选了太多 Fact/Summary/Source/full Segment：

```text
compiler reports context_window_exceeded
preview_payload = None
release returns compile_failed
```

它不会暗中删掉最大卡片，也不会把 full 偷偷换成 summary。

---

## 10. 代码级最小心智模型

如果只记住一条路径，就是这条：

```text
GET /_api/tui/hitl-context/{request_id}
  -> _ensure_tui_semantic_enrichment(allow_llm=False)
  -> _hitl_context_cards()
     -> segments from store or compact_groups fallback
     -> segment_summary_artifacts by segment_content_hash
     -> fact_records active/candidate/conflict
     -> semantic_blocks active
     -> semantic_candidates candidate
     -> build_context_cards()
        -> _fact_cards()
        -> _segment_cards()
  -> compile_logical_draft()
     -> _resolve_card()
     -> _manifest_sections()
     -> build_manifest_plan()
     -> _physical_recipe()
     -> _budget_estimate()
     -> materialize_recipe_payload()
     -> materialize_manifest_payload()
  -> HitlContextIdeDto
```

再浓缩一点：

```text
Summary Card:
  Segment + SummaryArtifact/atom summaries/extractive fallback
  -> ContextCardDto(kind="segment")
  -> Manifest Summaries when selected as summary

Fact Card:
  LLM/human FactRecord or human-confirmed SemanticBlock or LLM/human Candidate
  -> ContextCardDto(kind="fact")
  -> Manifest Facts when selected
```

---

## 11. 与老式“自动压缩”的区别

传统 auto rewrite：

```text
atoms
  -> propose_recipe()
  -> apply_recipe()
  -> rewritten payload
```

HITL Context IDE：

```text
atoms + segments + facts
  -> available cards
  -> user logical draft
  -> compiler
  -> physical recipe + Context Manifest
  -> materialized payload
```

区别：

| 维度 | Auto rewrite | HITL Context IDE |
|---|---|---|
| 决策主体 | 系统 proposal | 用户选择 |
| 语义单位 | Atom level | Card level |
| Summary 呈现 | L2 replacement | Manifest summary item |
| Fact 呈现 | 无显式 fact inventory | Fact Card inventory |
| 可解释性 | per-atom diff | card lineage + manifest + hints |
| LLM 调用 | optional summary cache | enrichment 可选，compiler 不调用 |

---

## 12. 结论

ctxpress 当前 HITL 组装层已经形成了一个清晰的两阶段模型：

```text
阶段 A：派生可理解的逻辑卡片
  - Summary Card 来自 segment summary / atom summaries / extractive fallback；
  - Fact Card 来自 LLM/human structured facts，规则 fallback 被拒绝；

阶段 B：确定性编译用户选择
  - Fact 与 Summary summary representation 进入 Context Manifest；
  - full segment / tool cluster 保持原始 chronology；
  - protected/cache frontier 永远优先保留；
  - 超预算或 provider unsafe 时显式报错。
```

这套机制的核心价值不是“自动少发 token”，而是：

```text
把上下文组装从不可见的压缩策略，变成用户可检查、可选择、可追溯、可编译的卡片系统。
```
