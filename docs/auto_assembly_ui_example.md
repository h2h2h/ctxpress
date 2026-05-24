┌─────────────────────────────────────────────────────────────┐
│                    LLM 收到的完整上下文                       │
├─────────────────────────────────────────────────────────────┤
│                                                             │
│  ┌─────────────────────────────────────────────────────┐   │
│  │ System Prompt（系统提示词）                           │   │
│  │ ├── 1. Provider 特定提示词（根据模型选择）            │   │
│  │ ├── 2. 环境信息（工作目录、平台、日期）               │   │
│  │ ├── 3. 技能列表摘要（告知有哪些技能可用）             │   │
│  │ └── 4. 指令文件（CLAUDE.md/AGENTS.md）               │   │
│  └─────────────────────────────────────────────────────┘   │
│                           ↓                                 │
│  ┌─────────────────────────────────────────────────────┐   │
│  │ Messages（对话历史）                                  │   │
│  │ ├── User 消息（用户的请求）                          │   │
│  │ ├── Assistant 消息（LLM 的回复）                     │   │
│  │ ├── Tool Calls（工具调用记录）                       │   │
│  │ └── Tool Results（工具返回结果）                     │   │
│  └─────────────────────────────────────────────────────┘   │
│                           ↓                                 │
│  ┌─────────────────────────────────────────────────────┐   │
│  │ Tools（工具定义）                                     │   │
│  │ ├── 内置工具（Read, Write, Bash...）                 │   │
│  │ ├── Skill 工具（包含当前可用的技能列表）              │   │
│  │ └── MCP 工具（外部工具服务器提供的工具）              │   │
│  └─────────────────────────────────────────────────────┘   │
│                                                             │
└─────────────────────────────────────────────────────────────┘

# 3 HITL 中 Auto Assembly 视图重构方案

## 目标

本方案只针对 `3 hitl` 页面里的 **auto assembly 视图**。当前 manual HITL 选卡/编辑 UI 先保持不变，不在这一轮重构范围内。

`3 hitl` 中的 auto assembly 视图不应该像调试面板，而应该像一个“当前 context window 账本”。用户进入这个视图时，首先要直观看到：

1. LLM 这次实际会收到哪些上下文组成部分。
2. 每个部分大概占用了多少 token。
3. 哪些内容是固定保留的，哪些是 ctxpress 选择加入的 Memory Card。
4. ctxpress 选择的 Memory Card 来自哪个 MemoryEvent、哪轮 turn、哪些 facts/source spans。
5. 如果后续需要进入 manual HITL，再跳转到现有 HITL 编辑界面。

`decision_trace`、原始 similarity score、hash、embedding、candidate_set 细节、materialization 内部结构等内容默认不展示。这些信息更适合进入 log，或者放到一个显式的 debug/advanced overlay 中。

## 核心心智模型

这一轮重构的重点是让 auto assembly 的结果更像一个可理解的 context window，而不是暴露内部调试对象。底层仍然可以沿用当前已经成型的 assembly 模型：

```text
MemoryEvent
  -> projected context cards
  -> selected card + depth
  -> AssemblyPlan
  -> materialized payload preview
```

本阶段的边界：

- auto assembly：系统根据 retrieval 结果、card 排名、budget 自动选择，本视图负责解释“最终放进了什么”。
- manual HITL：用户手动选卡和调 depth 的 UI 暂不改。

因此主界面先做成只读的 `Context Window Composition`。用户如果要接管选择，再进入现有 manual HITL 流程。

## 主界面信息架构

主界面建议分成三层。

第一层：本次上下文窗口总览

- 当前视图：`auto assembly`
- model 与 context window
- compiled tokens / window tokens / remaining tokens
- materialization strategy：例如 `replacement`
- 状态：ready / indexing / fallback / overflow

第二层：Context Window Timeline

按 LLM 实际收到的顺序展示上下文组成：

- Provider/System 固定部分
- Tools 固定部分
- Recent conversation 保留部分
- CtxPress Memory Context
- Current user turn

每一段只展示名称、token、状态和一行摘要，不直接塞 full text。按 Enter 打开详情窗口。

