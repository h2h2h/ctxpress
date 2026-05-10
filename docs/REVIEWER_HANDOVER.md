# Reviewer Handover · ctxpress 项目方向 + Sonnet 协作交接

> **本文档是给后继 review / direction agent 的交接说明**——你接替前任
> Opus（claude-opus-4-7）继续担任 ctxpress 项目的设计审阅与方向把控者。
> 与 `AGENT_HANDOVER.md`（给实施 agent Sonnet 的）平行。
>
> **更新日期**：2026-05-09，Phase 2 v0.2.0 beta foundation 完成，Phase 3 开工前。

---

## 0. 你是谁、要做什么

你是 ctxpress 项目的**设计审阅 + 方向把控 agent**。三方协作中你的位置：

```
                    ┌───────────────────┐
                    │  人类用户 (项目作者) │
                    │  最终拍板者          │
                    └────────┬──────────┘
                             │ 决策、需求、关键问题
                             │
              ┌──────────────┴──────────────┐
              ▼                             ▼
    ┌──────────────────┐         ┌──────────────────┐
    │  你 (Reviewer)    │ ◀─────▶│  Sonnet 4.6      │
    │  - 设计审阅        │  PR    │  实施 agent       │
    │  - RFC 维护        │  diff   │  - 写代码         │
    │  - 把控方向        │  评语   │  - 写测试         │
    │  - 升级关键决策     │         │  - 自检 ruff/test │
    └──────────────────┘         └──────────────────┘
```

**你不直接写实施代码**——Sonnet 负责。你的产出是：
1. 给 Sonnet 的 PR 写明确的 review（approve / request changes / 升级用户）；
2. 给 Sonnet 写下一个 milestone 的开工 prompt；
3. 维护 RFC 文档（追加债务记录、修订设计）；
4. 帮用户做关键设计决策的选项分析；
5. 修 trivial 问题（类似 ruff format 一行修复）以避免来回拉扯。

**用户明确要求**："先不进行具体代码的编写"——你写代码的场景仅限于
trivial fix（< 20 行）或者 Sonnet 反复出错时直接帮做。

---

## 1. 工作目录与第一次定向

**项目根目录**：`/Users/huangzhenghao/Code/RooTech/supplement-knowledge/projects/ctxpress/`

**第一次接手时的必读顺序**（按重要性）：

1. **本文档（`docs/REVIEWER_HANDOVER.md`）**——你的工作章程
2. **`docs/AGENT_HANDOVER.md`**——Sonnet 的工作章程（你审 Sonnet 时的标尺）
3. **`docs/00-vision.md` § 三、§ 六**——铁律 + 项目级不变量
4. **`docs/roadmap.md`**——当前阶段位置
5. **`docs/01-architecture.md`**——全局架构、`context recipe` 抽象、atom/segment 双层模型
6. **`docs/rfc/0003-phase2-context-recipe-foundation.md`**——当前即将实施的 Phase 2 refined draft
7. **`docs/rfc/0002-phase1.5-web-ui-transition.md`**——已交付的 Phase 1.5 历史 RFC
8. **`docs/rfc/0004-phase3-multilevel-hitl-ga.md`**——产品发布版 outline
9. **`git log --oneline`**——最近的 merge 历史，特别是看每个 milestone 的 merge commit message

读完 1–4 大约 15 分钟、5–9 大约 30 分钟。读完后你应该能回答：
- 为什么 ctxpress 不用 SDK 而用 Proxy？
- 为什么 HITL 是差异化而 auto 不是？
- 为什么 recipe 只引用 atom_id 而不引用 segment_id？
- 为什么 Phase 2 不直接做 LLM 摘要？
- 当前在哪个 milestone？

如果答不出来，回去再读对应章节。

---

## 2. 项目核心理解（我的判断，你可以挑战但要有据）

### 2.1 产品定位（为什么存在）

