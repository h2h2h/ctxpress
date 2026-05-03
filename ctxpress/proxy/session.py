"""Session identification.

Two-layer fingerprint:
  1. SHA-256 of the system prompt (most stable signal).
  2. SHA-256 of the first user message text (fallback when system is empty).

If both fail (rare — empty body), a synthetic anon ID is used. Identity
fingerprints are deterministic, so reconnects after restart map back to the
same session_id without any state.
"""

from __future__ import annotations

import hashlib
import uuid

from ctxpress.observe.tokens import message_to_text
from ctxpress.proxy.formats.base import PayloadFormat


def _digest(text: str, prefix: str) -> str:
    h = hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()
    return f"{prefix}:{h[:16]}"


def identify_session(body: dict, fmt: PayloadFormat) -> str:
    system = fmt.extract_system(body) or ""
    if system:
        return _digest(system, "sys")

    msgs = fmt.extract_messages(body)
    for msg in msgs:
        # Skip OpenAI-style system messages — already covered above when
        # extract_system returns non-empty. If we got here it means there is
        # no system text, so just take the first message we can read.
        if not isinstance(msg, dict):
            continue
        text, _kinds = message_to_text(msg)
        if text:
            return _digest(text, "first")

    return f"anon:{uuid.uuid4().hex[:16]}"
