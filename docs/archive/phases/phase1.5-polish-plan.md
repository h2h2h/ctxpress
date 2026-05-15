# Phase 1.5 Polish Plan: M9-M14

> 创建日期：2026-05-06
> 目的：在进入 Phase 2 之前，把 Phase 1.5 的观测基座补到“准确、完整、好看、可信”。

Phase 1.5 M1-M8 已经完成 Web UI 切换、实时数据、Inspector 初版、TUI 移除、
打包与文档迁移。但真实使用 `opencode + deepseek-v4-flash` 后暴露出两个必须
在 Phase 2 前处理的问题：

1. token / context-window / cache 的计算与 UI 语义还没有完全统一；
2. Inspector 还不能无遗漏地展示一轮请求中的完整上下文；
3. OpenCode/DeepSeek 的辅助请求会触发 session 识别碰撞，导致 turn 被归入
   错误 session；
4. M10 后 UI 信息架构已经成型，但 Inspector 展示边界、长文本折叠、工具
   definition 展开、tooltip 与 session 起始时间还需要最后一轮 polish；
5. M11 修复了辅助请求彼此碰撞，但同一次 OpenCode conversation 仍可能拆成
   main-answer session 与 title/meta session，裸 session 列表对用户仍显得杂乱；
6. M13 已经把 main / title / meta sessions 归成 conversation，但真实
   OpenCode subagent / `task` 调用会派生出新的 child session；这些 child
   sessions 仍可能因为首条 user 不同而形成独立 conversation。用户还需要
   删除本地 conversation 记录的能力，避免测试数据长期堆积。

这些问题会直接影响 Phase 2 的 recipe / HITL 设计。如果用户当前都不能确信
“ctxpress 看到的 session、conversation、turn、上下文和 token 是完整且准确的”，
就不应该继续做上下文编辑。

## 输入资料

- [`DESIGN-x.ai.md`](../design/DESIGN-x.ai.md)：Phase 1.5 收尾 UI 视觉方向。暗色、
  极简、工程感、少圆角、无装饰阴影，靠层级、留白、边框与交互呈现信息。
- [`research/context-cache-logic.md`](../../research/context-cache-logic.md)：当前
  Context Window、Composition、Cache token 逻辑调研。
- 真实测试基线：`opencode run --model deepseek/deepseek-v4-flash` 通过
  ctxpress 后可捕获约 12K token 的 OpenAI-compatible streaming 请求，其中
  tools 占主要部分。

## 总目标

- 尽可能清晰、直观、美观地让用户感受到当前完整上下文信息；
- 每个 turn 必须归属到正确底层 session，不能因为客户端辅助请求模板相同而串台；
- UI 层必须能把同一次用户对话里的 main / title / meta 请求归成同一个
  conversation，避免裸 session 列表刷屏；
- UI 层还必须识别 `task` / subagent 派生关系，把 parent conversation 与
  child sessions 归组，同时保留底层 session 独立性；
- 不遗漏任何 system prompt、tool definition、message、tool call、tool
  result 或 raw request 字段；
- 所有 token / cache / context-window 计算有清晰、统一、可测试的语义；
- 鼠标点击任意概览区域，都能进入对应细节；
- 为 Phase 2 recipe / HITL UI 留出稳定布局位置，但不提前实现 recipe 编辑。

## M9: Observability Accuracy + Full Context Inspector

### 核心判断

M9 是数据正确性任务，不是视觉重构。它必须先于 M10 完成，或者至少先冻结 API
contract。M10 的图形化表达只能基于 M9 的稳定数据语义。

### 目标

- `BudgetBar` 不再硬编码 `200_000`；
- context-window 由后端按 model + config 解析，并返回前端；
- cache ratio 全链路统一，fresh input 必须纳入分母；
- OpenAI-compatible / DeepSeek usage 语义必须修正；
- 默认 MemoryStore 模式下，点击当前进程内的 turn 也能看到完整 raw context；
- Inspector 能完整展示一轮请求的所有上下文，不只展示 system + 最近 message；
- raw JSON tab 作为最终兜底，保证“无遗漏”。