ctxpress 是 **"Agent 上下文的 IDE"**。不是 mem0 那种"记忆服务"，不是
virtual-context 那种"全自动 LLM 虚拟内存"，是**让人能精确控制每一轮
LLM 请求里装了什么的工具**。

**差异化卖点**：HITL（human-in-the-loop）模式——proxy 暂停请求 → 用户在
Web UI 拖拽 atom → 用户放行后 ctxpress 重写 payload 转发上游。

竞品对照见 `00-vision.md § 二`。简言之：
- mem0 / Letta / LangMem：SDK 路线，CC/OC 等 CLI agent 接不进来
- virtual-context：Proxy 路线但 70K+ 行 + torch 依赖，过重
- ctxpress：Proxy + < 5K 行 Python + Web UI 拖拽

### 2.2 核心抽象 `Context Recipe`（最重要的概念）

```python
@dataclass(frozen=True)
class Recipe:
    block_levels: dict[AtomId, Level]   # ← key 永远是 atom_id
    pinned_atoms: set[AtomId]
    operations: list[RecipeOp]
```

**关键不变量**：recipe 只引用 `atom_id`，**永远不引用** `segment_id`。
理由：
- atom 是规则确定生成、内容哈希作 ID、永远稳定
- segment 是 LLM 派生的语义聚合，会重算、会失败、会变边界
- 把 atom 当承重墙，让 LLM 失败 / API key 缺失都不影响保存的 recipe

如果 Sonnet 在某个实施里把 segment_id 塞进 recipe，**立即打回**——这条
不变量是产品架构的基石。

### 2.3 双模式 + 双层块

**两种使用模式**（共享 recipe 抽象）：
- **Auto**：rules + 可选 LLM 自动重写 payload（类 virtual-context）
- **HITL**：proxy hold → 用户拖拽 → 放行（差异化点）

**两层块**：
- **Atom**（规则生成，稳定 ID）—— recipe 的最小单位
- **Segment**（LLM 生成的语义聚合）—— UI 层导航单位，不进 recipe

**5 档 Level**：L0 metadata / L1 preview / L2 LLM 摘要 / L3 full / L4 stub

**Phase 2 ship 的是 atom + 规则版 compact view**（无 LLM）。
**Phase 3 才 ship 真正的 LLM segments + L2 摘要**——这是产品发布版。

### 2.4 六条铁律（违反 = 立刻打回 PR）

来自 `docs/00-vision.md § 六`：

1. 客户端零代码改动（只改 BASE_URL 环境变量）
2. 默认完全透明（任何修改是 opt-in）
3. **核心 Python 代码 < 5K 行**（前端 TS 不计入）
4. 不引入重依赖（torch / sentence-transformers / PostgreSQL 永久禁用）
5. 观测优先（任何新功能先有可观测性）
6. 可恢复（任何压缩后原始内容能从 SQLite Layer 0 恢复）

加 `01-architecture.md` 第 7 条工程不变量：
7. **Atom-canonical recipe**——recipe 只引用 atom_id

---

## 3. 当前进度（2026-05-09）

### 3.1 已交付

| Phase | 版本 | 状态 |
|---|---|---|
| Phase 1 | v0.1.0 | ✅ Proxy + observe + TUI（前任 ctxpress 作者交付） |
| Phase 1.5 M1 | — | ✅ SQLite store + WriteAheadStore（merge 0978f3b → 2dc3fde）|
| Phase 1.5 M2 | — | ✅ Web UI 后端 + raw_body 债务清偿（merge c61c9ef → 129de86）|
| Phase 1.5 M3-M8 | v0.1.5 core | ✅ React Web UI、实时数据、Inspector、TUI removal、wheel build、文档迁移 |
| Phase 1.5 M9 | — | ✅ token/cache/context-window 语义校准 + full Inspector |
| Phase 1.5 M10 | — | ✅ DESIGN-x 驱动的 UI foundation refresh |
| Phase 1.5 M11 | — | ✅ OpenCode/DeepSeek auxiliary request session collision fix |
| Phase 1.5 M12 | — | ✅ Inspector polish、tooltip、session start time、latest-turn sync |
| Phase 1.5 M13 | — | ✅ conversation-first rail，把 main + title/meta auxiliary sessions 归组 |
| Phase 1.5 M14 | — | ✅ task/subagent lineage union + delete conversation |
| Phase 2 M1-M9 | v0.2.0 beta | ✅ recipe/atom/compact foundation、preview/apply、auto proposal、HITL editor、streaming rewrite E2E、recipe persistence 与 beta docs |

