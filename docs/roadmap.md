# ctxpress Roadmap

> 滚动更新。每个 Phase 完成时回顾，按真实使用数据调整下一阶段。

---

## Phase 1 · v0.1.0 — Proxy 拦截 + TUI 监控

**主题**：先看清，不改动。

- Anthropic + OpenAI Chat 透明代理
- 流式 SSE 字节级透传
- 多会话识别
- TUI 实时展示当前轮上下文构成、cache 命中、历史轮列表
- Inspector 深度查看

详见 [`rfc/0001-phase1-proxy-monitor.md`](rfc/0001-phase1-proxy-monitor.md)。

**预计代码量**：~2.5K 行。

---

## Phase 2 · v0.2.0 — 轻量规则压缩（Mutation MVP）

**主题**：在不调用 LLM 的前提下，做能立刻省 token 的事。

候选功能（按 ROI 排序，最终入选取决于 Phase 1 收集的真实数据）：

- **工具输出 stub 化**：超过 N token 的工具结果替换为 `[stub: read file.py, 432 tokens, hash: abcd]`，
  下次需要时再展开（参考 virtual-context 的 chain collapse）；
- **重复消息合并**：连续多条 grep / read 返回相似结果时合并；
- **图片下采样**：>10KB 的 base64 图片统一压到 1024×1024 / quality=75
  （virtual-context 实测节省 ~88% payload）；
- **历史窗口限制**：可配置的硬上限（如 last 80 turns），用户掌控；
- **可观测性**：TUI 加一栏「mutation 节省」展示压缩前后 diff。

**Mutation 是 opt-in 的**——默认全关，用户在配置里显式打开每一项。

---

## Phase 3 · v0.3.0 — 可选 LLM 摘要压缩

**主题**：让用户用自己的 API key 做语义压缩。

- 段落级语义摘要（参考 virtual-context 的 segment summary）；
- 可插拔的 compressor 接口：`llm` / `extractive` / `none` / 自定义；
- 双阈值触发（70% soft / 85% hard），异步压缩，不阻塞请求路径；
- TUI 加压缩进度展示。

**风险点**：LLM 摘要会改变请求语义，必须有完善的"原始内容可恢复"
机制和 A/B 对照能力。

---

## Phase 4 · v0.4.0 — 跨会话记忆（标签索引 + 检索）

**主题**：把 virtual-context 的"标签 + 3-signal 检索"思路精简实现。

- 关键词级 tagger（不引入 embedding，零 torch 依赖）；
- SQLite FTS5 全文检索；
- 简化版 RRF（IDF tag overlap + BM25）；
- 跨会话的 `attach` 命令（参考 VCATTACH，但简化）。

> Embedding 增强作为可选包：`pip install ctxpress[embedding]`，使用外部
> API（OpenAI / Voyage）而非本地 torch。

---

## Phase 5 · v1.0.0 — 稳定 + 生态

**主题**：API 稳定承诺、文档、样例。

- 稳定的 plugin 接口（custom format、custom mutator、custom store）；
- 完整的用户文档站点；
- 与 mem0、virtual-context 的对照 benchmark；
- 第三方集成示例（Cursor、Cline、OpenInterpreter 等）。

---

## 永远不做（Anti-Roadmap）

- ❌ Web Dashboard（TUI 优先；如果有人想要 Web，做成可选包）
- ❌ 多 worker / 分布式（让 virtual-context 干这个）
- ❌ 托管 SaaS
- ❌ 绑定特定 Agent 框架
- ❌ 引入 torch / sentence-transformers / 其他 GB 级依赖
- ❌ Slack / Discord bot 等"应用层"功能
