"""Anthropic Messages API adapter.

Endpoint: POST /v1/messages.
Top-level shape: {model, system, messages[], tools?, stream?, ...}.
System is either a string OR a list of {type:"text", text, cache_control?}.
"""

from __future__ import annotations

import copy
import json

from ctxpress.tools.memory_detail import (
    TOOL_FULL_TEXT_RETRIEVAL,
    TOOL_LIST_EVENTS,
    TOOL_LIST_TURNS,
)


class AnthropicFormat:
    name = "anthropic"

    def detect(self, body: dict, path: str) -> bool:
        if not isinstance(body, dict):
            return False
        # Strongest signal: top-level "system" + "messages".
        if "system" in body and isinstance(body.get("messages"), list):
            return True
        # Or: model id starts with "claude" + has messages list.
        model = body.get("model")
        if (
            isinstance(model, str)
            and model.lower().startswith("claude")
            and isinstance(body.get("messages"), list)
        ):
            return True
        # Anthropic-specific path.
        return bool(path and "/messages" in path and isinstance(body.get("messages"), list))

    def extract_system(self, body: dict) -> str:
        sys = body.get("system")
        if sys is None:
            return ""
        if isinstance(sys, str):
            return sys
        if isinstance(sys, list):
            parts: list[str] = []
            for blk in sys:
                if isinstance(blk, dict):
                    t = blk.get("text", "")
                    if t:
                        parts.append(t)
                elif isinstance(blk, str):
                    parts.append(blk)
            return "\n".join(parts)
        return ""

    def extract_tools(self, body: dict) -> list[dict]:
        tools = body.get("tools")
        return tools if isinstance(tools, list) else []

    def extract_messages(self, body: dict) -> list[dict]:
        msgs = body.get("messages")
        return msgs if isinstance(msgs, list) else []

    def extract_model(self, body: dict) -> str:
        m = body.get("model")
        return m if isinstance(m, str) else ""

    def extract_stream(self, body: dict) -> bool:
        return bool(body.get("stream"))

    def system_message_role(self) -> str | None:
        return None  # system is top-level, not a message

    def memory_context_message(self, text: str) -> dict:
        return {"role": "user", "content": [{"type": "text", "text": text}]}

    def internal_detail_tool_definitions(
        self,
        tool_names: tuple[str, ...],
        *,
        require_event_id: bool = False,
    ) -> list[dict]:
        return [
            _anthropic_tool_definition(name, require_event_id=require_event_id)
            for name in tool_names
        ]

    def add_internal_detail_tools(self, body: dict, tool_definitions: list[dict]) -> dict:
        payload = copy.deepcopy(body)
        existing = payload.get("tools")
        tools = list(existing) if isinstance(existing, list) else []
        tools.extend(copy.deepcopy(tool_definitions))
        payload["tools"] = tools
        return payload

    def extract_tool_calls(self, response_body: dict) -> list[dict]:
        content = response_body.get("content")
        if not isinstance(content, list):
            return []
        calls: list[dict] = []
        for block in content:
            if not isinstance(block, dict) or block.get("type") != "tool_use":
                continue
            tool_id = str(block.get("id") or "")
            name = str(block.get("name") or "")
            if not tool_id or not name:
                continue
            arguments = block.get("input")
            calls.append(
                {
                    "id": tool_id,
                    "name": name,
                    "input": arguments if isinstance(arguments, dict) else {},
                }
            )
        return calls

    def append_internal_tool_results(
        self,
        body: dict,
        response_body: dict,
        tool_results: list[dict],
    ) -> dict:
        payload = copy.deepcopy(body)
        messages = payload.get("messages")
        if not isinstance(messages, list):
            raise ValueError("anthropic payload has no messages list")
        assistant_content = response_body.get("content")
        if not isinstance(assistant_content, list):
            assistant_content = []
        messages.append({"role": "assistant", "content": copy.deepcopy(assistant_content)})
        result_blocks = []
        for result in tool_results:
            result_blocks.append(
                {
                    "type": "tool_result",
                    "tool_use_id": str(result.get("tool_use_id") or ""),
                    "content": json.dumps(
                        result.get("output") if isinstance(result.get("output"), dict) else {},
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
        messages.append({"role": "user", "content": result_blocks})
        return payload


def _anthropic_tool_definition(name: str, *, require_event_id: bool) -> dict:
    return {
        "name": name,
        "description": _tool_description(name),
        "input_schema": _tool_schema(name, require_event_id=require_event_id),
    }


def _tool_description(name: str) -> str:
    if name == TOOL_LIST_EVENTS:
        return "List ctxpress memory events available in the current assembled context."
    if name == TOOL_LIST_TURNS:
        return "List ctxpress memory turns available in the current assembled context."
    if name == TOOL_FULL_TEXT_RETRIEVAL:
        return "Retrieve full text for an in-scope ctxpress memory turn."
    return "ctxpress internal memory tool."


def _tool_schema(name: str, *, require_event_id: bool) -> dict:
    if name == TOOL_LIST_EVENTS:
        return {"type": "object", "properties": {}, "additionalProperties": False}
    if name == TOOL_LIST_TURNS:
        schema = {
            "type": "object",
            "properties": {"event_id": {"type": "string"}},
            "additionalProperties": False,
        }
        if require_event_id:
            schema["required"] = ["event_id"]
        return schema
    if name == TOOL_FULL_TEXT_RETRIEVAL:
        return {
            "type": "object",
            "properties": {"turn_id": {"type": "string"}},
            "required": ["turn_id"],
            "additionalProperties": False,
        }
    return {"type": "object", "properties": {}, "additionalProperties": False}