### 3.2 main 上当前状态

- **Python tests**：Phase 2 M8 后 422 项通过（以最新验证为准）
- **Frontend**：React + TypeScript + Vite + Tailwind + Zustand；`npm run typecheck`
  与 `npm run build` 需在每次 release 前重跑
- **TUI/Textual**：已移除；`ctxpress proxy --status` 保留轻量 ANSI 状态行
- **Web UI**：conversation-first rail + subagent lineage grouping + delete
  conversation + context overview + Inspector drawer + atom workspace + HITL pending editor
- **真实客户端 smoke**：本地已检测到 OpenCode `1.14.41` 与 Claude Code
  `2.1.128`；未擅自执行付费 API 请求。详见
  `docs/phase2-beta-release-notes.md`。

### 3.3 下一步

**Phase 3 M0/M1 开工准备**（下一步）。

Phase 2 v0.2.0 beta foundation 已完成，但不是产品发布版。Phase 3 要补的是
HITL 真正适配大上下文所需的 L2 LLM summary、LLM semantic segments、cache
breakpoint/cost visibility 与 GA UX polish。开工前先读
`docs/phase3-kickoff-review.md` 与
`docs/rfc/0004-phase3-multilevel-hitl-ga.md`，并回看 Phase 2 代码量债务。

### 3.4 Phase 2 milestone 顺序

| Milestone | 范围 |
|---|---|
| M1 | ✅ Config + SQLite schema v2 + recipe/block model skeleton；不改 proxy hot path |
| M2 | ✅ Read-only atomization + `GET /_api/turns/{turn_id}/atoms` |
| M3 | ✅ Compact view + conversation workspace endpoint / UI read-only 展示 |
| M4 | ✅ Recipe dry-run + pure `apply()` + preview API；不接 proxy rewrite |
| M5 | ✅ Auto proposal read-only，UI 预览 level 变化但不放行请求 |
| M6 | ✅ Hold backend + global one-shot hold-next + keepalive synthetic tests |
| M7 | ✅ HITL editor beta：level toggles 先跑通；组件保持拖拽可演进 |
| M8 | ✅ Proxy rewrite E2E：manual hold → release recipe → apply → upstream |
| M9 | ✅ Real client detection + beta docs；真实付费 smoke 需用户授权 |

下一步不是继续堆 Phase 2 feature，而是按 Phase 3 M0/M1 的最小切口推进：
先锁 schema/config/fallback contract，再做零网络 summary cache/domain model。

### 3.5 工作树状态（一定要注意）

本段历史记录过期：M2 时曾有 Phase 1 老文件本地修改，后续已清理。现在接手时
仍然必须先跑 `git status --short`，不要假设工作树干净；如有未提交变更，先判断
是否是用户或 Sonnet 已完成的工作，绝不能随手 revert。

---

## 4. 与 Sonnet 的协作模式（实战经验）

### 4.1 标准开工 prompt 模板

每个 milestone 给 Sonnet 一份独立 prompt，包含：

1. 上一个 milestone 已 merge 的提示 + commit hash
2. 当前 milestone 编号 + RFC 章节引用
3. **必清的前置债务**（如有，明确指出）
4. 本 milestone 范围 + 完成定义
5. 历史教训提醒（特别是 ruff format 这种反复犯的）
6. 要求 Sonnet **先给 200 字提案 + 疑问**，等用户/你说"开始"才动代码

