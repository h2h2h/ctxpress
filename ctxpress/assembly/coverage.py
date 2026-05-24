"""Context coverage guards for auto add-memory assembly."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Literal

CoverageState = Literal[
    "not_visible",
    "already_visible_full",
    "partially_visible",
    "visible_but_compressed",
    "current_turn_overlap",
    "unknown",
]


@dataclass(frozen=True)
class ContextCoverage:
    visible_full_turn_ids: frozenset[str] = frozenset()
    current_turn_id: str | None = None
    recent_full_turn_ids: frozenset[str] = frozenset()
    protected_turn_ids: frozenset[str] = frozenset()
    compressed_turn_ids: frozenset[str] = frozenset()
    visible_source_refs: frozenset[str] = frozenset()
    compressed_source_refs: frozenset[str] = frozenset()

    def as_dict(self) -> dict[str, object]:
        return {
            "visible_full_turn_ids": sorted(self.visible_full_turn_ids),
            "current_turn_id": self.current_turn_id,
            "recent_full_turn_ids": sorted(self.recent_full_turn_ids),
            "protected_turn_ids": sorted(self.protected_turn_ids),
            "compressed_turn_ids": sorted(self.compressed_turn_ids),
            "visible_source_refs": sorted(self.visible_source_refs),
            "compressed_source_refs": sorted(self.compressed_source_refs),
        }


@dataclass(frozen=True)
class CoverageDecision:
    card_id: str
    card_kind: str
    origin_event_id: str
    retrieval_score: float
    coverage_state: CoverageState
    action: Literal["keep", "reject"]
    reason: str | None
    backing_turn_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, object]:
        data = dataclasses.asdict(self)
        data["backing_turn_ids"] = list(self.backing_turn_ids)
        data["source_refs"] = list(self.source_refs)
        return data


def build_context_coverage(
    *,
    store: object | None,
    visible_history_turn_ids: tuple[str, ...],
    current_turn_id: str | None,
    recent_full_turn_ids: tuple[str, ...],
    protected_turn_ids: tuple[str, ...],
    compression_plan: object | None,
) -> ContextCoverage:
    compressed_turn_ids = _compressed_turn_ids(compression_plan)
    compressed_source_refs = _compressed_source_refs(compression_plan)
    visible_source_refs = _visible_source_refs(store, visible_history_turn_ids)
    return ContextCoverage(
        visible_full_turn_ids=frozenset(_clean_ids(visible_history_turn_ids)),
        current_turn_id=str(current_turn_id) if current_turn_id else None,
        recent_full_turn_ids=frozenset(_clean_ids(recent_full_turn_ids)),
        protected_turn_ids=frozenset(_clean_ids(protected_turn_ids)),
        compressed_turn_ids=frozenset(compressed_turn_ids),
        visible_source_refs=frozenset(visible_source_refs),
        compressed_source_refs=frozenset(compressed_source_refs),
    )


def filter_memory_cards_by_context_coverage(
    candidate_cards: tuple[dict[str, object], ...],
    *,
    coverage: ContextCoverage,
    enabled: bool,
) -> tuple[tuple[dict[str, object], ...], list[dict[str, object]], list[dict[str, object]]]:
    if not candidate_cards:
        return (), [], []
    if not enabled:
        return candidate_cards, [], [
            _decision_for_card(
                card,
                coverage_state="unknown",
                action="keep",
                reason="context_coverage_filter_disabled",
            ).as_dict()
            for card in candidate_cards
        ]

    accepted: list[dict[str, object]] = []
    rejected: list[dict[str, object]] = []
    decisions: list[dict[str, object]] = []
    for card in candidate_cards:
        state = classify_card_coverage(card, coverage)
        action: Literal["keep", "reject"] = "keep"
        reason: str | None = None
        if state == "already_visible_full":
            action = "reject"
            reason = "already_visible_in_context"
        elif state == "current_turn_overlap":
            action = "reject"
            reason = "current_turn_overlap"

        decision = _decision_for_card(
            card,
            coverage_state=state,
            action=action,
            reason=reason,
        )
        row = decision.as_dict()
        decisions.append(row)
        if action == "reject":
            rejected.append(row)
        else:
            accepted.append(card)
    return tuple(accepted), rejected, decisions


def classify_card_coverage(card: dict[str, object], coverage: ContextCoverage) -> CoverageState:
    backing_turn_ids = set(_str_tuple(card.get("backing_turn_ids")))
    source_refs = set(_str_tuple(card.get("source_refs")))
    if coverage.current_turn_id and coverage.current_turn_id in backing_turn_ids:
        return "current_turn_overlap"
    if backing_turn_ids:
        if backing_turn_ids <= coverage.compressed_turn_ids:
            return "visible_but_compressed"
        if backing_turn_ids <= coverage.visible_full_turn_ids and not (
            backing_turn_ids & coverage.compressed_turn_ids
        ):
            return "already_visible_full"
        if backing_turn_ids & coverage.visible_full_turn_ids:
            return "partially_visible"
        return "not_visible"
    if source_refs:
        if source_refs <= coverage.compressed_source_refs:
            return "visible_but_compressed"
        if source_refs <= coverage.visible_source_refs and not (
            source_refs & coverage.compressed_source_refs
        ):
            return "already_visible_full"
        return "not_visible"
    return "unknown"


def _decision_for_card(
    card: dict[str, object],
    *,
    coverage_state: CoverageState,
    action: Literal["keep", "reject"],
    reason: str | None,
) -> CoverageDecision:
    return CoverageDecision(
        card_id=str(card.get("card_id") or ""),
        card_kind=str(card.get("card_kind") or ""),
        origin_event_id=str(card.get("origin_event_id") or ""),
        retrieval_score=_float_value(card.get("retrieval_score")),
        coverage_state=coverage_state,
        action=action,
        reason=reason,
        backing_turn_ids=_str_tuple(card.get("backing_turn_ids")),
        source_refs=_str_tuple(card.get("source_refs")),
    )


def _visible_source_refs(
    store: object | None,
    visible_history_turn_ids: tuple[str, ...],
) -> tuple[str, ...]:
    if store is None or not hasattr(store, "get_canonical_turn"):
        return ()
    refs: list[str] = []
    for turn_id in visible_history_turn_ids:
        try:
            turn = store.get_canonical_turn(turn_id)
        except Exception:
            turn = None
        refs.extend(str(ref) for ref in getattr(turn, "source_refs", ()) or () if str(ref))
    return tuple(dict.fromkeys(refs))


def _compressed_turn_ids(compression_plan: object | None) -> tuple[str, ...]:
    ids: list[str] = []
    for event in getattr(compression_plan, "compressed_events", ()) or ():
        ids.extend(_clean_ids(getattr(event, "replaced_turn_ids", ()) or ()))
    return tuple(dict.fromkeys(ids))


def _compressed_source_refs(compression_plan: object | None) -> tuple[str, ...]:
    refs: list[str] = []
    for event in getattr(compression_plan, "compressed_events", ()) or ():
        refs.extend(_clean_ids(getattr(event, "source_refs", ()) or ()))
    return tuple(dict.fromkeys(refs))


def _clean_ids(values: object) -> tuple[str, ...]:
    if isinstance(values, tuple):
        return tuple(str(value) for value in values if str(value))
    return _str_tuple(values)


def _str_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,) if value else ()
    if isinstance(value, (list, tuple, set, frozenset)):
        return tuple(str(row) for row in value if str(row))
    return ()


def _float_value(value: object) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0
