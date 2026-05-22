"""Synchronous HTTP client for live TUI mode."""

from __future__ import annotations

from typing import Any

import httpx

from ctxpress.tui.dto import JsonDict, Snapshot, as_dict


class TuiClientError(RuntimeError):
    def __init__(self, endpoint: str, message: str) -> None:
        super().__init__(f"{endpoint}: {message}")
        self.endpoint = endpoint
        self.message = message


class TuiClient:
    def __init__(
        self,
        base_url: str,
        *,
        timeout_s: float = 2.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._client = httpx.Client(
            base_url=self.base_url,
            timeout=timeout_s,
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def get_json(self, endpoint: str, *, params: dict[str, Any] | None = None) -> JsonDict:
        try:
            response = self._client.get(endpoint, params=params)
        except httpx.HTTPError as exc:
            raise TuiClientError(endpoint, str(exc)) from exc
        if response.status_code >= 400:
            raise TuiClientError(endpoint, _response_message(response))
        return as_dict(response.json())

    def post_json(self, endpoint: str, body: JsonDict | None = None) -> JsonDict:
        try:
            response = self._client.post(endpoint, json=body or {})
        except httpx.HTTPError as exc:
            raise TuiClientError(endpoint, str(exc)) from exc
        if response.status_code >= 400:
            raise TuiClientError(endpoint, _response_message(response))
        return as_dict(response.json())

    def put_json(self, endpoint: str, body: JsonDict | None = None) -> JsonDict:
        try:
            response = self._client.put(endpoint, json=body or {})
        except httpx.HTTPError as exc:
            raise TuiClientError(endpoint, str(exc)) from exc
        if response.status_code >= 400:
            raise TuiClientError(endpoint, _response_message(response))
        return as_dict(response.json())

    def delete_json(self, endpoint: str) -> JsonDict:
        try:
            response = self._client.delete(endpoint)
        except httpx.HTTPError as exc:
            raise TuiClientError(endpoint, str(exc)) from exc
        if response.status_code >= 400:
            raise TuiClientError(endpoint, _response_message(response))
        return as_dict(response.json())

    def fetch_snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_conversation_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot:
        snapshot: Snapshot = {
            "health": self.get_json("/_api/health"),
            "overview": self.get_json("/_api/tui/overview"),
            "context_cache": self.get_json("/_api/tui/context-cache"),
            "hold_next": self._maybe_get("/_api/hitl/hold-next"),
        }
        req_params = {}
        if selected_request_id:
            req_params["selected_request_id"] = selected_request_id
        if selected_conversation_id:
            req_params["selected_conversation_id"] = selected_conversation_id
        req_params = req_params or None
        requests = self.get_json("/_api/tui/requests", params=req_params)
        snapshot["requests"] = requests

        request_id = (
            requests.get("selected_turn_id")
            or requests.get("selected_request_id")
            or selected_request_id
        )
        if request_id:
            inspector = self._maybe_get(f"/_api/turns/{request_id}/inspector")
            if inspector.get("raw_state") == "available":
                raw_view = self._maybe_get(f"/_api/turns/{request_id}/messages")
                if "error" in raw_view:
                    inspector["raw_request"] = None
                    inspector["raw_request_error"] = raw_view
                else:
                    inspector["raw_request"] = raw_view.get("raw_request")
            snapshot["inspector"] = inspector
            hitl = self._maybe_get(f"/_api/tui/hitl-review/{request_id}")
            if "error" not in hitl:
                snapshot["hitl_review"] = hitl
                hitl_context = self._maybe_get(f"/_api/tui/hitl-context/{request_id}")
                if "error" not in hitl_context:
                    events = self._maybe_get(
                        f"/_api/tui/hitl-context/{request_id}/events",
                        params={"limit": 50},
                    )
                    if "error" not in events:
                        hitl_context["memory_events"] = events.get("events")
                        hitl_context["memory_events_next_cursor"] = events.get("next_cursor")
                        hitl_context["memory_events_index_state"] = events.get("index_state")
                    snapshot["hitl_context"] = hitl_context
                block_id = selected_block_id or _first_block_id(hitl)
                if block_id:
                    snapshot["block_detail"] = self._maybe_get(
                        f"/_api/tui/blocks/{block_id}",
                        params={"request_id": request_id},
                    )
                    snapshot["action_preview"] = self._maybe_preview(request_id, block_id)
        return snapshot

    def release(self, request_id: str, body: JsonDict | None = None) -> JsonDict:
        return self.post_json(f"/_api/hitl/{request_id}/release", body or {})

    def preview_hitl(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/hitl/{request_id}/preview", body)

    def hitl_context_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/tui/hitl-context/{request_id}/draft", body)

    def hitl_context_compile(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/tui/hitl-context/{request_id}/compile", body)

    def hitl_context_release(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/tui/hitl-context/{request_id}/release", body)

    def hitl_context_events(
        self,
        request_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JsonDict:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        return self.get_json(f"/_api/tui/hitl-context/{request_id}/events", params=params)

    def hitl_context_event_cards(self, request_id: str, event_id: str) -> JsonDict:
        return self.get_json(f"/_api/tui/hitl-context/{request_id}/events/{event_id}/cards")

    def action_preview(
        self,
        *,
        request_id: str,
        block_id: str,
        from_depth: str,
        to_depth: str,
    ) -> JsonDict:
        return self.post_json(
            "/_api/tui/action-preview",
            {
                "request_id": request_id,
                "action": "set_depth",
                "target_block_id": block_id,
                "from_depth": from_depth,
                "to_depth": to_depth,
            },
        )

    def use_auto(self, request_id: str) -> JsonDict:
        return self.post_json(f"/_api/hitl/{request_id}/use-auto", {})

    def cancel(self, request_id: str) -> JsonDict:
        return self.post_json(f"/_api/hitl/{request_id}/cancel", {})

    def toggle_hold_next(self) -> JsonDict:
        status = self.get_json("/_api/hitl/hold-next")
        if status.get("status") == "armed":
            return self.delete_json("/_api/hitl/hold-next")
        return self.post_json("/_api/hitl/hold-next", {})

    def edit_summary(self, block_id: str, body: JsonDict) -> JsonDict:
        return self.put_json(f"/_api/tui/blocks/{block_id}/summary", body)

    def confirm_candidate(self, candidate_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/tui/semantic-candidates/{candidate_id}/confirm", body)

    def reject_candidate(self, candidate_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/tui/semantic-candidates/{candidate_id}/reject", body)

    def save_recipe(self, body: JsonDict) -> JsonDict:
        return self.post_json("/_api/tui/recipes", body)

    def stage_plan(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.post_json(f"/_api/hitl/{request_id}/stage", body)

    def apply_staged_plan(self, staged_plan_id: str, body: JsonDict | None = None) -> JsonDict:
        return self.post_json(f"/_api/tui/staged-plans/{staged_plan_id}/apply", body or {})

    def discard_staged_plan(self, staged_plan_id: str) -> JsonDict:
        return self.delete_json(f"/_api/tui/staged-plans/{staged_plan_id}")

    def _maybe_get(self, endpoint: str, *, params: dict[str, Any] | None = None) -> JsonDict:
        try:
            return self.get_json(endpoint, params=params)
        except TuiClientError as exc:
            return {"error": exc.message, "code": "store_unavailable", "endpoint": exc.endpoint}

    def _maybe_preview(self, request_id: str, block_id: str) -> JsonDict:
        try:
            return self.action_preview(
                request_id=request_id,
                block_id=block_id,
                from_depth="full",
                to_depth="omit",
            )
        except TuiClientError as exc:
            return {"error": exc.message, "code": "store_unavailable", "endpoint": exc.endpoint}


def _first_block_id(hitl: JsonDict) -> str | None:
    blocks = hitl.get("blocks")
    if isinstance(blocks, list) and blocks:
        first = blocks[0]
        if isinstance(first, dict):
            value = first.get("block_id")
            return str(value) if value else None
    return None


def _response_message(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text or response.reason_phrase
    if isinstance(data, dict):
        code = data.get("code")
        error = data.get("error") or data.get("message") or response.reason_phrase
        return f"{code}: {error}" if code else str(error)
    return str(data)
