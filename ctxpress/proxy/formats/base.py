"""PayloadFormat protocol — what every format adapter must implement."""

from __future__ import annotations

from typing import Protocol, runtime_checkable


@runtime_checkable
class PayloadFormat(Protocol):
    """Read-only adapter for a wire-level LLM API payload.

    Phase 1 only reads from the body — never mutates. Future Mutator pipeline
    will get a separate write-side protocol.
    """

    name: str

    def detect(self, body: dict, path: str) -> bool:
        """Return True if `body` looks like this format."""

    def extract_system(self, body: dict) -> str:
        """Concatenate all system-prompt text into a single string."""

    def extract_tools(self, body: dict) -> list[dict]:
        """Return raw tool definitions (no normalization)."""

    def extract_messages(self, body: dict) -> list[dict]:
        """Return the message/turn list — analyzer will further classify."""

    def extract_model(self, body: dict) -> str:
        """Return model id (best-effort, may be empty)."""

    def extract_stream(self, body: dict) -> bool:
        """Return True if the request asks for streaming."""

    def system_message_role(self) -> str | None:
        """For chat-style formats where system lives inline as a message,
        return the role name (e.g. 'system'); else None."""

    def memory_context_message(self, text: str) -> dict:
        """Return a provider-native message carrying ctxpress memory context."""
