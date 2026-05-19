# ctxpress TUI User Guide

This guide explains how to run ctxpress with OpenCode and how to read each
section of the terminal UI.

> Current status: the TUI includes the HITL Context IDE panel on pending
> reviews, plus the compatibility HITL Assembly Lego Editor. The Context IDE
> lets you add/remove logical context cards, compile a cache-safe physical
> preview, and release the compiled logical draft. The legacy editor still lets
> you inspect episode blocks, edit depth/pin/omit/reset drafts, preview, edit
> summaries, confirm or reject semantic candidates, save recipes, stage plans,
> and apply or discard staged plans. The M6 contract is described in
> [`rfc/0006-m6-semantic-feedback-staged-plans.md`](rfc/0006-m6-semantic-feedback-staged-plans.md).

## Quick Start With OpenCode

Use three terminals while testing.

### Terminal A: Start ctxpress Proxy

Anthropic provider:

```bash
.venv/bin/ctxpress proxy \
  --listen 127.0.0.1:5757 \
  --upstream https://api.anthropic.com
```

OpenAI-compatible provider:

```bash
.venv/bin/ctxpress proxy \
  --listen 127.0.0.1:5757 \
  --upstream https://api.openai.com
```

For custom OpenAI-compatible providers, set `--upstream` to the real provider
base URL that OpenCode would normally call. If the real provider requires a path
prefix, keep that prefix on the ctxpress `--upstream` side and point OpenCode at
plain `http://127.0.0.1:5757`.

### Terminal B: Start The TUI

```bash
.venv/bin/ctxpress tui --base-url http://127.0.0.1:5757 --interval 1
```

For a no-backend visual smoke test:

```bash
.venv/bin/ctxpress tui --demo
```

### Terminal C: Start OpenCode Through ctxpress

Anthropic provider:

```bash
ANTHROPIC_BASE_URL=http://127.0.0.1:5757 opencode
```

OpenAI provider:

```bash
OPENAI_BASE_URL=http://127.0.0.1:5757 opencode
```

If OpenCode is configured through `opencode.json`, set the provider `baseURL` to
ctxpress:

```jsonc
{
  "provider": {
    "anthropic": {
      "options": {
        "baseURL": "http://127.0.0.1:5757"
      }
    }
  }
}
```

For OpenAI-compatible custom providers:

```jsonc
{
  "provider": {
    "my-provider": {
      "npm": "@ai-sdk/openai-compatible",
      "name": "My Provider",
      "options": {
        "baseURL": "http://127.0.0.1:5757"
      },
      "models": {
        "my-model": {}
      }
    }
  }
}
```

## HITL Test Mode

HITL and auto rewrite require persistence because ctxpress must be able to
recover the original Layer 0 payload.

Create `ctxpress.yaml`:

```yaml
observe:
  persist:
    enabled: true
    path: ~/.ctxpress/store.db
    scrub_secrets: true

hitl:
  enabled: true
  trigger:
    manual_hold_next: true
  hold_timeout_seconds: 180
  ping_interval_seconds: 30
```

Start proxy and TUI with the config:

```bash
.venv/bin/ctxpress proxy -c ctxpress.yaml
.venv/bin/ctxpress tui -c ctxpress.yaml
```

Arm the next request from the TUI with `h`. Press `h` again before the request
arrives to disarm it. The API form is still available:

```bash
curl -X POST http://127.0.0.1:5757/_api/hitl/hold-next
```

Then send a request from OpenCode. The TUI `hitl` screen should show the pending
review. The top Context IDE panel shows Available Context, Context Draft, and
Compile Preview. Use `s` or `f` to add the selected logical card, `o` to remove
it, `P` to compile, and `Enter` to release the compiled draft. The legacy block
editor remains visible for compatibility; use `u` for the auto recipe or `x` to
fall back transparently.

## Global Layout

The TUI uses a fixed-pane layout inspired by abtop:

