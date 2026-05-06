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

  2. **User message hash** — which user message and whether to add an
     auxiliary marker depends on the request shape:
       - tools present → first user (history replay, always stable)
       - no tools + multi-user + no assistant → last user + "aux" marker
         (auxiliary requests like OpenCode/DeepSeek observations)
       - no tools + assistant present → first user (ordinary multi-turn chat)
       - no tools + single user → first user (simple fallback)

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
    tool_names = sorted({n for n in (_tool_name(t) for t in fmt.extract_tools(body)) if n})
    if tool_names:
        parts.append("t=" + "|".join(tool_names))

    # Signal 2: user message hash.
    #
    # Three cases depending on tools and message structure:
    #
    #   a) tools present — main agent request.  History is fully replayed,
    #      so the first user message is stable across the whole session.
    #      Use it directly.
    #
    #   b) no tools + multi-user + no assistant — auxiliary/meta request
    #      (observed with OpenCode/DeepSeek: [system, user(template),
    #      user(actual_content)]).  The first user is a fixed template
    #      shared across unrelated conversations; the last user carries
    #      the real distinguishing content.  Hash the last non-empty user
    #      and add an "aux" marker so these never collide with (a) or (c).
    #
    #   c) no tools + assistant present — ordinary multi-turn chat.  The
    #      client replays history, so the first user message is stable.
    #      Use it (same as (a) logic, no marker).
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
            if text:
                user_texts.append(text)
        elif role == "assistant":
            has_assistant = True

    is_aux = not tool_names and len(user_texts) > 1 and not has_assistant
    chosen_text = user_texts[-1] if is_aux else (user_texts[0] if user_texts else "")
    if chosen_text:
        parts.append(
            "u="
            + hashlib.sha256(chosen_text.encode("utf-8", "ignore")).hexdigest()[:_USER_HASH_LEN]
        )
        if is_aux:
            parts.append("mode=aux")

    # Fallback signal 3: system prompt prefix (when there are no tools and
    # no user messages — e.g. probe requests, model listings).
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
