# ctxpress 项目愿景

> 「**轻量 Agent 上下文压缩与管理的 mem0**——以 Proxy 方式一行代码接入，跨框架通用。」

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

## 二、ctxpress 的定位：先看清，再压缩

```
ctxpress = virtual-context 的核心智慧 ÷ 90% 的代码膨胀
         + mem0 的"一行代码接入"DX
         + 任何 Agent 客户端零改动适配
```

**一句话**：通过透明 HTTP 代理，**先让用户看清自己的上下文**（Phase 1），
**再可选地、轻量地压缩与管理它**（Phase 2+）。

### 形态选择：为什么是 Proxy？

我们考虑过 SDK 路线（参见
[`research/sdk-vs-proxy.md`](research/sdk-vs-proxy.md)），但最终选了 Proxy：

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
| **ctxpress** | Proxy | ✅ | **强（TUI 实时）** | 轻量可插拔（Phase 2+） | **轻（< 5K 行）** |

ctxpress 的独特卡位：**Proxy 的接入便利 + 极致的可观测性 + 轻量级的压缩**。
不与任何一家正面竞争——virtual-context 是企业级方案，mem0 做记忆而非窗口
管理，Letta 是 Agent 框架。

---

## 三、设计哲学

### 三条铁律

**铁律 1：先观测，再优化。**
Phase 1 不做任何上下文修改。先把"上下文里到底有什么"展示得淋漓尽致，再讨论
怎么压缩。"过早优化是万恶之源"——在还看不清的时候就动手压缩，结果只能是
盲改。

**铁律 2：轻量第一。**
- 核心代码 < 5K 行；
- 必装依赖 < 8 个，全部纯 Python，**绝不引入 torch / sentence-transformers**；
- `pip install ctxpress` 在 5 秒内完成，< 30MB；
- 30 秒内能从 0 启动到 TUI 可见。

**铁律 3：零侵入。**
默认完全透传——不注入、不过滤、不修改。任何修改行为必须用户显式开启，并且
对每一次修改都有清晰的可观测记录。"用户的 token 是用户的"——我们不替用户
做决定。

### 反铁律：哪些事情明确不做

- **不做企业级特性**：多 worker 共享、Redis 集群、PostgreSQL/Neo4j 后端。
  这些都留给 virtual-context。
- **不做记忆提取（事实图谱）**：mem0/Zep 的赛道，不抢。
- **不绑定任何 Agent 框架**：不出 LangChain/CrewAI 适配器。
- **不做 Web Dashboard**：TUI 优先（Agent 用户大多在终端里）。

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

### Phase 1（拦截 + 监控）成功标准

1. Claude Code 用户改一个环境变量后，**完全感觉不到 ctxpress 的存在**（零
   延迟增加、零行为变化）；
2. TUI 能让用户在 5 秒内回答这个问题：「我这一轮请求里，**system / tools /
   历史 / 当前消息分别占了多少 token？哪些命中了 prompt cache？**」；
3. 安装 + 启动 + 看到第一个真实请求的端到端时间 < 60 秒。

### Phase 2+ 成功标准

待 Phase 1 收集真实使用数据后定义。原则上：**任何压缩功能都必须有
A/B 对照证据证明它"省下的 token > 损失的质量"，否则不上**。

---

## 六、不变量（项目级 Invariants）

无论项目怎么演化，这些必须始终成立：

1. **客户端零代码改动**——只改环境变量；
2. **默认完全透明**——压缩/修改是 opt-in 的，不是 opt-out；
3. **核心代码 < 5K 行**——超过则触发"必须砍东西"的硬刹车；
4. **不引入重依赖**——torch、sentence-transformers、PostgreSQL 永久禁用；
5. **观测优先**——任何新功能必须先有可观测性，再有逻辑。