- Header: one line at the top.
- Body: the active screen.
- Footer: one line of key hints and status.

When the terminal is resized, pane topology should stay stable. Width changes
are handled inside each pane by truncating text or hiding lower-value columns.
Very narrow terminals still use a single-pane fallback.

## Header

Example:

```text
ctxpress demo mode=desktop screen=overview proxy=running
```

| Field | Meaning |
|---|---|
| `ctxpress` | Application name. |
| `demo` or base URL | `demo` means fixture data; otherwise this shows the live backend target. |
| `mode` | Layout mode selected from terminal size: `desktop`, `compact`, or `narrow`. |
| `screen` | Active screen: `overview`, `inspector`, or `hitl`. |
| `proxy` | Proxy/backend status reported by the overview DTO. |

## Footer And Keys

| Key | Action |
|---|---|
| `1` or `o` | Overview screen. |
| `2` or `i` | Turn Inspector screen. |
| `3` | HITL review screen. |
| `h` or `H` | Toggle manual hold-next for the next eligible LLM request. |
| `j` / `k` | Move selected request down/up. On the HITL screen, move selected Context IDE card when present, otherwise selected block. |
| `J` / `K` | Move selected HITL block down/up from any screen. |
| `w` | Inspector wire view. |
| `b` | Inspector block view. |
| `r` | Inspector rewrite view. |
| `a` | Inspector raw view. |
| `/` | Request filter overlay. |
| `v` | View menu overlay. |
| `c` | Config overlay. |
| `?` | Help overlay. |
| `Space` | Add selected Context IDE card as summary when present; otherwise cycle selected HITL block depth. |
| `e` / `←` / `→` | Toggle/collapse/expand the selected HITL episode. |
| `f/s/v/m/t` | In Context IDE, `f` adds full and `s` adds summary. In legacy mode, set selected block to full/summary/preview/metadata/stub. |
| `o` | Remove selected Context IDE card when present; otherwise omit or restore the selected HITL block when safe. |
| `p` | Pin or unpin the selected HITL block. |
| `r` | Reset the selected HITL block to the proposed backend depth/state. |
| `P` | Compile the Context IDE draft when present; otherwise preview the whole edited draft plan. |
| `E` | Edit the selected block summary; Enter saves with a content-hash freshness guard. |
| `C` | Confirm the selected semantic candidate as a human-confirmed semantic block. |
| `R` | Reject the selected semantic candidate. |
| `W` | Save the current draft as an inactive reusable recipe. |
| `S` | Stage the current draft plan without releasing the held request. |
| `A` | Apply the selected staged plan after confirmation. |
| `D` | Discard the selected staged plan. |
| `Enter` | Release held request after confirmation. Context IDE sends the compiled logical draft; legacy mode sends the edited block draft body. |
| `u` | Use auto recipe after confirmation. |
| `x` | Fallback transparent after confirmation. |
| `q` | Quit. |

## Overview Screen

Overview is the operating dashboard. It answers: is ctxpress healthy, how much
context is being carried, what is compression doing, and what request is selected?

### context/cache

| Field | Meaning |
|---|---|
| `window used/context` | Estimated current payload tokens against context window. |
| meter | Visual usage ratio for the context window. |
| `growth` | Estimated context growth rate in tokens per minute. |
| `cache read` | Fraction of tokens served from provider cache where known. |
| `risk` | Cache safety state, for example `cache_risk_unknown`. |
| `mix P` | Protected tokens that should not be omitted or rewritten. |
| `mix R` | Recent tokens retained because they are temporally important. |
| `mix A` | Active-topic tokens retained by current-topic policy. |
| `mix M` | Memory/summary tokens used by assembly. |
| `Man` | Manifest or structural metadata tokens. |
| `outside omitted` | Recoverable tokens currently outside the assembled payload. |
| `staged` | Number of staged plans or pending assembly decisions. |
| `saved` | Number of inactive saved recipes in scope. |
| `sem` | Number of semantic feedback artifacts in scope. |