### Token 语义契约

`TokenUsage` 的字段语义必须统一为：

| 字段 | 语义 |
|---|---|
| `input_tokens` | fresh / uncached input tokens |
| `cache_read_input_tokens` | provider prompt cache hit tokens |
| `cache_creation_input_tokens` | provider prompt cache write/create tokens |
| `output_tokens` | completion / output tokens |

预算使用量：

```text
used_tokens = input_tokens + cache_read_input_tokens + cache_creation_input_tokens
```

cache hit ratio：

```text
cache_hit_ratio = cache_read_input_tokens /
  (input_tokens + cache_read_input_tokens + cache_creation_input_tokens)
```

如果 provider 没有 usage，则回退到 `PayloadAnalysis.total_tokens`，但 API 必须标注
这是 estimate。

### DeepSeek / OpenAI-compatible 修正

当前风险点：OpenAI-compatible 响应中的 `prompt_tokens` 通常是总 prompt tokens，
`prompt_tokens_details.cached_tokens` 或 DeepSeek 的 `prompt_cache_hit_tokens`
是其中的 cache hit 子集。不能把 `prompt_tokens` 直接当 fresh input。

修正优先级：

1. 若存在 DeepSeek 风格 `prompt_cache_miss_tokens`，用它作为 `input_tokens`；
2. 若存在 `prompt_tokens_details.cached_tokens`，则
   `input_tokens = max(prompt_tokens - cached_tokens, 0)`；
3. 若只存在 `prompt_tokens`，才把它当 `input_tokens`；
4. `cache_read_input_tokens` 优先取 `prompt_cache_hit_tokens`，否则取
   `prompt_tokens_details.cached_tokens`；
5. OpenAI-compatible 没有明确 cache write 时，`cache_creation_input_tokens = 0`。

必须为 Anthropic、OpenAI 标准、OpenAI cached、DeepSeek hit/miss 分别加测试。

### API Contract

`/_api/turns/{turn_id}` 至少补充：

```json
{
  "budget": {
    "used_tokens": 12300,
    "context_window": 200000,
    "used_source": "provider_usage",
    "context_window_source": "config_default | model_heuristic | config_override"
  },
  "analysis": {
    "total_tokens": 12317,
    "is_estimate": true,
    "system_tokens": 3269,
    "tool_definitions_tokens": 9033,
    "history_messages_tokens": 0,
    "current_message_tokens": 15
  }
}
```

说明：

- `budget.used_tokens` 用 provider usage 优先；
- `analysis.total_tokens` 是静态估算，用于 composition breakdown；
- UI 必须明确区分 provider truth 与 tokenizer estimate；
- `context_window` 不能在前端硬编码。

### Full Inspector Contract

`/_api/turns/{turn_id}/messages` 应升级为“context inspector endpoint”，可命名仍
保持兼容，但返回结构必须覆盖完整上下文：

- metadata：format、model、stream、request_id、timestamp；
- system：完整 system blocks / system messages，带原始 index；
- tools：完整 tool definitions，包含 name、description、schema/raw JSON、
  token estimate；
- messages：完整 message timeline，**不要跳过 role=system**，每条 message
  保留 role、index、content blocks、plain text preview、raw JSON；
- raw_request：完整 scrubbed raw JSON；
- current_message_index：最后一条 user message 的原始 index。

UI 层可以避免重复展示，但 raw JSON tab 必须能证明没有遗漏。

### 完成定义

- opencode + deepseek-v4-flash 一轮请求后：
  - Budget 显示 used/context window，used 接近 provider 报告的总 prompt usage；
  - Cache 显示 hit/create/fresh，hit ratio 与公式一致；
  - Composition 显示 system/tools/history/current 的 estimate，并明确是当前请求构成；
  - Inspector 中可以看到 full system、full tools、full messages、raw JSON；
  - 不开启 persistence 时，当前进程内新 turn 也可以打开完整 Inspector；
  - 开启 persistence 重启后，warmup turn 也可以打开完整 Inspector。
