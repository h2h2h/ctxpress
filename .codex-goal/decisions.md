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
