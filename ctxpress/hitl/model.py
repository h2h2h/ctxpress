"""DTO and domain models for the HITL Context IDE logical compiler."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Literal

JsonDict = dict[str, object]

CardKind = Literal["fact", "turn", "segment", "tool_cluster", "tool_evidence", "source_span"]
CardDepth = Literal["full", "summary", "preview", "metadata", "stub", "omit"]
CollectionKind = Literal["facts", "summaries", "tools", "sources"]
CompileMode = Literal["cache_safe", "balanced", "freeform"]
SelectionAction = Literal["add", "remove"]
Representation = Literal["summary", "full"]
CompileStatus = Literal["ok", "warning", "error"]

VALID_CARD_KINDS = {"fact", "turn", "segment", "tool_cluster", "tool_evidence", "source_span"}


@dataclass(frozen=True)
class CardCollectionDto:
    collection_id: str
    kind: CollectionKind
    title: str
    count: int
    loaded_count: int = 0
    issue_count: int = 0
    total_tokens: int = 0

    def as_dict(self) -> JsonDict:
        return {
            "collection_id": self.collection_id,
            "kind": self.kind,
            "title": self.title,
            "count": self.count,
            "loaded_count": self.loaded_count,
            "issue_count": self.issue_count,
            "total_tokens": self.total_tokens,
        }


@dataclass(frozen=True)
class ContextCardDto:
    card_id: str
    collection_id: str
    kind: CardKind
    title: str
    text_preview: str
    text_full: str = ""
    source_refs: tuple[str, ...] = ()
    backing_atom_ids: tuple[str, ...] = ()
    tokens_full: int = 0
    tokens_summary: int | None = None
    state: str = "available"
    retrieval: JsonDict | None = None
    summary_status: str | None = None
    representation_options: tuple[str, ...] = ()
    metadata: JsonDict = field(default_factory=dict)

    def as_dict(self) -> JsonDict:
        available_depths = self.metadata.get("available_depths")
        token_cost_by_depth = self.metadata.get("token_cost_by_depth")
        selected_depth = self.metadata.get("selected_depth")
        return {
            "card_id": self.card_id,
            "collection_id": self.collection_id,
            "kind": self.kind,
            "title": self.title,
            "text_preview": self.text_preview,
            "text_full": self.text_full,
            "text_full_available": bool(self.text_full and self.text_full != self.text_preview),
            "source_refs": list(self.source_refs),
            "backing_atom_ids": list(self.backing_atom_ids),
            "tokens_full": self.tokens_full,
            "tokens_summary": self.tokens_summary,
            "state": self.state,
            "retrieval": self.retrieval,
            "summary_status": self.summary_status,
            "representation_options": list(self.representation_options),
            "available_depths": list(available_depths)
            if isinstance(available_depths, (list, tuple))
            else [],
            "token_cost_by_depth": dict(token_cost_by_depth)
            if isinstance(token_cost_by_depth, dict)
            else {},
            "selected_depth": selected_depth if isinstance(selected_depth, str) else None,
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class CompilerConstraints:
    target_window: int = 0
    minimum_safe_tokens: int = 0
    minimum_safe_tokens_floor: int = 4096
    preserve_chronology: bool = True
    preserve_cache_frontier: bool = True
    preserve_provider_structure: bool = True

    @classmethod
    def from_dict(cls, value: JsonDict | None) -> CompilerConstraints:
        if not value:
            return cls()
        return cls(
            target_window=_int(value.get("target_window")),
            minimum_safe_tokens=_int(value.get("minimum_safe_tokens")),
            minimum_safe_tokens_floor=_int(value.get("minimum_safe_tokens_floor"), 4096),
            preserve_chronology=bool(value.get("preserve_chronology", True)),
            preserve_cache_frontier=bool(value.get("preserve_cache_frontier", True)),
            preserve_provider_structure=bool(value.get("preserve_provider_structure", True)),
        )

    def as_dict(self) -> JsonDict:
        return {
            "target_window": self.target_window,
            "minimum_safe_tokens": self.minimum_safe_tokens,
            "minimum_safe_tokens_floor": self.minimum_safe_tokens_floor,
            "preserve_chronology": self.preserve_chronology,
            "preserve_cache_frontier": self.preserve_cache_frontier,
            "preserve_provider_structure": self.preserve_provider_structure,
        }


@dataclass(frozen=True)
class DraftSelection:
    selection_id: str
    card_id: str
    card_kind: CardKind
    action: SelectionAction = "add"
    representation: Representation | None = None
    depth: CardDepth | None = None
    priority: Literal["hard"] = "hard"
    source_refs: tuple[str, ...] = ()
    created_at: float = 0.0

    @classmethod
    def from_dict(cls, value: JsonDict) -> DraftSelection:
        kind = str(value.get("card_kind") or value.get("kind") or "")
        if kind not in VALID_CARD_KINDS:
            raise ValueError(f"invalid card_kind: {kind}")
        action = str(value.get("action") or "add")
        if action not in {"add", "remove"}:
            raise ValueError(f"invalid action: {action}")
        raw_rep = value.get("representation")
        representation = str(raw_rep) if raw_rep is not None else None
        if representation not in {None, "summary", "full"}:
            raise ValueError(f"invalid representation: {representation}")
        raw_depth = value.get("depth")
        depth = str(raw_depth) if raw_depth is not None else None
        if depth not in {None, "full", "summary", "preview", "metadata", "stub", "omit"}:
            raise ValueError(f"invalid depth: {depth}")
        return cls(
            selection_id=str(value.get("selection_id") or ""),
            card_id=str(value.get("card_id") or ""),
            card_kind=kind,  # type: ignore[arg-type]
            action=action,  # type: ignore[arg-type]
            representation=representation,  # type: ignore[arg-type]
            depth=depth,  # type: ignore[arg-type]
            priority="hard",
            source_refs=tuple(str(ref) for ref in _as_list(value.get("source_refs"))),
            created_at=float(value.get("created_at") or time.time()),
        )

    def as_dict(self) -> JsonDict:
        return {
            "selection_id": self.selection_id,
            "card_id": self.card_id,
            "card_kind": self.card_kind,
            "action": self.action,
            "representation": self.representation,
            "depth": self.depth,
            "priority": self.priority,
            "source_refs": list(self.source_refs),
            "created_at": self.created_at,
        }


@dataclass(frozen=True)
class LogicalContextDraft:
    draft_id: str
    request_id: str
    base_request_id: str
    mode: CompileMode = "cache_safe"
    selections: tuple[DraftSelection, ...] = ()
    constraints: CompilerConstraints = field(default_factory=CompilerConstraints)

    @classmethod
    def initial(
        cls,
        request_id: str,
        *,
        base_request_id: str | None = None,
        target_window: int = 0,
    ) -> LogicalContextDraft:
        return cls(
            draft_id=f"draft:{request_id}",
            request_id=request_id,
            base_request_id=base_request_id or request_id,
            mode="cache_safe",
            selections=(),
            constraints=CompilerConstraints(target_window=target_window),
        )

    @classmethod
    def from_dict(cls, value: JsonDict, *, request_id: str | None = None) -> LogicalContextDraft:
        mode = str(value.get("mode") or "cache_safe")
        if mode not in {"cache_safe", "balanced", "freeform"}:
            raise ValueError(f"invalid mode: {mode}")
        selections = tuple(
            DraftSelection.from_dict(item)
            for item in _as_list(value.get("selections"))
            if isinstance(item, dict)
        )
        req_id = str(value.get("request_id") or request_id or "")
        return cls(
            draft_id=str(value.get("draft_id") or f"draft:{req_id}"),
            request_id=req_id,
            base_request_id=str(value.get("base_request_id") or req_id),
            mode=mode,  # type: ignore[arg-type]
            selections=selections,
            constraints=CompilerConstraints.from_dict(_as_dict(value.get("constraints"))),
        )

    def with_selection(self, selection: DraftSelection) -> LogicalContextDraft:
        by_card = {item.card_id: item for item in self.selections}
        if selection.action == "remove":
            by_card.pop(selection.card_id, None)
        else:
            by_card[selection.card_id] = selection
        return LogicalContextDraft(
            draft_id=self.draft_id,
            request_id=self.request_id,
            base_request_id=self.base_request_id,
            mode=self.mode,
            selections=tuple(by_card.values()),
            constraints=self.constraints,
        )

    def as_dict(self) -> JsonDict:
        return {
            "draft_id": self.draft_id,
            "request_id": self.request_id,
            "base_request_id": self.base_request_id,
            "mode": self.mode,
            "selections": [selection.as_dict() for selection in self.selections],
            "constraints": self.constraints.as_dict(),
        }


@dataclass(frozen=True)
class ResolvedCard:
    card_id: str
    card_kind: CardKind
    title: str
    representation: Representation | None
    source_refs: tuple[str, ...]
    atom_ids: tuple[str, ...]
    text: str
    token_estimate: int
    summary_status: str | None = None
    metadata: JsonDict = field(default_factory=dict)


@dataclass(frozen=True)
class PhysicalRepresentation:
    card_id: str
    kind: Literal["manifest", "full_atoms", "tool_cluster"]
    text: str = ""
    atom_ids: tuple[str, ...] = ()
    token_estimate: int = 0
    source_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class BudgetEstimate:
    target_tokens: int
    minimum_safe_tokens: int
    selected_context_tokens: int
    remaining_tokens: int
    overflow_tokens: int
    estimate_state: Literal["live", "compiled"] = "live"
    largest_selected_cards: tuple[JsonDict, ...] = ()

    def as_dict(self) -> JsonDict:
        return {
            "target_tokens": self.target_tokens,
            "minimum_safe_tokens": self.minimum_safe_tokens,
            "selected_context_tokens": self.selected_context_tokens,
            "remaining_tokens": self.remaining_tokens,
            "overflow_tokens": self.overflow_tokens,
            "estimate_state": self.estimate_state,
            "largest_selected_cards": [dict(item) for item in self.largest_selected_cards],
        }


@dataclass(frozen=True)
class CompilerHint:
    code: str
    severity: Literal["info", "warning", "error"]
    message: str
    card_id: str | None = None
    suggested_actions: tuple[str, ...] = ()

    def as_dict(self) -> JsonDict:
        return {
            "code": self.code,
            "severity": self.severity,
            "message": self.message,
            "card_id": self.card_id,
            "suggested_actions": list(self.suggested_actions),
        }


@dataclass(frozen=True)
class CompiledCardResult:
    card_id: str
    logical_state: str
    physical_depth: str
    placement: str
    tokens_before: int
    tokens_after: int
    changed: bool
    reason: str

    def as_dict(self) -> JsonDict:
        return {
            "card_id": self.card_id,
            "logical_state": self.logical_state,
            "physical_depth": self.physical_depth,
            "placement": self.placement,
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "changed": self.changed,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class PhysicalTimelineEntry:
    label: str
    placement: str
    token_estimate: int
    card_ids: tuple[str, ...] = ()

    def as_dict(self) -> JsonDict:
        return {
            "label": self.label,
            "placement": self.placement,
            "token_estimate": self.token_estimate,
            "card_ids": list(self.card_ids),
        }


@dataclass(frozen=True)
class ManifestSection:
    section: Literal["facts", "summaries", "sources", "tools"]
    title: str
    text: str
    card_ids: tuple[str, ...]
    source_refs: tuple[str, ...]
    token_estimate: int

    def as_dict(self) -> JsonDict:
        return {
            "section": self.section,
            "title": self.title,
            "text": self.text,
            "card_ids": list(self.card_ids),
            "source_refs": list(self.source_refs),
            "token_estimate": self.token_estimate,
        }


@dataclass(frozen=True)
class ManifestPlan:
    sections: tuple[ManifestSection, ...]
    insertion: Literal["before_current_user", "prepend_current_user", "none"]
    wrapper: str = "ctxpress_selected_context"
    insertion_index: int | None = None

    @property
    def token_estimate(self) -> int:
        return sum(section.token_estimate for section in self.sections)

    def as_dict(self) -> JsonDict:
        return {
            "sections": [section.as_dict() for section in self.sections],
            "insertion": self.insertion,
            "wrapper": self.wrapper,
            "insertion_index": self.insertion_index,
            "token_estimate": self.token_estimate,
        }


@dataclass(frozen=True)
class CompileResult:
    status: CompileStatus
    logical_plan_id: str
    physical_plan_id: str
    materialized_payload_id: str | None
    token_summary: JsonDict
    budget_estimate: BudgetEstimate
    cache_impact: JsonDict
    physical_timeline: tuple[PhysicalTimelineEntry, ...] = ()
    card_results: tuple[CompiledCardResult, ...] = ()
    hints: tuple[CompilerHint, ...] = ()
    preview_payload: JsonDict | None = None
    manifest_plan: ManifestPlan | None = None
    card_lineage: JsonDict = field(default_factory=dict)

    def as_dict(self) -> JsonDict:
        return {
            "status": self.status,
            "logical_plan_id": self.logical_plan_id,
            "physical_plan_id": self.physical_plan_id,
            "materialized_payload_id": self.materialized_payload_id,
            "token_summary": dict(self.token_summary),
            "budget_estimate": self.budget_estimate.as_dict(),
            "cache_impact": dict(self.cache_impact),
            "physical_timeline": [entry.as_dict() for entry in self.physical_timeline],
            "card_results": [result.as_dict() for result in self.card_results],
            "hints": [hint.as_dict() for hint in self.hints],
            "preview_payload": self.preview_payload,
            "manifest_plan": self.manifest_plan.as_dict() if self.manifest_plan else None,
            "card_lineage": dict(self.card_lineage),
        }


@dataclass(frozen=True)
class HitlContextIdeDto:
    request_id: str
    card_collections: tuple[CardCollectionDto, ...]
    available_cards: tuple[ContextCardDto, ...]
    draft: LogicalContextDraft
    compile_result: CompileResult
    global_map: JsonDict
    memory_index: JsonDict | None = None

    def as_dict(self) -> JsonDict:
        return {
            "request_id": self.request_id,
            "card_collections": [collection.as_dict() for collection in self.card_collections],
            "available_cards": [card.as_dict() for card in self.available_cards],
            "draft": self.draft.as_dict(),
            "compile_result": self.compile_result.as_dict(),
            "global_map": dict(self.global_map),
            "memory_index": dict(self.memory_index) if self.memory_index else None,
        }


def _as_list(value: object) -> list:
    return value if isinstance(value, list) else []


def _as_dict(value: object) -> JsonDict:
    return value if isinstance(value, dict) else {}


def _int(value: object, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
