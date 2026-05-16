# ctxpress 项目愿景

> 「**Agent 上下文的 IDE**——以 Proxy 方式一行代码接入，让人和 LLM 都能精确控制每一轮请求里装了什么。」

> **本文档于 2026-05-04 经过结构性修订**，反映 Phase 1 落地后的产品形态调整：
> 从"自动压缩工具"演化为"上下文 IDE"——在保留自动模式（auto）的同时，
> 引入差异化的人在回路模式（HITL，human-in-the-loop）。修订背景见
> [`roadmap.md`](roadmap.md) 的 Phase 1.5 / 2 / 3。
>
> **2026-05-16 基线说明**：Phase 1.5 删除的是旧 Textual TUI。后续重新引入
> 的是 abtop 风格 operational TUI，作为 Web UI 之外的监控、检查与快速 HITL
> 操作界面；当前 Rich TUI 已具备 core HITL Assembly Lego Editor，剩余增强
> 是 episode-level 编辑、semantic feedback 和 staged/cache planner。当前 contract 见
> [`rfc/0005-contract-freeze-architecture-tui.md`](rfc/0005-contract-freeze-architecture-tui.md)。

---

## 一、问题：上下文是 Agent 的一切，但当前没有人好好管它

任何稍有规模的 LLM Agent 工作流（Claude Code、OpenCode、Cursor、Cline 等）
都会撞上同一堵墙：

```
对话 turn 数 ↑ → 工具调用 ↑ → payload 膨胀 → cost ↑ + 推理质量 ↓ + cache miss
```

例子：一次 50 轮的 Claude Code 编程会话，原始 payload 达到 **937K token**，
而真正有意义的对话内容只有 ~60K。剩下的 ~880K 是文件读取、grep 输出、命令
回显——**90% 是噪音**。

现有方案的盲点：

| 方案 | 问题 |
|---|---|
| 客户端原生压缩（CC `/compact`、OC 自动总结） | 不可逆、信息永久丢失、用户无感、无观测 |
| RAG / mem0 / Letta | 做"加法"——往窗口里加东西，不管理窗口本身 |
| virtual-context（OS 虚拟内存） | 思想正确，但 70K 行代码、3GB torch 依赖、4 种格式适配，重 |
| 啥都不做 | 烧钱 + 推理质量下降 + cache 永远 miss |

**痛点的本质**：
1. 用户对自己的上下文窗口"瞎"——不知道什么占了多少。
2. 即使想优化，没有跨框架的、轻量的工具可用。
3. 现有的"管理上下文"方案要么过重（virtual-context），要么仅适配单一生态
   （LangMem、Letta）。

---

## 二、ctxpress 的定位：上下文 IDE

```
ctxpress = virtual-context 的核心智慧 ÷ 90% 的代码膨胀
         + mem0 的"一行代码接入"DX
         + 任何 Agent 客户端零改动适配
         + 把上下文窗口可视化、块化、可审阅/可组装的差异化交互
```

**一句话**：通过透明 HTTP 代理，**先让用户看清自己的上下文**（Phase 1 ✅），
**再让人和 LLM 都能精确控制每一轮装了什么**（Phase 2+）。

### 双模式产品形态（差异化定位）

ctxpress 提供**两种使用模式**，共享同一个核心抽象 `context recipe`：

| 模式 | 谁在管理上下文 | 类比 |
|---|---|---|
| **Auto** | LLM + 规则自动重写 payload | virtual-context（LLM 作为虚拟内存管理器）|
| **HITL** | 人通过 Web UI / TUI 审阅、调整、放行 | **本项目独有**（人作为虚拟内存管理器）|

两模式都基于 `context recipe`——一个声明式的"这一轮该装什么"配方。Auto
模式由 ctxpress 自动生成 recipe；HITL 模式下 ctxpress 先给一份建议
recipe，由人通过 UI 调整后再放行。**HITL 编辑器永远预填 auto 的提议**——
用户大多数时候是微调，不是从零组装。

实现状态注记：上述 HITL 的 core block-level editing 已在 Rich TUI 中落地：
可以逐块改变 depth、pin/unpin、omit/restore、预览 draft，并 release edited
draft plan。完整 episode/semantic/staged workflow 仍是后续增强，见
[`assembly-lego-editor-design.md`](assembly-lego-editor-design.md)。

### 多粒度 Block 与多 Depth 表示：可理解、可组装、可回退

ctxpress 不把"块"固定成一条 message，也不让用户直接面对每个 tool call。
压缩层先把 Layer 0 事实映射为可追溯的 `Atomic Block`，再生成更适合人
操作的 `Episode Block`；后续 `Semantic Block` 可作为摘要、决策、约束、
主题等长期语义资产。每个 block 都保留 `source_refs`，因此任何压缩结果都
可以回到原始上下文。

每个 block 在组装时可以选择不同的 depth：

