"""OpenAI Chat Completions adapter.

Endpoint: POST /v1/chat/completions (or /chat/completions).
Top-level shape: {model, messages[role,content], tools?, stream?, ...}.
System lives inline as messages with role="system".
"""

from __future__ import annotations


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
