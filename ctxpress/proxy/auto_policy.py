"""Auto-mode context assembly policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

AutoContextState = Literal["transport", "context_assembly"]


@dataclass(frozen=True)
class AutoContextDecision:
    state: AutoContextState
    reason: str
    raw_payload_tokens: int
    context_window: int
    assembly_threshold: float
    threshold_tokens: int
    index_state: str

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "reason": self.reason,
            "raw_payload_tokens": self.raw_payload_tokens,
            "context_window": self.context_window,
            "assembly_threshold": self.assembly_threshold,
            "threshold_tokens": self.threshold_tokens,
            "index_state": self.index_state,
        }


def choose_auto_context_state(
    raw_payload_tokens: int,
    context_window: int,
    assembly_threshold: float,
    index_state: str,
) -> AutoContextDecision:
    threshold_tokens = int(context_window * assembly_threshold) if context_window > 0 else 0
    if context_window <= 0:
        return AutoContextDecision(
            state="transport",
            reason="context_window_unknown",
            raw_payload_tokens=max(0, int(raw_payload_tokens)),
            context_window=int(context_window),
            assembly_threshold=float(assembly_threshold),
            threshold_tokens=0,
            index_state=str(index_state or "unknown"),
        )
    if raw_payload_tokens < threshold_tokens:
        return AutoContextDecision(
            state="transport",
            reason="below_token_threshold",
            raw_payload_tokens=max(0, int(raw_payload_tokens)),
            context_window=int(context_window),
            assembly_threshold=float(assembly_threshold),
            threshold_tokens=threshold_tokens,
            index_state=str(index_state or "unknown"),
        )
    if index_state != "caught_up":
        return AutoContextDecision(
            state="transport",
            reason=f"index_{index_state}",
            raw_payload_tokens=max(0, int(raw_payload_tokens)),
            context_window=int(context_window),
            assembly_threshold=float(assembly_threshold),
            threshold_tokens=threshold_tokens,
            index_state=str(index_state or "unknown"),
        )
    return AutoContextDecision(
        state="context_assembly",
        reason="token_threshold_met",
        raw_payload_tokens=max(0, int(raw_payload_tokens)),
        context_window=int(context_window),
        assembly_threshold=float(assembly_threshold),
        threshold_tokens=threshold_tokens,
        index_state="caught_up",
    )
