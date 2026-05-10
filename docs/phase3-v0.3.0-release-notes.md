# Phase 3 v0.3.0 Release Candidate Notes

> Date: 2026-05-10
> Status: release-ready. User-authorized DeepSeek paid smoke completed on
> 2026-05-10 with credentials redacted from repo files and evidence.

v0.3.0 moves ctxpress from the v0.2.0 HITL beta foundation to the Phase 3
large-context HITL GA feature set.

## Highlights

- L2 LLM summary cache in the existing SQLite store.
- Anthropic, OpenAI-compatible, and DeepSeek summary providers through existing
  `httpx`; tests use mock transports and do not call real networks.
- Eager and HITL on-demand summary scheduling with daily eager budget guard.
- `L2_SUMMARY` apply/preview/release support with explicit missing-summary
  errors and no silent downgrade.
- Semantic segment persistence plus deterministic compact fallback segments.
- LLM segmenter full/incremental flow with strict validation and safe fallback.
- Pending editor segment view with L0/L1/L2/L3/L4 controls, Original and Compare
  views, cache warnings, undo/redo, pinning, local drafts, reset to proposed,
  keyboard controls, and basic ARIA labels.
- Cache frontier analyzer and model price registry for Anthropic high-confidence
  and OpenAI-compatible/DeepSeek best-effort cache-risk warnings.
- Auto mode with cache-safe rewrites and cached-L2 opt-in.

## Compatibility And Invariants

- Default `transparent` mode remains byte-identical.
- `auto` and `hitl` rewrite still require SQLite persistence.
- Original Layer 0 request payloads remain recoverable.
- Recipes still key `block_levels` by `atom_id` only.
- Segments remain derived UI views and never become recipe keys.
- Phase 3 still does not enable reorder/drop, manual segment merge/split,
  recipe templates, cross-session memory/search, embeddings, torch,
  PostgreSQL, or Redis.

## Configuration Notes

L2 summaries are opt-in:

```yaml
blocks:
  summarizer:
    enabled: true
    provider: anthropic
    model: claude-haiku-4-5
    api_key_env: ANTHROPIC_API_KEY
    daily_budget_usd: 1.0

auto:
  enabled: true
  allow_l2_summary: true
  l2_timeout_s: 3.0
```

`auto.use_llm_summary` is still accepted as a compatibility spelling for older
local config files, but `auto.allow_l2_summary` is the Phase 3 name.

## Synthetic 100K+ Benchmark

Command:

```bash
.venv/bin/pytest -q -s tests/test_phase3_benchmark.py::test_phase3_synthetic_100k_cached_l2_benchmark
```

Result on 2026-05-10:

```text
phase3_100k_benchmark atoms=82 segments=82 tokens=140337 rewritten=107610 l2_atoms=19 elapsed_ms=2.9
1 passed in 0.02s
```

Coverage:

- Anthropic-style 140K token synthetic request.
- Atom grouping.
- Compact fallback segment generation.
- Cache-safe auto proposal.
- Cached L2 summary selection.
- Format-aware apply to rewritten request.

## Real-Client Smoke Status

Non-consuming local detection on 2026-05-10:

| Check | Result |
|---|---|
| `opencode` binary | `/opt/homebrew/bin/opencode` |
| `opencode --version` | `1.14.41` |
| `claude` binary | `/Users/huangzhenghao/.nvm/versions/node/v22.20.0/bin/claude` |
| `claude --version` | `2.1.128 (Claude Code)` |
| `ANTHROPIC_API_KEY` | not present in Codex process environment |
| `OPENAI_API_KEY` | not present in Codex process environment |
| `DEEPSEEK_API_KEY` | not present in Codex process environment before user authorization |

User authorized a DeepSeek OpenAI-compatible paid smoke on 2026-05-10.
Credential material was not written to repo files or evidence.

### 2026-05-10 DeepSeek Smoke Evidence

Runtime setup:

- ctxpress started with SQLite persistence and HITL enabled.
- ctxpress upstream: `https://api.deepseek.com`
- OpenCode provider base URL: `http://127.0.0.1:5757`
- Model: `deepseek-v4-pro`

Real OpenCode request:

- Request id: `a76db565ed08`
- Format/model: `openai-chat` / `deepseek-v4-pro`
- HITL release: `recipe:hitl_user:a76db565ed08:f15175c3ff37`
- Apply status: `applied`
- Upstream status: `200`
- Response preview: `ctxpress coordinated HITL ok`
- Usage: input `44`, output `35`, cache read `12672`

OpenCode's live request had only protected atoms (`TOOLS_DEF`,
`SYSTEM_PROMPT`, current `USER_MSG`), so the smoke released it at `L3_FULL`
rather than violating the protected-atom invariant. A second low-cost
OpenAI-compatible DeepSeek request with history verified the edited rewrite
path:

- Request id: `52b4e27fbe90`
- Format/model: `openai-chat` / `deepseek-v4-pro`
- Edited atom: `atom:76d6ad30a4e3b4c7`, `USER_MSG`, level `L1_PREVIEW`
- HITL release: `recipe:hitl_user:52b4e27fbe90:c47c36ce56d2`
- Apply status: `applied`
- Upstream status: `200`
- Inspector API confirmed raw request, rewritten request, rewritten view, and
  one changed atom.

### OpenCode / DeepSeek Checklist

- [x] Start ctxpress with persistence and HITL enabled.
- [x] Configure OpenCode provider base URL to `http://127.0.0.1:5757`.
- [x] Send a small request through OpenCode.
- [x] Confirm ctxpress records the request.
- [x] Trigger hold-next.
- [x] Release through HITL.
- [x] Confirm edited recipe on an OpenAI-compatible DeepSeek request with
  unprotected history.
- [x] Confirm the upstream call completes.
- [x] Confirm Inspector API exposes Original and Rewritten payloads.

### Claude Code / Anthropic Checklist

- [ ] Start ctxpress with persistence and HITL enabled.
- [ ] Run Claude Code with `ANTHROPIC_BASE_URL=http://127.0.0.1:5757`.
- [ ] Send a small request through Claude Code.
- [ ] Confirm ctxpress records the request.
- [ ] Trigger hold-next.
- [ ] Release an edited recipe.
- [ ] Confirm the upstream call completes.
- [ ] Confirm L2 unavailable/ready state is visible depending on summary config.

## Validation

Required release validation commands:

```bash
.venv/bin/ruff check ctxpress/ tests/
.venv/bin/ruff format --check ctxpress/ tests/
.venv/bin/pytest -q
cd frontend && npm run typecheck
cd frontend && npm run build
git diff --check
```

Current latest recorded results are in `.codex-goal/evidence.md`.

## Code Size Review

2026-05-10 Python LOC snapshot:

```text
9021 total ctxpress Python LOC
```

Largest files:

- `ctxpress/web/routes.py`: 1585 lines
- `ctxpress/proxy/server.py`: 1233 lines
- `ctxpress/store/sqlite.py`: 839 lines

Decision: do not split these during Phase 3 release work. The split is
better handled as a focused post-v0.3 maintenance task because M12 is release
evidence, not a refactor milestone.

## Known Boundaries

- OpenAI-compatible/DeepSeek cache warnings remain best-effort and expose
  confidence rather than certainty.
- Summary and segment quality depend on provider output; invalid segment output
  falls back to compact view.
- L2 missing summary is explicit: the UI disables L2 or backend returns
  `missing_summary`.