### traffic

| Field | Meaning |
|---|---|
| `active sessions` | Session count currently visible to ctxpress. |
| `requests/min` | Recent request throughput. |
| `pending HITL` | Number of held requests awaiting review. |
| `errors 5m` | Recent error count in the last five minutes. |

### compression

| Field | Meaning |
|---|---|
| `enabled` | Whether summary/compression workers are enabled. |
| `queued` | Summary jobs waiting to run. |
| `running` | Summary jobs currently running. |
| `budget` | Summary budget state. |
| `summary` | Summary status codes observed in the current snapshot. |

### assembly

| Field | Meaning |
|---|---|
| `request` | Currently selected request id. |
| `plan` | Assembly plan state for the selected request. |
| `hitl` | HITL plan id if a review exists. |
| `rewrite` | Rewrite/materialization state for the selected request. |
| `preview` | Current action-preview status. |
| `saved` | Estimated tokens saved by the previewed action. |

### health

| Field | Meaning |
|---|---|
| `health` | Backend health status. |
| `version` | ctxpress version reported by the backend. |
| `listen` | Proxy listen address. |
| `upstream` | Default upstream provider base URL. |
| `store` | Persistence state or store path. `memory` means no SQLite persistence. |

### requests

| Column | Meaning |
|---|---|
| marker | `>` marks the selected request. |
| `request` | Short summary or request id. |
| `state` | Request lifecycle state, for example `completed`, `hitl_pending`, or `upstream_error`. |
| `model` | Model observed in the request. |
| `tokens` | Estimated payload tokens. |
| `cache` | Cache read ratio. |
| title range | `1-3/30`, `^`, and `v` show the visible slice and scroll direction. |

### signals

Signals collects notable state codes and recent errors. Treat this pane as the
"why does the UI look weird?" area.

Common codes:

| Code | Meaning |
|---|---|
| `raw_request_unavailable` | Original payload is not available for this request. |
| `summary_missing` | A block has no summary yet. |
| `summary_stale` | A summary exists but may not match current source content. |
| `rewrite_unavailable` | No rewritten payload is available. |
| `fallback_transparent` | ctxpress fell back to byte-preserving forwarding. |
| `cache_risk_unknown` | Cache safety cannot be confidently classified. |
| `store_unavailable` | SQLite/store access failed or is disabled for a requested view. |
| `upstream_error` | Upstream provider returned or caused an error. |
| `omit_schema_uncertain` | Omit would risk invalid provider/tool message structure. |
| `protected_atom` | The selected block is protected and cannot be reduced. |

## Turn Inspector Screen

The inspector screen shows the selected request. It keeps the request list on the
left and inspector details on the right.

### requests sidebar

The sidebar is a compact request list. It intentionally hides lower-priority
columns so the pane stays readable after resize.

| Column | Meaning |
|---|---|
| marker | `>` marks the selected request. |
| `request` | Short summary or request id. |
| `state` | Request lifecycle state. |

### turn inspector header

| Field | Meaning |
|---|---|
| `views` | Available inspector tabs: `wire`, `blocks`, `rewrite`, `raw`. |
| `request` | Selected request id. |
| `raw` | Raw payload state. |
| `format` | Detected provider format, for example `anthropic` or `openai_chat`. |

### wire view

Wire view shows provider payload structure before any ctxpress assembly decision.

| Column | Meaning |
|---|---|
| `kind` | Payload part type: system, tool, user, assistant, etc. |
| `id` | Index, tool name, or local identifier. |
| `tokens` | Estimated tokens for that part. |
| `preview` | Short content preview or raw reference. |

### blocks view

Blocks view shows the logical context blocks produced by compression.

| Column | Meaning |
|---|---|
| `block` | Block id. |
| `depth` | Selected assembly depth. |
| `summary` | Summary status for the block. |
| `cache` | Cache risk for changing this block. |

### rewrite view