- Python tests 覆盖 usage parsing、budget API、full inspector extraction；
- 前端 typecheck/build 通过；
- 用真实 opencode smoke test 手动验收一次。

## M10: UI Foundation Refresh

### 核心判断

M10 不是“最终产品 UI”，而是 Phase 2 前的 UI 地基重构。它要把当前 demo-like
dashboard 提升为 context workspace，但不实现 recipe editor、拖拽或 HITL。

### 视觉方向

遵循 [`DESIGN-x.ai.md`](../design/DESIGN-x.ai.md)，但按 ctxpress 的工具属性做克制适配：

- dark-first：`#1f2228` 或非常接近的背景；
- 单色为主：白色和不同透明度灰白建立层级；
- 功能色只用于必要状态：cache hit / warning / error / focus；
- 无渐变、无装饰图形、无 box-shadow；
- sharp corners 为默认，最多 4px radius；
- monospace 用于数字、token、按钮、技术标签；
- UI 应像工作台，不像 landing page；
- 不做卡片套卡片，不做营销式 hero。

### 信息架构

目标布局：

- 左侧：Session rail，显示 session、model、last activity、turn count、cache 简况；
- 中间：Context overview + Turn timeline；
- 右侧：Inspector / Details drawer，点击任意 session、turn、composition segment、
  cache segment 后展示对应细节。

为 Phase 2 预留：

- 中间或右侧可以在未来切换到 recipe workspace；
- 当前不出现 recipe、level、drag/drop 控件；
- 不提前引入 dnd-kit。

### 可视化组件

允许把当前各种 bar 升级为更高级表达，但必须以清晰为先：

- Context Window：大号数字 + circular / radial gauge 或单一进度条，显示
  `used / context_window`；
- Composition：stacked token strip + optional donut，展示 system/tools/history/current；
- Cache：hit/create/fresh 的 segmented ring 或 compact token-flow visualization；
- Turn Timeline：每个 turn 保留模型、状态、token、duration、cache hit；
- Inspector：从 modal 升级为 drawer 或 split panel，支持 Structured / Raw tabs。

交互原则：

- 点击 Context Window → 显示 budget 计算来源；
- 点击 Composition segment → Inspector 聚焦对应 system/tools/history/current；
- 点击 Cache segment → 显示 provider usage 原始字段；
- 点击 Turn → 打开完整 context inspector；
- 所有长文本必须 wrap，不允许撑破容器；
- 所有固定格式区域要有稳定尺寸，避免 hover / loading 造成布局跳动。

### 组件地基

M10 可以重构出这些基础组件：

- `MetricNumber`
- `TokenGauge`
- `TokenDonut` 或 `TokenComposition`
- `SegmentedTokenStrip`
- `SessionRail`
- `TurnTimeline`
- `InspectorDrawer`
- `StructuredContextView`
- `RawJsonView`
- `PanelHeader`
- `EmptyState`

这些组件要服务当前功能，也要给 Phase 2 recipe UI 留出扩展点。

### 完成定义

- 真实 opencode + deepseek-v4-flash 捕获数据能在首屏清晰理解：
  - 当前使用量；
  - system/tools/history/current 比例；
  - cache hit/create/fresh；
  - turn 列表；
  - 完整上下文入口。
- 点击任意 turn 能在 500ms 内打开完整 Inspector；
- 桌面宽屏、普通 laptop、移动宽度无文本重叠；
- 前端 typecheck/build 通过；
- 至少用浏览器截图验证桌面和移动布局；
- 不引入 recipe/HITL/drag/drop 功能；
- 不引入重型 UI 库。

## M11: Session Classification + Auxiliary Request Collision Fix

### 核心判断

M11 是数据归属正确性任务，优先级高于所有 UI polish。真实使用中观察到的
“某次 turn 进入其他 session”不是前端渲染问题，也不是 SQLite / MemoryStore
写错，而是 session fingerprint heuristic 对 OpenCode/DeepSeek 辅助请求不够
稳健。

