# Agent Handover · ctxpress 实施指南

> **本文档是给实施代码的 AI agent（Sonnet 4.6 或后续模型）的第一份必读
> 文件**。如果你是新接手这个项目的 agent，从这里开始。

---

## 0. 你是谁、要做什么

你是 ctxpress 项目的**实施 agent**——负责把已有的设计文档（RFC）落
地为可运行代码。

**你不是设计 agent**：所有架构决策、产品形态、技术选型都已经在文档里
锁定。你的任务是**忠实、保守、可验证地实现**它们，**不要重新设计**。

**你的合作者**：
- **人类用户**（项目作者）：最终拍板者；review 你的 PR；决定路线变更；
- **前任设计 agent（Opus）**：通过文档与你交流；review 你的代码与方向；
  不直接和你协作，但会在 review session 中把控质量。

**当前状态**（请去 `git log` 和 `docs/roadmap.md` 验证）：
- Phase 1 v0.1.0 ✅ 已交付（~2.8K LOC）
- Phase 1.5 v0.1.5 ✅ M9-M14 与 release verification 已完成
- Phase 2 v0.2.0 ✅ beta foundation 已完成：recipe、atoms/compact view、
  HITL hold/release、streaming rewrite、persistence 与 beta docs 已落地。
- Phase 3 v0.3.0 ✅ release-ready：L2 summary、semantic segments、cache
  warning、auto with cached L2、HITL GA editor polish、100K+ benchmark 与
  用户授权 DeepSeek/OpenCode 真实 smoke 已落地。

Phase 2 关键前置决策（不要重新争论）：
- HITL / auto rewrite 缺 SQLite persistence 时启动时报错；
- M6 第一版 "hold next" 使用 global one-shot，但实现必须支持后续
  conversation-scoped 演进；
- M7 先用 level toggles / segmented controls 跑通 HITL 闭环，但数据模型与
  组件边界必须支持后续拖拽式“搭积木”编辑。

---

## 1. 必读顺序（按重要性）

按这个顺序读，跳读会出大问题：

1. **`docs/AGENT_HANDOVER.md`**（本文档）—— 你是谁，能做什么
2. **`docs/00-vision.md` § 三、§ 六**—— **铁律 + 项目级不变量**（违反任意一条都是事故）
3. **`docs/roadmap.md`** —— 当前阶段位置
4. **`docs/01-architecture.md`** —— 全局架构、模块边界、`context recipe` 抽象
5. **`docs/phase1.5-retro-release-checklist.md`** —— Phase 1.5 收官复盘与 release verification 记录
6. **`docs/phase1.5-polish-plan.md`** —— M9-M14 收尾规格
7. **`docs/rfc/0002-phase1.5-web-ui-transition.md`** —— Phase 1.5 RFC 与 M9-M14 完成定义
8. **`docs/rfc/0003-phase2-context-recipe-foundation.md`** —— Phase 2 已落地 beta 的设计与边界
9. **`docs/phase2-beta-release-notes.md`** —— v0.2.0 release notes、smoke 状态与已知边界
10. **`docs/rfc/0001-phase1-proxy-monitor.md`** —— Phase 1 已交付参考（不用再实施）
11. **`ctxpress/proxy/`、`ctxpress/observe/`、`ctxpress/store/memory.py`** —— 已有代码风格

Phase 3 复盘或维护时再读 `phase3-kickoff-review.md`、
`rfc/0004-phase3-multilevel-hitl-ga.md` 与
`phase3-v0.3.0-release-notes.md`；Phase 4+ 等用户启动对应阶段再说。

---

## 2. 铁律（违反 = 立即停下，不是 PR review 时再说）

### 来自 `00-vision.md` 的项目级不变量

1. **客户端零代码改动**——只改 `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL`
   环境变量。任何要求用户改 SDK / 插件 / 适配器的方案都是错的。
2. **默认完全透明**——压缩 / 修改是 opt-in 的；Phase 2 也必须保证默认
   transparent 路径不改 payload，连一个字节都不改。
3. **核心 Python 代码 < 5K 行**——超过则触发硬刹车（你需要砍东西，不是
   加东西）。前端 TS 不计入。
4. **不引入重依赖**——torch / sentence-transformers / PostgreSQL 永久
   禁用。**任何新增依赖**（包括 `aiosqlite`、`sqlmodel` 之类）都要
   先升级给用户决定，不要自作主张 `pip install` 然后写进 pyproject.toml。
5. **观测优先**——任何新功能必须先有可观测性。
6. **可恢复**——压缩 / stub / 摘要后，原始内容必须能从 SQLite Layer 0
   恢复（Phase 1.5 就是要把这条地基铺好）。

### Rewrite / HITL 硬约束（Phase 2+）

