# virtual-context 对照笔记

> ctxpress 的核心思想来自 virtual-context。本文记录"借鉴什么、扬弃什么"。
> 完整 virtual-context 分析见 `~/repo-analyses/virtual-context-20260430/`。

---

## 一、virtual-context 在做什么

一句话：**透明 HTTP 代理 + OS 虚拟内存式上下文管理引擎**。

```
客户端设置 contextWindow = 20M
    ↓
virtual-context 代理
    ├─ tag → retrieve → assemble（同步路径）
    └─ segment → compact → persist（异步路径）
    ↓
模型实际看到 60K curated signal
```

LongMemEval 上 95% vs 33%（baseline）的准确率，60K 物理窗口达到 200K 全
量窗口达不到的效果——核心机制是"压缩 + 索引 + 按需调页"。

---

## 二、ctxpress 直接借鉴的部分

### 2.1 Proxy 透明代理形态（核心，100% 借鉴）

- **catch-all 路由**：`@app.api_route("/{path:path}")`，不做 URL 白名单；
- **格式自动检测**：通过请求体结构嗅探（不依赖 path）；
- **Raw-byte SSE 转发**：上游字节流原样 yield 给客户端，旁路解析仅用于
  统计——这是与"代理但不破坏 SDK 兼容性"的关键工程经验；
- **HTTP/2 全局单例**：解决 OpenRouter/Cloudflare 的 chunked 响应 hang
  问题（virtual-context 的踩坑教训）；
- **会话指纹三层 fallback**（ctxpress 简化为两层）：system prompt hash →
  first message hash → 新建。

### 2.2 多格式适配的 Strategy 模式（部分借鉴）

virtual-context 用 `PayloadFormat` ABC + 4 个实现处理 Anthropic / OpenAI
Chat / OpenAI Responses / Gemini，**不归一化**（避免信息丢失 + 字节级兼
容）。ctxpress 借鉴这个模式但只实现 2 种格式（Anthropic + OpenAI Chat），
后续按需扩展。

### 2.3 Envelope 剥离的思路（Phase 2+ 用）

不同客户端会包装额外元数据（OpenClaw 的 sender 标记、Telegram 的频道头
部）。Phase 1 不需要剥离，但 Phase 2 做压缩时需要先剥离再算 token。

### 2.4 双水位线压缩触发（Phase 3 用）

70% soft / 85% hard 的双阈值是教科书级 OS swap 设计。ctxpress 在做语义
压缩时直接复用这个策略。

### 2.5 标签索引 + RRF 检索（Phase 4 用，简化版）

3-signal RRF（IDF tag overlap + BM25 + embedding cosine）的核心洞察是
"不同信号的分数不可比，只看排名共识"。ctxpress Phase 4 用 2-signal
（IDF tag overlap + BM25），不引入 embedding。

### 2.6 结构化事实与 supersession（HITL Context IDE 用，简化版）

virtual-context 把 facts 当作 memory write/manage/read 的结构化结果，而不是
规则抽取出来的关键词句子。ctxpress 在 HITL Context IDE 中应借鉴这点：

- fact 由 LLM compactor/extractor 从 committed/frozen segment 中生成；
- fact 输出保留 `subject`、`verb`、`object`、`what`、`fact_type`、`status`
  和 provenance；
- 新 fact 进入时先检索相关旧 fact，再判断 `same_as`、`supersedes`、
  `contradicts`、`related_to`；
- 被 supersede 的旧 fact 不直接删除，而是保留来源和关系；
- 冲突 fact 不由编译器擅自裁决，应该以 HITL hint 暴露给用户。

ctxpress 不需要照搬 virtual-context 的多后端 FactStore / FactLinkStore 架构。
一个 SQLite 存储层即可，但不能把 fact 降级成不可更新的纯文本。最小可行结构是：

```text
FactRecord
  fact_id
  conversation_id
  subject / verb / object / what
  fact_type
  status
  confidence / importance
  source_segment_id
  source_turn_ids
  created_at / updated_at

FactLink
  source_fact_id
  target_fact_id
  relation: same_as | supersedes | contradicts | related_to
  rationale
```

规则、TF-IDF、BM25 可以用于查找相关旧 fact 或生成 summary fallback，但不应作为
用户可添加的 Fact Card 来源。