当前 `identify_session()` 使用“工具列表 + 第一条 user message”识别 session。
这对主 agent turn 基本可用，但 OpenCode/DeepSeek 会发送无 tools 的辅助请求：

- `tools = []`；
- `messages` 中有多条 user；
- 第一条 user 是固定模板；
- 后面的 user 才是真正区分当前会话的内容。

结果是多个不同会话的辅助请求被折叠进同一个 session。M11 必须先修复这个
碰撞，再继续做 Phase 2。

### 目标

- 修复 no-tools + multi-user 请求的 session collision；
- 保持有 tools 的主 agent 请求稳定性；
- 不做数据库迁移；
- 不改变 payload；
- 不改 Web UI；
- 用 synthetic fixtures 覆盖复现，不依赖用户本地数据库。

### Session 识别契约

`identify_session(body, fmt)` 的最小契约：

| 请求形态 | session 识别信号 |
|---|---|
| 有 tools 的主请求 | tools signature + 首个有效 user message |
| 无 tools，只有一条 user | 该 user message |
| 无 tools，多条 user | 不使用固定模板式第一条 user；使用最后一条或明确 content-bearing user，并加入辅助请求 marker |
| 无 user，有 system | system prefix fallback |
| 无任何信号 | anonymous UUID |

说明：

- “有 tools”仍视为 agent 主请求，因为 OpenCode / Claude Code 的工具集合在同一
  主会话内稳定，且首个 user 通常是会话 opener；
- “无 tools + 多 user”应视为辅助 / meta 请求候选，不能让固定模板成为跨会话
  合并信号；
- M11 不要求把辅助请求隐藏或单独建 UI 分组，但必须避免不同真实上下文碰撞；
- 已有持久化数据库不会自动重分组，修复只保证新捕获请求正确归属。

### 完成定义

- 两个 OpenAI-compatible synthetic body：
  - `tools = []`；
  - 第一条 user 完全相同；
  - 第二条 user 不同；
  - 识别出的 `session_id` 必须不同。
- 同一个 no-tools multi-user body 重复识别必须稳定；
- no-tools single-user fallback 不回归；
- tools-present 主请求不回归；
- dynamic system prompt / appended history / different tool set 现有测试继续通过；
- Python tests 通过。

## M12: Inspector + Context Metrics UI Polish

### 核心判断

M12 是 Phase 1.5 的最后一轮产品体验收尾。M10 已经把 UI 从 demo dashboard
升级为三栏 context workspace；M12 不再重构整体布局，而是修正细节信息边界和
可用性：Inspector 只展示“当前 turn 的完整上下文 / 请求内容”，Composition
和 Cache 作为概览指标提供准确 tooltip 和细节解释。

### 目标

- SYSTEM 默认预览，用户可展开完整文本；
- TOOLS 默认紧凑展示，用户可展开 description / schema / raw JSON；
- Inspector 中移除 Cache section；
- Inspector Structured tab 建议顺序为 REQUEST metadata → SYSTEM → TOOLS →
  MESSAGES；
- Raw tab 继续作为完整 scrubbed raw request 兜底；
- Session rail 展示 session 开始时间；
- Composition / Cache 的 label 或图标 hover/focus 时显示解释；
- 不引入新 UI 库，不改 Python API，除非现有 API 缺字段导致无法满足需求。

### Inspector 信息边界

Inspector 应展示当前 turn 的“上下文内容”：

- REQUEST metadata：model、format、stream、max_tokens、temperature、
  tool_choice 等轻量请求参数；
- SYSTEM：完整 system blocks / OpenAI system messages；
- TOOLS：完整 tool definitions，包含 name、description、schema/raw JSON；
- MESSAGES：完整 message timeline，包含 text、tool_use、tool_result 与 raw
  message JSON；
- RAW：完整 scrubbed raw request。

Inspector 不展示 Cache。Cache 是 provider usage / 观测指标，应留在 context
overview 的 Cache visualization 和 tooltip 里。

