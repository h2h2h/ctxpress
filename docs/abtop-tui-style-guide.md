# abtop TUI 风格沉淀

> Status: discussion draft.
> Purpose: 为 ctxpress 后续 TUI 重构提炼 `abtop` 的视觉语言、交互模式、
> 渲染架构与可复用设计原则。本文只沉淀风格与实现精髓，不绘制 ctxpress
> 最终 Layout；后续 Layout 需要结合
> [`context-observation-compression-assembly-design.md`](context-observation-compression-assembly-design.md)
> 再展开。
>
> Reference project: `/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/abtop`

---

## 1. 一句话定位

abtop 的 TUI 不是传统“表单式后台”，而是一个 **btop 风格的实时观测仪表盘**：

```text
高密度信息
强视觉层级
低解释文本
实时刷新
键盘优先
面板可开关
窄屏可降级
```

它的气质来自几个核心选择：

```text
1 行 header + 多个 bordered panels + 1 行 footer。
面板内优先展示数字、状态、条形仪表、sparkline、短摘要。
所有交互都围绕键盘模式和当前选中对象。
视觉重点靠颜色、边框、渐变、选中行和符号完成，而不是长文案。
```

对于 ctxpress 来说，模仿 abtop 不应该只是“用圆角边框”，而是继承它的仪表盘哲学：

```text
让用户一眼看见系统状态；
让细节按需展开；
让高风险操作有确认；
让实时变化不会破坏布局稳定。
```

---

## 2. 读过的关键源码

| 文件 | 观察重点 |
|---|---|
| `src/main.rs` | terminal lifecycle、event loop、key handling、tick/render 节奏 |
| `src/app.rs` | App 状态模型、panel visibility、narrow mode、filter/config/help/view 状态 |
| `src/theme.rs` | 主题 token、语义色、box 色、渐变定义 |
| `src/ui/mod.rs` | 主 layout、desktop/narrow 响应式分支、panel primitives、meter/sparkline |
| `src/ui/header.rs` | 单行 header、指标裁剪、右对齐时钟与计数 |
| `src/ui/footer.rs` | 单行快捷键 legend、filter/status/peak warning |
| `src/ui/sessions.rs` | 主列表、选中态、二级详情、滚动条、树形行、响应式列 |
| `src/ui/context.rs` | context 仪表、braille graph、context usage bar |
| `src/ui/tokens.rs` | token breakdown、meter bars、selected session detail |
| `src/ui/quota.rs` | quota bars、固定 column、stale data 降级 |
| `src/ui/config.rs` | centered overlay、选中项、on/off 状态 |
| `src/ui/help.rs` | help overlay、分组快捷键 |
| `src/ui/view_menu.rs` | view overlay、panel toggles、action/on/off 状态 |

---

## 3. 视觉语言

### 3.1 btop 式面板

abtop 的面板不是普通 card，而是“终端仪表仓”。

典型形式：

```text
╭─┐¹context┌────────────────────────╮
│ ... compact metrics / graph ...   │
╰───────────────────────────────────╯
```

源码中的核心 primitive 是 `btop_block_active()`：

```text
title:  ┐ + superscript number + title + ┌
border: Rounded
color:  每类 panel 有独立 box color
active: title 后追加 (*)
```

风格要点：

```text
1. 每个主面板都有编号。
2. 面板标题是功能名，不写解释句。
3. active panel 用 (*) 而不是额外大面积高亮。
4. border color 是类别色，不是随机装饰。
5. 面板内部留 1 列 padding，信息贴近但不拥挤。
```

ctxpress 应继承：

```text
context / traffic / assembly / blocks / store / hitl 等面板都应有稳定编号。
active/focused panel 用 title(*) 表达。
边框颜色对应领域含义，而不是页面装饰。
```

### 3.2 颜色系统

abtop 使用主题 token，而不是到处硬编码颜色。

主题结构大致分为：

```text
base:
  main_bg
  main_fg
  title
  hi_fg
  selected_bg
  selected_fg
  inactive_fg
  graph_text
  meter_bg
  div_line

semantic:
  status_fg
  warning_fg
  session_id
  proc_misc

box:
  cpu_box
  mem_box
  net_box
  proc_box

gradients:
  cpu_grad
  proc_grad
  used_grad
  free_grad
  cached_grad
```

这套系统的精髓是：

```text
颜色先表达语义，再表达美感。
灰色负责结构和次要信息。
高亮色负责选择、危险、焦点和关键数字。
渐变负责连续量，比如 token/context/quota 使用率。
```

ctxpress 可映射为：

```text
safe/cache hit      -> cached/free gradient
token pressure      -> used/cpu gradient
HITL pending        -> hi/status color
fallback/error      -> status_fg
staged plan         -> warning_fg
confirmed decision  -> proc_misc or title
inactive/old blocks -> inactive_fg
```

### 3.3 仪表和图形

abtop 的数据展示很“终端原生”：

