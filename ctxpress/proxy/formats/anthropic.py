"""Anthropic Messages API adapter.

Endpoint: POST /v1/messages.
Top-level shape: {model, system, messages[], tools?, stream?, ...}.
System is either a string OR a list of {type:"text", text, cache_control?}.
"""

from __future__ import annotations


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