### Tooltip 语义

Composition：

| 标签 | 解释 |
|---|---|
| System | system prompt blocks / system messages 的 token estimate |
| Tools | tool definitions 的 token estimate |
| History | 当前请求中历史消息的 token estimate |
| Current | 当前 / 最新 user message 的 token estimate |

Cache：

| 标签 | 解释 |
|---|---|
| Hit | provider prompt cache read tokens |
| Create | tokens written into provider prompt cache |
| Fresh | uncached input tokens |

### 完成定义

- 点击 turn 打开 Inspector 后，SYSTEM / TOOLS / MESSAGES 都能完整查看；
- 长 SYSTEM 默认折叠，不撑破 drawer；
- tool description / schema 可展开查看；
- Inspector 不再出现 Cache section；
- Session rail 能看到 session start time；
- Composition 和 Cache tooltip 解释准确，可 hover/focus 触发；
- 桌面、平板、移动端无明显文本重叠；
- `npm run typecheck` 和 `npm run build` 通过。

### M12 Follow-up: Session Selection Inspector Sync

真实体验中还有一个轻量交互缺口：当 Inspector 已打开时，用户点击切换左侧
session，右侧 Inspector 应切换到该 session 的最新 turn；如果 Inspector 关闭，
则不应因为点击 session 而强行打开 drawer。

这是 M13 前可以独立完成的小修：

- 仅改前端状态流；
- `selectSession(id)` 拉取 turns 后取得 latest turn；
- 保持 `turnDetail` 更新；
- 如果当前 `inspectorTurnId` 非空且 latest 存在，则 `openInspector(latest.turn_id)`；
- 如果 Inspector 当前关闭，则只切换 overview，不自动打开；
- M13 改成 conversation rail 后，这个行为继续保留，只是触发对象从 session
  变成 conversation。

## M13: Conversation Grouping + Session Rail Cleanup

### 核心判断

M11 解决的是“辅助请求互相串台”的底层 session fingerprint 问题，但真实
OpenCode/DeepSeek 会为同一次用户对话发多条不同形态的请求：

- main answer request：有 tools，通常 `roles=[system,user]`；
- title / meta request：无 tools，`temperature=0.5`，通常
  `roles=[system,user(template),user(actual)]`；
- 后续还可能有摘要、标题更新、索引等辅助请求。

这些请求不应强行合并成同一个 `session_id`。底层 session 仍应表示“同形态请求
流”，这样 token、composition、cache 与 Inspector 语义保持清晰。但 UI 上应新增
更高一层的 `conversation`，把同一次用户对话下的 main / auxiliary sessions
归在一起，左侧默认展示 conversation，而不是裸 sessions。

### 目标

- 引入可派生的 `conversation_id` 与 `request_kind`；
- 左侧列表从 `SessionRail` 产品语义升级为 conversation-first；
- main-answer session 作为 conversation 主体；
- title/meta/auxiliary sessions 默认折叠或以辅助标签展示，不再作为主列表项刷屏；
- 点击 conversation 默认选中 main/latest turn；
- Inspector / TurnTimeline 仍可查看 auxiliary turn，但辅助请求不污染主 metrics；
- 优先按 raw request 派生，不做 SQLite migration。

### Request Kind 契约

| kind | 识别线索 | UI 语义 |
|---|---|---|
| `main` | tools present | 用户真正关心的 agent answer request |
| `auxiliary` | no tools + multi-user + no assistant | title/meta/summary 等辅助请求候选 |
| `normal` | no tools + assistant present，或 no tools + single user | 普通 no-tools chat 或简单请求 |

### Conversation 归组契约

最小可行规则：

- `main`：conversation key 使用首个有效 user message hash；
- `auxiliary`：conversation key 使用最后一个有效 user message hash；
- `normal`：conversation key 使用 session key / first user，避免误并入 main；
- 同一 key、相近时间窗口、同 model / format 的请求可归为同一 conversation；
- 不同真实 user 内容必须归到不同 conversation；
- 已有旧数据库可以按 raw_request 派生 conversation，不要求 migration。