```text
meter bar: ■■■■■■■□□□
sparkline: braille symbols
area graph: multi-row braille
scrollbar: ┃ / │ with ↑↓ hints
tree rows: ├─ / └─
selected: ►
```

它避免使用大段说明文字，而是把连续数据压成小图：

```text
context %
token rate
quota remaining
cache read/write
per-turn token history
```

ctxpress 应重点继承这几种可视化：

```text
context window usage
cache frontier / cache hit ratio
assembly token budget
block depth distribution
summary coverage
pending HITL queue
request throughput / error rate
```

---

## 4. Layout 哲学

### 4.1 Header 和 footer 固定一行

abtop 的 header 是全局状态条：

```text
abtop v0.4.4   CPU 12% MEM 34% ─ agents Σ1.2G ctx%45%       14:32  3↑ 7●
```

特点：

```text
左侧品牌/版本。
中间展示系统/agent aggregate。
右侧固定展示时间、active count、session count。
宽度不足时先丢 host metrics，再丢 agent metrics。
```

footer 是快捷键和状态条：

```text
↑↓ select  ↵ jump  x kill  / filter  v view  c config  ? help  q quit
```

特点：

```text
当前 mode 改变 footer 内容。
filter mode 下 footer 变成输入框。
宽度不足时压缩快捷键说明。
右侧显示 session count 或 transient status。
```

ctxpress 应继承：

```text
header 放全局运行态：proxy status、mode、active sessions、pending HITL、cache/LLM summary 状态。
footer 放当前 mode 可用操作：select、filter、hold/release、depth、view、help、quit。
```

### 4.2 Desktop layout

abtop 的 desktop threshold 是 `DESKTOP_WIDTH = 100`。

桌面布局大致为：

```text
header
context panel      optional
mid panels         quota / tokens / projects / ports / mcp 等横向均分
sessions panel     主列表和详情
footer
```

重要的是它不是平均分屏，而是按信息优先级分配：

```text
header/footer 固定 1 行。
context 有理想高度，但空间不够会隐藏。
mid panels 有最小高度。
sessions 是主面板，占剩余空间。
```

ctxpress 应继承“主面板优先”：

```text
主面板应该是当前请求/会话/上下文组装对象。
指标面板是辅助，不应抢走第一屏。
```

### 4.3 Narrow layout

窄屏不是简单挤压桌面布局，而是切换成 tabbed layout：

```text
header
active narrow panel
Work(w) Usage(u) System(s)
footer
```

每个 tab 下有若干 section：

```text
Work:   Sessions, Projects
Usage:  Context, Quota, Tokens
System: Ports, MCP
```

并且支持：

```text
左右键/Tab 切 tab。
w/u/s 快速切 tab。
+ 最大化当前 section。
- 恢复 section 分屏。
鼠标点击 tab/section/zoom。
```

ctxpress TUI 必须从一开始设计窄屏，而不是最后补丁式压缩。建议先定义：

```text
Work      当前会话、请求流、HITL pending
Context   budget、cache、block coverage、summary 状态
System    proxy/upstream/store/health
```

最终具体 Layout 后续再定。

---

## 5. 交互模型

### 5.1 键盘优先

abtop 的基础键位：

```text
↑↓ / j k   select
←→ / Tab   narrow tab
Enter      primary action
/          filter
v          view menu
c          config
?          help
t          cycle theme
1-7        toggle panels
r          refresh
q          quit
```

交互哲学：

```text
常用操作一键完成。
危险操作二次确认。
复杂配置进 overlay。
当前 mode 决定键盘语义。
footer 永远提示当前可用键。
```

ctxpress 可以延续：

```text
j/k or ↑↓        选择 block/request/session
Enter            展开/进入详情
Space            toggle include/depth cycle 的候选
/                filter blocks
v                view/panel toggles
c                config
?                help
h                hold next or toggle HITL panel
r                refresh/reload store
q                quit
```

具体键位后续 Layout 阶段再定，但应保持 abtop 式“短键、可见、模式化”。

### 5.2 Mode 明确

abtop 有多个互斥 mode：

```text
normal
filter_active
config_open
help_open
view_open
```

每个 mode 拦截自己的键盘事件。overlay 打开时，普通操作不会误触发。

ctxpress 需要同样明确的 mode：

```text
normal
filter
help
view menu
config
HITL review
block detail
summary edit
confirm action
```

尤其是 release request、apply recipe、kill/clear/delete 一类操作，必须有明确确认态。

### 5.3 状态提示

abtop 用 transient status message 处理轻量反馈：

```text
theme: dracula
mcp session suppression: on
Press x again to kill: ...
```

消息放在 footer，一段时间后自动清除。

ctxpress 可用于：

```text
recipe staged
released with cache-safe plan
summary generation queued
fallback transparent: validation failed
cache break risk accepted
```

### 5.4 Overlay

abtop 的 overlay 风格统一：