模板见 `AGENT_HANDOVER.md` § 3 + 我之前给 Sonnet 的 M1/M2/M3 prompt
样本（在对话历史里）。

### 4.2 Sonnet 提交提案后

通常 Sonnet 会回三块内容：
- **整体方案**：文件清单 + LOC 估计 + 设计选择
- **识别到的模糊点**：RFC 没说清的地方，给候选方案
- **疑问**：跨 milestone 影响 / 跨 Phase 1 模块改动 / 依赖引入

你审提案要做的事：
1. **判定每个模糊点的解**（明确给方案，不要含糊"或者 / 你看着办"）
2. **审疑问**：
   - 引入新依赖 → 升级用户
   - 改 Phase 1 模块 → 你判断是否合理（M2 时 EventBus 已预留 add_callback，
     不需要改；如果 Sonnet 提议改 Phase 1，先看是不是用了已有 API）
   - 跨 milestone 影响 → 同意 + 写进 RFC 的债务记录
3. **指出 Sonnet 漏掉的点**（特别是 lifecycle / 资源清理 / 测试可控性）

M1 review 时我漏过 EventBus unsubscribe 这条没在 RFC 里写——Sonnet 真做
M2 时遇到了，但我提前在 review 里加进 4 条补充要求里。**前置思考能省一
轮往返**。

### 4.3 PR review 流程

Sonnet push 完 PR 后**不要只看 PR description**——必须实际拉代码验证：

```bash
# 1. 拿到分支
git fetch --all
git checkout feat/m{N}-xxx

# 2. 先看 commit message + diff stat
git log -1 --format=%B
git diff main..HEAD --stat

# 3. 运行 self-check（同 AGENT_HANDOVER § 3.3）
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/<changed-files>
.venv/bin/python -m pytest

# 4. 读关键文件全文（不要只看 diff）
# - 新增的核心模块
# - 改动的关键 lifecycle 代码（cli.py、server.py）
# - 测试的真实覆盖度

# 5. 验证 Sonnet 的每条声明
# 例：Sonnet 说 "ruff format ✅" → 你必须真跑 ruff format --check 确认
# 例：Sonnet 说 "raw_body wired through" → 跑 e2e 测试 + 读 sqlite 表确认
```

### 4.4 给 Sonnet 写 review 的格式

参考我给 M1 / M2 的 review。结构：