| Field | Meaning |
|---|---|
| `state` | Rewrite/materialization state. |
| `plan` | Applied plan id, if any. |
| `original` | Original payload token estimate. |
| `rewritten` | Rewritten payload token estimate. |
| `fallback` | Fallback reason when rewrite did not apply. |
| `changed` | Blocks that changed in materialization. |

### raw view

Raw view shows the original request payload when persistence allows it. Possible
states:

| State | Meaning |
|---|---|
| JSON payload | Raw request was loaded successfully. |
| `redacted` | Raw payload exists but is intentionally redacted. |
| `raw_request_unavailable` | Raw payload was not stored or cannot be recovered. |
| `store_unavailable ...` | Store/API failed while loading the raw payload. |

## HITL Assembly Editor Screen

The HITL screen appears when the selected request has a pending review.

Current behavior:

```text
You can operate on logical Context IDE cards: Facts, Summaries, Tools, Sources.
You can add Segment cards as summary or full, add Fact/Tool/Source cards, or
remove cards from the logical draft.
You can compile the logical draft into a cache_safe provider payload with
budget, manifest placement, warnings, and actionable errors.
You can release the compiled logical draft payload.
You can inspect the proposed block plan.
You can move through episode blocks and inspect the selected block.
You can expand an episode to reveal editable child atom rows.
You can change selected block depth in a local draft.
You can pin/unpin protected context choices in that draft.
You can omit/restore a block when deterministic materializer validation says it is safe.
You can reset a block back to the backend proposal.
You can preview the whole edited draft plan.
You can edit a block summary with stale-content protection.
You can confirm or reject semantic candidates.
You can save an inactive reusable recipe.
You can stage a plan, then apply or discard it.
You can release the edited draft body.
You can use auto.
You can cancel HITL and forward the original payload transparently.
```

Current scope:

```text
The editor defaults to human-readable episode/group rows.
Episode-level edits are translated into deterministic atom-keyed draft bodies.
Expanded child atom rows remain directly editable.
Summary edits and candidate decisions are persisted as feedback artifacts.
Saved recipes default to conversation scope and do not auto-apply.
Staged plans remain inactive until explicit apply, and discard leaves the held
request unchanged.
Protected or provider-unsafe edits are rejected explicitly instead of being
silently materialized.
```

### context ide

The Context IDE panel is the primary V1 flow. It has three rows:

| Row | Meaning |
|---|---|
| `Available Context` | Counts for Facts, Summaries, Tools, and Sources. `loaded/total` shows what is currently selected in the logical draft. |
| `Context Draft` | Selected-card count, compile mode, and the currently highlighted card. V1 compile mode defaults to `cache_safe`. |
| `Compile Preview` | Compiler status, remaining/overflow budget, manifest insertion plan, and compiler hints. |

Context cards map to deterministic compiler behavior:

| Card | V1 action |
|---|---|
| Fact | Hard include in the Context Manifest. |
| Semantic Segment | Add as `summary` or `full`; missing LLM summaries use source-backed extractive fallback with a warning. |
| Tool Cluster | Add/remove the provider-safe tool chain as a unit. |
| Source Span | Add/remove a source-backed span in the Context Manifest. |

The broader editor roadmap is tracked in
[`assembly-lego-editor-design.md`](assembly-lego-editor-design.md).

### review header

| Field | Meaning |
|---|---|
| `plan` | HITL plan id. |
| `payload/context_window` | Current payload tokens against model context window. |
| `saved` | Estimated tokens saved by the proposed plan. |
| `cache` | Cache safety/risk for the plan. |
| `staged` | Number of staged plans for this held request. |
| `saved` | Number of active saved recipes in the current session/conversation scope. |

### block list

