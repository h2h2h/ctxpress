# Phase 1.5 Polish Plan: M9 + M10

> 创建日期：2026-05-06
> 目的：在进入 Phase 2 之前，把 Phase 1.5 的观测基座补到“准确、完整、好看、可信”。

Phase 1.5 M1-M8 已经完成 Web UI 切换、实时数据、Inspector 初版、TUI 移除、
打包与文档迁移。但真实使用 `opencode + deepseek-v4-flash` 后暴露出两个必须
在 Phase 2 前处理的问题：

1. token / context-window / cache 的计算与 UI 语义还没有完全统一；
2. Inspector 还不能无遗漏地展示一轮请求中的完整上下文。

这两个问题会直接影响 Phase 2 的 recipe / HITL 设计。如果用户当前都不能确信
“ctxpress 看到的上下文是完整且准确的”，就不应该继续做上下文编辑。

## 输入资料

- [`DESIGN-x.ai.md`](../DESIGN-x.ai.md)：Phase 1.5 收尾 UI 视觉方向。暗色、
  极简、工程感、少圆角、无装饰阴影，靠层级、留白、边框与交互呈现信息。
- [`research/context-cache-logic.md`](research/context-cache-logic.md)：当前
  Context Window、Composition、Cache token 逻辑调研。
- 真实测试基线：`opencode run --model deepseek/deepseek-v4-flash` 通过
  ctxpress 后可捕获约 12K token 的 OpenAI-compatible streaming 请求，其中
  tools 占主要部分。

## 总目标

- 尽可能清晰、直观、美观地让用户感受到当前完整上下文信息；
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

遵循 [`DESIGN-x.ai.md`](../DESIGN-x.ai.md)，但按 ctxpress 的工具属性做克制适配：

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

## 推荐执行顺序

1. M9 backend token semantics + tests；
2. M9 Inspector API + tests；
3. M9 frontend data wiring；
4. M10 visual system + component foundation；
5. M10 browser verification；
6. 更新 README / release checklist；
7. 再决定是否进入 Phase 2。

## 给实施 agent 的总提醒

- 不要修改 payload；
- 不要引入 Phase 2 recipe / HITL；
- 不要把 `segment_id` 引入任何 recipe 相关概念；
- 不要为了视觉效果牺牲 token 语义准确性；
- 不要把 provider usage 与 tokenizer estimate 混为一谈；
- 不要把 DeepSeek/OpenAI 的 `prompt_tokens` 直接等同于 fresh input；
- 不要把完整上下文展示依赖在 SQLite persistence 开关上。