```text
居中
固定最大宽高
Clear 背景
Rounded border
title 居中
内部列表
Esc/任意键关闭
```

这适合 ctxpress 的：

```text
help
view menu
config
cache break confirmation
release confirmation
summary edit mini dialog
```

---

## 6. 渲染架构

### 6.1 App 状态集中

abtop 的 `App` 是一个集中状态对象：

```text
sessions
selected
token_rates
rate_limits
theme
panel visibility
narrow tab/section
filter state
config/help/view state
status message
```

渲染函数只读 `&App`：

```rust
terminal.draw(|f| ui::draw(f, &app))?;
```

风格精髓：

```text
数据采集和渲染分离。
draw 函数不做 I/O。
UI 状态显式存在 App 里。
每个 panel 是一个独立 draw_x_panel 模块。
```

ctxpress TUI 也应保持：

```text
TuiAppState
  sessions / requests / pending_hitl
  selected pane/object
  assembly plan draft
  block filters
  theme
  mode
  status message

draw(state)
  pure render

tick()
  poll local API/store/event stream
```

### 6.2 Tick 和 render 节奏分离

abtop：

```text
render interval: 500ms
data tick:       2s
rate limit poll: 每 5 tick
```

好处：

```text
按键响应快。
动画/sparkline 平滑。
昂贵采集不拖慢渲染。
用户输入时跳过一次 tick，避免卡顿。
```

ctxpress：

```text
render 可以 250-500ms。
proxy/event/store polling 可以 500ms-2s。
summary/index health 可以更慢。
WebSocket/event stream 可替代轮询，但 render 仍应与数据事件解耦。
```

### 6.3 Panel 模块化

abtop 每个 panel 一个文件：

```text
context.rs
quota.rs
tokens.rs
projects.rs
ports.rs
sessions.rs
mcp.rs
```

每个 panel 通常提供：

```rust
draw_x_panel(...)
draw_x_panel_active(..., active: bool)
```

ctxpress 也应按领域拆：

```text
traffic.rs / requests.rs
context.rs
assembly.rs
blocks.rs
hitl.rs
store.rs
health.rs
footer.rs
header.rs
help.rs
view_menu.rs
```

### 6.4 字符宽度和裁剪

abtop 大量使用：

```text
truncate_str()
fixed column widths
width threshold gates
saturating_sub()
chars().count()
```

这是 TUI 稳定性的基础。ctxpress 必须避免：

```text
长 prompt 撑爆列宽。
长 file path 覆盖状态列。
中文/Unicode 未考虑宽度导致错位。
低宽度下仍强行展示所有列。
```

后续实现时应准备：

```text
truncate_display_width()
fit_line()
responsive_columns()
safe_rect_inner()
```

---

## 7. 数据展示风格

### 7.1 主列表 + 详情区

abtop 的 sessions panel 是核心模式：

```text
上半：session table
分隔线
下半：selected session detail
```

列表行负责扫视：

```text
agent
project
summary
status
model
context %
tokens
memory
turn
```

详情区负责展开：

```text
selected session header
task
children/subagents
timeline/chat/file audit
memory/version
```

ctxpress 可以继承这个模式：

```text
上半：requests / sessions / pending reviews 列表
下半：selected request 的 context/assembly/block detail
```

或者在 block 视图中：

```text
上半：block/episode list
下半：selected block descriptor + source refs + depth preview
```

### 7.2 二行列表项

abtop 的 session 行常用两行：

```text
第一行：结构化列
第二行：└─ 当前任务文本
```

这很适合 ctxpress block：

```text
第一行：kind / title / depth / tokens / cache risk / status
第二行：└─ gist / source / rationale
```

这样可以保留高密度，又让人理解每块积木。

### 7.3 响应式列

abtop 根据宽度决定是否显示列：

```text
show_pid        w >= 120
show_session_id w >= 76
show_model      w >= 90
show_tokens     w >= 86
show_memory     w >= 100
```

ctxpress 应做类似优先级：

```text
必须显示：
  marker, kind, title/gist, depth, tokens/cache status

宽屏才显示：
  source id, model, provider, exact request id, content hash, latency
```

### 7.4 空态和降级

abtop 的空态非常克制：

```text
— no data
run setup
no active sessions
```

ctxpress 也应避免大段引导文案。TUI 空态应短：

```text
no sessions
no pending HITL
summary unavailable
persistence disabled
waiting for first request
```

---

## 8. 对 ctxpress 的风格转译

先不画最终 Layout，但可以确定几条转译原则。

### 8.1 ctxpress 的 TUI 不应复制 Web UI

Web UI 适合：

```text
长文本 diff
大块编辑
复杂 form
鼠标操作
```

TUI 应该适合：

```text
实时监控
快速筛选
HITL 快速放行
block/depth 快速切换
cache/token 风险扫视
服务健康状态
```