| Depth | 内容 | 来源 |
|---|---|---|
| `metadata` | "12 file reads · 8.4K tokens" | 规则确定，0 LLM |
| `preview` | 文件路径 / 首 100 字符 / tool 名 / 短 gist | 规则确定，0 LLM |
| `summary` | "调研 auth flow：读了 src/auth 12 个文件..." | 可选异步 LLM，预算受控 |
| `full` | 原始完整内容 | Layer 0 raw 恢复 |
| `stub` | `[stub: hash=abcd, 8.4K tokens]` | 规则确定，0 LLM |
| `omit` | 本轮不装入上下文 | 组装策略或用户选择 |

旧的 `L0_METADATA` / `L1_PREVIEW` / `L2_SUMMARY` / `L3_FULL` / `L4_STUB`
仍然可以作为当前 `Recipe.block_levels` 的兼容层命名；新的架构和 TUI 表达
优先使用 `metadata`、`preview`、`summary`、`full`、`stub`、`omit` 这些
depth。Auto 模式由策略自动选择 depth；HITL 模式让人看懂 block 描述、cache
风险和推荐理由后进行覆盖。最终 payload 的物理实例化始终由确定性 materializer
完成，不由 LLM 编译。

### Prompt cache 经济学可视化

ctxpress 的另一个差异化点：**显式向用户展示每次 recipe 编辑对 prompt
cache 的影响**。UI 实时计算："这一改会 bust 142K cache，预估增加
$0.42"。recipe 提议算法默认**优先前缀保留型操作**（只 stub/摘要后段，
不 reorder 早期块）——没用户主动越过线，就一直省钱。

### 形态选择：为什么是 Proxy？

我们考虑过 SDK 路线，但最终选了 Proxy：

| 维度 | SDK | Proxy（最终选择） |
|---|---|---|
| 接入成本 | 改代码、改框架 | **改一个 `BASE_URL` 环境变量** |
| 跨客户端 | 每个框架写 adapter | **任何走标准 API 的客户端都能用** |
| Claude Code / OpenCode 适配 | ❌ 无法接入（它们是 CLI 工具） | ✅ 改环境变量即可 |
| 可观测性 | 只能看自己 SDK 用户的数据 | **能看到完整的 wire-level payload** |
| 实现复杂度 | 低 | 中 |
| 与 mem0 类比 | 类似 mem0 SDK | 类似 mem0 Hosted（更"无感") |

Proxy 的核心代价是**实现复杂度更高**（流式 SSE、多格式适配），但带来的接入便
利性和可观测性，是 Agent 场景下不可替代的。

### 与同类方案的横向对比

| 项目 | 形态 | 跨客户端？ | 可观测性 | 压缩管理 | 重量 |
|---|---|---|---|---|---|
| **virtual-context** | Proxy | ✅ | 有 dashboard | 完整 OS 虚拟内存 | 重（70K 行 + torch） |
| **mem0** | SDK + Hosted | 有限（需 SDK 集成） | 一般 | 记忆提取（不管窗口） | 中（依赖向量库） |
| **Letta / MemGPT** | Agent Framework | ❌（绑框架） | 一般 | LLM 自管理 | 中重 |
| **LangMem** | LangChain 集成 | ❌（仅 LC） | 弱 | 长期记忆 | 中 |
| **ctxpress** | Proxy | ✅ | **强（Web UI + TUI + HITL 组装）** | 双模式（Auto + HITL） | **轻（核心 < 5K 行 Python）** |

ctxpress 的独特卡位：**Proxy 的接入便利 + 极致的可观测性 + 人在回路的
上下文组装**。不与任何一家正面竞争——virtual-context 是企业级 LLM 自管
理方案，mem0 做记忆而非窗口管理，Letta 是 Agent 框架。

> **关于 HITL 的工程现实**：HITL 模式会暂停一个进行中的请求（最多 N 秒，
> 可配置，默认 180s），等待人通过 UI 完成编辑。我们利用 Anthropic /
> OpenAI SSE 协议中的 `ping` 事件保活客户端连接，超时回退到 auto 模式
> 自动放行——保证最坏情况 = auto 模式，不是请求失败。详见
> [`rfc/0003-phase2-context-recipe-foundation.md`](rfc/0003-phase2-context-recipe-foundation.md)。

---

## 三、设计哲学

### 三条铁律

**铁律 1：先观测，再优化。**
Phase 1 不做任何上下文修改。先把"上下文里到底有什么"展示得淋漓尽致，再讨论
怎么压缩。"过早优化是万恶之源"——在还看不清的时候就动手压缩，结果只能是
盲改。

**铁律 2：轻量第一。**
- **核心 Python 代码 < 5K 行**（Web 前端预构建静态文件不计入此预算）；
- 必装依赖 < 10 个，全部纯 Python，**绝不引入 torch / sentence-transformers**；
- `pip install ctxpress` 在 5 秒内完成，**用户无需 Node 工具链**——前端
  随 wheel 发布预构建静态文件（gzipped ~250KB）；
- 30 秒内能从 0 启动到 Web UI 可见。

**铁律 3：零侵入（默认）。**
默认完全透传——不注入、不过滤、不修改。任何修改行为必须用户显式开启
（`auto` / `hitl` 模式必须在配置或 CLI 显式启用），并且对每一次修改
都有清晰的可观测记录。"用户的 token 是用户的"——我们不替用户做决定。

