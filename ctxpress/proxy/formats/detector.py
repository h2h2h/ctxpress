"""Format detection — first match wins.

Priority order matters: AnthropicFormat is checked before OpenAIChatFormat
because Anthropic responses typically also have a `messages` list, and the
system-key signal is more specific.
"""

from __future__ import annotations

from ctxpress.proxy.formats.anthropic import AnthropicFormat
from ctxpress.proxy.formats.base import PayloadFormat
from ctxpress.proxy.formats.openai_chat import OpenAIChatFormat

REGISTRY: list[PayloadFormat] = [
    AnthropicFormat(),
    OpenAIChatFormat(),
]


def detect_format(body: dict, path: str = "") -> PayloadFormat | None:
    """Return the first format that claims `body`, else None."""
    if not isinstance(body, dict):
        return None
    for fmt in REGISTRY:
        try:
            if fmt.detect(body, path):
                return fmt
        except Exception:
            # Defensive: a buggy adapter must never break detection chain.
            continue
    return None


def get_format(name: str) -> PayloadFormat | None:
    for fmt in REGISTRY:
        if fmt.name == name:
            return fmt
    return None