所以 ctxpress TUI 应模仿 abtop 的“监控 + 快速操作”气质，而不是把 React 页面
搬进终端。

### 8.2 面板应围绕三层架构

结合三层架构，未来 TUI 面板应优先表达：

```text
Observation:
  request stream, upstream status, event bus/store health

Compression:
  block coverage, summary status, episode/segment readiness, semantic candidates

Assembly:
  current plan, depth distribution, token budget, cache frontier, HITL pending
```

这与 abtop 的信息层次类似：

```text
host/agent aggregate
usage panels
main sessions panel
selected detail
```

ctxpress 可以变成：

```text
proxy/session aggregate
context/cache/summary panels
main requests or assembly panel
selected block/request detail
```

### 8.3 btop 风格但 ctxpress 语义

不要照抄 abtop 的 panel 名称。应保留形式，替换语义：

```text
context     -> context budget / cache frontier
quota       -> upstream/cache/summary budget
tokens      -> request token breakdown
sessions    -> ctxpress sessions/requests/HITL queue
ports/mcp   -> system/proxy/store health
```

### 8.4 HITL 的 TUI 表达

HITL 在 TUI 中应该更像“待审队列 + 当前 plan 编辑器”：

```text
pending request highlighted
block list with depth badges
cache risk meter
release/stage/fallback actions in footer
confirm overlay for cache-breaking release
```

abtop 的选中行、二行摘要、footer 操作提示、overlay confirm 都可以直接借鉴。

---

## 9. 应避免的反模式

```text
不要把主界面写成长文档。
不要在每个 panel 里塞完整 raw prompt。
不要所有信息都用同一种颜色。
不要低宽度下强行展示所有列。
不要让 draw 函数做 I/O 或等待网络。
不要让 summary/LLM 调用阻塞 TUI 交互。
不要把危险操作设计成单键立即执行。
不要让隐藏/折叠后的内容不可恢复。
不要只做 desktop，不做 narrow layout。
```

---

## 10. 可复用实现清单

后续 ctxpress TUI 可以先抽这些 primitives：

```text
Theme
  btop-like default
  semantic colors for cache/hitl/error/summary
  gradients for token/cache pressure

PanelBlock
  btop title notch
  active marker (*)
  numbered panels

Meter
  gradient ■ bar
  remaining bar
  percent label

Sparkline
  braille single-row
  braille multi-row

ResponsiveTable
  required columns
  optional columns by width
  selected row style
  two-line rows

Overlay
  centered Clear + rounded border
  help/view/config/confirm variants

Footer
  mode-aware key legend
  filter input
  transient status

NarrowLayout
  tabs
  active section
  zoom/restore
```

---

## 11. ctxpress TUI 界面图

本节给出 ctxpress TUI 的第一版 Layout 草图。它不是最终实现稿，而是把
`abtop` 的 btop 式仪表盘语言，转译到 ctxpress 的三层架构：

```text
Observation   观测层：request stream / upstream / event bus / store
Compression   压缩层：blocks / summaries / episodes / semantic candidates
Assembly      组装层：plan / depth / token budget / cache frontier / HITL release
```

### 11.1 Desktop 总览布局

推荐桌面尺寸：`120x40` 或更大。桌面模式优先展示全局状态、上下文/cache
压力、请求流和当前选中请求的详情。

```text
 ctxpress v0.x  proxy● auto:balanced hitl:armed  upstream:anthropic  store● summaries:73%     22:41  1!  4●
╭─┐¹context/cache┌──────────────────────────────────────────────────────────────────────────────────────╮
│ window 126k/200k ■■■■■■■■■■■■■□□□□ 63%   cache read 78% ■■■■■■■■■■■■■■□□   frontier 91k safe        │
│ grow +1.8k/min ▁▂▃▅▆▇▆▅▃▂▁   mix P34k R18k A42k M9k m1k  ■■■■■■■■■■■■■□□   outside omit31k stage0 │
╰───────────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─┐²traffic┌────────────────╮╭─┐³compression┌───────────────╮╭─┐⁴assembly┌────────────────╮╭─┐⁵health┌──────────────╮
│ req/s 0.2  err 0          ││ blocks 428  episodes 57      ││ mode balanced             ││ proxy 5757 ●             │
│ stream 1   held 1         ││ summaries 312 ready 9 queue  ││ full 58k summary 21k      ││ sqlite ok  wal 0         │
│ p50 812ms  p95 2.4s       ││ stale 6  candidates 14       ││ cache risk safe           ││ upstream 200  last 812ms │
╰───────────────────────────╯╰──────────────────────────────╯╰────────────────────────────╯╰────────────────────────╯
╭─┐⁶requests(*)┌────────────────────────────────────────────────────────────────────────────────────────╮
│   AI  SESSION  REQ        STATE      MODEL          TOKENS  CACHE  PLAN       SUMMARY                  │
│ ► CC  ctx-42   req_a18f   HITL       claude-sonnet  126k    78%    draft      讨论 ctxpress TUI 布局     │
│   └─ user asks to draw TUI layout from observation/compression/assembly architecture                    │
│   OC  ctx-41   req_91bc   applied    deepseek       118k    81%    balanced   输出三层架构设计文档        │
│   └─ rewritten: 31 blocks full, 44 summary, 19 stub                                                     │
│   CC  ctx-40   req_76ad   observe    claude-sonnet   92k    64%    none       阅读 abtop TUI 源码          │
│   └─ transparent request, no rewrite                                                                    │
│───────────────────────────────────────────────────────────────────────────────────────────────────────│
│ REQUEST req_a18f · session ctx-42 · HITL pending · cache-safe release available                         │
│ user: 请你在文档中绘制出 ctxpress 的 tui 界面图                                                          │
│ plan: balanced draft   budget 128k/200k   saved 72k   invalidates 0 cached tokens                       │
│ blocks: full 12  summary 18  preview 9  stub 22  omitted 31                                             │
│ cache: prefix stable through /system + /tools + 37 history blocks                                       │
╰───────────────────────────────────────────────────────────────────────────────────────────────────────╯
 ↑↓ select  ↵ detail  h hold  a apply  s stage  / filter  v view  c config  ? help  q quit     4 requests
```

