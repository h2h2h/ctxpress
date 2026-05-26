"""Session identification and request classification.

The fingerprint must satisfy two conflicting goals:

  * **Stable within a conversation.** Claude Code's `system` prompt embeds
    dynamic content (today's date, current working directory, git status,
    sometimes per-request UUIDs). Hashing the raw system text would mint a
    new session ID for *every* request, fragmenting the timeline.

  * **Distinct across conversations.** Two parallel CC sessions in different
    repos must not collapse into one entry, even though their system
    prompts (and tool sets) are nearly identical.

Strategy: combine two highly stable signals:

  1. **Tool signature** — sorted tool names. CC ships ~14 tools and OpenCode
     similarly; both keep the tool set fixed for the lifetime of a session.
     A change in tools (`/init`, MCP server toggle, …) legitimately marks a
     new conversation.

  2. **User message hash** — which user message and whether to add an
     auxiliary marker depends on the request shape:
       - tools present → first user (history replay, always stable)
       - no tools + multi-user + no assistant → last user + "aux" marker
         (auxiliary requests like OpenCode/DeepSeek observations)
       - no tools + assistant present → first user (ordinary multi-turn chat)
       - no tools + single user → first user (simple fallback)

Fall back to a system-prefix hash, then anonymous UUID, when neither
signal is available.

Request classification (for conversation grouping):

  - **main**: tools present — the agent answer request.
  - **auxiliary**: no tools + multi-user + no assistant — title/meta/summary.
  - **normal**: everything else — simple requests, multi-turn chat.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass

from ctxpress.memory.logical_turns import clean_user_intent_text
from ctxpress.observe.tokens import message_to_text
from ctxpress.proxy.formats.base import PayloadFormat

_SYS_PREFIX_LEN = 256
_USER_HASH_LEN = 24
_FINAL_HASH_LEN = 16


@dataclass(frozen=True)
class RequestSignals:
    tool_names: list[str]
    user_texts: list[str]
    has_assistant: bool
    is_aux: bool
    content_key: str


def _extract_signals(body: dict, fmt: PayloadFormat) -> RequestSignals:
    tool_names = sorted({n for n in (_tool_name(t) for t in fmt.extract_tools(body)) if n})
    sys_role = fmt.system_message_role()
    user_texts: list[str] = []
    has_assistant = False
    for msg in fmt.extract_messages(body):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if sys_role and role == sys_role:
            continue
        if role == "user":
            text, _ = message_to_text(msg)
            text = clean_user_intent_text(text)
            if text:
                user_texts.append(text)
        elif role == "assistant":
            has_assistant = True

    is_aux = not tool_names and len(user_texts) > 1 and not has_assistant
    chosen_text = user_texts[-1] if is_aux else (user_texts[0] if user_texts else "")
    content_key = (
        hashlib.sha256(chosen_text.encode("utf-8", "ignore")).hexdigest()[:_USER_HASH_LEN]
        if chosen_text
        else ""
    )
    return RequestSignals(
        tool_names=tool_names,
        user_texts=user_texts,
        has_assistant=has_assistant,
        is_aux=is_aux,
        content_key=content_key,
    )


def identify_session(body: dict, fmt: PayloadFormat) -> str:
    sig = _extract_signals(body, fmt)
    parts: list[str] = []

    if sig.tool_names:
        parts.append("t=" + "|".join(sig.tool_names))

    if sig.content_key:
        parts.append("u=" + sig.content_key)
        if sig.is_aux:
            parts.append("mode=aux")

    if not parts:
        sys_text = fmt.extract_system(body) or ""
        if sys_text:
            prefix = sys_text[:_SYS_PREFIX_LEN].strip()
            if prefix:
                parts.append(
                    "s="
                    + hashlib.sha256(prefix.encode("utf-8", "ignore")).hexdigest()[:_USER_HASH_LEN]
                )

    if parts:
        raw = "\n".join(parts)
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:_FINAL_HASH_LEN]
        return f"sess:{digest}"

    return f"anon:{uuid.uuid4().hex[:_FINAL_HASH_LEN]}"


def classify_request(body: dict, fmt: PayloadFormat) -> tuple[str, str]:
    """Return (request_kind, content_key) for conversation grouping.

    request_kind is one of: "main", "auxiliary", "normal".
    content_key is a stable hash of the distinguishing user message text.
    """
    sig = _extract_signals(body, fmt)
    if sig.tool_names:
        kind = "main"
    elif sig.is_aux:
        kind = "auxiliary"
    else:
        kind = "normal"
    return kind, sig.content_key


def _tool_name(tool) -> str:
    """Extract the canonical name from a tool definition.

    Anthropic shape:  {"name": "X", "description": "...", "input_schema": ...}
    OpenAI shape:     {"type": "function", "function": {"name": "X", ...}}
    """
    if not isinstance(tool, dict):
        return ""
    fn = tool.get("function")
    if isinstance(fn, dict):
        name = fn.get("name")
        if isinstance(name, str):
            return name
    name = tool.get("name")
    return name if isinstance(name, str) else ""


def _content_key_for_text(text: str) -> str:
    if not text:
        return ""
    return hashlib.sha256(text.encode("utf-8", "ignore")).hexdigest()[:_USER_HASH_LEN]


def extract_task_lineage(raw: dict | None) -> list[str]:
    """Extract content_keys for task tool call prompts from a raw request.

    Scans assistant messages for both OpenAI tool_calls and Anthropic
    tool_use content blocks where name == "task". Returns content_keys
    derived from the prompt field using the same hash as classify_request.
    """
    return [edge["content_key"] for edge in extract_task_lineage_details(raw)]


def extract_task_lineage_details(raw: dict | None) -> list[dict]:
    """Extract task lineage details for UI parent/child rendering."""
    if not isinstance(raw, dict):
        return []
    messages = raw.get("messages")
    if not isinstance(messages, list):
        return []
    keys: list[str] = []
    for msg in messages:
        if not isinstance(msg, dict) or msg.get("role") != "assistant":
            continue
        _scan_openai_task_calls(msg, keys)
        _scan_anthropic_task_blocks(msg, keys)
    return keys


def _scan_openai_task_calls(msg: dict, keys: list[dict]) -> None:
    tool_calls = msg.get("tool_calls")
    if not isinstance(tool_calls, list):
        return
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function")
        if not isinstance(fn, dict) or fn.get("name") != "task":
            continue
        args_str = fn.get("arguments")
        if not isinstance(args_str, str):
            continue
        try:
            args = json.loads(args_str)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(args, dict):
            prompt = args.get("prompt")
            if isinstance(prompt, str) and prompt:
                keys.append(_task_lineage_detail(prompt))


def _scan_anthropic_task_blocks(msg: dict, keys: list[dict]) -> None:
    content = msg.get("content")
    if not isinstance(content, list):
        return
    for block in content:
        if not isinstance(block, dict):
            continue
        if block.get("type") != "tool_use" or block.get("name") != "task":
            continue
        inp = block.get("input")
        if isinstance(inp, dict):
            prompt = inp.get("prompt")
            if isinstance(prompt, str) and prompt:
                keys.append(_task_lineage_detail(prompt))


def _task_lineage_detail(prompt: str) -> dict:
    preview = " ".join(prompt.split())
    return {
        "content_key": _content_key_for_text(prompt),
        "prompt_preview": preview[:160],
        "label": "task",
    }