| Column | Meaning |
|---|---|
| marker | `>` marks the selected block. |
| `block` | Human-readable block title. Episode rows use `+`/`-` for collapsed/expanded state; child atom rows are indented. |
| `flags` | Draft flags: dirty, pinned, omitted, or `-`. Episode flags roll up child atom draft state. |
| `depth` | Current draft/effective depth: full, summary, preview, metadata, stub, omit, etc. Dirty rows differ from the backend proposal. |
| `tokens` | Estimated current block token cost. |
| `status` | Summary readiness or action state. |
| `cache` | Cache risk for changing this block. |
| caption range | Visible block slice and scroll direction. |

### block detail

| Field | Meaning |
|---|---|
| `block` | Selected block id. |
| `summary` | Summary status. |
| `cache` | Cache risk. |
| `protected` | Whether this block is protected from reduction. |
| `costs` | Token estimates for each available depth. |
| `refs` | Source refs used to build the block. |
| `feedback` | Counts for human summaries, semantic candidates, and confirmed semantic blocks. |
| final line | Rationale or explanation for this block/action. |

### omit preview

| Field | Meaning |
|---|---|
| `status` | Whether the selected block edit or omit would be ok, rejected, or degraded. |
| `code` | Machine-readable reason. |
| `depth requested -> effective` | Requested draft depth and the depth ctxpress can actually materialize. |
| `tokens before -> after` | Estimated token change. |
| `saved` | Estimated tokens saved. |
| `warnings` | Non-fatal issues the user should notice before release. |

### HITL actions

| Key | Meaning |
|---|---|
| `j/k` or `↑/↓` | Move through Context IDE cards when present; otherwise move through blocks. |
| `e` | Expand or collapse the selected episode row. |
| `→` / `←` | Expand or collapse the selected episode row. |
| `Space` | Add selected Context IDE card as summary when present; otherwise cycle selected block depth. |
| `f/s/v/m/t` | In Context IDE, `f` adds full and `s` adds summary; in legacy mode set selected block to full/summary/preview/metadata/stub. |
| `o` | Remove selected Context IDE card when present; otherwise omit or restore selected block if safe. |
| `p` | Pin or unpin selected block. |
| `r` | Reset selected block to the backend proposal. |
| `P` | Compile Context IDE draft when present; otherwise preview the whole edited draft plan. |
| `E` | Edit and save a human summary for the selected block. |
| `C` | Confirm the selected semantic candidate. |
| `R` | Reject the selected semantic candidate. |
| `W` | Save the current draft as an inactive recipe. |
| `S` | Stage the current draft plan. |
| `A` | Apply the selected staged plan. |
| `D` | Discard the selected staged plan. |
| `Enter` | Release compiled Context IDE draft when present; otherwise release the held request with the edited block draft body. |
| `u` | Use the auto plan. |
| `x` | Cancel HITL and forward the original payload transparently. |
| `y` | Confirm the selected dangerous action. |
| `Esc` or `n` | Cancel confirmation. |

M6 write actions use freshness guards. A summary edit or semantic candidate
decision is rejected as `stale_target` if the content hash no longer matches.
Confirmed constraints default to `guideline`; `requirement` strength needs an
explicit confirmation path.

## Overlays

| Overlay | Trigger | Meaning |
|---|---|---|
| help | `?` | Shows key bindings. |
| filter | `/` | Filters request rows by id, session, client, state, model, or summary. |
| view menu | `v` | Reminds available screens and inspector views. |
| config | `c` | Shows runtime mode and base URL. |
| confirm | action keys | Requires explicit confirmation for release/use-auto/fallback. |

## What To Watch During OpenCode Testing

1. Confirm the header shows `proxy=running`.
2. Send an OpenCode request and verify the `requests` pane gets a new row.
3. Select the row and inspect `wire` to confirm provider format detection.
4. Switch to `raw` and confirm raw payload availability when persistence is enabled.
5. If testing HITL, arm hold-next, send one OpenCode request, then verify the `hitl`
   screen shows blocks, block detail, and action preview.
6. Resize the terminal. The pane topology should stay stable; content should
   truncate or hide columns instead of rearranging the screen.