设计说明：

```text
1. Header 显示 ctxpress 运行态，不解释功能。
2. ¹context/cache 是全局压力仪表，负责 token、cache、frontier、速率。
3. ²traffic、³compression、⁴assembly、⁵health 是横向指标面板。
4. ⁶requests 是主面板，占最大空间；上半列表，下半 selected detail。
5. footer 显示当前 mode 的可用操作和 request count。
```

### 11.2 context/cache 字段含义

`context/cache` 是 TUI 的全局上下文压力仪表。它回答三个问题：

```text
当前 payload 离窗口上限还有多远？
当前请求能吃到多少 prompt cache？
组装层把 token 花在了哪些语义桶里？
```

示例：

```text
│ window 126k/200k ■■■■■■■■■■■■■□□□□ 63%   cache read 78% ■■■■■■■■■■■■■■□□   frontier 91k safe        │
│ grow +1.8k/min ▁▂▃▅▆▇▆▅▃▂▁   mix P34k R18k A42k M9k m1k  ■■■■■■■■■■■■■□□   outside omit31k stage0 │
```

字段说明：

| 字段 | 含义 | 来源/计算方式 |
|---|---|---|
| `window 126k/200k` | 当前将发送或已分析 payload 的 token 使用量 / provider context window 上限 | `PayloadAnalysis.total_tokens` 或 materialized payload token estimate；window 来自模型配置 |
| `■■■■... 63%` | context window 使用率条 | `126k / 200k`；颜色用 token pressure gradient，越接近上限越偏 warning/danger |
| `cache read 78%` | 本次或最近请求中，输入 token 里由 provider prompt cache 命中的比例 | 优先使用 provider usage 的 `cache_read_input_tokens`；没有 usage 时用 ctxpress cache planner 估算 |
| 第二个 `■■■■...` | cache 命中率/缓存健康条 | `cache read` 越高越好；低命中但 cache break risk 高时应显示 warning 色 |
| `frontier 91k safe` | 当前可认为稳定/可缓存前缀的边界位置和本次计划是否跨越边界 | cache planner 根据 provider `cache_control`、stable prefix hash、历史 request diff 推导 |
| `grow +1.8k/min ▁▂...` | 最近一段时间上下文增长速度和趋势 | 由请求 token 增量的滑动窗口计算，类似 abtop 的 token rate |
| `mix P34k R18k A42k M9k m1k` | 当前 payload 的互斥 token 分桶 | `P` protected、`R` recent、`A` active topic、`M` long-term memory、`m` manifest/stub hints |
| `mix` 后的 `■■■■...` | payload allocation 视觉条 | 按上述互斥分桶着色；不是 cache 条，也不是 window 条 |
| `outside omit31k stage0` | payload 外的可恢复上下文和暂存计划 | `omit` 是本次未进入 payload 但可恢复的原始 token；`stage` 是 staged AssemblyPlan 的数量或 delta |

第二行采用这个结构，是为了避免把不同性质的指标混在一起：

```text
grow
  只回答“上下文正在多快变大”。

mix
  只回答“已经进入 payload 的 token 被花在了哪里”。

outside
  只回答“没有进入 payload、但仍影响后续操作的东西是什么”。
```

`mix` 分桶必须互斥，否则 stacked bar 会误导。建议第一版定义为：

| 缩写 | 全称 | 含义 |
|---|---|---|
| `P` | protected | system、tools、current user、provider 必需结构、user pinned full |
| `R` | recent | 最近 N 轮中未被 `P` 覆盖的上下文 |
| `A` | active topic | 当前请求强相关 topic/episode/blocks，未被 `P/R` 覆盖 |
| `M` | memory | confirmed decisions、constraints、facts、long-term summaries |
| `m` | manifest | omitted context manifest、stub/ref hints、restore pointers |

