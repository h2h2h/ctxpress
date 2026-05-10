"""Format-aware SSE keepalive frame builder.

M6 scope: frame builder + synthetic shape tests only.
Real ping injection into streaming proxy path belongs to M8.
"""

from __future__ import annotations


def build_keepalive_frame(fmt_name: str) -> bytes:
    """Build a format-appropriate SSE keepalive frame.

    - Anthropic: ``event: ping\\ndata: {"type":"ping"}\\n\\n``
    - OpenAI Chat / unknown: ``: keepalive\\n\\n``
    """
    if fmt_name == "anthropic":
        return b'event: ping\ndata: {"type":"ping"}\n\n'
    return b": keepalive\n\n"