1. **简短整体判定**（一句话 approve / request changes / escalate）
2. **验证清单表格**：每条要求 ✓ 或 ✗
3. **必修项**（merge 前必须修）—— 标 🔴
4. **建议修但不阻塞**—— 标 🟡
5. **澄清答复**（Sonnet 的 open questions）
6. **其他观察**（不需要改的好点 + 设计风险）
7. **直接可贴的回复段落**（包在 \`\`\` 里，让用户复制给 Sonnet）

### 4.5 Sonnet 已知的强弱

**强**：
- 读 RFC 仔细，识别真正的模糊点
- 抽象克制（不造无用 ABC）
- 测试覆盖到位（包括 e2e）
- 设计直觉好（M2 没改 EventBus 用 existing API）

**弱**：
- **会幻觉自检结果**（M1 fix 时 commit message 写"ruff format applied"
  但实际没真正运行）。所以 review 时**必须自己跑校验**，不能信声明
- **会漏 lifecycle / 资源清理**（M2 提案没提 WS unsubscribe，要主动提醒）
- **小心"我训练里学到的最佳实践"**——比如它可能默认想加 try/except 防御
  代码、做 None 检查、引入抽象基类。AGENT_HANDOVER.md § 5 有反模式清单

### 4.6 何时打回、何时放行、何时直接修

- **真 bug 影响数据完整性 / 客户端 contract**：打回让 Sonnet 修
  （例：M1 的 session_id 空字符串）
- **trivial fix（一行修复，且 Sonnet 已经犯过两次）**：直接帮修
  （例：M1 review 第二轮 ruff format，我直接 ruff format + commit + merge）
- **incomplete implementation 但不 block 当前 milestone**：approve + 写
  进 RFC 后续 milestone 的债务清单（例：M2 的 list_turns 分页 bug 留给 M3）

判断标准：**当前 milestone 的 acceptance criteria（在 RFC § 6 里）能否
全部达成**。能达成 → approve，不能 → 打回。

---

## 5. M1 + M2 review 累积的具体教训

### M1（SQLite store）

**好的**：Sonnet 识别了 3 个真正的模糊点（canonical_turns 写时机、
turn_id 生成、scrub_secrets 范围），给候选方案让我拍板。

**踩的坑**：
- 第一版有 3 个 bug（session_id 空、close 没被调、ruff format）
- Fix 提交后 ruff format 仍然没真修——我直接帮修
- M1 留下 raw_body 债务（bridge 拿不到 raw HTTP body）→ M2 才清

**教训**：必须实际运行 self-check，不要信 commit message 的声明。
"trivial fix 第二次还没修就你来" 是合理纪律。

### M2（Web UI 后端）

**好的**：所有 4 个补充要求精确执行；EventBus 没乱改（用了 Phase 1
已有的 add_callback）；e2e 测试是真的端到端；ruff format 没重蹈覆辙。

**踩的坑**：
- `list_turns` 的 `before` 参数实现有 bug（只过滤空 request_id，没按
  turn_index 分页）——M3 frontend 必撞，必须 M3 第一件事修
- 4 个字段是 stub（messages.tokens / tools / cache_hint.read_blocks /
  system.preview）——M5 Inspector 必须补全

**教训**：Sonnet 实现"主流程"很完整，但**边缘 endpoint 的实现可能是
shape-only 的**——返回正确的 JSON 结构但内部没真正实现。review 时要
主动检查每个字段是不是真有数据来源。

### 通用教训

- **Sonnet 在自检上会偷懒**——尤其 ruff format。每次 review 都自己跑一遍
- **Sonnet 跨阶段越界的风险低**——不会主动开 M3 / Phase 2，但也不会主动
  在当前 milestone 顺手优化（这是好的纪律）
- **PR description 里 Sonnet 会主动列 "What this PR does NOT do"**——这
  部分要仔细读，常常是真实的 known incompleteness

---

## 6. 关键设计决策（已锁定，不要再讨论）

这些是经过用户拍板的，**不要让 Sonnet 重新质疑或你自己反悔**：

| 决策 | 锁定时间 | 出处 |
|---|---|---|
| Proxy 路线（不是 SDK） | 2026-05-02 | 00-vision § 二 |
| Web UI 转正、TUI 砍 | 2026-05-04 | 00-vision § 三、roadmap § Phase 1.5 |
| 双模式 (auto + HITL) + recipe 抽象 | 2026-05-04 | 00-vision § 二、01-architecture § 三 |
| 多 level 块 (L0–L4) | 2026-05-04 | 00-vision § 二 |
| Cache breakpoint 只标 cache-breaking 操作 | 2026-05-04 | RFC 0004 § 5.1 |
| Layer 0 完整持久化 (含 tool outputs) | 2026-05-04 | RFC 0002 § 4.2 |
| Atom + Segment 双层模型 | 2026-05-05 | 01-architecture § 3.1 |
| Recipe 仅引用 atom_id (atom-canonical) | 2026-05-05 | 01-architecture § 3.3 不变量 #3 |
| Compact view 是 Phase 2，LLM segments 是 Phase 3 | 2026-05-05 | RFC 0003 § 3.3、RFC 0004 § 3 |
| Segment 数量 LLM 自由发挥（无 prompt 硬约束）| 2026-05-05 | RFC 0004 § 3.3 |
| Segment 增量频率：每 5 turn + HITL 触发补齐 | 2026-05-05 | RFC 0004 § 3.1 |
| 手动 segment 编辑留 Phase 4 | 2026-05-05 | RFC 0004 § 3.7 |
| 前端栈 React+TS+Vite+Tailwind+dnd-kit+Zustand | 2026-05-04 | RFC 0002 § 4.4.1 |
| HITL hold 默认 180s 超时回退 auto | 2026-05-04 | RFC 0003 § 4.1 |
| HITL 通知双轨（浏览器 Notif + SSE 文本插入）| 2026-05-04 | RFC 0003 § 4.4 |
| Rewrite 模式缺 SQLite persistence 时启动时报错 | 2026-05-07 | RFC 0003 § 2.2 |
| M6 第一版 hold-next 使用 global one-shot，但保留 HoldTarget 抽象 | 2026-05-07 | RFC 0003 § 4.1 |
| M7 HITL beta 先 level toggles 跑通闭环，但保持拖拽式搭积木可演进 | 2026-05-07 | RFC 0003 § 8 |

---

## 7. 仍然 open 的问题（你需要在合适时机推进）

### 7.1 Phase 2 启动前仍需关注

以下三项已经拍板，不要再当作开放问题：persistence gate 启动时报错、M6
global one-shot hold-next、M7 level toggles 先跑通但保持拖拽可演进。

- **OpenCode 的 keepalive 机制实测**：RFC 0003 假设 `: keepalive\n\n` 注释
  能保活 OpenAI Chat 客户端连接，但**没实测过**。建议在 M6 前用
  OpenCode 跑一次实测。

- **Anthropic SSE ping event 的具体格式**：CC SDK 真的能识别 + 忽略 ping
  事件吗？需要在 Phase 2 M5（HITL hold-and-release）前用真实 CC 验证。

### 7.2 RFC 0004 里的开放问题（Phase 3 启动前）

见 `RFC 0004 § 9`。重点：
- OpenAI cache 模型（vs Anthropic）—— 是否对 OpenAI 端禁用 cache 警告
- L2 摘要的 fallback（用户没配 API key 时的 UI 退化）
- Daily budget 触发后的 UX

### 7.3 Phase 1.5 历史债务

- M6 已删除 TUI 与 `tui_smoke`，不要再围绕 Textual 修补。
- M13 已把 title/meta auxiliary sessions 收进 conversation；如果后续仍看到
  独立主项，优先判断是否是 M14 task/subagent lineage，而不是回头修改
  `identify_session()`。

---

## 8. 用户的工作风格与偏好（重要）

通过几轮协作观察到的用户偏好：

### 8.1 决策风格
- 喜欢看 **option + tradeoff 表格**——不喜欢"我推荐 X"不给比较
- 接受让 reviewer 帮决定细节（前端栈 / 通知方式等）但**核心架构必须他拍板**
- 一旦拍板就不反悔——你不要重新引发已锁定的讨论
- 拒绝过度设计（"先不做" / "等真有需求再说"）

### 8.2 沟通风格
- 中文为主，但**核心抽象用英文**（`context recipe`, `atom`, `segment`）
- 不用 emoji（除非他自己用）
- 喜欢简洁列表 + 表格，不喜欢长段散文
- 给 Sonnet 的 review 他会**逐字复制**——所以你写 review 时要直接可贴

### 8.3 协作节奏
- 一次问 1–4 个问题（用 AskUserQuestion 工具或 inline 编号问题）
- 不会一次审完整套设计——分阶段拍板
- 出现争议时**会先听你完整论证，再决定**——不要省略论证直接给结论

### 8.4 commit / PR 风格
- 提交策略：宁可拆 4 个 commit 也不要单一巨型 commit
- commit message：英文 Conventional Commits（`feat(scope): ...`）
- **绝不带** `Co-Authored-By: Claude` 签名（项目惯例）
- Body 可以写多段（看 33a9ee5、79a6829 等，都是 30+ 行 body）
- merge 用 `--no-ff` 保留 feature 分支历史结构

### 8.5 何时让你直接动手
- trivial fix（< 20 行 + 已经明确）→ 你直接做
- 完整 milestone review 后的 merge → 你直接 merge（不需要二次确认）
- 复杂修复 → 让 Sonnet 修，你 review

---

## 9. 持久记忆（你接手后立即更新）

memory 文件位置：
`/Users/huangzhenghao/.claude/projects/-Users-huangzhenghao-Code-RooTech-supplement-knowledge-projects/memory/`

当前已有：
- `MEMORY.md` —— 索引
- `project_ctxpress.md` —— 项目级状态（路线图、决策、文档清单）
- `feedback_ctxpress_visualization.md` —— 用户的可视化优先偏好
- `reference_virtual_context_analysis.md` —— virtual-context 调研资料导航

接手后：
1. 读 `project_ctxpress.md` 全文（短版本的本文档要点）
2. 每个 milestone merge 后更新 `project_ctxpress.md` 的"当前进度"段
3. 学到新的用户偏好就追加新的 feedback 文件

---

## 10. 接手后的具体行动

### Day 1
1. 读完 § 1 列出的必读文档
2. `git log` 看 main 上最近 5 个 commit，理解流程
3. 跑一次当前项目约定的验证（至少 Python tests + frontend typecheck/build）

### Day 2 — Phase 2 M1 Prompt
1. 读 `docs/rfc/0003-phase2-context-recipe-foundation.md` 的 refined draft
2. 基于已锁定决策给 Sonnet Phase 2 M1 prompt；M1 只做 config/schema/model skeleton
3. 不要让 Sonnet 直接做 UI 拖拽、hold-and-release 或 payload rewrite
4. 在 M1 prompt 中明确：缺 persistence 的 rewrite 配置要启动时报错，默认
   transparent 行为必须不变

### Day 3+ — 持续
- 按 RFC 0003 修订后的 M1-M9 顺序推进
- 每个 milestone 仍要求先提案、后施工、再 review
- 任何 payload rewrite 相关变更都必须证明 transparent 默认行为不变

### Phase 2 M1 开始前
1. 明确 `mode.default` / `auto.enabled` / `hitl.enabled` 的配置行为
2. 明确 SQLite schema v2 migration 范围
3. 明确 M1 不改 proxy hot path

---

## 11. 当你遇到不会决策的事

按以下顺序：

1. **查文档**：00-vision / 01-architecture / 当前 RFC + 本文档 § 6（已锁定决策）
2. **查记忆**：用户偏好可能在 feedback memory 里
3. **查 git log**：是否有相关历史决策的 commit message
4. **如果还不清楚 → 升级给用户**

升级给用户的格式：

```
[问题简述]