这块面板有两个容易混淆的点：

```text
window 使用率表示“当前 payload 有多满”。
cache read 表示“这次 input 有多少被 provider cache 命中”。

frontier 表示“缓存安全边界在哪里”。
mix 表示“payload 内 token 被分配到了哪些互斥桶”。
outside 表示“payload 外仍可恢复或待应用的上下文资产”。
```

所以：

```text
window 高，不一定 cache 差；
cache read 高，不代表上下文质量好；
frontier 大，不代表所有 frontier 之前的内容都 protected；
P 桶大，才说明组装层可操作空间变小；
omit 大，不代表 payload 很满，只代表可恢复历史很多。
```

推荐颜色规则：

| 指标 | 好 | 警告 | 危险 |
|---|---|---|---|
| `window` | `<70%` | `70-85%` | `>85%` |
| `cache read` | `>70%` | `30-70%` | `<30%` 且有 cache expectation |
| `frontier` | 稳定且 plan 不跨越 | plan 接近 frontier | plan 修改 frontier 内内容 |
| `staged` | `0` | 有 staged plan | staged plan 过期或与当前 payload 冲突 |

### 11.3 面板语义

第一版建议 6 个主面板：

| 编号 | 面板 | 对应层 | 作用 |
|---|---|---|---|
| ¹ | `context/cache` | Assembly | 全局 token budget、cache frontier、cache hit、staged cost |
| ² | `traffic` | Observation | 请求速率、stream/held 数、错误率、上游延迟 |
| ³ | `compression` | Compression | block/episode/summary/candidate 覆盖率 |
| ⁴ | `assembly` | Assembly | 当前 auto/HITL plan、depth 分布、cache risk |
| ⁵ | `health` | Observation/System | proxy、SQLite、event bus、upstream、summary worker |
| ⁶ | `requests` | Cross-layer | 会话/请求/HITL 队列和 selected request detail |

后续如果需要第 7 个面板，可以给 `blocks` 或 `hitl` 独立出来：

```text
⁷blocks      selected request 的 block list / episode list
⁷hitl        pending review queue + release actions
```

但第一版建议不要过早拆太多。`requests` 面板可以先承载列表和详情。

### 11.4 HITL Review 界面

当选中 pending request 并进入 HITL review，主面板从 request list 切换为
plan editor。此界面是 ctxpress TUI 的核心。

实现状态说明：

```text
当前已实现的是 core HITL Assembly Editor：
  block list、block detail、summary/cache 状态、depth/pin/omit/reset、
  aggregate draft preview、edited release/use-auto/fallback。

下面的 plan editor 草图仍是视觉参考：
  block-level depth cycle、pin、omit 已落地；edit summary、episode bulk edit、
  stage/apply 与 semantic feedback 仍属于后续增强，详见
  assembly-lego-editor-design.md。
```

```text
 ctxpress v0.x  HITL REVIEW  req_a18f  mode:balanced  cache:safe  upstream:anthropic          22:43  1!  4●
╭─┐¹budget/cache┌───────────────────────────────────────────────────────────────────────────────────────╮
│ payload 128k/200k ■■■■■■■■■■■■□□□□ 64%   saved 72k   cache break 0   apply: safe   stage: available   │
╰───────────────────────────────────────────────────────────────────────────────────────────────────────╯
╭─┐⁶hitl review(*)┌────────────────────────────────────────────╮╭─┐⁷block detail┌──────────────────────╮
│   DEPTH  KIND        TOKENS  CACHE   STATUS      TITLE        ││ block blk_decision_01                 │
│ ► FULL   decision       340  safe    confirmed   Compiler 无 LLM││ kind: DecisionBlock                    │
│   └─ human confirmed; must be preserved in architecture docs   ││ depth: full                            │
│   SUM    topic        2.1k  safe    ready       观测/压缩/组装 ││ source: turn 38, turn 41               │
│   └─ covers architecture discussion and data contracts         ││ provenance: human confirmed             │
│   PREV   tool ep.       620  safe    no L2       阅读 abtop 源码 ││ tokens full 340 / summary 96 / ref 38  │
│   └─ 9 calls: rg, sed; files ui/mod.rs, app.rs, theme.rs       ││ cache: after frontier, safe             │
│   STUB   tool ep.        44  safe    old         pytest 全量验证 ││                                      │
│   └─ old verification logs, recoverable from Layer 0           ││ gist                                  │
│   OMIT   message          0  safe    low-rel     旧发布 checklist││ Materializer/compiler must be           │
│   └─ omitted, listed in manifest                               ││ deterministic and must not call LLM.    │
│───────────────────────────────────────────────────────────────││                                      │
│ manifest: 31 omitted blocks recoverable · 6 stale summaries    ││ actions                                │
│ selected rationale: included full because confirmed constraint ││ [space] cycle depth  [p] pin  [e] edit  │
╰───────────────────────────────────────────────────────────────╯╰──────────────────────────────────────╯
 ↑↓ select block  Space depth  p pin  e edit summary  a apply  s stage  b back  / filter  ? help
```

