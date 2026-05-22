"""OpenAI Chat Completions adapter.

Endpoint: POST /v1/chat/completions (or /chat/completions).
Top-level shape: {model, messages[role,content], tools?, stream?, ...}.
System lives inline as messages with role="system".
"""

from __future__ import annotations

import copy
import json

from ctxpress.tools.memory_detail import (
    TOOL_FULL_TEXT_RETRIEVAL,
    TOOL_LIST_EVENTS,
    TOOL_LIST_TURNS,
)


class OpenAIChatFormat:
    name = "openai-chat"

    def detect(self, body: dict, path: str) -> bool:
        if not isinstance(body, dict):
            return False
        msgs = body.get("messages")
        if not isinstance(msgs, list):
            return False
        # Anthropic also has top-level "system" — it should win first.
        if "system" in body:
            return False
        # Gemini has "contents"; OpenAI Responses has top-level "input" list.
        if "contents" in body:
            return False
        if isinstance(body.get("input"), list):
            return False
        # Reject claude-prefixed models — they belong to AnthropicFormat
        # (which runs first in REGISTRY and matches them via the model signal).
        model = body.get("model")
        return not (isinstance(model, str) and model.lower().startswith("claude"))

    def extract_system(self, body: dict) -> str:
        msgs = body.get("messages") or []
        parts: list[str] = []
        for m in msgs:
            if not isinstance(m, dict):
                continue
            if m.get("role") != "system":
                continue
            content = m.get("content")
            if isinstance(content, str):
                parts.append(content)
            elif isinstance(content, list):
                for blk in content:
                    if isinstance(blk, dict):
                        t = blk.get("text", "")
                        if t:
                            parts.append(t)
        return "\n".join(parts)

    def extract_tools(self, body: dict) -> list[dict]:
        tools = body.get("tools")
        return tools if isinstance(tools, list) else []

    def extract_messages(self, body: dict) -> list[dict]:
        # Returns ALL messages — analyzer skips role=="system" when totaling
        # the conversation history (those tokens are already in system_tokens).
        msgs = body.get("messages")
        return msgs if isinstance(msgs, list) else []

    def extract_model(self, body: dict) -> str:
        m = body.get("model")
        return m if isinstance(m, str) else ""

    def extract_stream(self, body: dict) -> bool:
        return bool(body.get("stream"))

    def system_message_role(self) -> str | None:
        return "system"

    def memory_context_message(self, text: str) -> dict:
        return {"role": "user", "content": text}

    def internal_detail_tool_definitions(
        self,
        tool_names: tuple[str, ...],
        *,
        require_event_id: bool = False,
    ) -> list[dict]:
        return [
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": _tool_description(name),
                    "parameters": _tool_schema(name, require_event_id=require_event_id),
                },
            }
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
        choices = response_body.get("choices")
        if not isinstance(choices, list) or not choices:
            return []
        message = choices[0].get("message") if isinstance(choices[0], dict) else None
        if not isinstance(message, dict):
            return []
        tool_calls = message.get("tool_calls")
        if not isinstance(tool_calls, list):
            return []
        calls: list[dict] = []
        for call in tool_calls:
            if not isinstance(call, dict):
                continue
            call_id = str(call.get("id") or "")
            function = call.get("function")
            if not call_id or not isinstance(function, dict):
                continue
            name = str(function.get("name") or "")
            if not name:
                continue
            arguments = _parse_arguments(function.get("arguments"))
            calls.append({"id": call_id, "name": name, "input": arguments})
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
            raise ValueError("openai-chat payload has no messages list")
        choices = response_body.get("choices")
        message = choices[0].get("message") if isinstance(choices, list) and choices else None
        if not isinstance(message, dict):
            message = {"role": "assistant", "content": None}
        messages.append(copy.deepcopy(message))
        for result in tool_results:
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": str(result.get("tool_use_id") or ""),
                    "content": json.dumps(
                        result.get("output") if isinstance(result.get("output"), dict) else {},
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
        return payload


def _parse_arguments(raw: object) -> dict[str, object]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, json.JSONDecodeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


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