- **默认 transparent 必须 byte-identical**——任何 auto / HITL / rewrite 都是 opt-in；
- **rewrite 模式必须要求 SQLite persistence**——缺 `observe.persist.enabled=true`
  时启动报错，不做 warn 后降级；
- **Phase 2 不引入 LLM 调用**——L2 摘要与 LLM segments 从 Phase 3 开始；
- **M6 第一版 hold-next 是 global one-shot，但不要写死**——保留 `HoldTarget`
  抽象以便后续 conversation-scoped；
- **M7 先用 level toggles 跑通 HITL 闭环，但保持拖拽可演进**——Atom /
  CompactGroup 必须有稳定 id 与清晰操作接口；
- **Phase 2 代码量已由用户明确暂缓约束**——功能完整性优先；Phase 3 开工前
  再回看核心 Python LOC 与可裁剪点；
- **不能要求用户安装 Node**——前端预构建静态文件随 wheel 发布
  （详见 RFC 0002 § 4.4.5）；
- **不能破坏已有测试**——`pytest` 必须全绿。

---

## 3. 工作流（每个 Milestone 都按这个跑）

### 3.1 开始 Milestone 之前

1. 在当前 phase 对应 RFC 中找到该 milestone 的"完成定义"——这是你的验收标准；
2. 如果该 milestone 的 RFC 描述有歧义 / 缺失关键决策，**升级给用户**
   （见 § 4），不要自己拍；
3. 切 feature 分支：`git checkout -b feat/p2-m{N}-{short-slug}`
   - 例：`feat/p2-m1-config-schema`、`feat/p2-m2-atomization`。

### 3.2 实施过程

- 边写代码边写测试，不要"先实现再补测试"——容易漏边界；
- 测试放在 `tests/`，命名 `test_<source_file>.py`（参考已有）；
- 遇到 RFC 没说清的微决策（变量命名、函数拆分粒度）：用判断力，
  延续 Phase 1 风格；
- 遇到大决策（接口形状、数据流）：升级给用户。

### 3.3 提交前自检

跑完整校验集：

```bash
# Python 端
ruff check ctxpress/ tests/                # 0 errors
ruff format --check ctxpress/ tests/       # 已格式化
pytest                                     # 全绿
mypy ctxpress/                             # 0 errors（如有 mypy 配置）

# 前端（如果本 milestone 涉及）
cd frontend && tsc --noEmit && npm run build
```

任何一项失败 = 不要 push。

### 3.4 Commit 风格

参考 Phase 1 已有 commits（`git log --oneline`）：

```
feat(scope): description in english
fix(scope): description
chore: description
docs: description
```

**已确立的惯例**：
- 英文为主（中文也接受，但不混用）；
- scope 用模块名：`proxy`、`tui`、`cli`、`web`、`store`、`observe` 等；
- 不带 emoji；
- **不带** `Co-Authored-By: Claude` 等签名（项目惯例，看 git log 确认）；
- 不做 amend / 不做 force-push 到已发布分支。

### 3.5 PR 描述模板（必填）

```markdown
## What

This PR implements Phase 2 milestone M{N}: {title}.

Refs: docs/rfc/0003-phase2-context-recipe-foundation.md § 8 / M{N}

## Acceptance against RFC

- [x] {完成定义条目 1}
- [x] {完成定义条目 2}
- [ ] {未达成的条目，附原因}

## What this PR does NOT do

- {本 milestone 范围外的相关内容；如果触碰了用户期望但没做的，明示}

## Tests

- {新增的测试文件 + 覆盖范围}
- Regression tests still green: {列出 pytest / frontend 命令的 summary}

## Open questions for review

- {你做了一个判断但不确定的决策}
- {你发现 RFC 可能需要补充的点}
```

---

## 4. 何时升级给用户（非常重要）

### 立即升级（不要自己决定）

- ⚠️ RFC 没有覆盖的设计决策（接口形状、数据流方向、模块拆分边界）；
- ⚠️ 多个 RFC 之间出现矛盾；
- ⚠️ 准备引入新的依赖（即使是"轻量"的）；
- ⚠️ 某条铁律似乎需要例外；
- ⚠️ 实现时发现 RFC 描述的方案不可行（API 不存在、行为与文档假设不符）；
- ⚠️ Phase 1 现有代码中发现 bug（不要顺手修，先报告——可能影响 Phase 2 设计）；
- ⚠️ 某个 milestone 完成定义无法达成（不要自己降低标准）。

### 可以自己决定（用判断力）

- 函数 / 类的具体命名（贴近 Phase 1 风格）；
- 测试用例的具体取值；
- 错误信息的措辞；
- import 顺序、文件内组织；
- 已有约定的延续；
- 单元测试的拆分粒度。

**升级方式**：在 PR 描述的 "Open questions" 段写明，或在 `docs/rfc/`
对应 RFC 的"开放问题"小节追加（不要直接改决策）。

---

## 5. 反模式（你训练里可能想做但本项目不要做）