这一屏的重点不是完整显示原文，而是让 human 快速判断：

```text
这块是什么？
为什么进上下文？
当前 depth 是否合适？
会不会破坏 cache？
是否有 summary / 是否 stale？
能否展开或编辑？
```

Block 列表建议使用两行格式：

```text
第一行：depth / kind / tokens / cache / status / title
第二行：└─ gist or rationale
```

这继承了 abtop `sessions` panel 的二行 session 模式。

### 11.5 Block Detail / Source Preview

当用户按 `Enter` 或打开详情时，右侧 detail 可以切换为 source preview。

```text
╭─┐⁷block detail(*)┌──────────────────────────────────────────────────────────╮
│ ToolEpisode blk_tool_19                                                     │
│ title    阅读 abtop TUI 源码                                                  │
│ status   summary_missing · deterministic preview available                   │
│ coverage 9 tool calls · 4 files · 18.2k tokens                                │
│ files    src/ui/mod.rs  src/app.rs  src/theme.rs  src/ui/sessions.rs          │
│                                                                              │
│ depth costs                                                                   │
│   full    18.2k  ■■■■■■■■■■■■■■■■■■                                          │
│   preview 620    ■                                                           │
│   summary —      queued                                                      │
│   stub    44     ·                                                           │
│                                                                              │
│ source preview                                                                │
│   rg -n "btop_block_active|meter_bar|draw_header" src                         │
│   sed -n '1,320p' src/ui/mod.rs                                               │
│   sed -n '1,320p' src/theme.rs                                                │
│                                                                              │
│ rationale                                                                     │
│   collapsed to preview because L2 summary is missing and raw tool output      │
│   is large; current request only needs layout/style conclusions.              │
╰──────────────────────────────────────────────────────────────────────────────╯
```

这里依然遵守原则：

```text
默认不贴完整 raw output。
先展示 descriptor、coverage、token cost、source refs。
full 原文需要显式展开，或者进入 Web UI。
```

### 11.6 Cache Break Confirm Overlay

当用户选择 `apply` 且 plan 会破坏 cache frontier 时，使用居中确认 overlay。

```text
                              ╭──────────── Cache Break ────────────╮
                              │                                      │
                              │ This plan changes cached prefix.      │
                              │                                      │
                              │ invalidated cached tokens   42.1k    │
                              │ estimated extra cost        $0.13    │
                              │ affected blocks             7        │
                              │                                      │
                              │  a  apply now                        │
                              │  s  stage until cache cools           │
                              │  c  keep cache-safe subset            │
                              │  Esc cancel                           │
                              │                                      │
                              ╰──────────────────────────────────────╯
```

危险操作不应该一键完成。确认 overlay 的选项也要直接对应 ctxpress 的真实
assembly 策略：

```text
apply now
stage until cache cools
keep cache-safe subset
cancel
```

### 11.7 Narrow Layout

小于 `100` 列时，不应硬挤 desktop。继承 abtop 的 tabbed narrow layout。

```text
 ctxpress v0.x  proxy● hitl:1  cache 78%                                      22:44
╭─┐⁶requests(*)┌────────────────────────────────────────────────────────────────╮
│   REQ      STATE   TOKENS  PLAN       SUMMARY                                  │
│ ► a18f     HITL    126k    draft      绘制 ctxpress TUI layout                  │
│   └─ cache safe · 12 full · 18 summary · 22 stub                               │
│   91bc     applied 118k    balanced   输出三层架构设计文档                      │
│   └─ saved 72k tokens                                                          │
│───────────────────────────────────────────────────────────────────────────────│
│ selected req_a18f · HITL pending                                               │
│ budget 128k/200k  cache break 0  summaries 73%                                 │
╰───────────────────────────────────────────────────────────────────────────────╯
                                                Work(w)  Context(u)  System(s)
 ↑↓ select  ←→ tabs  ↵ detail  a apply  s stage  / filter  v view  ? help  q quit
```

Narrow tabs 建议：

```text
Work
  requests
  hitl review

Context
  context/cache
  compression
  assembly
  blocks

System
  traffic
  health
  store
  upstream
```

Narrow 模式下支持：

```text
←/→ or Tab     切 tab
w/u/s          直达 Work/Context/System
+              最大化当前 section
-              恢复同 tab 多 section
```

### 11.8 View Menu Overlay

`v` 打开 view menu，保持 abtop 的 action/on/off 风格。