**铁律 4：可恢复。**
任何压缩 / stub / 摘要操作都不能丢失原始信息。Layer 0（原始 messages +
tool outputs）必须**永久持久化**到 SQLite，使得任何块都能被人或 LLM
重新展开为 `full` depth。这是 HITL 模式下"用户可以反悔"的工程基础。

### 反铁律：哪些事情明确不做

- **不做企业级特性**：多 worker 共享、Redis 集群、PostgreSQL/Neo4j 后端。
  这些都留给 virtual-context。
- **不做记忆提取（事实图谱）**：mem0/Zep 的赛道，不抢。
- **不绑定任何 Agent 框架**：不出 LangChain/CrewAI 适配器。
- ~~**不做 Web Dashboard**：TUI 优先~~ — **2026-05-04 该铁律作废**。
  HITL 的精细拖拽编辑需要 Web UI 承载；**2026-05-15 之后重新引入的 TUI**
  不是旧 Textual dashboard，而是 abtop 风格 operational surface，用于监控、
  检查和快速 HITL 决策。当前 TUI 已具备 block-by-block core Assembly
  Editor；episode/semantic/staged recipe 等更高阶工作流仍可由 Web UI 或后续
  TUI 扩展承载。Web UI 与 TUI 共享后端 contract，不互相复制。

---

## 四、目标用户

1. **Claude Code / OpenCode 重度用户**：每天烧几十美金 token，想看清钱花在哪。
2. **自己写 Agent 的开发者**：用 OpenAI/Anthropic SDK 直连，想加一层观测但
   不想改代码。
3. **研究者**：想观察自己的 Agent 上下文行为模式，输出洞察。

**不是目标用户**：
- 想要 SaaS、托管、SLA 的企业用户（→ virtual-context cloud）；
- 想要长期记忆和事实图谱的（→ mem0 / Zep）；
- 想要框架级深度集成的（→ Letta / LangMem）。

---

## 五、成功指标

### Phase 1（拦截 + 监控）成功标准 ✅ 已达成

1. Claude Code 用户改一个环境变量后，**完全感觉不到 ctxpress 的存在**（零
   延迟增加、零行为变化）；
2. UI 能让用户在 5 秒内回答这个问题：「我这一轮请求里，**system / tools /
   历史 / 当前消息分别占了多少 token？哪些命中了 prompt cache？**」；
3. 安装 + 启动 + 看到第一个真实请求的端到端时间 < 60 秒。

### Phase 1.5（Web UI 转正）成功标准

1. TUI 完全移除（保留 `--status` 60 行文字状态），相关 1.2K LOC 全部消除；
2. `ctxpress` 启动后浏览器打开 `http://127.0.0.1:5757/_ui` 即看到原 TUI
   全部信息（read-only），无 Phase 1 提到的 widget bug；
3. SQLite 持久化所有事件 + Layer 0 原始内容；进程重启后历史不丢。

### Phase 2（recipe 抽象 + HITL beta）成功标准

1. 用户能在 Web UI 上看到当前轮的语义块分组（基于规则）；
2. 触发 HITL 时（阈值 ≥70% 或手动"hold next"），proxy 暂停请求、Web UI
   弹出编辑器、用户编辑完成并点"放行"后请求正常完成；
3. 提供 `metadata` / `preview` / `stub`（不含 LLM `summary`）就足以让用户
   在小上下文（< 30K）场景下完成有意义的编辑——这是 beta 验收。

### Phase 3（HITL GA + 多 depth + cache 可视化）成功标准

1. 每个块支持 `metadata` / `preview` / `summary` / `full` / `stub` depth；
   `summary` 由 ctxpress 在后台 eager 生成（window > 50% 触发），用户开
   HITL 时即开即用；
2. cache 破坏型操作（如 reorder 早期块）在 UI 中**显式高亮警告**并预估
   $ 损失；前缀保留型操作不警告；
3. 一次完整的 100K+ 上下文会话能通过 HITL 编辑组装出有意义的"recipe"
   并完成请求——产品发布版以此为里程碑。

### Phase 4+ 成功标准

待 Phase 3 收集真实 HITL 使用数据后定义。原则上：**任何 auto 模式的
recipe 提议算法都必须能在 A/B 对照中证明它"省下的 token > 损失的质量"，
否则不作为默认行为**。

---

## 六、不变量（项目级 Invariants）

无论项目怎么演化，这些必须始终成立：

1. **客户端零代码改动**——只改环境变量；
2. **默认完全透明**——压缩 / 修改是 opt-in 的，不是 opt-out；
3. **核心 Python 代码 < 5K 行**——超过则触发"必须砍东西"的硬刹车；
   前端代码不计入，但 wheel 总体积 < 5MB；
4. **不引入重依赖**——torch、sentence-transformers、PostgreSQL 永久禁用；
   用户安装链路不需要 Node 工具链；
5. **观测优先**——任何新功能必须先有可观测性，再有逻辑；
6. **可恢复**——任何压缩 / stub / 摘要后，原始内容必须能从 Layer 0
   完整恢复（这是 HITL 用户能"反悔"的基础）。