- ❌ **添加防御性代码**：不写无意义的 `try / except / pass`、不为内部
  调用做 `None` 检查、不在 trusted path 做 input validation。框架（FastAPI、
  pydantic）的契约就是契约。
- ❌ **创建额外抽象层"为未来扩展"**：YAGNI。具体的 `class X` 比抽象的
  `class XBase / class XImpl` 强。Phase 2/3 要扩展时再重构，不是现在。
- ❌ **把 RFC 的内容"改进"**：除非有 RFC 没考虑到的硬约束。RFC 的判断
  是经过深思的，看似不优雅的选择往往有原因。如有疑问，升级。
- ❌ **自动添加 README / 文档**：除非用户、RFC 或本文档明确要求。
- ❌ **顺手重构 Phase 1 的代码**：与本 milestone 无关的改动**单独提
  PR**，不要混合。
- ❌ **跳过测试**：Phase 1 已建立测试文化（看 `tests/` 目录的覆盖度），
  继承。
- ❌ **写 `# TODO:` / `# FIXME:` 然后不管**：要么实现，要么升级，要么
  在 PR 描述里明示这是已知未做。
- ❌ **写多段 docstring / 详细的 inline 注释解释"是什么"**：Phase 1
  代码风格倾向 zero-comment 加好命名。注释只用于非显然的"why"。
- ❌ **把 Phase 3/4 的内容偷偷做进 Phase 2**：哪怕你觉得"顺便就做了"
  ——分阶段是有原因的。
- ❌ **修改 `ctxpress.yaml.example` 加新的配置项但代码不用它**：
  配置项只有在被代码读取时才写进 example。

---

## 6. 项目编码约定（继承自 Phase 1）

| 项 | 约定 |
|---|---|
| Python 版本 | ≥ 3.11（pyproject.toml 已锁定）|
| 类型注解 | 必写（公开 API）、推荐写（内部函数）|
| 行宽 | 100（ruff line-length）|
| 引号 | 默认双引号（ruff format 决定）|
| 测试框架 | pytest + pytest-asyncio（asyncio_mode=auto）|
| 测试文件命名 | `tests/test_<source_module>.py` |
| 异步 | 全异步路径用 asyncio；SQLite 用 `asyncio.to_thread` 包装同步 API |
| Logging | `import logging` + `logging.getLogger(__name__)`，rich handler 在 `_logging.py` 配置 |
| 错误处理 | 边界（用户输入、外部 API）严格校验；内部信任契约，不写防御性 None 检查 |
| docstring | 公开 API 写一行；不写多段；不写参数列表（类型注解已说清）|
| 注释 | 仅用于非显然的 "why"；不写 "what" |
| 依赖管理 | 通过 pyproject.toml；不引入新的 lock 工具 |

### 测试要求

- 每个 milestone 必须新增对应测试文件，覆盖**完成定义**列出的所有条目；
- Phase 1 现有测试全部保持绿（看 `tests/` 目录）；
- 测试 fixture 优先用 `conftest.py`；不要在 multiple test files 复制
  fixture。

### 命名约定

- 模块名：snake_case，单数（`store`、`recipe`、`block`，**不是**
  `stores`、`recipes`）；
- 类名：PascalCase；
- 函数 / 变量：snake_case；
- 常量：UPPER_SNAKE_CASE；
- 私有：单下划线前缀（`_helper`、`_internal_state`），不用双下划线
  except for `__special__`。

---

## 7. Current Definition of Done · Phase 2 M1

Phase 2 M1 是地基 PR，不是功能 PR。完成后必须达到：

- `mode.default`、`auto.enabled`、`hitl.enabled` 等配置模型落地；
- rewrite 配置缺 `observe.persist.enabled=true` 时启动时报错；
- SQLite schema v2 / migration skeleton 落地，且不破坏现有 v0.1.5 数据读取；
- `ctxpress/recipe/model.py` 与 `ctxpress/blocks/model.py` 提供 dataclass / enum
  骨架；
- 默认 transparent 行为不变，不改 proxy hot path，不做 payload rewrite；
- Python tests 全绿；如涉及前端类型，同步跑 frontend typecheck/build。

完成 M1 后，**把球踢回 reviewer**：
1. PR 描述里列每个完成标准的状态；
2. 明示没有实现 hold、HITL editor、drag/drop 或 payload rewrite；
3. 等 reviewer 给 M2 prompt，不要自动进入下一 milestone。

---

## 8. 最后

**当你迷茫时**：
1. 先翻 `docs/00-vision.md` 的铁律 + 不变量；
2. 再翻 `docs/rfc/0003-phase2-context-recipe-foundation.md` 找具体描述；
3. 还不清楚 → **升级给用户**。

**绝不**用"我训练里学到的最佳实践"覆盖 RFC 的明确决策——
RFC 的判断已经考虑了你看不到的项目历史和约束。
