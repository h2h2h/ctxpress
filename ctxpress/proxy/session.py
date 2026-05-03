"""Session identification.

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

  2. **First user message hash** — the very first user turn uniquely
     identifies the conversation but is invariant across the rest of it
     (CC always replays the full history, so message[0] is fixed).

Fall back to a system-prefix hash, then anonymous UUID, when neither
signal is available.
"""

from __future__ import annotations

import hashlib
import uuid

from ctxpress.observe.tokens import message_to_text
from ctxpress.proxy.formats.base import PayloadFormat

_SYS_PREFIX_LEN = 256
_USER_HASH_LEN = 24
_FINAL_HASH_LEN = 16


def identify_session(body: dict, fmt: PayloadFormat) -> str:
    parts: list[str] = []

    # Signal 1: tools (very stable across a CC/OC session).
    tool_names = sorted(
        {n for n in (_tool_name(t) for t in fmt.extract_tools(body)) if n}
    )
    if tool_names:
        parts.append("t=" + "|".join(tool_names))

    # Signal 2: hash of the first user message.
    sys_role = fmt.system_message_role()
    first_user_text = ""
    for msg in fmt.extract_messages(body):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if sys_role and role == sys_role:
            continue
        if role == "user":
            text, _ = message_to_text(msg)
            if text:
                first_user_text = text
                break
    if first_user_text:
        parts.append(
            "u="
            + hashlib.sha256(
                first_user_text.encode("utf-8", "ignore")
            ).hexdigest()[:_USER_HASH_LEN]
        )

    # Fallback signal 3: system prompt prefix (when there are no tools and
    # no user messages — e.g. probe requests, model listings).
    if not parts:
        sys_text = fmt.extract_system(body) or ""
        if sys_text:
            prefix = sys_text[:_SYS_PREFIX_LEN].strip()
            if prefix:
                parts.append(
                    "s="
                    + hashlib.sha256(
                        prefix.encode("utf-8", "ignore")
                    ).hexdigest()[:_USER_HASH_LEN]
                )

    if parts:
        sig = "\n".join(parts)
        digest = hashlib.sha256(sig.encode("utf-8")).hexdigest()[:_FINAL_HASH_LEN]
        return f"sess:{digest}"

    return f"anon:{uuid.uuid4().hex[:_FINAL_HASH_LEN]}"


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