```text
                         ╭──────────── View ────────────╮
                         │  1  context/cache       on    │
                         │  2  traffic             on    │
                         │  3  compression         on    │
                         │  4  assembly            on    │
                         │  5  health              on    │
                         │  6  requests            on    │
                         │  7  block detail        off   │
                         │  T  tree episodes       on    │
                         │  L  request timeline    off   │
                         │  C  cache frontier      on    │
                         │  t  cycle theme         action│
                         │                               │
                         │ key toggles · Esc closes      │
                         ╰───────────────────────────────╯
```

### 11.9 Help Overlay

`?` 打开 help。帮助内容分组，不放进主界面。

```text
                         ╭──────────── Help ─────────────╮
                         │ Navigation                    │
                         │   ↑↓ / j k      select         │
                         │   ↵             detail         │
                         │   ←→ / Tab      tabs           │
                         │   /             filter         │
                         │                               │
                         │ HITL                          │
                         │   Space         cycle depth    │
                         │   p             pin block      │
                         │   e             edit summary   │
                         │   a             apply plan     │
                         │   s             stage plan     │
                         │                               │
                         │ Views                         │
                         │   v             view menu      │
                         │   c             config         │
                         │   t             theme          │
                         │   q             quit           │
                         │                               │
                         │ press any key to close         │
                         ╰───────────────────────────────╯
```

### 11.10 Filter Mode

`/` 进入 filter mode，footer 变成输入框。

```text
 /server.py cache streaming_  4/38 blocks  (Esc clear, Enter keep)
```

过滤目标应包括：

```text
request id
session id
block title/gist
file path
kind
state
summary status
cache risk
```

### 11.11 Config Overlay

`c` 打开配置 overlay，主要放轻量 TUI 设置，不替代 `ctxpress.yaml`。

```text
                         ╭─────────── Config ───────────╮
                         │ > theme                 btop  │
                         │   auto refresh          on    │
                         │   show raw previews     off   │
                         │   cache warnings        on    │
                         │   llm summary badges    on    │
                         │   compact narrow mode   on    │
                         │   language              zh    │
                         │                              │
                         │ Enter/Space change · Esc close│
                         ╰──────────────────────────────╯
```

### 11.12 状态到颜色的映射

建议沿用 abtop 的主题 token，但赋予 ctxpress 语义：

| ctxpress 状态 | 视觉表达 |
|---|---|
| proxy/upstream/store 正常 | `proc_misc` / green-ish |
| HITL pending | `hi_fg` + `!` |
| cache safe | cached/free gradient |
| cache breaking | `warning_fg`，必要时 overlay |
| request error / fallback | `status_fg` |
| stale summary | `warning_fg` or `inactive_fg` |
| missing summary | `graph_text` |
| confirmed decision/constraint | `title` + bold |
| candidate semantic block | `session_id` / muted yellow |
| omitted/recoverable | `inactive_fg` |
| selected row | `selected_bg` + `selected_fg` + bold |

### 11.13 第一版实现优先级

为了避免一开始就过度复杂，TUI 重构应分成两个层次。

当前已落地层次：

```text
M1
  desktop overview
  requests panel
  context/cache panel
  footer/header
  help/view/config/filter/confirm overlay

M2
  HITL review block list
  selected block detail
  summary/cache/action-preview 状态展示
  release/use-auto/fallback actions

M3
  inspector wire/blocks/rewrite/raw views
  fixed-pane desktop/compact/narrow/too-small layouts
  live backend + demo fixtures
```

真正“搭积木”的后续层次：

```text
M4
  local HITL draft state
  depth cycle / direct depth keys
  pin/unpin
  omit/restore with safety preview

M5
  aggregate draft preview
  edited plan release body
  cache break confirm overlay based on edited draft

M6
  episode-level editing
  human summary edit
  confirm/reject semantic candidates
  save/stage recipe
```

第一版可暂时不做完整 raw diff。TUI 的职责先是“扫视与快速决策”，复杂文本
diff 仍可以跳转或保留给 Web UI。

---

## 12. 设计原则总结

abtop 的精髓可以压成 10 条：

```text
1. 第一屏是仪表盘，不是说明书。
2. 面板是信息容器，边框和标题就是导航系统。
3. 颜色必须有语义，渐变用于连续量。
4. 数字、条形、sparkline 优先于长文本。
5. 主列表负责扫视，详情区负责展开。
6. 键盘模式清晰，footer 永远告诉用户能做什么。
7. 桌面和窄屏是两套布局策略，不是同一布局硬挤。
8. 渲染是纯函数，采集和后台任务在 tick 中推进。
9. 所有长文本都必须可裁剪、可展开、可降级。
10. 危险操作必须确认，失败必须在状态栏可见。
```

ctxpress 后续 TUI 重构应把这些原则落到自己的领域对象上：

```text
request
session
context block
assembly plan
cache frontier
summary status
HITL pending review
store/proxy health
```

换句话说，目标不是“ctxpress 长得像 abtop”，而是：

```text
ctxpress 像 abtop 一样，让复杂系统在终端里变得可扫视、可操作、可放心。
```