说明：

- `session_id` 仍然保留，是请求层 / 存储层 ID；
- `conversation_id` 是 UI / 产品层分组 ID；
- M13 可以新增 `/_api/conversations`，也可以先在 `/_api/sessions` 增加派生字段。
  实施前必须比较两种 API 方案；
- 最终左侧 UI 可以继续叫 “Sessions” 作为用户文案，但数据形态应是
  conversation-first，避免用户看到 title/meta session 刷屏。

### 完成定义

- Synthetic main request + title/meta request 能归到同一 conversation；
- 两个不同真实 user 内容不会归到同一 conversation；
- 普通 no-tools multi-turn chat 不被误判为 auxiliary；
- 左侧列表默认不再把 title/meta 请求显示成独立主项；
- 选中 conversation 时，overview 与 Inspector 默认指向 main/latest turn；
- auxiliary/meta turns 仍可在详情中查看，不丢数据；
- Python tests 覆盖 request_kind / conversation_id 派生；
- 前端 typecheck/build 通过。

## M14: Conversation Lineage + Delete Conversation

### 核心判断

M13 解决了 main-answer session 与 title / meta auxiliary sessions 的归组问题，
但真实 OpenCode/DeepSeek 在用户显式派生 subagent 调研时，会通过主请求中的
`task` tool call 再发起一个新的 child agent 请求。这个 child 请求通常有自己的
tools、自己的首条 user，因此按 M13 的 content key 会成为独立 conversation。

这不应改变底层 `session_id`：parent agent 与 child agent 仍是不同请求流。
但 UI / 产品层应能识别 lineage，把“同一次用户对话派生出的 child sessions”
收在同一个 conversation 下。

同时，真实测试会快速产生大量 conversation。Phase 1.5 在进入 Phase 2 前需要
提供删除本地 conversation 观测记录的能力，避免用户只能手动清数据库。

### 目标

- 在 `/_api/conversations` 派生层识别 parent → child task lineage；
- 支持 OpenAI-compatible `assistant.message.tool_calls[].function.name == "task"`；
- 尽量支持 Anthropic content block 中 `type="tool_use"`、`name="task"`、
  `input.prompt` 的等价结构；
- 用 task prompt 的内容 hash 关联 child session / child conversation；
- 支持嵌套 subagent：parent → child → grandchild 通过 union/DSU 归成一个
  conversation；
- raw request 缺失时安全 fallback，不误合并；
- 新增删除 conversation 的本地 API 与前端确认交互；
- 删除只影响 ctxpress 本地观测数据，不影响上游客户端、模型供应商或真实
  项目文件。

### Task Lineage 契约

| 协议形态 | lineage 信号 | 说明 |
|---|---|---|
| OpenAI-compatible | assistant message 的 `tool_calls[].function.name == "task"`，`function.arguments` JSON 中的 `prompt` | OpenCode subagent 常见形态 |
| Anthropic-compatible | message content block 的 `type == "tool_use"`，`name == "task"`，`input.prompt` | 若结构存在，应与 OpenAI 形态保持同等支持 |

lineage key 必须使用与 `classify_request()` content key 兼容的文本哈希规则。
也就是说：父请求里的 `task.prompt` hash 应能匹配 child 请求的首个真实 user
content key。

### Conversation Union 契约

- M14 不改变 `identify_session()`，不把 child session 合并进 parent
  `session_id`；
- 在 conversation 派生时，先按 M13 规则得到底层 groups；
- 扫描 group 内 raw requests，抽取 task lineage edges：
  `parent_group_key -> child_content_key`；
- 若某个 child group 的 content key 与 task prompt key 匹配，则用 union/DSU
  把 parent group 与 child group 合并为一个 conversation；
- 嵌套 task 调用应通过传递闭包自然归并；
- `primary_session_id` 仍优先选择最新 main session；若存在多个 main，可继续
  按 `last_seen` 选择；
