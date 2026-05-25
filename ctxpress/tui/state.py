"""State and action dispatch for the ctxpress TUI."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ctxpress.tui.dto import JsonDict, Snapshot, as_dict, as_list
from ctxpress.tui.fixtures import demo_snapshot
from ctxpress.tui.layout import clamp_index

DEPTH_TO_LEVEL = {
    "metadata": "L0_METADATA",
    "preview": "L1_PREVIEW",
    "summary": "L2_SUMMARY",
    "full": "L3_FULL",
    "stub": "L4_STUB",
}
DEPTH_CYCLE = ("full", "summary", "preview", "metadata", "stub")
EDITABLE_DEPTHS = (*DEPTH_CYCLE, "omit")
HITL_BLOCK_PAGE_SIZE = 5
PIPELINE_TREE_PAGE_SIZE = 12


class TuiDataSource(Protocol):
    def snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_conversation_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot: ...

    def perform_action(self, action: str, state: TuiState) -> JsonDict: ...

    def preview_block_depth(
        self,
        request_id: str,
        block_id: str,
        *,
        from_depth: str,
        to_depth: str,
    ) -> JsonDict: ...

    def preview_draft(self, request_id: str, body: JsonDict) -> JsonDict: ...

    def context_draft(self, request_id: str, body: JsonDict) -> JsonDict: ...

    def compile_context_draft(self, request_id: str, body: JsonDict) -> JsonDict: ...

    def context_events(
        self,
        request_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JsonDict: ...

    def context_event_cards(self, request_id: str, event_id: str) -> JsonDict: ...


class DemoDataSource:
    def snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_conversation_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot:
        data = demo_snapshot()
        if selected_conversation_id:
            data["requests"]["selected_conversation_id"] = selected_conversation_id
            for row in data["requests"].get("conversations", []):
                row["selected"] = row.get("conversation_id") == selected_conversation_id
        if selected_request_id:
            data["requests"]["selected_request_id"] = selected_request_id
            data["requests"]["selected_turn_id"] = selected_request_id
            for row in data["requests"]["requests"]:
                row["selected"] = row.get("request_id") == selected_request_id
            for row in data["requests"].get("turns", []):
                row["selected"] = row.get("request_id") == selected_request_id
        return data

    def perform_action(self, action: str, state: TuiState) -> JsonDict:
        if action == "toggle_hold_next":
            current = str(as_dict(state.snapshot_data.get("hold_next")).get("status") or "")
            return {
                "status": "disarmed" if current == "armed" else "armed",
                "scope": "global",
                "action": action,
            }
        return {
            "status": "demo",
            "action": action,
            "request_id": state.selected_request_id(),
            "body": _action_body_for_state(action, state),
        }

    def preview_block_depth(
        self,
        request_id: str,
        block_id: str,
        *,
        from_depth: str,
        to_depth: str,
    ) -> JsonDict:
        snapshot = demo_snapshot()
        preview = as_dict(as_dict(snapshot.get("action_preview")).get("preview"))
        if to_depth == "omit" and block_id == "atom:system:0":
            status = "rejected"
            code = "protected_atom"
            effective_depth = from_depth
        else:
            status = "ok"
            code = None
            effective_depth = to_depth
        return {
            "request_id": request_id,
            "action": "set_depth",
            "target_block_id": block_id,
            "from_depth": from_depth,
            "to_depth": to_depth,
            "preview": {
                **preview,
                "status": status,
                "code": code,
                "requested_depth": to_depth,
                "effective_depth": effective_depth,
            },
        }

    def preview_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        changed = len(as_dict(body.get("block_levels"))) + len(as_list(body.get("omitted_atoms")))
        return {
            "request_id": request_id,
            "status": "ok",
            "original_tokens": 118300,
            "rewritten_tokens": max(0, 118300 - 2400 * max(1, changed)),
            "estimated_tokens_saved": 2400 * max(1, changed),
            "changed_atoms": sorted(
                set(as_dict(body.get("block_levels"))) | set(as_list(body.get("omitted_atoms")))
            ),
        }

    def context_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        context = dict(as_dict(demo_snapshot().get("hitl_context")))
        draft = dict(as_dict(context.get("draft")))
        selections = [as_dict(item) for item in as_list(draft.get("selections"))]
        selection = dict(as_dict(body.get("selection")))
        if selection:
            selection.setdefault("selection_id", f"sel:{selection.get('card_id', '')}")
            selection.setdefault("action", "add")
            selection.setdefault("created_at", 0.0)
            if selection.get("action") == "remove":
                selections = [
                    item for item in selections if item.get("card_id") != selection.get("card_id")
                ]
            else:
                selections = [
                    item for item in selections if item.get("card_id") != selection.get("card_id")
                ]
                selections.append(selection)
        draft["request_id"] = request_id
        draft["selections"] = selections
        context["draft"] = draft
        selected = {str(item.get("card_id")) for item in selections}
        for card in as_list(context.get("available_cards")):
            if isinstance(card, dict):
                card["state"] = "loaded" if str(card.get("card_id")) in selected else "available"
        return context

    def compile_context_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        context = as_dict(demo_snapshot().get("hitl_context"))
        result = dict(as_dict(context.get("compile_result")))
        result["logical_plan_id"] = str(as_dict(body.get("draft")).get("draft_id") or "draft:demo")
        return result

    def context_events(
        self,
        request_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JsonDict:
        context = as_dict(demo_snapshot().get("hitl_context"))
        return {
            "request_id": request_id,
            "index_state": context.get("memory_events_index_state") or {"state": "ready"},
            "events": as_list(context.get("memory_events"))[:limit],
            "next_cursor": None,
        }

    def context_event_cards(self, request_id: str, event_id: str) -> JsonDict:
        context = as_dict(demo_snapshot().get("hitl_context"))
        payloads = as_dict(context.get("memory_event_card_payloads"))
        payload = as_dict(payloads.get(event_id))
        if payload:
            return payload
        return {
            "request_id": request_id,
            "event_id": event_id,
            "index_state": "ready",
            "card_collections": context.get("card_collections") or [],
            "cards": [
                card
                for card in as_list(context.get("available_cards"))
                if as_dict(as_dict(card).get("metadata")).get("origin_event_id") == event_id
            ],
            "cards_by_family": {},
        }


class LiveDataSource:
    def __init__(self, client) -> None:
        self.client = client

    def snapshot(
        self,
        *,
        selected_request_id: str | None = None,
        selected_conversation_id: str | None = None,
        selected_block_id: str | None = None,
    ) -> Snapshot:
        return self.client.fetch_snapshot(
            selected_request_id=selected_request_id,
            selected_conversation_id=selected_conversation_id,
            selected_block_id=selected_block_id,
        )

    def perform_action(self, action: str, state: TuiState) -> JsonDict:
        if action == "toggle_hold_next":
            return self.client.toggle_hold_next()
        request_id = state.selected_request_id()
        if not request_id:
            return {"status": "ignored", "code": "no_request"}
        if action == "release":
            return self.client.release(request_id, state.draft_body())
        if action == "release_context":
            return self.client.hitl_context_release(request_id, state.context_draft_body())
        if action == "use_auto":
            return self.client.use_auto(request_id)
        if action in {"fallback_transparent", "cancel"}:
            return self.client.cancel(request_id)
        if action == "edit_summary":
            edit = state.summary_edit
            if edit is None:
                return {"status": "ignored", "code": "no_summary_edit"}
            return self.client.edit_summary(edit.block_id, edit.body())
        if action == "confirm_candidate":
            candidate = state.selected_candidate()
            candidate_id = str(candidate.get("candidate_id") or "")
            if not candidate_id:
                return {"status": "ignored", "code": "no_candidate"}
            return self.client.confirm_candidate(
                candidate_id,
                {"target_content_hash": candidate.get("content_hash"), "strength": "guideline"},
            )
        if action == "reject_candidate":
            candidate = state.selected_candidate()
            candidate_id = str(candidate.get("candidate_id") or "")
            if not candidate_id:
                return {"status": "ignored", "code": "no_candidate"}
            return self.client.reject_candidate(
                candidate_id,
                {"target_content_hash": candidate.get("content_hash")},
            )
        if action == "save_recipe":
            return self.client.save_recipe(_action_body_for_state(action, state))
        if action == "stage_plan":
            return self.client.stage_plan(request_id, _action_body_for_state(action, state))
        if action == "apply_staged_plan":
            staged = state.selected_staged_plan()
            staged_plan_id = str(staged.get("staged_plan_id") or "")
            if not staged_plan_id:
                return {"status": "ignored", "code": "no_staged_plan"}
            return self.client.apply_staged_plan(staged_plan_id, {"cache_impact_ack": True})
        if action == "discard_staged_plan":
            staged = state.selected_staged_plan()
            staged_plan_id = str(staged.get("staged_plan_id") or "")
            if not staged_plan_id:
                return {"status": "ignored", "code": "no_staged_plan"}
            return self.client.discard_staged_plan(staged_plan_id)
        return {"status": "ignored", "code": "unknown_action", "action": action}

    def preview_block_depth(
        self,
        request_id: str,
        block_id: str,
        *,
        from_depth: str,
        to_depth: str,
    ) -> JsonDict:
        return self.client.action_preview(
            request_id=request_id,
            block_id=block_id,
            from_depth=from_depth,
            to_depth=to_depth,
        )

    def preview_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.client.preview_hitl(request_id, body)

    def context_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.client.hitl_context_draft(request_id, body)

    def compile_context_draft(self, request_id: str, body: JsonDict) -> JsonDict:
        return self.client.hitl_context_compile(request_id, body)

    def context_events(
        self,
        request_id: str,
        *,
        cursor: str | None = None,
        limit: int = 50,
    ) -> JsonDict:
        return self.client.hitl_context_events(request_id, cursor=cursor, limit=limit)

    def context_event_cards(self, request_id: str, event_id: str) -> JsonDict:
        return self.client.hitl_context_event_cards(request_id, event_id)


@dataclass
class ConfirmOverlay:
    action: str
    title: str
    message: str


@dataclass
class SummaryEditState:
    request_id: str
    block_id: str
    target_content_hash: str
    resolved_atom_ids: list[str]
    text: str = ""

    def body(self) -> JsonDict:
        return {
            "request_id": self.request_id,
            "target_content_hash": self.target_content_hash,
            "target_resolved_atom_ids": list(self.resolved_atom_ids),
            "summary_text": self.text,
        }


@dataclass
class InspectorDetailOverlay:
    kind: str
    block_id: str
    scroll: int = 0


@dataclass
class HitlDiffOverlay:
    block_id: str
    scroll: int = 0


@dataclass
class ContextCardDetailOverlay:
    card_id: str
    scroll: int = 0


@dataclass
class AutoAssemblyDetailOverlay:
    row_key: str
    scroll: int = 0


@dataclass
class HitlDraftState:
    request_id: str
    base_plan_id: str
    base_depth_by_block: dict[str, str] = field(default_factory=dict)
    depth_overrides: dict[str, str] = field(default_factory=dict)
    base_pinned_blocks: set[str] = field(default_factory=set)
    pinned_blocks: set[str] = field(default_factory=set)
    omitted_blocks: set[str] = field(default_factory=set)
    last_preview: JsonDict | None = None
    last_error: str = ""
    rejected_action: JsonDict | None = None


@dataclass
class TuiState:
    demo: bool = False
    base_url: str = ""
    screen: str = "overview"
    inspector_view: str = "wire"
    inspector_payload_view: str = "forwarded"
    filter_text: str = ""
    filter_active: bool = False
    overlay: str | None = None
    confirm: ConfirmOverlay | None = None
    summary_edit: SummaryEditState | None = None
    inspector_detail_overlay: InspectorDetailOverlay | None = None
    hitl_diff_overlay: HitlDiffOverlay | None = None
    context_card_overlay: ContextCardDetailOverlay | None = None
    auto_assembly_detail_overlay: AutoAssemblyDetailOverlay | None = None
    selected_request_index: int = 0
    selected_turn_index: int = 0
    selected_block_index: int = 0
    selected_context_collection_index: int = 0
    selected_memory_event_index: int = 0
    selected_inspector_block_index: int = 0
    selected_auto_assembly_index: int = 0
    selected_pipeline_node_index: int = 0
    selected_payload_diff_index: int = 0
    hitl_focus: str = "auto"
    snapshot_data: Snapshot = field(default_factory=dict)
    hitl_drafts: dict[str, HitlDraftState] = field(default_factory=dict)
    expanded_hitl_blocks: set[str] = field(default_factory=set)
    expanded_context_cards: set[str] = field(default_factory=set)
    expanded_inspector_blocks: set[str] = field(default_factory=set)
    expanded_pipeline_nodes: set[str] = field(default_factory=set)
    expanded_payload_diff_rows: set[int] = field(default_factory=set)
    collapsed_turn_nodes: set[str] = field(default_factory=set)
    status: str = ""
    last_error: str = ""
    should_quit: bool = False

    def refresh(self, source: TuiDataSource) -> None:
        try:
            self.snapshot_data = source.snapshot(
                selected_request_id=self.selected_request_id(),
                selected_conversation_id=self.selected_conversation_id(),
                selected_block_id=self.selected_block_id(),
            )
            self.last_error = ""
            self._clamp_selection()
        except Exception as exc:
            self.last_error = str(exc)
            errors = self.snapshot_data.setdefault("errors", [])
            if isinstance(errors, list):
                errors.append({"code": "store_unavailable", "message": self.last_error})

    def selected_request_id(self) -> str | None:
        requests = as_dict(self.snapshot_data.get("requests"))
        if not as_list(requests.get("conversations")) and not as_list(requests.get("turns")):
            rows = self.visible_requests()
            if rows:
                index = clamp_index(self.selected_request_index, len(rows))
                value = as_dict(rows[index]).get("request_id")
                return str(value) if value else None
        rows = self.visible_turns()
        if not rows:
            value = requests.get("selected_turn_id") or requests.get("selected_request_id")
            return str(value) if value else None
        index = clamp_index(self.selected_turn_index, len(rows))
        value = as_dict(rows[index]).get("request_id")
        return str(value) if value else None

    def selected_conversation_id(self) -> str | None:
        rows = self.visible_requests()
        if not rows:
            value = as_dict(self.snapshot_data.get("requests")).get("selected_conversation_id")
            return str(value) if value else None
        index = clamp_index(self.selected_request_index, len(rows))
        value = as_dict(rows[index]).get("conversation_id")
        return str(value) if value else None

    def selected_block_id(self) -> str | None:
        blocks = self.hitl_blocks()
        if not blocks:
            detail = as_dict(self.snapshot_data.get("block_detail"))
            value = detail.get("block_id")
            return str(value) if value else None
        index = clamp_index(self.selected_block_index, len(blocks))
        value = as_dict(blocks[index]).get("block_id")
        return str(value) if value else None

    def visible_requests(self) -> list[JsonDict]:
        requests = as_dict(self.snapshot_data.get("requests"))
        raw = as_list(requests.get("conversations")) or as_list(requests.get("requests"))
        rows = [as_dict(row) for row in raw]
        if not self.filter_text:
            return rows
        query = self.filter_text.lower()
        return [
            row
            for row in rows
            if query
            in " ".join(
                str(row.get(key, ""))
                for key in (
                    "conversation_id",
                    "request_id",
                    "session_id",
                    "primary_session_id",
                    "main_session_id",
                    "client",
                    "state",
                    "model",
                    "summary",
                    "request_kind",
                )
            ).lower()
        ]

    def visible_turns(self) -> list[JsonDict]:
        requests = as_dict(self.snapshot_data.get("requests"))
        selected = self.selected_conversation_id()
        conversations = as_list(requests.get("conversations"))
        for row in self.visible_requests() if conversations else []:
            if selected and row.get("conversation_id") != selected:
                continue
            tree_turns = [as_dict(turn) for turn in as_list(row.get("turn_tree"))]
            if tree_turns:
                return _flatten_turn_tree(tree_turns, self.collapsed_turn_nodes)
            row_turns = [as_dict(turn) for turn in as_list(row.get("turns"))]
            if row_turns:
                return row_turns
        tree_turns = [as_dict(row) for row in as_list(requests.get("turn_tree"))]
        if tree_turns:
            return _flatten_turn_tree(tree_turns, self.collapsed_turn_nodes)
        turns = [as_dict(row) for row in as_list(requests.get("turns"))]
        if turns:
            return turns
        return [as_dict(row) for row in as_list(requests.get("requests"))]

    def hitl_blocks(self) -> list[JsonDict]:
        visible: list[JsonDict] = []
        for block in self.hitl_root_blocks():
            visible.append(block)
            block_id = _block_id(block)
            if block_id not in self.expanded_hitl_blocks:
                continue
            for child in as_list(block.get("children")):
                child_row = dict(as_dict(child))
                child_row["parent_block_id"] = block_id
                child_row["row_level"] = 1
                visible.append(child_row)
        return visible

    def hitl_root_blocks(self) -> list[JsonDict]:
        roots = []
        for item in as_list(as_dict(self.snapshot_data.get("hitl_review")).get("blocks")):
            row = dict(as_dict(item))
            row.setdefault("row_level", 0)
            roots.append(row)
        return roots

    def all_hitl_blocks(self) -> list[JsonDict]:
        rows: list[JsonDict] = []
        for block in self.hitl_root_blocks():
            rows.append(block)
            block_id = _block_id(block)
            for child in as_list(block.get("children")):
                child_row = dict(as_dict(child))
                child_row["parent_block_id"] = block_id
                child_row["row_level"] = 1
                rows.append(child_row)
        return rows

    def has_context_ide(self) -> bool:
        return bool(as_dict(self.snapshot_data.get("hitl_context")))

    def has_context_cards(self) -> bool:
        return bool(self.context_cards())

    def has_memory_events(self) -> bool:
        return bool(self.memory_events())

    def has_usable_context_ide(self) -> bool:
        if not self.has_context_ide():
            return False
        if self.has_context_cards() or self.has_memory_events():
            return True
        return not bool(self.hitl_blocks())

    def active_hitl_focus(self) -> str:
        if not self.has_usable_context_ide():
            return "legacy" if self.hitl_blocks() else "empty"
        if self.hitl_focus != "auto":
            if self.hitl_focus == "events" and self.has_memory_events():
                return "events"
            if self.hitl_focus == "cards" and self.visible_context_cards():
                return "cards"
            if self.hitl_focus == "legacy" and self.hitl_blocks():
                return "legacy"
        if self.visible_context_cards():
            return "cards"
        if self.has_memory_events():
            return "events"
        if self.hitl_blocks():
            return "legacy"
        return "empty"

    def context_collections(self) -> list[JsonDict]:
        context = as_dict(self.snapshot_data.get("hitl_context"))
        return [as_dict(row) for row in as_list(context.get("card_collections"))]

    def context_cards(self) -> list[JsonDict]:
        context = as_dict(self.snapshot_data.get("hitl_context"))
        return [as_dict(card) for card in as_list(context.get("available_cards"))]

    def memory_events(self) -> list[JsonDict]:
        context = as_dict(self.snapshot_data.get("hitl_context"))
        return [as_dict(row) for row in as_list(context.get("memory_events"))]

    def selected_memory_event(self) -> JsonDict:
        events = self.memory_events()
        if not events:
            return {}
        index = clamp_index(self.selected_memory_event_index, len(events))
        return events[index]

    def selected_context_collection(self) -> JsonDict:
        collections = self.context_collections()
        if not collections:
            return {}
        index = clamp_index(self.selected_context_collection_index, len(collections))
        return collections[index]

    def visible_context_cards(self) -> list[JsonDict]:
        cards = self.context_cards()
        collection_id = str(self.selected_context_collection().get("collection_id") or "")
        if not collection_id:
            return cards
        return [card for card in cards if str(card.get("collection_id") or "") == collection_id]

    def selected_context_card(self) -> JsonDict:
        cards = self.visible_context_cards()
        if not cards:
            return {}
        index = clamp_index(self.selected_block_index, len(cards))
        return cards[index]

    def inspector_blocks(self) -> list[JsonDict]:
        inspector = as_dict(self.snapshot_data.get("inspector"))
        overlay = as_dict(inspector.get("block_overlay"))
        return [as_dict(block) for block in as_list(overlay.get("blocks"))]

    def selected_inspector_block(self) -> JsonDict:
        blocks = self.inspector_blocks()
        if not blocks:
            return {}
        index = clamp_index(self.selected_inspector_block_index, len(blocks))
        return blocks[index]

    def pipeline_tree_nodes(self) -> list[JsonDict]:
        inspector = as_dict(self.snapshot_data.get("inspector"))
        trace = as_dict(inspector.get("pipeline_trace"))
        memory = as_dict(trace.get("memory"))
        nodes: list[JsonDict] = []
        for index, event in enumerate(as_list(memory.get("events"))):
            event = as_dict(event)
            event_id = str(event.get("event_id") or f"event-{index + 1}")
            event_node_id = f"memory_event:{event_id}"
            expanded = event_node_id in self.expanded_pipeline_nodes
            nodes.append(
                {
                    "node_id": event_node_id,
                    "kind": "event",
                    "depth": 0,
                    "expandable": True,
                    "expanded": expanded,
                    "label": f"MemoryEvent {event.get('event_index', index)}",
                    "detail": _event_node_detail(event),
                }
            )
            if not expanded:
                continue
            nodes.extend(self._pipeline_event_child_nodes(event_node_id, event))
        return nodes

    def selected_pipeline_node(self) -> JsonDict:
        nodes = self.pipeline_tree_nodes()
        if not nodes:
            return {}
        index = clamp_index(self.selected_pipeline_node_index, len(nodes))
        return nodes[index]

    def _pipeline_event_child_nodes(self, event_node_id: str, event: JsonDict) -> list[JsonDict]:
        nodes: list[JsonDict] = []
        summary = as_dict(event.get("summary"))
        anchor = as_dict(event.get("boundary_anchor"))
        raw_context = as_dict(event.get("raw_context"))
        facts = [as_dict(fact) for fact in as_list(event.get("facts"))]
        turns = [as_dict(turn) for turn in as_list(event.get("turns"))]
        turn_ids = [str(turn_id) for turn_id in as_list(event.get("turn_ids"))]
        if not turns:
            turns = [
                {"turn_id": turn_id, "summary": "", "status": "missing"} for turn_id in turn_ids
            ]
        nodes.extend(
            _pipeline_asset_nodes(
                self.expanded_pipeline_nodes,
                parent_id=event_node_id,
                asset_id="summary",
                kind="summary",
                label="summary",
                detail=_summary_node_detail(summary),
                rows=_summary_detail_rows(summary),
            )
        )
        nodes.extend(
            _pipeline_asset_nodes(
                self.expanded_pipeline_nodes,
                parent_id=event_node_id,
                asset_id="boundary",
                kind="boundary",
                label="boundary",
                detail=_boundary_node_detail(anchor),
                rows=_boundary_detail_rows(anchor),
            )
        )
        nodes.extend(
            _pipeline_asset_nodes(
                self.expanded_pipeline_nodes,
                parent_id=event_node_id,
                asset_id="raw",
                kind="raw",
                label="raw context",
                detail=_raw_context_node_detail(raw_context, turn_ids),
                rows=_raw_context_detail_rows(raw_context, turn_ids),
            )
        )
        if str(event.get("status") or "") == "closed":
            facts_node_id = f"{event_node_id}:facts"
            facts_expanded = facts_node_id in self.expanded_pipeline_nodes
            fallback_count = _fallback_fact_count(facts)
            facts_detail = f"{len(facts)} facts"
            if fallback_count:
                facts_detail = f"{facts_detail} fallback={fallback_count}"
            nodes.append(
                {
                    "node_id": facts_node_id,
                    "kind": "facts",
                    "depth": 1,
                    "expandable": bool(facts),
                    "expanded": facts_expanded,
                    "label": "facts",
                    "detail": facts_detail,
                }
            )
            if facts and facts_expanded:
                for index, fact in enumerate(facts):
                    fact_id = str(fact.get("fact_id") or f"fact-{index + 1}")
                    fact_node_id = f"{facts_node_id}:{fact_id}"
                    fact_expanded = fact_node_id in self.expanded_pipeline_nodes
                    nodes.append(
                        {
                            "node_id": fact_node_id,
                            "kind": "fact",
                            "depth": 2,
                            "expandable": True,
                            "expanded": fact_expanded,
                            "label": fact_id,
                            "detail": _fact_node_detail(fact),
                        }
                    )
                    if fact_expanded:
                        nodes.extend(_fact_detail_nodes(fact_node_id, fact))
        turns_node_id = f"{event_node_id}:turns"
        turns_expanded = turns_node_id in self.expanded_pipeline_nodes
        nodes.append(
            {
                "node_id": turns_node_id,
                "kind": "turns",
                "depth": 1,
                "expandable": bool(turns),
                "expanded": turns_expanded,
                "label": "turns",
                "detail": f"{len(turns)} turns",
            }
        )
        if turns and turns_expanded:
            for index, turn in enumerate(turns):
                turn_id = str(turn.get("turn_id") or f"turn-{index + 1}")
                turn_node_id = f"{turns_node_id}:{turn_id}"
                turn_expanded = turn_node_id in self.expanded_pipeline_nodes
                nodes.append(
                    {
                        "node_id": turn_node_id,
                        "kind": "turn",
                        "depth": 2,
                        "expandable": True,
                        "expanded": turn_expanded,
                        "label": _turn_node_label(turn, index),
                        "detail": _turn_node_detail(turn),
                    }
                )
                if turn_expanded:
                    nodes.extend(
                        _turn_detail_nodes(self.expanded_pipeline_nodes, turn_node_id, turn)
                    )
        return nodes

    def selected_hitl_block(self) -> JsonDict:
        blocks = self.hitl_blocks()
        if not blocks:
            return {}
        index = clamp_index(self.selected_block_index, len(blocks))
        return blocks[index]

    def ensure_hitl_draft(self) -> HitlDraftState | None:
        review = as_dict(self.snapshot_data.get("hitl_review"))
        request_id = str(review.get("request_id") or self.selected_request_id() or "")
        if not request_id:
            return None
        plan_id = str(review.get("plan_id") or "")
        draft = self.hitl_drafts.get(request_id)
        if draft is not None and draft.base_plan_id == plan_id:
            return draft
        base_depths: dict[str, str] = {}
        base_pins: set[str] = set()
        for block in self.all_hitl_blocks():
            block_id = _block_id(block)
            if not block_id:
                continue
            base_depth = _base_depth(block)
            base_depths[block_id] = base_depth
            for atom_id in _resolved_atom_ids(block):
                base_depths.setdefault(atom_id, base_depth)
            if bool(block.get("pinned")):
                base_pins.update(_resolved_atom_ids(block))
        draft = HitlDraftState(
            request_id=request_id,
            base_plan_id=plan_id,
            base_depth_by_block=base_depths,
            base_pinned_blocks=set(base_pins),
            pinned_blocks=set(base_pins),
        )
        self.hitl_drafts[request_id] = draft
        return draft

    def active_draft(self) -> HitlDraftState | None:
        request_id = self.selected_request_id()
        return self.hitl_drafts.get(request_id) if request_id else None

    def effective_block_depth(self, block: JsonDict) -> str:
        block_id = _block_id(block)
        draft = self.active_draft()
        atom_ids = _resolved_atom_ids(block)
        if block_id and draft is not None:
            if _is_episode_block(block) and atom_ids:
                depths = {self._effective_atom_depth(atom_id) for atom_id in atom_ids}
                if len(depths) == 1:
                    return next(iter(depths))
                return "mixed"
            if block_id in draft.omitted_blocks:
                return "omit"
            if block_id in draft.pinned_blocks:
                return "full"
            if block_id in draft.depth_overrides:
                return draft.depth_overrides[block_id]
        return _base_depth(block)

    def draft_dirty_count(self) -> int:
        draft = self.active_draft()
        if draft is None:
            return 0
        pinned_dirty = draft.pinned_blocks.symmetric_difference(draft.base_pinned_blocks)
        return len(draft.depth_overrides) + len(draft.omitted_blocks) + len(pinned_dirty)

    def draft_token_delta(self) -> int:
        draft = self.active_draft()
        if draft is None:
            return 0
        delta = 0
        atom_rows = {
            _block_id(block): block
            for block in self.all_hitl_blocks()
            if not _is_episode_block(block)
        }
        for block in self.hitl_root_blocks():
            atom_ids = _resolved_atom_ids(block)
            if _is_episode_block(block) and len(atom_ids) > 1:
                for atom_id in atom_ids:
                    atom_row = atom_rows.get(atom_id, {"block_id": atom_id})
                    base = draft.base_depth_by_block.get(atom_id, _base_depth(atom_row))
                    effective = self._effective_atom_depth(atom_id)
                    costs = as_dict(atom_row.get("token_cost_by_depth"))
                    delta += _depth_cost(costs, effective, atom_row.get("tokens")) - _depth_cost(
                        costs, base, atom_row.get("tokens")
                    )
                continue
            costs = as_dict(block.get("token_cost_by_depth"))
            if not costs:
                costs = as_dict(
                    as_dict(self.snapshot_data.get("block_detail")).get("token_cost_by_depth")
                )
            base = draft.base_depth_by_block.get(_block_id(block), _base_depth(block))
            effective = self.effective_block_depth(block)
            base_tokens = _depth_cost(costs, base, block.get("tokens"))
            effective_tokens = _depth_cost(costs, effective, block.get("tokens"))
            delta += effective_tokens - base_tokens
        return delta

    def draft_preview_status(self) -> str:
        draft = self.active_draft()
        if draft is None:
            return "none"
        if draft.last_error:
            return "error"
        if draft.last_preview is not None:
            return str(draft.last_preview.get("status") or "ok")
        return "dirty" if self.draft_dirty_count() else "ready"

    def draft_body(self) -> JsonDict:
        draft = self.ensure_hitl_draft()
        if draft is None:
            return {"block_levels": {}, "pinned_atoms": [], "omitted_atoms": [], "operations": []}
        blocks = {_block_id(block): block for block in self.all_hitl_blocks()}
        block_levels: JsonDict = {}
        operations: list[JsonDict] = []
        for block_id, depth in sorted(draft.depth_overrides.items()):
            if depth == "omit" or block_id in draft.omitted_blocks:
                continue
            level = DEPTH_TO_LEVEL.get(depth)
            if level is None:
                continue
            for atom_id in _resolved_atom_ids(blocks.get(block_id, {"block_id": block_id})):
                block_levels[atom_id] = level
                operations.append({"op": "SET_LEVEL", "atom_id": atom_id, "args": {"level": level}})
        pinned_atoms = sorted(
            atom_id
            for block_id in draft.pinned_blocks
            for atom_id in _resolved_atom_ids(blocks.get(block_id, {"block_id": block_id}))
        )
        omitted_atoms = sorted(
            atom_id
            for block_id in draft.omitted_blocks
            for atom_id in _resolved_atom_ids(blocks.get(block_id, {"block_id": block_id}))
        )
        return {
            "block_levels": block_levels,
            "pinned_atoms": pinned_atoms,
            "omitted_atoms": omitted_atoms,
            "omitted_atom_ids": omitted_atoms,
            "operations": operations,
        }

    def context_draft_body(self) -> JsonDict:
        return {"draft": as_dict(as_dict(self.snapshot_data.get("hitl_context")).get("draft"))}

    def add_selected_context_card(
        self,
        representation: str | None = None,
        source: TuiDataSource | None = None,
    ) -> bool:
        card = self.selected_context_card()
        request_id = str(as_dict(self.snapshot_data.get("hitl_context")).get("request_id") or "")
        card_id = str(card.get("card_id") or "")
        card_kind = str(card.get("kind") or "")
        if not request_id or not card_id or not card_kind:
            self.status = "no context card selected"
            return False
        depth = _context_card_depth_for_selection(card, representation)
        if representation is None and depth in {"summary", "full"}:
            representation = depth
        elif representation not in {"summary", "full"}:
            representation = None
        body = {
            "selection": {
                "selection_id": f"sel:{card_id}",
                "card_id": card_id,
                "card_kind": card_kind,
                "action": "add",
                "representation": representation,
                "depth": depth,
                "source_refs": as_list(card.get("source_refs")),
            }
        }
        return self._apply_context_draft(request_id, body, source, f"added {card_id}")

    def remove_selected_context_card(self, source: TuiDataSource | None = None) -> bool:
        card = self.selected_context_card()
        request_id = str(as_dict(self.snapshot_data.get("hitl_context")).get("request_id") or "")
        card_id = str(card.get("card_id") or "")
        card_kind = str(card.get("kind") or "")
        if not request_id or not card_id or not card_kind:
            self.status = "no context card selected"
            return False
        body = {
            "selection": {
                "selection_id": f"sel:{card_id}:remove",
                "card_id": card_id,
                "card_kind": card_kind,
                "action": "remove",
            }
        }
        return self._apply_context_draft(request_id, body, source, f"removed {card_id}")

    def compile_context_draft(self, source: TuiDataSource | None = None) -> bool:
        context = as_dict(self.snapshot_data.get("hitl_context"))
        request_id = str(context.get("request_id") or self.selected_request_id() or "")
        if not request_id:
            self.status = "no context draft"
            return False
        body = self.context_draft_body()
        try:
            result = (
                source.compile_context_draft(request_id, body)
                if source is not None
                else as_dict(context.get("compile_result"))
            )
        except Exception as exc:
            self.status = f"context compile failed: {exc}"
            self.last_error = str(exc)
            return False
        updated = dict(context)
        updated["compile_result"] = result
        self.snapshot_data["hitl_context"] = updated
        self.status = f"context compile: {result.get('status', 'ok')}"
        self.last_error = ""
        return True

    def load_selected_memory_event_cards(self, source: TuiDataSource | None = None) -> bool:
        context = as_dict(self.snapshot_data.get("hitl_context"))
        request_id = str(context.get("request_id") or self.selected_request_id() or "")
        event = self.selected_memory_event()
        event_id = str(event.get("event_id") or "")
        if not request_id or not event_id:
            self.status = "no MemoryEvent selected"
            return False
        try:
            payload = (
                source.context_event_cards(request_id, event_id)
                if source is not None
                else _local_context_event_cards(context, event_id)
            )
        except Exception as exc:
            self.status = f"event cards failed: {exc}"
            self.last_error = str(exc)
            return False
        self.snapshot_data["hitl_context"] = _merge_context_event_cards(
            context,
            as_dict(payload),
        )
        self._mark_memory_event_loaded(event_id, as_list(as_dict(payload).get("cards")))
        self._clamp_selection()
        self.hitl_focus = "cards" if self.visible_context_cards() else "events"
        self.status = f"loaded {len(as_list(as_dict(payload).get('cards')))} cards from {event_id}"
        self.last_error = ""
        return True

    def dispatch_key(self, key: str, source: TuiDataSource | None = None) -> None:
        if self.summary_edit is not None:
            self._dispatch_summary_edit_key(key, source)
            return
        if self.confirm is not None:
            self._dispatch_confirmation(key, source)
            return
        if self.filter_active:
            self._dispatch_filter_key(key)
            return
        if self.overlay == "inspector_detail":
            self._dispatch_inspector_detail_key(key)
            return
        if self.overlay == "hitl_diff":
            self._dispatch_hitl_diff_key(key)
            return
        if self.overlay == "context_card_detail":
            self._dispatch_context_card_detail_key(key)
            return
        if self.overlay == "auto_assembly_detail":
            self._dispatch_auto_assembly_detail_key(key)
            return
        if key in {"q", "ctrl-c"}:
            self.should_quit = True
        elif key == "?":
            self.overlay = None if self.overlay == "help" else "help"
        elif key == "/":
            self.filter_active = True
            self.overlay = "filter"
        elif (
            self.screen == "hitl"
            and self.has_usable_context_ide()
            and key in {"s", " ", "space"}
        ):
            self.add_selected_context_card("summary", source)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "f":
            self.add_selected_context_card("full", source)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key in {"o", "r"}:
            self.remove_selected_context_card(source)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "P":
            self.compile_context_draft(source)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "l":
            self.load_selected_memory_event_cards(source)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "enter":
            self.request_action("release_context")
        elif (
            self.screen == "hitl"
            and self.has_usable_context_ide()
            and key in {"n", "]", "right"}
        ):
            self._move_context_collection(1)
        elif (
            self.screen == "hitl"
            and self.has_usable_context_ide()
            and key in {"z", "[", "left"}
        ):
            self._move_context_collection(-1)
        elif (
            self.screen == "hitl"
            and self.has_usable_context_ide()
            and key in {"j", "down"}
        ):
            self._move_hitl_primary(1)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key in {"k", "up"}:
            self._move_hitl_primary(-1)
        elif (
            self.screen == "hitl"
            and self.has_usable_context_ide()
            and key in {"pagedown", "ctrl-f"}
        ):
            self._move_hitl_primary(HITL_BLOCK_PAGE_SIZE)
        elif (
            self.screen == "hitl"
            and self.has_usable_context_ide()
            and key in {"pageup", "ctrl-b"}
        ):
            self._move_hitl_primary(-HITL_BLOCK_PAGE_SIZE)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "J":
            self._move_memory_event(1)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "K":
            self._move_memory_event(-1)
        elif self.screen == "hitl" and self.has_usable_context_ide() and key == "e":
            if self.active_hitl_focus() == "events":
                self.load_selected_memory_event_cards(source)
            else:
                self.open_context_card_detail_overlay()
        elif self.screen == "hitl" and self.has_read_only_auto_assembly() and key in {"j", "down"}:
            self._move_auto_assembly_row(1)
        elif self.screen == "hitl" and self.has_read_only_auto_assembly() and key in {"k", "up"}:
            self._move_auto_assembly_row(-1)
        elif self.screen == "hitl" and self.has_read_only_auto_assembly() and key in {"e", "enter"}:
            self.open_auto_assembly_detail_overlay()
        elif self.screen == "hitl" and self.has_read_only_auto_assembly() and key == "p":
            self.screen = "inspector"
            self.inspector_view = "payload"
            self.status = "payload preview"
        elif self.screen == "hitl" and self.has_read_only_auto_assembly() and key == "l":
            self.status = "auto assembly debug details are in ctxpress logs"
        elif self.screen == "hitl" and key in {" ", "space"}:
            self.cycle_selected_depth(source)
        elif self.screen == "hitl" and key in {"f", "s", "v", "m", "t"}:
            self.set_selected_depth(
                {"f": "full", "s": "summary", "v": "preview", "m": "metadata", "t": "stub"}[key],
                source,
            )
        elif self.screen == "hitl" and key == "o":
            self.toggle_selected_omit(source)
        elif self.screen == "hitl" and key == "p":
            self.toggle_selected_pin()
        elif self.screen == "hitl" and key == "r":
            self.reset_selected_block()
        elif self.screen == "hitl" and key == "P":
            self.preview_draft(source)
        elif self.screen == "hitl" and key == "E":
            self.start_summary_edit()
        elif self.screen == "hitl" and key == "C":
            self.request_action("confirm_candidate")
        elif self.screen == "hitl" and key == "R":
            self.request_action("reject_candidate")
        elif self.screen == "hitl" and key == "S":
            self.request_action("stage_plan")
        elif self.screen == "hitl" and key == "W":
            self.request_action("save_recipe")
        elif self.screen == "hitl" and key == "A":
            self.request_action("apply_staged_plan")
        elif self.screen == "hitl" and key == "D":
            self.request_action("discard_staged_plan")
        elif self.screen == "hitl" and key == "e":
            self.toggle_selected_expansion()
        elif self.screen == "hitl" and key == "d":
            self.open_hitl_diff_overlay()
        elif (
            self.screen == "inspector" and self.inspector_view == "blocks" and key in {"e", "enter"}
        ):
            self.toggle_selected_inspector_block_expansion()
        elif (
            self.screen == "inspector"
            and self.inspector_view == "pipeline"
            and key in {"e", "enter"}
        ):
            self.toggle_selected_pipeline_node_expansion()
        elif (
            self.screen == "inspector"
            and self.inspector_view == "blocks"
            and key in {"g", "m", "t"}
        ):
            self.open_inspector_detail_overlay({"g": "gist", "m": "messages", "t": "tree"}[key])
        elif self.screen == "inspector" and (
            (self.inspector_view in {"payload", "raw"} and key == "enter")
            or (self.inspector_view == "raw" and key == "f")
        ):
            self.open_inspector_raw_overlay()
        elif (
            self.screen == "inspector"
            and self.inspector_view == "payload"
            and key
            in {
                "f",
                "o",
            }
        ):
            self.inspector_payload_view = {
                "f": "forwarded",
                "o": "original",
            }[key]
        elif (
            self.screen == "inspector"
            and self.inspector_view == "payload_diff"
            and key
            in {
                "e",
                "enter",
            }
        ):
            self.toggle_payload_diff_expansion()
        elif key == "e" and self.screen in {"overview", "inspector"}:
            self.toggle_selected_turn_expansion()
        elif key == "v":
            self.overlay = None if self.overlay == "view" else "view"
        elif key == "c":
            self.overlay = None if self.overlay == "config" else "config"
        elif key in {"h", "H"}:
            self.toggle_hold_next(source)
        elif key in {"1", "o"}:
            self.screen = "overview"
        elif key in {"2", "i"}:
            self.screen = "inspector"
        elif key == "3":
            self.screen = "hitl"
        elif key == "tab":
            self._next_screen()
        elif key in {"j", "down"} and self.screen == "hitl":
            self._move_block(1)
        elif key in {"k", "up"} and self.screen == "hitl":
            self._move_block(-1)
        elif key in {"pagedown", "ctrl-f"} and self.screen == "hitl":
            self._move_block(HITL_BLOCK_PAGE_SIZE)
        elif key in {"pageup", "ctrl-b"} and self.screen == "hitl":
            self._move_block(-HITL_BLOCK_PAGE_SIZE)
        elif (
            key in {"j", "down"} and self.screen == "inspector" and self.inspector_view == "blocks"
        ):
            self._move_inspector_block(1)
        elif key in {"k", "up"} and self.screen == "inspector" and self.inspector_view == "blocks":
            self._move_inspector_block(-1)
        elif (
            key in {"j", "down"}
            and self.screen == "inspector"
            and self.inspector_view == "pipeline"
        ):
            self._move_pipeline_node(1)
        elif (
            key in {"k", "up"} and self.screen == "inspector" and self.inspector_view == "pipeline"
        ):
            self._move_pipeline_node(-1)
        elif key == "n" and self.screen == "inspector" and self.inspector_view == "pipeline":
            self._move_pipeline_node(PIPELINE_TREE_PAGE_SIZE)
        elif key == "N" and self.screen == "inspector" and self.inspector_view == "pipeline":
            self._move_pipeline_node(-PIPELINE_TREE_PAGE_SIZE)
        elif (
            key in {"j", "down"}
            and self.screen == "inspector"
            and self.inspector_view == "payload_diff"
        ):
            self._move_payload_diff_row(1)
        elif (
            key in {"k", "up"}
            and self.screen == "inspector"
            and self.inspector_view == "payload_diff"
        ):
            self._move_payload_diff_row(-1)
        elif key in {".", "]"} and self.screen in {"overview", "inspector"}:
            self._move_turn(1)
        elif key in {",", "["} and self.screen in {"overview", "inspector"}:
            self._move_turn(-1)
        elif key in {"j", "down"}:
            self._move_request(1)
        elif key in {"k", "up"}:
            self._move_request(-1)
        elif key == "J":
            self._move_block(1)
        elif key == "K":
            self._move_block(-1)
        elif key == "w":
            self.inspector_view = "wire"
            self.screen = "inspector"
        elif key == "b":
            self.inspector_view = "blocks"
            self.screen = "inspector"
        elif key == "r":
            self.inspector_view = "rewrite"
            self.screen = "inspector"
        elif key in {"f", "a"}:
            self.inspector_view = "payload"
            self.inspector_payload_view = "forwarded"
            self.screen = "inspector"
        elif key == "d" and self.screen == "inspector":
            self.inspector_view = "payload_diff"
            self.screen = "inspector"
        elif key == "p" and self.screen == "inspector":
            self.inspector_view = "pipeline"
            self.screen = "inspector"
        elif key == "enter":
            self.request_action("release")
        elif key == "u":
            self.request_action("use_auto")
        elif key == "x":
            self.request_action("fallback_transparent")
        elif key == "esc":
            self.overlay = None

    def toggle_hold_next(self, source: TuiDataSource | None = None) -> bool:
        if source is None:
            current = str(as_dict(self.snapshot_data.get("hold_next")).get("status") or "")
            status = "disarmed" if current == "armed" else "armed"
            self.snapshot_data["hold_next"] = {"status": status, "scope": "global"}
            self.status = f"HITL hold-next {status}"
            return True
        try:
            result = source.perform_action("toggle_hold_next", self)
        except Exception as exc:
            self.status = f"hold-next failed: {exc}"
            self.last_error = str(exc)
            return False
        status = str(result.get("status") or "unknown")
        self.snapshot_data["hold_next"] = {
            "status": status,
            "scope": result.get("scope") or "global",
        }
        self.status = f"HITL hold-next {status}"
        self.last_error = ""
        return status in {"armed", "disarmed"}

    def cycle_selected_depth(self, source: TuiDataSource | None = None) -> None:
        block = self.selected_hitl_block()
        current = self.effective_block_depth(block)
        available = [depth for depth in DEPTH_CYCLE if depth in _available_depths(block)]
        if not available:
            available = ["full"]
        next_depth = (
            available[(available.index(current) + 1) % len(available)]
            if current in available
            else available[0]
        )
        self.set_selected_depth(next_depth, source)

    def set_selected_depth(self, depth: str, source: TuiDataSource | None = None) -> bool:
        if depth not in EDITABLE_DEPTHS:
            self._reject_hitl_action(depth, "depth_unavailable")
            return False
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        atom_ids = _resolved_atom_ids(block)
        draft = self.ensure_hitl_draft()
        if not block_id or draft is None:
            self._reject_hitl_action(depth, "no_block")
            return False
        if depth == "omit":
            return self._set_selected_omit(source)
        if bool(block.get("protected")) and depth != "full":
            self._reject_hitl_action(depth, "protected_atom")
            return False
        if depth not in _available_depths(block):
            self._reject_hitl_action(depth, _unavailable_depth_code(block, depth))
            return False
        for atom_id in atom_ids:
            base = draft.base_depth_by_block.get(atom_id, _base_depth(block))
            draft.omitted_blocks.discard(atom_id)
            if depth == base:
                draft.depth_overrides.pop(atom_id, None)
            else:
                draft.depth_overrides[atom_id] = depth
        draft.last_error = ""
        draft.rejected_action = None
        draft.last_preview = None
        self.status = f"{block_id} depth={depth} atoms={len(atom_ids)}"
        return True

    def toggle_selected_pin(self) -> bool:
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        atom_ids = _resolved_atom_ids(block)
        draft = self.ensure_hitl_draft()
        if not block_id or draft is None:
            return False
        if any(atom_id in draft.omitted_blocks for atom_id in atom_ids):
            self._reject_hitl_action("pin", "block_omitted")
            return False
        if all(atom_id in draft.pinned_blocks for atom_id in atom_ids):
            for atom_id in atom_ids:
                draft.pinned_blocks.discard(atom_id)
            self.status = f"{block_id} unpinned"
        else:
            for atom_id in atom_ids:
                draft.pinned_blocks.add(atom_id)
                draft.depth_overrides.pop(atom_id, None)
            self.status = f"{block_id} pinned atoms={len(atom_ids)}"
        draft.last_error = ""
        draft.rejected_action = None
        draft.last_preview = None
        return True

    def toggle_selected_omit(self, source: TuiDataSource | None = None) -> bool:
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        atom_ids = _resolved_atom_ids(block)
        draft = self.ensure_hitl_draft()
        if not block_id or draft is None:
            return False
        if atom_ids and all(atom_id in draft.omitted_blocks for atom_id in atom_ids):
            for atom_id in atom_ids:
                draft.omitted_blocks.discard(atom_id)
            draft.last_error = ""
            draft.rejected_action = None
            draft.last_preview = None
            self.status = f"{block_id} restored"
            return True
        return self._set_selected_omit(source)

    def reset_selected_block(self) -> bool:
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        atom_ids = _resolved_atom_ids(block)
        draft = self.ensure_hitl_draft()
        if not block_id or draft is None:
            return False
        for atom_id in atom_ids:
            draft.depth_overrides.pop(atom_id, None)
            draft.omitted_blocks.discard(atom_id)
            if atom_id in draft.base_pinned_blocks:
                draft.pinned_blocks.add(atom_id)
            else:
                draft.pinned_blocks.discard(atom_id)
        draft.last_error = ""
        draft.rejected_action = None
        draft.last_preview = None
        self.status = f"{block_id} reset atoms={len(atom_ids)}"
        return True

    def toggle_selected_expansion(self, *, force: bool = False, collapse: bool = False) -> bool:
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        if not block_id or not as_list(block.get("children")):
            return False
        if collapse:
            self.expanded_hitl_blocks.discard(block_id)
        elif force:
            self.expanded_hitl_blocks.add(block_id)
        elif block_id in self.expanded_hitl_blocks:
            self.expanded_hitl_blocks.remove(block_id)
        else:
            self.expanded_hitl_blocks.add(block_id)
        self._clamp_selection()
        state = "expanded" if block_id in self.expanded_hitl_blocks else "collapsed"
        self.status = f"{block_id} {state}"
        return True

    def toggle_selected_context_card_expansion(
        self, *, force: bool = False, collapse: bool = False
    ) -> bool:
        card = self.selected_context_card()
        card_id = str(card.get("card_id") or "")
        if not card_id:
            return False
        if collapse:
            self.expanded_context_cards.discard(card_id)
        elif force:
            self.expanded_context_cards.add(card_id)
        elif card_id in self.expanded_context_cards:
            self.expanded_context_cards.remove(card_id)
        else:
            self.expanded_context_cards.add(card_id)
        state = "expanded" if card_id in self.expanded_context_cards else "collapsed"
        self.status = f"{card_id} {state}"
        return True

    def open_context_card_detail_overlay(self) -> bool:
        card = self.selected_context_card()
        card_id = str(card.get("card_id") or "")
        if not card_id:
            return False
        if not str(card.get("text_full") or card.get("text_preview") or card.get("title") or ""):
            self.status = f"{card_id} has no expandable detail"
            return False
        self.context_card_overlay = ContextCardDetailOverlay(card_id=card_id)
        self.expanded_context_cards.add(card_id)
        self.overlay = "context_card_detail"
        self.status = f"{card_id} full detail"
        return True

    def auto_assembly_view(self) -> JsonDict:
        return _auto_assembly_view(self.snapshot_data)

    def auto_assembly_rows(self) -> list[JsonDict]:
        return [as_dict(row) for row in as_list(self.auto_assembly_view().get("focus_rows"))]

    def has_read_only_auto_assembly(self) -> bool:
        if as_dict(self.snapshot_data.get("hitl_review")):
            return False
        return bool(as_list(self.auto_assembly_view().get("sections")))

    def selected_auto_assembly_row(self) -> JsonDict:
        rows = self.auto_assembly_rows()
        if not rows:
            return {}
        return rows[min(self.selected_auto_assembly_index, len(rows) - 1)]

    def open_auto_assembly_detail_overlay(self) -> bool:
        row = self.selected_auto_assembly_row()
        row_key = str(row.get("row_key") or "")
        if not row_key:
            return False
        self.auto_assembly_detail_overlay = AutoAssemblyDetailOverlay(row_key=row_key)
        self.overlay = "auto_assembly_detail"
        self.status = f"{row_key} detail"
        return True

    def toggle_selected_inspector_block_expansion(
        self, *, force: bool = False, collapse: bool = False
    ) -> bool:
        block = self.selected_inspector_block()
        block_id = _block_id(block)
        if not block_id:
            return False
        if collapse:
            self.expanded_inspector_blocks.discard(block_id)
        elif force:
            self.expanded_inspector_blocks.add(block_id)
        elif block_id in self.expanded_inspector_blocks:
            self.expanded_inspector_blocks.remove(block_id)
        else:
            self.expanded_inspector_blocks.add(block_id)
        state = "expanded" if block_id in self.expanded_inspector_blocks else "collapsed"
        self.status = f"{block_id} {state}"
        return True

    def _move_payload_diff_row(self, delta: int) -> None:
        count = _payload_diff_row_count(as_dict(self.snapshot_data.get("inspector")))
        self.selected_payload_diff_index = clamp_index(
            self.selected_payload_diff_index + delta,
            count,
        )

    def toggle_payload_diff_expansion(self) -> bool:
        count = _payload_diff_row_count(as_dict(self.snapshot_data.get("inspector")))
        if count <= 0:
            self.status = "payload diff has no rows"
            return False
        self.selected_payload_diff_index = clamp_index(self.selected_payload_diff_index, count)
        index = self.selected_payload_diff_index
        if index in self.expanded_payload_diff_rows:
            self.expanded_payload_diff_rows.remove(index)
            state = "collapsed"
        else:
            self.expanded_payload_diff_rows.add(index)
            state = "expanded"
        self.status = f"payload diff row {index + 1} {state}"
        return True

    def toggle_selected_pipeline_node_expansion(self) -> bool:
        node = self.selected_pipeline_node()
        node_id = str(node.get("node_id") or "")
        if not node_id or not bool(node.get("expandable")):
            self.status = "pipeline node has no children"
            return False
        if node_id in self.expanded_pipeline_nodes:
            self.expanded_pipeline_nodes.remove(node_id)
            state = "collapsed"
        else:
            self.expanded_pipeline_nodes.add(node_id)
            state = "expanded"
        self.selected_pipeline_node_index = clamp_index(
            self.selected_pipeline_node_index,
            len(self.pipeline_tree_nodes()),
        )
        self.status = f"{node_id} {state}"
        return True

    def open_inspector_detail_overlay(self, kind: str) -> bool:
        block = self.selected_inspector_block()
        block_id = _block_id(block)
        if not block_id or kind not in {"gist", "messages", "tree"}:
            return False
        if kind == "gist" and not str(block.get("gist") or ""):
            self.status = f"{block_id} has no gist"
            return False
        if kind == "messages" and not as_list(block.get("source_span_details")):
            self.status = f"{block_id} has no message details"
            return False
        if kind == "tree" and not any(
            as_list(as_dict(span).get("source_tree"))
            for span in as_list(block.get("source_span_details"))
        ):
            self.status = f"{block_id} has no source tree"
            return False
        self.inspector_detail_overlay = InspectorDetailOverlay(kind=kind, block_id=block_id)
        self.overlay = "inspector_detail"
        self.status = f"{block_id} full {kind}"
        return True

    def open_inspector_raw_overlay(self) -> bool:
        inspector = as_dict(self.snapshot_data.get("inspector"))
        request_id = str(inspector.get("request_id") or self.selected_request_id() or "raw")
        if inspector.get("raw_request") is None:
            self.status = f"{request_id} has no raw request"
            return False
        self.inspector_detail_overlay = InspectorDetailOverlay(kind="raw", block_id=request_id)
        self.overlay = "inspector_detail"
        self.status = f"{request_id} full raw"
        return True

    def toggle_selected_turn_expansion(self) -> bool:
        turns = self.visible_turns()
        if not turns:
            return False
        turn = as_dict(turns[clamp_index(self.selected_turn_index, len(turns))])
        node_id = _turn_node_id(turn)
        if not node_id or not as_list(turn.get("children")):
            return False
        if node_id in self.collapsed_turn_nodes:
            self.collapsed_turn_nodes.remove(node_id)
            self.status = f"{node_id} expanded"
        else:
            self.collapsed_turn_nodes.add(node_id)
            self.status = f"{node_id} collapsed"
        self._clamp_selection()
        return True

    def _dispatch_inspector_detail_key(self, key: str) -> None:
        detail = self.inspector_detail_overlay
        if detail is None:
            self.overlay = None
            return
        if key == "esc":
            self.inspector_detail_overlay = None
            self.overlay = None
        elif key in {"j", "down"}:
            detail.scroll += 1
        elif key in {"k", "up"}:
            detail.scroll = max(0, detail.scroll - 1)
        elif key in {"pagedown", "ctrl-f"}:
            detail.scroll += 8
        elif key in {"pageup", "ctrl-b"}:
            detail.scroll = max(0, detail.scroll - 8)
        elif key == "home":
            detail.scroll = 0
        elif key == "end":
            detail.scroll = 10_000

    def _dispatch_hitl_diff_key(self, key: str) -> None:
        detail = self.hitl_diff_overlay
        if detail is None:
            self.overlay = None
            return
        if key == "esc":
            self.hitl_diff_overlay = None
            self.overlay = None
        elif key in {"j", "down"}:
            detail.scroll += 1
        elif key in {"k", "up"}:
            detail.scroll = max(0, detail.scroll - 1)
        elif key in {"pagedown", "ctrl-f"}:
            detail.scroll += 8
        elif key in {"pageup", "ctrl-b"}:
            detail.scroll = max(0, detail.scroll - 8)
        elif key == "home":
            detail.scroll = 0
        elif key == "end":
            detail.scroll = 10_000

    def _dispatch_context_card_detail_key(self, key: str) -> None:
        detail = self.context_card_overlay
        if detail is None:
            self.overlay = None
            return
        if key == "esc":
            self.expanded_context_cards.discard(detail.card_id)
            self.context_card_overlay = None
            self.overlay = None
        elif key in {"j", "down"}:
            detail.scroll += 1
        elif key in {"k", "up"}:
            detail.scroll = max(0, detail.scroll - 1)
        elif key in {"pagedown", "ctrl-f"}:
            detail.scroll += 8
        elif key in {"pageup", "ctrl-b"}:
            detail.scroll = max(0, detail.scroll - 8)
        elif key == "home":
            detail.scroll = 0
        elif key == "end":
            detail.scroll = 10_000

    def _dispatch_auto_assembly_detail_key(self, key: str) -> None:
        detail = self.auto_assembly_detail_overlay
        if detail is None:
            self.overlay = None
            return
        if key in {"esc", "escape", "q", "enter"}:
            self.auto_assembly_detail_overlay = None
            self.overlay = None
        elif key in {"j", "down"}:
            detail.scroll += 1
        elif key in {"k", "up"}:
            detail.scroll = max(0, detail.scroll - 1)
        elif key in {"pagedown", "ctrl-f"}:
            detail.scroll += 8
        elif key in {"pageup", "ctrl-b"}:
            detail.scroll = max(0, detail.scroll - 8)
        elif key == "home":
            detail.scroll = 0
        elif key == "end":
            detail.scroll = 10_000

    def open_hitl_diff_overlay(self) -> bool:
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        if not block_id:
            self.status = "no block selected"
            return False
        before_depth = self.base_block_depth(block)
        after_depth = self.effective_block_depth(block)
        if before_depth == after_depth:
            self.status = f"{block_id} unchanged"
            return False
        self.hitl_diff_overlay = HitlDiffOverlay(block_id=block_id)
        self.overlay = "hitl_diff"
        self.status = f"{block_id} full diff"
        return True

    def base_block_depth(self, block: JsonDict) -> str:
        draft = self.active_draft()
        atom_ids = _resolved_atom_ids(block)
        if draft is not None and atom_ids:
            depths = {
                draft.base_depth_by_block.get(atom_id, _base_depth(block)) for atom_id in atom_ids
            }
            if len(depths) == 1:
                return next(iter(depths))
            return "mixed"
        return _base_depth(block)

    def hitl_block_flags(self, block: JsonDict) -> str:
        draft = self.active_draft()
        if draft is None:
            return "-"
        atom_ids = _resolved_atom_ids(block)
        dirty = any(
            atom_id in draft.depth_overrides or atom_id in draft.omitted_blocks
            for atom_id in atom_ids
        )
        pinned = any(atom_id in draft.pinned_blocks for atom_id in atom_ids)
        omitted = any(atom_id in draft.omitted_blocks for atom_id in atom_ids)
        flags = ""
        if dirty:
            flags += "*"
        if pinned:
            flags += "P"
        if omitted:
            flags += "O"
        return flags or "-"

    def preview_draft(self, source: TuiDataSource | None = None) -> bool:
        draft = self.ensure_hitl_draft()
        if draft is None:
            return False
        if source is None:
            draft.last_preview = {
                "status": "local",
                "estimated_tokens_saved": -self.draft_token_delta(),
            }
            self.status = "draft preview local"
            return True
        try:
            result = source.preview_draft(draft.request_id, self.draft_body())
        except Exception as exc:
            draft.last_error = str(exc)
            self.last_error = str(exc)
            self.status = f"preview failed: {exc}"
            return False
        draft.last_preview = result
        draft.last_error = ""
        self.status = f"preview: {result.get('status', 'ok')}"
        return True

    def request_action(self, action: str) -> None:
        labels = {
            "release": "Release held request",
            "release_context": "Release compiled context",
            "use_auto": "Use auto recipe",
            "fallback_transparent": "Fallback transparent",
            "confirm_candidate": "Confirm semantic candidate",
            "reject_candidate": "Reject semantic candidate",
            "save_recipe": "Save recipe",
            "stage_plan": "Stage plan",
            "apply_staged_plan": "Apply staged plan",
            "discard_staged_plan": "Discard staged plan",
        }
        self.confirm = ConfirmOverlay(
            action=action,
            title=labels.get(action, action),
            message="Press y to confirm or Esc to cancel.",
        )
        self.overlay = "confirm"

    def _dispatch_confirmation(self, key: str, source: TuiDataSource | None) -> None:
        if key in {"esc", "n"}:
            self.status = f"cancelled {self.confirm.action}" if self.confirm else "cancelled"
            self.confirm = None
            self.overlay = None
            return
        if key != "y":
            return
        action = self.confirm.action if self.confirm else ""
        self.confirm = None
        self.overlay = None
        if source is None:
            self.status = f"confirmed {action}"
            return
        try:
            result = source.perform_action(action, self)
        except Exception as exc:
            self.status = f"{action} failed: {exc}"
            self.last_error = str(exc)
            return
        if action == "release" and result.get("status") == "released":
            request_id = self.selected_request_id()
            if request_id:
                self.hitl_drafts.pop(request_id, None)
        if action == "apply_staged_plan" and result.get("status") == "released":
            request_id = self.selected_request_id()
            if request_id:
                self.hitl_drafts.pop(request_id, None)
        self.status = f"{action}: {result.get('status', 'ok')}"

    def start_summary_edit(self) -> bool:
        request_id = self.selected_request_id()
        detail = as_dict(self.snapshot_data.get("block_detail"))
        selected = self.selected_hitl_block()
        block_id = str(detail.get("block_id") or _block_id(selected))
        content_hash = str(detail.get("content_hash") or selected.get("content_hash") or "")
        atom_ids = [
            str(atom_id)
            for atom_id in (
                as_list(detail.get("resolved_atom_ids"))
                or as_list(selected.get("resolved_atom_ids"))
            )
            if str(atom_id)
        ]
        if not request_id or not block_id or not content_hash:
            self.status = "summary edit unavailable"
            return False
        artifacts = [as_dict(item) for item in as_list(detail.get("summary_artifacts"))]
        active = next((item for item in artifacts if item.get("status") == "active"), {})
        text = str(active.get("summary_text") or selected.get("gist") or detail.get("gist") or "")
        self.summary_edit = SummaryEditState(
            request_id=request_id,
            block_id=block_id,
            target_content_hash=content_hash,
            resolved_atom_ids=atom_ids,
            text=text,
        )
        self.overlay = "summary_edit"
        self.status = f"editing summary {block_id}"
        return True

    def selected_candidate(self) -> JsonDict:
        detail = as_dict(self.snapshot_data.get("block_detail"))
        for candidate in as_list(detail.get("semantic_candidates")):
            row = as_dict(candidate)
            if row.get("state") == "candidate":
                return row
        return {}

    def selected_staged_plan(self) -> JsonDict:
        review = as_dict(self.snapshot_data.get("hitl_review"))
        for plan in as_list(review.get("staged_plans")):
            row = as_dict(plan)
            if row.get("status") == "staged":
                return row
        return {}

    def _dispatch_summary_edit_key(self, key: str, source: TuiDataSource | None) -> None:
        edit = self.summary_edit
        if edit is None:
            return
        if key == "esc":
            self.summary_edit = None
            self.overlay = None
            self.status = "summary edit cancelled"
            return
        if key == "backspace":
            edit.text = edit.text[:-1]
            return
        if key == "enter":
            if source is None:
                self.status = "summary edit saved"
            else:
                try:
                    result = source.perform_action("edit_summary", self)
                    self.status = f"edit_summary: {result.get('status', 'ok')}"
                except Exception as exc:
                    self.status = f"edit_summary failed: {exc}"
                    self.last_error = str(exc)
                    return
            self.summary_edit = None
            self.overlay = None
            return
        if len(key) == 1 and key.isprintable():
            edit.text += key

    def _dispatch_filter_key(self, key: str) -> None:
        if key in {"enter", "esc"}:
            self.filter_active = False
            self.overlay = None
            self._clamp_selection()
            return
        if key == "backspace":
            self.filter_text = self.filter_text[:-1]
        elif len(key) == 1 and key.isprintable():
            self.filter_text += key
        self._clamp_selection()

    def _next_screen(self) -> None:
        order = ["overview", "inspector", "hitl"]
        index = order.index(self.screen) if self.screen in order else 0
        self.screen = order[(index + 1) % len(order)]

    def _move_request(self, delta: int) -> None:
        before = self.selected_request_index
        self.selected_request_index = clamp_index(
            self.selected_request_index + delta,
            len(self.visible_requests()),
        )
        if self.selected_request_index != before:
            self.selected_turn_index = 0
            self.selected_inspector_block_index = 0

    def _move_block(self, delta: int) -> None:
        self.selected_block_index = clamp_index(
            self.selected_block_index + delta,
            len(self.hitl_blocks()),
        )

    def _move_context_card(self, delta: int) -> None:
        if not self.visible_context_cards():
            self.status = self._hitl_no_primary_target_status()
            return
        self.selected_block_index = clamp_index(
            self.selected_block_index + delta,
            len(self.visible_context_cards()),
        )

    def _move_context_collection(self, delta: int) -> None:
        self.selected_context_collection_index = clamp_index(
            self.selected_context_collection_index + delta,
            len(self.context_collections()),
        )
        self.selected_block_index = 0
        self.hitl_focus = "cards" if self.visible_context_cards() else "auto"

    def _move_memory_event(self, delta: int) -> None:
        if not self.memory_events():
            self.status = self._hitl_no_primary_target_status()
            return
        self.selected_memory_event_index = clamp_index(
            self.selected_memory_event_index + delta,
            len(self.memory_events()),
        )
        self.hitl_focus = "events"

    def _move_hitl_primary(self, delta: int) -> None:
        focus = self.active_hitl_focus()
        if focus == "cards":
            self._move_context_card(delta)
            return
        if focus == "events":
            self._move_memory_event(delta)
            return
        if focus == "legacy":
            self._move_block(delta)
            return
        self.status = self._hitl_no_primary_target_status()

    def _move_auto_assembly_row(self, delta: int) -> None:
        self.selected_auto_assembly_index = clamp_index(
            self.selected_auto_assembly_index + delta,
            len(self.auto_assembly_rows()),
        )

    def _move_turn(self, delta: int) -> None:
        before = self.selected_turn_index
        self.selected_turn_index = clamp_index(
            self.selected_turn_index + delta,
            len(self.visible_turns()),
        )
        if self.selected_turn_index != before:
            self.selected_inspector_block_index = 0

    def _move_inspector_block(self, delta: int) -> None:
        self.selected_inspector_block_index = clamp_index(
            self.selected_inspector_block_index + delta,
            len(self.inspector_blocks()),
        )

    def _move_pipeline_node(self, delta: int) -> None:
        self.selected_pipeline_node_index = clamp_index(
            self.selected_pipeline_node_index + delta,
            len(self.pipeline_tree_nodes()),
        )

    def _clamp_selection(self) -> None:
        self.selected_request_index = clamp_index(
            self.selected_request_index, len(self.visible_requests())
        )
        self.selected_turn_index = clamp_index(self.selected_turn_index, len(self.visible_turns()))
        self.selected_context_collection_index = clamp_index(
            self.selected_context_collection_index,
            len(self.context_collections()),
        )
        self._select_first_non_empty_context_collection()
        self.selected_memory_event_index = clamp_index(
            self.selected_memory_event_index,
            len(self.memory_events()),
        )
        self.selected_auto_assembly_index = clamp_index(
            self.selected_auto_assembly_index,
            len(self.auto_assembly_rows()),
        )
        hitl_rows = (
            self.visible_context_cards() if self.has_usable_context_ide() else self.hitl_blocks()
        )
        self.selected_block_index = clamp_index(self.selected_block_index, len(hitl_rows))
        self.selected_inspector_block_index = clamp_index(
            self.selected_inspector_block_index, len(self.inspector_blocks())
        )
        self.selected_pipeline_node_index = clamp_index(
            self.selected_pipeline_node_index, len(self.pipeline_tree_nodes())
        )

    def _select_first_non_empty_context_collection(self) -> None:
        if not self.has_context_ide() or self.visible_context_cards():
            return
        cards = self.context_cards()
        if not cards:
            return
        collections = self.context_collections()
        for index, collection in enumerate(collections):
            collection_id = str(collection.get("collection_id") or "")
            if any(str(card.get("collection_id") or "") == collection_id for card in cards):
                self.selected_context_collection_index = index
                self.selected_block_index = 0
                return

    def _hitl_no_primary_target_status(self) -> str:
        context = as_dict(self.snapshot_data.get("hitl_context"))
        index_state = as_dict(context.get("memory_events_index_state")) or as_dict(
            context.get("memory_index")
        )
        reason = str(index_state.get("reason") or index_state.get("state") or "")
        if reason:
            return f"HITL memory unavailable: {reason}"
        if self.has_context_ide():
            return "no HITL context item available"
        return "no HITL block available"

    def _apply_context_draft(
        self,
        request_id: str,
        body: JsonDict,
        source: TuiDataSource | None,
        status: str,
    ) -> bool:
        try:
            result = (
                source.context_draft(request_id, body)
                if source is not None
                else _local_context_draft(as_dict(self.snapshot_data.get("hitl_context")), body)
            )
        except Exception as exc:
            self.status = f"context draft failed: {exc}"
            self.last_error = str(exc)
            return False
        self.snapshot_data["hitl_context"] = result
        self.status = status
        self.last_error = ""
        return True

    def _mark_memory_event_loaded(self, event_id: str, cards: list) -> None:
        context = dict(as_dict(self.snapshot_data.get("hitl_context")))
        events = []
        for row in as_list(context.get("memory_events")):
            event = dict(as_dict(row))
            if str(event.get("event_id") or "") == event_id:
                event["cards_loaded"] = True
                event["loaded_card_count"] = len(cards)
            events.append(event)
        if events:
            context["memory_events"] = events
            self.snapshot_data["hitl_context"] = context

    def _set_selected_omit(self, source: TuiDataSource | None) -> bool:
        block = self.selected_hitl_block()
        block_id = _block_id(block)
        atom_ids = _resolved_atom_ids(block)
        draft = self.ensure_hitl_draft()
        if not block_id or draft is None:
            return False
        if bool(block.get("protected")):
            self._reject_hitl_action("omit", "protected_atom")
            return False
        if "omit" not in _available_depths(block):
            self._reject_hitl_action("omit", "depth_unavailable")
            return False
        if source is not None:
            try:
                preview = source.preview_block_depth(
                    draft.request_id,
                    block_id,
                    from_depth=self.effective_block_depth(block),
                    to_depth="omit",
                )
            except Exception as exc:
                self._reject_hitl_action("omit", str(exc))
                return False
            preview_status = as_dict(preview.get("preview")).get("status")
            preview_code = as_dict(preview.get("preview")).get("code")
            if preview_status == "rejected" or preview_code:
                self._reject_hitl_action("omit", str(preview_code or preview_status))
                return False
        for atom_id in atom_ids:
            draft.omitted_blocks.add(atom_id)
            draft.depth_overrides.pop(atom_id, None)
            draft.pinned_blocks.discard(atom_id)
        draft.last_error = ""
        draft.rejected_action = None
        draft.last_preview = None
        self.status = f"{block_id} omitted atoms={len(atom_ids)}"
        return True

    def _reject_hitl_action(self, requested_depth: str, code: str) -> None:
        block = self.selected_hitl_block()
        draft = self.ensure_hitl_draft()
        rejected = {
            "block_id": _block_id(block),
            "requested_depth": requested_depth,
            "code": code,
        }
        if draft is not None:
            draft.rejected_action = rejected
            draft.last_error = code
        self.status = f"{requested_depth} rejected: {code}"

    def _effective_atom_depth(self, atom_id: str) -> str:
        draft = self.active_draft()
        if draft is not None:
            if atom_id in draft.omitted_blocks:
                return "omit"
            if atom_id in draft.pinned_blocks:
                return "full"
            if atom_id in draft.depth_overrides:
                return draft.depth_overrides[atom_id]
            if atom_id in draft.base_depth_by_block:
                return draft.base_depth_by_block[atom_id]
        for block in self.all_hitl_blocks():
            if _block_id(block) == atom_id:
                return _base_depth(block)
        return "full"


def _block_id(block: JsonDict | None) -> str:
    if not block:
        return ""
    return str(block.get("block_id") or "")


def _turn_node_id(turn: JsonDict | None) -> str:
    if not turn:
        return ""
    return str(turn.get("node_id") or turn.get("request_id") or turn.get("turn_id") or "")


def _flatten_turn_tree(
    nodes: list[JsonDict], collapsed: set[str], depth: int = 0
) -> list[JsonDict]:
    rows: list[JsonDict] = []
    for node in nodes:
        row = dict(as_dict(node))
        children = [as_dict(child) for child in as_list(row.get("children"))]
        row["tree_depth"] = depth
        row["has_child_turns"] = bool(children)
        rows.append(row)
        node_id = _turn_node_id(row)
        if children and node_id not in collapsed:
            rows.extend(_flatten_turn_tree(children, collapsed, depth + 1))
    return rows


def _base_depth(block: JsonDict) -> str:
    return str(block.get("selected_depth") or block.get("depth") or "full")


def _available_depths(block: JsonDict) -> set[str]:
    raw = as_list(block.get("available_depths"))
    if raw:
        return {str(depth) for depth in raw}
    metadata_depths = as_list(as_dict(block.get("metadata")).get("available_depths"))
    if metadata_depths:
        return {str(depth) for depth in metadata_depths}
    status = str(block.get("summary_status") or block.get("status") or "")
    depths = {"full", "preview", "metadata", "stub", "omit"}
    if status in {"ready", "summary_ready"}:
        depths.add("summary")
    return depths


def _context_card_depth_for_selection(card: JsonDict, representation: str | None) -> str:
    available = _available_depths(card)
    if representation in {"summary", "full"} and representation in available:
        return representation
    selected_depth = str(card.get("selected_depth") or "")
    if selected_depth in available:
        return selected_depth
    if str(card.get("kind") or "") == "segment" and "summary" in available:
        return "summary"
    if "full" in available:
        return "full"
    for depth in ("preview", "metadata", "stub", "summary"):
        if depth in available:
            return depth
    return "omit"


def _unavailable_depth_code(block: JsonDict, depth: str) -> str:
    if depth == "summary":
        status = str(block.get("summary_status") or block.get("status") or "")
        if status in {"summary_missing", "summary_stale", "summary_error", "summary_unavailable"}:
            return status
    return "depth_unavailable"


def _resolved_atom_ids(block: JsonDict) -> list[str]:
    atoms = as_list(block.get("resolved_atom_ids")) or as_list(block.get("atom_ids"))
    if atoms:
        return [str(atom_id) for atom_id in atoms if str(atom_id)]
    block_id = _block_id(block)
    return [block_id] if block_id else []


def _is_episode_block(block: JsonDict) -> bool:
    return str(block.get("block_type") or block.get("row_type") or "") == "episode"


def _depth_cost(costs: JsonDict, depth: str, fallback: object) -> int:
    value = costs.get(depth)
    if value is None and depth == "omit":
        return 0
    if value is None:
        value = costs.get("full", fallback)
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _auto_assembly_view(snapshot: Snapshot) -> JsonDict:
    inspector = as_dict(snapshot.get("inspector"))
    trace = as_dict(inspector.get("pipeline_trace"))
    assembly = as_dict(trace.get("assembly"))
    if not assembly:
        return {}
    retrieval = as_dict(trace.get("retrieval"))
    add_memory = as_dict(trace.get("add_memory"))
    memory = as_dict(trace.get("memory"))
    materialization = as_dict(trace.get("materialization"))
    composition = as_dict(inspector.get("composition"))
    budget = as_dict(assembly.get("budget"))
    items = [as_dict(item) for item in as_list(assembly.get("items"))]
    selected_items = [item for item in items if str(item.get("depth") or "") != "omit"]
    event_groups = _auto_memory_event_groups(selected_items, memory)
    selected_tokens = _sum_tokens(
        card for group in event_groups for card in as_list(group.get("cards"))
    )
    if not selected_tokens:
        selected_tokens = _safe_int(assembly.get("selected_tokens"))

    system_tokens = _safe_int(composition.get("system_tokens"))
    tool_tokens = _safe_int(composition.get("tool_definitions_tokens"))
    provider_tokens = _safe_int(budget.get("reserved_provider_tokens"))
    if not system_tokens and not tool_tokens and provider_tokens:
        system_tokens = provider_tokens
    recent_tokens = _safe_int(budget.get("reserved_recent_context_tokens")) or _safe_int(
        composition.get("history_messages_tokens")
    )
    current_tokens = _safe_int(budget.get("reserved_current_user_tokens")) or _safe_int(
        composition.get("current_message_tokens")
    )
    safety_tokens = _safe_int(budget.get("safety_margin_tokens"))
    compiled_tokens = _safe_int(materialization.get("token_estimate")) or (
        system_tokens + tool_tokens + recent_tokens + selected_tokens + current_tokens
    )
    context_window = (
        _safe_int(budget.get("context_window"))
        or _safe_int(composition.get("total_tokens"))
        or compiled_tokens
    )
    remaining_tokens = max(0, context_window - compiled_tokens)

    sections = [
        _auto_section(
            "system",
            "Provider / System",
            "fixed",
            system_tokens,
            "runtime, platform, policies",
            "payload.system",
        ),
        _auto_section(
            "tools",
            "Tools",
            "fixed",
            tool_tokens,
            "callable tool schemas",
            "payload.tools",
        ),
        _auto_section(
            "recent",
            "Recent Conversation",
            "kept",
            recent_tokens,
            "recent complete turns kept in context",
            "payload.messages",
        ),
        _auto_section(
            "memory",
            "CtxPress Memory Context",
            "selected" if selected_items else "empty",
            selected_tokens,
            _auto_memory_summary(event_groups, add_memory),
            "ctxpress_memory_context",
        ),
        _auto_section(
            "current",
            "Current User Turn",
            "fixed",
            current_tokens,
            "current request",
            "payload.current_user",
        ),
    ]
    if safety_tokens:
        sections.append(
            _auto_section(
                "safety",
                "Safety Margin",
                "reserved",
                safety_tokens,
                "reserved by ctxpress",
                "budget",
            )
        )
    sections = [
        section
        for section in sections
        if _safe_int(section.get("tokens")) or section["section_id"] == "memory"
    ]

    focus_rows: list[JsonDict] = []
    focus_rows.extend(sections)
    for group in event_groups:
        focus_rows.extend(as_dict(card) for card in as_list(group.get("cards")))

    return {
        "request_id": inspector.get("request_id") or trace.get("request_id"),
        "status": assembly.get("status") or materialization.get("status") or "unknown",
        "mode": assembly.get("mode") or "auto",
        "materialization_strategy": materialization.get("materialization_strategy")
        or assembly.get("materialization_strategy")
        or "unknown",
        "retrieval_status": retrieval.get("status"),
        "retrieved_event_count": retrieval.get("retrieved_event_count"),
        "retrieved_turn_count": retrieval.get("retrieved_turn_count"),
        "candidate_card_count": retrieval.get("candidate_card_count"),
        "add_memory": add_memory,
        "compiled_tokens": compiled_tokens,
        "context_window": context_window,
        "remaining_tokens": remaining_tokens,
        "selected_tokens": selected_tokens,
        "sections": sections,
        "event_groups": event_groups,
        "focus_rows": focus_rows,
    }


def _auto_section(
    section_id: str,
    label: str,
    state: str,
    token_count: int,
    summary: str,
    placement: str,
) -> JsonDict:
    return {
        "row_key": f"section:{section_id}",
        "row_type": "section",
        "section_id": section_id,
        "label": label,
        "state": state,
        "tokens": max(0, int(token_count)),
        "summary": summary,
        "placement": placement,
    }


def _auto_memory_event_groups(items: list[JsonDict], memory: JsonDict) -> list[JsonDict]:
    events = {
        str(event.get("event_id") or ""): as_dict(event)
        for event in as_list(memory.get("events"))
        if str(as_dict(event).get("event_id") or "")
    }
    groups: dict[str, JsonDict] = {}
    order: list[str] = []
    for item in items:
        event_id = _auto_item_event_id(item)
        if event_id not in groups:
            event = events.get(event_id, {})
            groups[event_id] = {
                "row_key": f"event:{event_id}",
                "event_id": event_id,
                "status": event.get("status") or "unknown",
                "summary": _auto_event_summary(event),
                "turn_count": len(as_list(event.get("turn_ids"))),
                "tokens": 0,
                "cards": [],
            }
            order.append(event_id)
        card = _auto_card_row(item, groups[event_id])
        groups[event_id]["tokens"] = _safe_int(groups[event_id].get("tokens")) + _safe_int(
            card.get("tokens")
        )
        as_list(groups[event_id].setdefault("cards", [])).append(card)
    return [groups[event_id] for event_id in order]


def _auto_card_row(item: JsonDict, group: JsonDict) -> JsonDict:
    card_id = str(item.get("card_id") or "")
    event_id = str(group.get("event_id") or "")
    backing_turn_ids = [str(turn_id) for turn_id in as_list(item.get("backing_turn_ids"))]
    source_refs = [str(ref) for ref in as_list(item.get("source_refs"))]
    preview = str(item.get("preview_text") or item.get("title") or item.get("reason") or "")
    return {
        "row_key": f"card:{card_id}",
        "row_type": "card",
        "card_id": card_id,
        "event_id": event_id,
        "event_summary": group.get("summary"),
        "card_kind": item.get("card_kind") or "card",
        "depth": item.get("depth") or "summary",
        "placement": item.get("placement") or "manifest",
        "tokens": _safe_int(item.get("token_cost")),
        "title": item.get("title") or card_id,
        "preview": preview,
        "reason": _friendly_auto_reason(str(item.get("reason") or "")),
        "source_refs": source_refs,
        "backing_turn_ids": backing_turn_ids,
        "path": _auto_card_path(event_id, backing_turn_ids, source_refs),
    }


def _auto_item_event_id(item: JsonDict) -> str:
    event_id = str(item.get("origin_event_id") or "")
    if event_id:
        return event_id
    card_id = str(item.get("card_id") or "")
    if card_id.startswith("event:"):
        return card_id.removeprefix("event:")
    return "unknown"


def _auto_event_summary(event: JsonDict) -> str:
    summary = as_dict(event.get("summary"))
    text = str(summary.get("text_preview") or summary.get("text") or "")
    if text:
        return _short(text, 96)
    return _short(str(event.get("event_id") or "MemoryEvent"), 96)


def _auto_memory_summary(event_groups: list[JsonDict], add_memory: JsonDict | None = None) -> str:
    card_count = sum(len(as_list(group.get("cards"))) for group in event_groups)
    event_count = len(event_groups)
    if not card_count:
        add_memory = as_dict(add_memory)
        already_visible = _safe_int(add_memory.get("rejected_already_visible_count"))
        coverage_rejected = _safe_int(add_memory.get("rejected_context_coverage_count"))
        low_relevance = _safe_int(add_memory.get("rejected_low_relevance_count"))
        if already_visible:
            return f"{already_visible} related cards already visible"
        if coverage_rejected:
            return f"{coverage_rejected} related cards skipped by coverage"
        if low_relevance:
            return f"{low_relevance} cards below relevance threshold"
        return "no memory cards selected"
    return f"{card_count} cards from {event_count} MemoryEvents"


def _auto_card_path(event_id: str, turn_ids: list[str], source_refs: list[str]) -> str:
    parts = [f"MemoryEvent {event_id}" if event_id and event_id != "unknown" else "MemoryEvent"]
    if turn_ids:
        parts.append("turn " + ", ".join(turn_ids[:2]))
    elif source_refs:
        parts.append("source " + ", ".join(source_refs[:1]))
    return " -> ".join(parts)


def _friendly_auto_reason(reason: str) -> str:
    lowered = reason.lower()
    if "downgrad" in lowered or "budget" in lowered:
        return "kept in the richest form that fits the token budget"
    if "protected" in lowered:
        return "already covered by protected recent context"
    if "selected" in lowered:
        return "selected as relevant memory for this request"
    return reason or "selected by auto assembly"


def _sum_tokens(rows) -> int:
    return sum(
        _safe_int(as_dict(row).get("tokens") or as_dict(row).get("token_cost")) for row in rows
    )


def _safe_int(value: object) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _event_node_detail(event: JsonDict) -> str:
    turn_count = len(as_list(event.get("turn_ids")))
    status = str(event.get("status") or "unknown")
    if status == "closed":
        facts = [as_dict(fact) for fact in as_list(event.get("facts"))]
        fact_text = f"facts={len(facts)}"
        fallback_count = _fallback_fact_count(facts)
        if fallback_count:
            fact_text = f"{fact_text} fallback={fallback_count}"
    else:
        turn_fact_count = sum(
            len(as_list(as_dict(turn).get("facts"))) for turn in as_list(event.get("turns"))
        )
        fact_text = f"turn_facts={turn_fact_count}"
    return f"{status} turns={turn_count} {fact_text} {event.get('event_id') or ''}".strip()


def _summary_node_detail(summary: JsonDict) -> str:
    if not summary:
        return "missing"
    keywords = as_list(summary.get("keywords"))
    status = str(summary.get("summary_status") or "unknown")
    return f"{status} keywords={len(keywords)}".strip()


def _boundary_node_detail(anchor: JsonDict) -> str:
    if not anchor:
        return "missing"
    turn_count = len(as_list(anchor.get("boundary_turn_ids")))
    return f"turns={turn_count} {anchor.get('boundary_anchor_id') or ''}".strip()


def _raw_context_node_detail(raw_context: JsonDict, fallback_turn_ids: list[str]) -> str:
    if not raw_context:
        return f"turns={len(fallback_turn_ids)} raw ref missing"
    turn_count = len(as_list(raw_context.get("canonical_turn_ids")) or fallback_turn_ids)
    ref_count = len(as_list(raw_context.get("source_refs")))
    return (
        f"turns={turn_count} refs={ref_count} {raw_context.get('raw_context_ref_id') or ''}".strip()
    )


def _fact_node_detail(fact: JsonDict) -> str:
    bits = [
        str(fact.get("fact_type") or "fact"),
        str(fact.get("status") or "unknown"),
    ]
    if _fact_is_fallback(fact):
        bits.append("fallback")
    score_bits = []
    if fact.get("confidence") is not None:
        score_bits.append(f"conf={fact.get('confidence')}")
    if fact.get("importance") is not None:
        score_bits.append(f"imp={fact.get('importance')}")
    if score_bits:
        bits.append(" ".join(score_bits))
    what = _short(str(fact.get("what") or ""), 80)
    if what:
        bits.append(what)
    return " ".join(bits)


def _fallback_fact_count(facts: list[JsonDict]) -> int:
    return sum(1 for fact in facts if _fact_is_fallback(fact))


def _fact_is_fallback(fact: JsonDict) -> bool:
    if fact.get("fallback") is True:
        return True
    if str(fact.get("consolidation") or "").strip().lower() == "fallback":
        return True
    rationale = str(fact.get("rationale") or "")
    return rationale.startswith("Fallback event consolidation")


def _turn_node_label(turn: JsonDict, index: int) -> str:
    raw_index = turn.get("turn_index")
    try:
        turn_index = int(raw_index)
    except (TypeError, ValueError):
        turn_index = index + 1
    return f"turn {turn_index}"


def _turn_node_detail(turn: JsonDict) -> str:
    bits = [str(turn.get("status") or "available")]
    topic = as_dict(turn.get("topic_signal"))
    topic_text = _short(str(topic.get("topic") or topic.get("topic_preview") or ""), 70)
    if topic_text:
        bits.append(f"topic={topic_text}")
    if turn.get("tool_outline_available"):
        bits.append("tools")
    fact_count = len(as_list(turn.get("facts")))
    if fact_count:
        bits.append(f"facts={fact_count}")
    summary = _short(str(turn.get("summary") or ""), 100)
    if summary:
        bits.append(summary)
    else:
        bits.append(str(turn.get("turn_id") or ""))
    return " ".join(bit for bit in bits if bit).strip()


def _turn_detail_nodes(
    expanded_nodes: set[str],
    parent_id: str,
    turn: JsonDict,
) -> list[JsonDict]:
    topic = as_dict(turn.get("topic_signal"))
    topic_node_id = f"{parent_id}:topic"
    topic_expanded = topic_node_id in expanded_nodes
    nodes: list[JsonDict] = [
        {
            "node_id": topic_node_id,
            "kind": "topic",
            "depth": 3,
            "expandable": bool(topic),
            "expanded": topic_expanded,
            "label": "topic",
            "detail": _topic_node_detail(topic),
        }
    ]
    if topic and topic_expanded:
        nodes.extend(_topic_detail_nodes(topic_node_id, topic))
    nodes.extend(_turn_fact_nodes(expanded_nodes, parent_id, as_list(turn.get("facts"))))
    rows = _compact_detail_rows(
        [
            ("summary", str(turn.get("summary") or "")),
            ("user", str(turn.get("user_text_preview") or "")),
            ("assistant", str(turn.get("assistant_text_preview") or "")),
            ("tool", str(turn.get("tool_outline_preview") or "")),
            ("request", str(turn.get("request_id") or "")),
            ("refs", ", ".join(str(item) for item in as_list(turn.get("source_refs")))),
            ("hash", str(turn.get("content_hash") or "")),
        ]
    )
    nodes.extend(
        {
            "node_id": f"{parent_id}:{key}",
            "kind": "detail",
            "depth": 3,
            "expandable": False,
            "expanded": False,
            "label": key,
            "detail": value,
        }
        for key, value in rows
    )
    return nodes


def _turn_fact_nodes(
    expanded_nodes: set[str],
    parent_id: str,
    facts: list[object],
) -> list[JsonDict]:
    if not facts:
        return []
    facts_node_id = f"{parent_id}:facts"
    facts_expanded = facts_node_id in expanded_nodes
    nodes: list[JsonDict] = [
        {
            "node_id": facts_node_id,
            "kind": "facts",
            "depth": 3,
            "expandable": bool(facts),
            "expanded": facts_expanded,
            "label": "facts",
            "detail": f"{len(facts)} turn facts",
        }
    ]
    if facts_expanded:
        for index, raw_fact in enumerate(facts):
            fact = as_dict(raw_fact)
            fact_id = str(fact.get("fact_id") or f"fact-{index + 1}")
            fact_node_id = f"{facts_node_id}:{fact_id}"
            fact_expanded = fact_node_id in expanded_nodes
            nodes.append(
                {
                    "node_id": fact_node_id,
                    "kind": "fact",
                    "depth": 4,
                    "expandable": True,
                    "expanded": fact_expanded,
                    "label": fact_id,
                    "detail": _fact_node_detail(fact),
                }
            )
            if fact_expanded:
                nodes.extend(_fact_detail_nodes(fact_node_id, fact, depth=5))
    return nodes


def _topic_node_detail(topic: JsonDict) -> str:
    if not topic:
        return "missing"
    keywords = as_list(topic.get("keywords"))
    text = _short(str(topic.get("topic") or topic.get("topic_preview") or ""), 90)
    bits = [text, f"keywords={len(keywords)}"]
    return " ".join(bit for bit in bits if bit).strip()


def _topic_detail_nodes(parent_id: str, topic: JsonDict) -> list[JsonDict]:
    rows = _compact_detail_rows(
        [
            ("topic", str(topic.get("topic") or topic.get("topic_preview") or "")),
            ("keywords", ", ".join(str(item) for item in as_list(topic.get("keywords")))),
            ("topic text", str(topic.get("topic_text") or topic.get("topic_text_preview") or "")),
            ("model", str(topic.get("extractor_model") or "")),
            ("prompt", str(topic.get("prompt_version") or "")),
            ("embedding", str(topic.get("embedding_ref") or "")),
            ("hash", str(topic.get("content_hash") or "")),
        ]
    )
    return [
        {
            "node_id": f"{parent_id}:{key}",
            "kind": "detail",
            "depth": 4,
            "expandable": False,
            "expanded": False,
            "label": key,
            "detail": value,
        }
        for key, value in rows
    ]


def _pipeline_asset_nodes(
    expanded_nodes: set[str],
    *,
    parent_id: str,
    asset_id: str,
    kind: str,
    label: str,
    detail: str,
    rows: list[tuple[str, str]],
) -> list[JsonDict]:
    node_id = f"{parent_id}:{asset_id}"
    expanded = node_id in expanded_nodes
    nodes: list[JsonDict] = [
        {
            "node_id": node_id,
            "kind": kind,
            "depth": 1,
            "expandable": bool(rows),
            "expanded": expanded,
            "label": label,
            "detail": detail,
        }
    ]
    if expanded:
        for key, value in rows:
            nodes.append(
                {
                    "node_id": f"{node_id}:{key}",
                    "kind": "detail",
                    "depth": 2,
                    "expandable": False,
                    "expanded": False,
                    "label": key,
                    "detail": value,
                }
            )
    return nodes


def _summary_detail_rows(summary: JsonDict) -> list[tuple[str, str]]:
    if not summary:
        return []
    return _compact_detail_rows(
        [
            ("text", str(summary.get("text") or summary.get("text_preview") or "")),
            ("keywords", ", ".join(str(item) for item in as_list(summary.get("keywords")))),
            ("model", str(summary.get("model") or "")),
        ]
    )


def _boundary_detail_rows(anchor: JsonDict) -> list[tuple[str, str]]:
    if not anchor:
        return []
    return _compact_detail_rows(
        [
            ("text", str(anchor.get("text") or anchor.get("text_preview") or "")),
            ("from", str(anchor.get("from_event_id") or "")),
            ("to", str(anchor.get("to_event_id") or "")),
            ("turns", ", ".join(str(item) for item in as_list(anchor.get("boundary_turn_ids")))),
            ("model", str(anchor.get("model") or "")),
            ("embedding", str(anchor.get("embedding_ref") or "")),
        ]
    )


def _raw_context_detail_rows(
    raw_context: JsonDict, fallback_turn_ids: list[str]
) -> list[tuple[str, str]]:
    if not raw_context and not fallback_turn_ids:
        return []
    turn_ids = as_list(raw_context.get("canonical_turn_ids")) or fallback_turn_ids
    return _compact_detail_rows(
        [
            ("turns", ", ".join(str(item) for item in turn_ids)),
            (
                "source refs",
                ", ".join(str(item) for item in as_list(raw_context.get("source_refs"))),
            ),
            ("atoms", ", ".join(str(item) for item in as_list(raw_context.get("atom_ids")))),
            ("payloads", ", ".join(str(item) for item in as_list(raw_context.get("payload_refs")))),
        ]
    )


def _fact_detail_nodes(parent_id: str, fact: JsonDict, *, depth: int = 3) -> list[JsonDict]:
    consolidation = str(fact.get("consolidation") or "")
    if not consolidation and _fact_is_fallback(fact):
        consolidation = "fallback"
    rows = _compact_detail_rows(
        [
            ("what", str(fact.get("what") or "")),
            (
                "triple",
                " ".join(
                    str(fact.get(key) or "")
                    for key in ("subject", "verb", "object")
                    if str(fact.get(key) or "")
                ),
            ),
            ("source", str(fact.get("source") or "")),
            ("consolidation", consolidation),
            ("turns", ", ".join(str(item) for item in as_list(fact.get("source_turn_ids")))),
            ("refs", ", ".join(str(item) for item in as_list(fact.get("source_refs")))),
            ("rationale", str(fact.get("rationale") or "")),
            ("hash", str(fact.get("content_hash") or "")),
        ]
    )
    return [
        {
            "node_id": f"{parent_id}:{key}",
            "kind": "detail",
            "depth": depth,
            "expandable": False,
            "expanded": False,
            "label": key,
            "detail": value,
        }
        for key, value in rows
    ]


def _compact_detail_rows(rows: list[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(key, _short(value, 220)) for key, value in rows if value.strip()]


def _short(value: str, limit: int) -> str:
    value = " ".join(value.split())
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)].rstrip() + "..."


def _action_body_for_state(action: str, state: TuiState) -> JsonDict:
    if action == "edit_summary":
        return state.summary_edit.body() if state.summary_edit is not None else {}
    if action == "release_context":
        return state.context_draft_body()
    request_id = state.selected_request_id()
    review = as_dict(state.snapshot_data.get("hitl_review"))
    draft = state.draft_body()
    if action == "save_recipe":
        return {
            **draft,
            "request_id": request_id,
            "name": f"TUI draft {request_id or ''}".strip(),
            "scope": "conversation",
            "source_plan_id": review.get("plan_id"),
        }
    if action == "stage_plan":
        return {**draft, "plan_id": review.get("plan_id")}
    return draft if action == "release" else {}


def _payload_diff_row_count(inspector: JsonDict) -> int:
    raw = inspector.get("raw_request")
    forwarded = as_dict(inspector.get("forwarded_payload_view")).get("payload")
    keys: list[str] = []
    seen: set[str] = set()
    for payload in (raw, forwarded):
        for key in _payload_wire_keys(payload):
            if key not in seen:
                seen.add(key)
                keys.append(key)
    return len(keys)


def _payload_wire_keys(payload: object) -> list[str]:
    if not isinstance(payload, dict):
        return []
    keys: list[str] = []
    if payload.get("system") is not None:
        keys.append("system")
    for index, _tool in enumerate(as_list(payload.get("tools"))):
        keys.append(f"tool:{index}")
    for index, _message in enumerate(as_list(payload.get("messages"))):
        keys.append(f"message:{index}")
    return keys


def _local_context_draft(context: JsonDict, body: JsonDict) -> JsonDict:
    updated = dict(context)
    draft = dict(as_dict(updated.get("draft")))
    selections = [dict(as_dict(item)) for item in as_list(draft.get("selections"))]
    selection = dict(as_dict(body.get("selection")))
    if selection:
        card_id = str(selection.get("card_id") or "")
        selection.setdefault("selection_id", f"sel:{card_id}")
        selection.setdefault("action", "add")
        selection.setdefault("created_at", 0.0)
        if selection.get("action") == "remove":
            selections = [item for item in selections if str(item.get("card_id")) != card_id]
        else:
            selections = [item for item in selections if str(item.get("card_id")) != card_id]
            selections.append(selection)
    draft["selections"] = selections
    updated["draft"] = draft
    selected = {str(item.get("card_id")) for item in selections}
    depth_by_card = {
        str(item.get("card_id")): str(item.get("depth") or item.get("representation") or "")
        for item in selections
    }
    cards = []
    for card in as_list(updated.get("available_cards")):
        card_row = dict(as_dict(card))
        card_id = str(card_row.get("card_id") or "")
        card_row["state"] = "loaded" if card_id in selected else "available"
        card_row["selected_depth"] = depth_by_card.get(card_id) or None
        cards.append(card_row)
    updated["available_cards"] = cards
    return updated


def _local_context_event_cards(context: JsonDict, event_id: str) -> JsonDict:
    payloads = as_dict(context.get("memory_event_card_payloads"))
    payload = as_dict(payloads.get(event_id))
    if payload:
        return payload
    cards = [
        as_dict(card)
        for card in as_list(context.get("available_cards"))
        if str(as_dict(as_dict(card).get("metadata")).get("origin_event_id") or "") == event_id
    ]
    return {
        "request_id": context.get("request_id"),
        "event_id": event_id,
        "index_state": "ready",
        "cards": cards,
        "card_collections": _context_collections_from_cards(cards),
        "cards_by_family": {},
    }


def _merge_context_event_cards(context: JsonDict, payload: JsonDict) -> JsonDict:
    updated = dict(context)
    existing = {
        str(as_dict(card).get("card_id") or ""): dict(as_dict(card))
        for card in as_list(updated.get("available_cards"))
    }
    for card in as_list(payload.get("cards")):
        row = dict(as_dict(card))
        card_id = str(row.get("card_id") or "")
        if card_id:
            existing[card_id] = row
    cards = sorted(
        existing.values(),
        key=lambda row: (
            str(as_dict(row.get("metadata")).get("origin_event_id") or ""),
            _collection_sort_key(str(row.get("collection_id") or "")),
            str(row.get("card_id") or ""),
        ),
    )
    updated["available_cards"] = cards
    updated["card_collections"] = _context_collections_from_cards(cards)
    return updated


def _context_collections_from_cards(cards: list[JsonDict]) -> list[JsonDict]:
    configs = (
        ("facts", "facts", "Facts"),
        ("summaries", "summaries", "Summaries"),
        ("tools", "tools", "Tools"),
        ("sources", "sources", "Sources"),
    )
    rows: list[JsonDict] = []
    for collection_id, kind, title in configs:
        selected = [
            as_dict(card)
            for card in cards
            if str(as_dict(card).get("collection_id") or "") == collection_id
        ]
        rows.append(
            {
                "collection_id": collection_id,
                "kind": kind,
                "title": title,
                "count": len(selected),
                "loaded_count": sum(1 for card in selected if card.get("state") == "loaded"),
                "issue_count": sum(
                    1
                    for card in selected
                    if str(card.get("summary_status") or "")
                    in {"extractive_fallback", "llm_failed"}
                    or bool(as_dict(card.get("metadata")).get("warning"))
                ),
                "total_tokens": sum(
                    int(card.get("tokens_summary") or card.get("tokens_full") or 0)
                    for card in selected
                ),
            }
        )
    return rows


def _collection_sort_key(collection_id: str) -> int:
    return {"facts": 0, "summaries": 1, "tools": 2, "sources": 3}.get(collection_id, 99)