---

## 三、ctxpress 明确不借鉴的部分

### 3.1 多后端存储（5 协议 + 4 后端）

virtual-context 有 SQLite / PostgreSQL / Neo4j / FalkorDB，存储层 15K 行。
ctxpress 只用 SQLite，~400 行足矣。

### 3.2 Embedding tagger + sentence-transformers + torch

torch 依赖 ~2GB，对轻量 SDK/CLI 工具不可接受。ctxpress 用关键词 tagger
（零依赖），需要 embedding 时调用外部 API（不打包本地模型）。

### 3.3 Lifecycle Epoch + Generation Counter

防御多 worker delete-resurrect 竞态。ctxpress Phase 1-3 是单进程，不需
要这套复杂度。

### 3.4 五协议存储架构（SegmentStore / FactStore / FactLinkStore / StateStore / SearchStore）+ CompositeStore

过度抽象，对单后端 SDK 是灾难。ctxpress 用一个简单的 `Store` 类直接覆盖
所有职责。

### 3.5 vc_* 工具循环（vc_expand_topic / vc_collapse_topic / vc_find_quote）

模型主动分页是优雅的设计，但实现复杂度极高（continuation 循环、
event-level SSE 解析、tool 拦截 + 重注入）。ctxpress Phase 1-5 都不做。
如果要做"按需展开"，倾向于做成 MCP 工具或者用户显式指令。

### 3.6 多 worker + Redis session cache

virtual-context 为高并发场景设计。ctxpress 是单用户单进程优先，Redis
不在路线图上。

### 3.7 Web Dashboard（dashboard.html + dashboard.py）

10K 行内联 HTML/CSS/JS，维护成本高。ctxpress 只做 TUI。

### 3.8 MCP server

Phase 1 不做，但是个有趣的方向——把"上下文洞察"做成 MCP 工具，让用户
在 CC 里直接 query。可能是 Phase 5 的事。

---

## 四、ctxpress 与 virtual-context 的工程理念差异

| 维度 | virtual-context | ctxpress |
|---|---|---|
| **Proxy 与 Engine 的关系** | 紧耦合（同一进程互调） | 解耦（事件总线） |
| **TUI 的角色** | 独立 chat client | 监控 dashboard |
| **配置复杂度** | ~30 个 frozen dataclass，~15 条语义约束 | < 10 个顶层配置项 |
| **首次启动门槛** | 需要 LLM API key（tagger 用）+ 可选 embedding | 零依赖、不需要 API key 也能用（Phase 1 不调 LLM） |
| **代码量目标** | ~70K 行 | < 5K 行 |
| **测试 fixture** | 53 个会话 fixtures | 起步从 5 个 CC/OC 真实抓包开始 |

---

## 五、被 virtual-context 教会的关键经验

1. **流式 SSE 必须 raw-byte**：踩 Node.js Anthropic SDK 的坑，重编码 = 客户端崩。
2. **HTTP/2 全局单例**：解决 chunked 响应 hang。
3. **格式检测靠请求体而非 URL**：透明代理不能依赖 path 白名单。
4. **会话指纹要多层 fallback**：单一信号都会失效（system prompt 偶尔会变）。
5. **inbound 必须同步**：异步会导致模型引用未压缩的上下文，幻觉飙升。
6. **completion 可异步**：下一个请求只需要轻量的 tag index。
7. **Cache-Aware Compaction**：等到 prompt cache 过期再重写 payload，否
   则破坏 cache hit。这是 ctxpress Phase 2+ 必须遵守的隐性约束。

---

## 六、参考资料

- 源码：`projects/virtual-context/`
- 深度分析：`~/repo-analyses/virtual-context-20260430/ANALYSIS_REPORT.md`
- 模块拆解：`~/repo-analyses/virtual-context-20260430/drafts/06-module-*.md`
- 虚拟内存类比设计：`~/repo-analyses/virtual-context-20260430/VIRTUAL_MEMORY_DESIGN.md`
- 早期 SDK 路线 brainstorm（已弃用，留作历史记录）：
  `~/repo-analyses/virtual-context-20260430/CTXPRESS_BRAINSTORM.md`
