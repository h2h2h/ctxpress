# Goal Decisions

Record design/product/implementation decisions that future turns must preserve.

## 2026-05-15 - TUI Uses Existing DTO Surface

- Decision: Build the TUI as a client of existing RFC0005 DTO/inspector/HITL
  endpoints and avoid backend schema changes unless implementation discovers a
  true missing action.
- Source: `docs/agents/tui-agent.md`, `docs/01-architecture.md`,
  `docs/rfc/0005-contract-freeze-architecture-tui.md`, and inspected
  `ctxpress/web/routes.py`.
- Reason: The architecture branch already exposes the contract surface needed by
  the TUI, preserving proxy behavior and keeping render code independent of
  backend domain models.
- Impact: `ctxpress/tui/*` should import DTO dictionaries and client/state
  helpers, not internal store/session/block domain dataclasses.

## 2026-05-15 - Rich-Only App With Pure Render Boundary

- Decision: Implement a small Rich live-loop plus pure render functions rather
  than introducing Textual or another event-loop framework.
- Source: `AGENTS.md`, `docs/agents/tui-agent.md`, and abtop source/style guide.
- Reason: The goal requires Python + Rich by default and explicitly forbids TUI
  draw/render code from doing I/O.
- Impact: Data polling and action calls belong in client/app state code;
  render modules only transform state/DTOs into Rich renderables.

## 2026-05-15 - Add HITL Cancel Endpoint For TUI Fallback

- Decision: Add `POST /_api/hitl/{request_id}/cancel` and have the TUI map its
  fallback-transparent action to that endpoint.
- Source: `docs/agents/tui-agent.md` requires backend-supported release/cancel
  and fallback actions; `HoldCoordinator.cancel()` already implements the
  transparent-forward behavior used by disconnect handling.
- Reason: The architecture DTO advertised `can_fallback_transparent`, but there
  was no REST route for the TUI to trigger that existing coordinator path.
- Impact: The change is additive, does not alter transparent default behavior,
  and is covered by `test_hitl_cancel_endpoint_releases_pending_as_transparent_fallback`.

## 2026-05-15 - Reuse Full Inspector Endpoint For Raw Tab

- Decision: Keep `/_api/turns/{id}/inspector` as the TurnContextInspector DTO
  and fetch `/_api/turns/{id}/messages` from the TUI client when
  `raw_state=available`, merging only `raw_request` into the client snapshot.
- Source: follow-up review Finding 1; RFC0005 raw-state contract; existing
  web route behavior.
- Reason: `/_api/turns/{id}/messages` already returns the recoverable raw
  payload, so no backend schema change or new endpoint is needed.
- Impact: Render functions remain pure and live Raw view can display raw
  payloads while still showing explicit unavailable/redacted/store-unavailable
  states.

## 2026-05-15 - Local Draft Reducer For Lego Edits

- Decision: Keep HITL depth/pin/omit edits in `TuiState` as a local
  `HitlDraftState`, derive the release/preview request body from DTO block rows,
  and call live backend preview/release endpoints only from state/client action
  code.
- Source: `docs/assembly-lego-editor-design.md`; AGENTS.md render purity and
  DTO-boundary constraints.
- Reason: The editor needs responsive local changes, dirty counts, and failure
  preservation without moving backend dataclasses or I/O into render code.
- Impact: Render consumes draft DTO state only; `LiveDataSource` now sends
  `state.draft_body()` to `/_api/hitl/{id}/release`.

## 2026-05-15 - Additive Omit Contract On Recipe

- Decision: Add `Recipe.omitted_atoms` and carry `omitted_atoms`/
  `omitted_atom_ids` through HITL preview/release using the existing
  deterministic materializer and omit safety validator.
- Source: `docs/assembly-lego-editor-design.md`; RFC0005 materialized payload
  contract; AGENTS.md invariant that materializer/compiler must be
  deterministic and not call an LLM.
- Reason: Legacy `Recipe.block_levels` has no omit level, while the editor must
  safely omit blocks and release that edited draft through the backend.
- Impact: Existing block-level recipe compatibility remains intact; omit is
  additive, persisted in recipe JSON, rejected for protected/unsafe atoms, and
  applied only when HITL/auto rewrite is explicitly enabled.

## 2026-05-16 - Episode Rows Are A View, Drafts Stay Atom-Keyed

- Decision: Expose episode/group rows as the default HITL TUI view while keeping
  preview and release draft bodies atom-keyed through `block_levels`,
  `pinned_atoms`, and `omitted_atoms`.
- Source: M5 goal, AGENTS.md `Recipe.block_levels` invariant, RFC0005 resolved
  atom IDs contract, and `docs/assembly-lego-editor-design.md`.
- Reason: Episode rows are the human-readable editing unit, but the current
  compatibility layer and deterministic materializer still operate on atoms.
- Impact: HITL review DTOs include episode rows with `children`,
  `resolved_atom_ids`, and additive `atom_blocks`; TUI expand/collapse and
  reducer state are DTO/view behavior only. Backend preview/release remains the
  authority for provider-safe materialization and omit validation.

## 2026-05-16 - M6 Feedback Artifacts Are Additive And Guarded

- Decision: Add a separate RFC0006 feedback artifact family
  (`FeedbackEvent`, `SummaryArtifact`, `SemanticCandidate`, `SemanticBlock`,
  `SavedRecipe`, `StagedPlan`) instead of overloading summary cache or legacy
  recipes.
- Source: RFC0006 §§5-11 and AGENTS.md raw Layer 0/Recipe compatibility
  invariants.
- Reason: Human edits and staged plans must be observable, reversible, and
  delete-scoped without overwriting raw requests, generated summaries, or the
  atom-keyed Recipe compatibility layer.
- Impact: Summary/candidate writes require `target_content_hash` freshness
  guards; human summaries become effective only when fresh, active, verified,
  and config-enabled; saved recipes default inactive; staged plan apply
  revalidates through existing deterministic HITL validation paths.

## 2026-05-16 - TUI M6 Actions Stay In State/Client, Not Render

- Decision: Wire M6 actions through `TuiState`, `LiveDataSource`, and
  `TuiClient`, while render code only displays DTO fields and overlays.
- Source: TUI agent render-purity rule and RFC0006 TUI requirements.
- Reason: Summary editing, candidate decisions, save/stage/apply/discard all
  perform HTTP writes and must stay outside Rich render functions.
- Impact: Keys `E/C/R/W/S/A/D` dispatch to state/client actions; render shows
  feedback counts and the edit overlay but performs no I/O.