第三层：Memory Context 解释区

只对 `CtxPress Memory Context` 展开解释，按 MemoryEvent 分组展示被选中的 cards：

- MemoryEvent 摘要
- 被选中的 cards 数量和 token
- 每张 card 的类型：turn summary / fact / tool evidence / source span
- depth：summary / detail / full 等
- 追溯路径：MemoryEvent -> turn -> fact/source refs

这里展示的是“为什么这块内容出现在上下文里”的用户可理解版本，不展示 raw decision trace。

## 效果图：主界面

```text
┌──────────────────────────────────────────────────────────────────────────────────────────────┐
│  3 HITL · Auto Assembly                                      ready · replacement · auto plan  │
│  request 52896d673226 · deepseek-v4-flash                     41.8k / 200k tokens · 158.2k free│
├──────────────────────────────────────────────────────────────────────────────────────────────┤
│ Context Window                                                                            │
│                                                                                              │
│  order   section                         tokens      state      summary                       │
│  ──────────────────────────────────────────────────────────────────────────────────────────  │
│   01     Provider / System              6.2k        fixed      runtime, platform, policies     │
│   02     Tools                           18.4k       fixed      callable tool schemas           │
│   03     Recent Conversation             12.7k       kept       last 6 complete turns           │
│   04   > CtxPress Memory Context         2.1k        selected   3 cards from 2 MemoryEvents     │
│   05     Current User Turn               0.8k        fixed      "那 维克托 有什么使用技巧"       │
│                                                                                              │
│  Token mix                                                                                   │
│  [system 6.2k] [tools 18.4k] [recent 12.7k] [memory 2.1k] [current 0.8k] [free 158.2k]          │
├──────────────────────────────────────────────────────────────────────────────────────────────┤
│ Selected Memory Cards                                                                        │
│                                                                                              │
│  event:b229a511e81b64ce3c                         2 cards · 1.4k tokens · open               │
│    > turn summary  detail  0.9k  "那 维克托 有什么使用技巧..."                                │
│      path: MemoryEvent b229 -> turn 52896d673226                                             │
│      reason: related to current champion question                                             │
│                                                                                              │
│    > fact          summary 0.2k  "用户正在询问英雄联盟维克托玩法..."                          │
│      path: MemoryEvent b229 -> turn 52896d673226 -> fact                                     │
│      reason: compact durable fact                                                            │
│                                                                                              │
│  event:88382af6d1f3530295                         1 card  · 0.7k tokens · closed             │
│    > turn summary  summary 0.7k  "用户之前询问鳄鱼怒气机制..."                                │
│      path: MemoryEvent 883 -> turn 9f5fbfcc2023                                              │
│      reason: nearby game-mechanics context                                                    │
├──────────────────────────────────────────────────────────────────────────────────────────────┤
│ Enter open · p payload preview · l logs · r refresh · h open HITL editor · a accept · q back   │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

## 效果图：展开固定部分

固定部分展开后仍然不直接展示 full text，而是展示分段摘要和 token 分布。用户需要继续展开时，再打开 raw preview。

```text
┌──────────────────────────── Provider / System ────────────────────────────┐
│ tokens: 6.2k · state: fixed · placement: payload.system                    │
├───────────────────────────────────────────────────────────────────────────┤
│  block                         tokens       preview                        │
│  ────────────────────────────────────────────────────────────────────────  │
│  Provider runtime              1.1k         model/provider compatibility    │
│  Environment                   0.4k         cwd, platform, current date     │
│  Developer instructions        3.8k         behavioral and tool policy      │
│  Project instructions          0.9k         repo-local guidance             │
│                                                                           │
│  This section is fixed for this request. It is not selected by ctxpress.   │
│                                                                           │
│  Enter raw preview · Esc close                                             │
└───────────────────────────────────────────────────────────────────────────┘
```

## 效果图：展开 Memory Card

Memory Card 展开时重点展示“内容本身”和“追溯路径”。score 可以省略；如果需要排查，提示用户去 log。

```text
┌──────────────────────────── Memory Card Detail ───────────────────────────┐
│ card: turn:52896d673226:summary                                            │
│ type: turn summary · selected depth: detail · tokens: 0.9k                 │
│ source: event:b229a511e81b64ce3c                                           │
├───────────────────────────────────────────────────────────────────────────┤
│ Content Preview                                                            │
│                                                                           │
│  User asked about Viktor gameplay tips. The assistant explained spacing,   │
│  laser usage, wave control, scaling, and teamfight positioning.            │
│                                                                           │
├───────────────────────────────────────────────────────────────────────────┤
│ Trace                                                                      │
│                                                                           │
│  Current request                                                           │
│    "有什么选手 维克托 用得很好"                                             │
│        │                                                                  │
│        ▼                                                                  │
│  MemoryEvent                                                               │
│    event:b229a511e81b64ce3c · open                                         │
│    summary: 用户正在连续询问英雄联盟维克托玩法                              │
│        │                                                                  │
│        ▼                                                                  │
│  Source turn                                                               │
│    turn 52896d673226 · "那 维克托 有什么使用技巧"                           │
│        │                                                                  │
│        ├─ facts: 1 selected                                                │
│        └─ source spans: 2 available                                        │
│                                                                           │
│  Debug details are written to log: retrieval score, decision trace, hashes.│
│                                                                           │
│  d change depth · space toggle · Enter raw turn · Esc close                │
└───────────────────────────────────────────────────────────────────────────┘
```

## Auto 模式下应该隐藏或降级的内容

默认不在主界面显示：

- `decision_trace`
- embedding ref / vector / embedding model 细节
- content hash / payload hash
- raw candidate set JSON
- raw retrieval trace
- exact similarity score
- assembly item 内部排序依据

可以保留但放到 log 或 advanced overlay：

- retrieval event scores
- turn rerank scores
- blocked depths
- remaining_before / remaining_after
- materialization diff internals
- fallback reason 的完整 trace

主界面只展示用户可理解的解释：

- selected because related to current request
- selected because it is a durable fact
- selected because it belongs to a nearby MemoryEvent
- omitted because it would exceed budget
- omitted because recent conversation already contains it

## 推荐的交互

```text
↑/↓       move
Enter     open selected section/card detail
h         open existing manual HITL editor
p         preview materialized payload
l         open related logs/debug trace
r         refresh memory/index state
a         accept/release
Esc       close overlay/back
```

## 实现建议

第一步先改 TUI 呈现，不必重做 assembly 算法：

1. 从已有 `pipeline_trace.assembly`、`pipeline_trace.materialization`、HITL `CompileResult` 中整理一个 view model。
2. 新增 `context_window_sections`，统一描述 fixed/recent/memory/current 几类 section。
3. 对 memory section 使用已有 cards，并按 `origin_event_id` 分组。
4. 主界面只展示 section 和 selected cards。
5. `decision_trace` 从主界面移除，改为 log/advanced。

建议的 view model 形状：

```json
{
  "mode": "auto",
  "status": "ready",
  "materialization_strategy": "replacement",
  "token_summary": {
    "context_window": 200000,
    "compiled_tokens": 41800,
    "remaining_tokens": 158200
  },
  "sections": [
    {
      "section_id": "system",
      "label": "Provider / System",
      "kind": "fixed",
      "tokens": 6200,
      "placement": "payload.system",
      "summary": "runtime, platform, policies"
    },
    {
      "section_id": "memory",
      "label": "CtxPress Memory Context",
      "kind": "memory",
      "tokens": 2100,
      "summary": "3 cards from 2 MemoryEvents",
      "event_groups": [
        {
          "event_id": "event:b229a511e81b64ce3c",
          "summary": "用户正在连续询问英雄联盟维克托玩法",
          "cards": [
            {
              "card_id": "turn:52896d673226:summary",
              "card_kind": "turn_summary",
              "selected_depth": "detail",
              "tokens": 900,
              "source_turn_ids": ["52896d673226"],
              "reason": "related to current champion question"
            }
          ]
        }
      ]
    }
  ]
}
```
