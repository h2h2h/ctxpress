"""Wire-level payload format adapters.

Phase 1 supports Anthropic Messages API and OpenAI Chat Completions.
Adding more (Gemini, OpenAI Responses) is a matter of dropping a new module
that satisfies the PayloadFormat protocol and registering it in detector.py.
"""

from ctxpress.proxy.formats.anthropic import AnthropicFormat
from ctxpress.proxy.formats.base import PayloadFormat
from ctxpress.proxy.formats.detector import REGISTRY, detect_format, get_format
from ctxpress.proxy.formats.openai_chat import OpenAIChatFormat

__all__ = [
    "REGISTRY",
    "AnthropicFormat",
    "OpenAIChatFormat",
    "PayloadFormat",
    "detect_format",
    "get_format",
]