- raw request 缺失、arguments 非 JSON、prompt 为空或过短时，不创建 edge；
- 不使用宽松文本相似度，不按时间邻近硬猜，避免误合并不同用户任务。

### Delete Conversation 契约

新增本地删除 API：

```http
DELETE /_api/conversations/{conversation_id}
```

语义：

- 删除该 conversation 下所有 `session_ids` 的本地 ctxpress 观测记录；
- MemoryStore 模式：删除 sessions、turns、raw bodies；
- SQLite / WriteAheadStore 模式：删除 `sessions`、`canonical_turns`、相关
  `events`，并同步清理 MemoryStore cache；
- 删除后再次 `GET /_api/conversations` 不应返回该 conversation；
- 若 conversation 不存在，返回 404；
- 若有正在进行中的 request，M14 不负责取消上游请求；后续事件可能重新创建
  新记录，这是可接受行为；
- 该操作不删除模型供应商数据、不修改上游 payload、不清理用户项目文件。

### Frontend 删除 UX

- Conversation row 上提供独立删除按钮，不能嵌套在主选择 button 中；
- 点击删除先弹出确认，文案明确“只删除 ctxpress 本地观测记录”；
- 删除成功后刷新 conversations；
- 如果删除的是当前 selected conversation：
  - 清空 `selectedConversationId` / `selectedSessionId`；
  - 清空 turns 与 `turnDetail`；
  - 关闭 Inspector；
  - 若还有其他 conversation，可选择自动选中最新一个，但必须保持行为清晰；
- 删除失败时显示简短错误，不静默吞掉。

### 完成定义

- 真实 OpenCode/DeepSeek subagent 调研场景中，child session 被归入 parent
  conversation；
- title/meta auxiliary 与 task child sessions 都不会作为独立主项刷屏；
- 两个不同真实用户任务不会因为 task lineage 被误合并；
- nested task fixture 能归成同一 conversation；
- 删除 conversation 后，API 与 UI 都不再显示该 conversation；
- 删除当前 conversation 时，overview / timeline / Inspector 状态被清理；
- Python tests 覆盖 OpenAI task lineage、Anthropic task lineage、nested union、
  raw 缺失 fallback、delete API；
- 前端 typecheck/build 通过。

## 推荐执行顺序

1. M9 backend token semantics + tests；
2. M9 Inspector API + tests；
3. M9 frontend data wiring；
4. M10 visual system + component foundation；
5. M10 browser verification；
6. M11 session classification tests + heuristic fix；
7. M11 真实 OpenCode/DeepSeek smoke 验证；
8. M12 Inspector / tooltip / session start time UI polish；
9. M12 follow-up：切换 session/conversation 时 Inspector 同步到 latest turn；
10. M13 conversation grouping + session rail cleanup；
11. M14 conversation lineage + delete conversation；
12. 更新 README / release checklist；
13. 再决定是否进入 Phase 2。

## 给实施 agent 的总提醒

- 不要修改 payload；
- 不要引入 Phase 2 recipe / HITL；
- 不要把 `segment_id` 引入任何 recipe 相关概念；
- 不要为了视觉效果牺牲 token 语义准确性；
- 不要把 provider usage 与 tokenizer estimate 混为一谈；
- 不要在 M11 前把 session 串台问题解释为前端展示问题；
- 不要把 Cache 放进 Inspector；Cache 是观测指标，不是上下文内容。
- 不要把 title/meta 请求硬合并进主 `session_id`；M13 应通过 conversation
  层归组，而不是破坏底层 session 语义；
- 不要把 subagent / task child 请求硬合并进 parent `session_id`；M14 只能在
  conversation 层做 lineage union；
- 删除 conversation 只删除 ctxpress 本地观测记录，不删除上游模型数据或用户
  项目文件；
- 不要把 DeepSeek/OpenAI 的 `prompt_tokens` 直接等同于 fresh input；
- 不要把完整上下文展示依赖在 SQLite persistence 开关上。