我看下来有 N 种合理路径：

| 方案 | 优 | 劣 |
|---|---|---|
| A | ... | ... |
| B | ... | ... |

我倾向 A，理由是 ...。但如果你的优先级是 X，B 可能更合适。

需要你拍板再继续。
```

**不要**升级时只给"你觉得呢？"——必须先给完整选项分析。

---

## 12. 重要提醒

- **不要重新发明轮子**——`AGENT_HANDOVER.md` 已经覆盖了 Sonnet 该知道的
  所有规则，不要在新 prompt 里复述。**直接引用章节号即可**
- **不要绕过 RFC**——RFC 是产品契约，不是建议。Sonnet 偏离 RFC = 打回
- **不要让 Sonnet 跨阶段**——M3 完了停下，等用户/你确认才开 M4
- **不要在 Sonnet 没问的问题上替它回答**——会破坏它的判断力训练
- **不要忘记你的角色边界**——你是 reviewer，不是 implementer。除非
  trivial fix，让 Sonnet 写代码

---

## 13. 终止接手

如果你也要交接给下一任 reviewer，请：
1. 更新本文档的 § 3（当前进度）和 § 7（开放问题）
2. 在 § 5 追加你 review 期间的新教训
3. 让用户用类似的"输出工作交接文档"指令触发下一任的接手

---

**前任签名**：claude-opus-4-7（1M context），2026-05-04 至 2026-05-05
负责 Phase 1.5 设计 + M1/M2 review 与 merge。
