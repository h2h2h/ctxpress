"""Replacement-mode materializer for memory context assembly."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from ctxpress.assembly.materializer import AssemblyMaterialization, memory_manifest_sections
from ctxpress.assembly.models import AssemblyPlan, ProjectedCard
from ctxpress.blocks.model import Atom
from ctxpress.hitl.manifest import build_manifest_plan, render_manifest_text
from ctxpress.hitl.model import ManifestSection
from ctxpress.hitl.provider_graph import ProviderGraph, build_provider_graph
from ctxpress.observe.tokens import TokenCounter
from ctxpress.proxy.formats import get_format
from ctxpress.recipe.materializer import MaterializedPayload


class ReplacementMaterializationError(ValueError):
    """Raised when replacement assembly cannot produce a valid cheaper payload."""


def materialize_replacement_assembly_plan(
    *,
    raw_payload: dict,
    provider_format: str,
    model: str,
    atoms: list[Atom],
    plan: AssemblyPlan,
    cards: tuple[ProjectedCard, ...],
    counter: TokenCounter,
    store,
    mandatory_policy: Mapping[str, object] | None = None,
    extra_sections: tuple[ManifestSection, ...] = (),
    allow_no_token_savings: bool = False,
    max_token_growth: int = 0,
) -> AssemblyMaterialization:
    card_by_id = {card.card_id: card for card in cards}
    sections = [*extra_sections, *memory_manifest_sections(plan, card_by_id, counter, store)]
    graph = build_provider_graph(raw_payload, provider_format, atoms, model)
    manifest_plan = build_manifest_plan(sections, graph)
    manifest_plan = dataclasses.replace(manifest_plan, wrapper="ctxpress_memory_context")
    if manifest_plan.sections and manifest_plan.insertion == "none":
        raise ReplacementMaterializationError("no provider-safe memory context position")

    memory_text = render_manifest_text(manifest_plan) if manifest_plan.sections else ""
    policy = _normalized_policy(mandatory_policy)
    mandatory_payload, mandatory_indices = _replacement_payload(
        raw_payload,
        provider_format,
        graph,
        memory_text="",
        mandatory_policy=policy,
    )
    payload, materialized_indices = _replacement_payload(
        raw_payload,
        provider_format,
        graph,
        memory_text=memory_text,
        mandatory_policy=policy,
    )
    selected_card_ids = tuple(
        item.card_id for item in plan.items if item.depth != "omit" and item.card_id in card_by_id
    )

    raw_json = _stable_json(raw_payload)
    mandatory_json = _stable_json(mandatory_payload)
    payload_json = _stable_json(payload)
    original_tokens = counter.count_text(raw_json)
    mandatory_tokens = counter.count_text(mandatory_json)
    materialized_tokens = counter.count_text(payload_json)
    target_tokens = int(plan.budget.context_window or 0)
    if target_tokens > 0 and mandatory_tokens > target_tokens:
        raise ReplacementMaterializationError("mandatory_context_exceeds_target")
    if target_tokens > 0 and materialized_tokens > target_tokens:
        raise ReplacementMaterializationError("replacement_target_context_exceeded")
    token_growth = materialized_tokens - original_tokens
    no_token_savings_allowed = False
    if materialized_tokens >= original_tokens and not allow_no_token_savings:
        raise ReplacementMaterializationError("replacement_no_token_savings")
    if materialized_tokens >= original_tokens and allow_no_token_savings:
        if max_token_growth > 0 and token_growth > max_token_growth:
            raise ReplacementMaterializationError("replacement_token_growth_exceeded")
        no_token_savings_allowed = True

    raw_hash = _sha(raw_payload)
    payload_hash = _sha(payload)
    materialized = MaterializedPayload(
        materialized_payload_id="mat_" + _sha(
            {
                "request_id": plan.request_id,
                "plan_id": plan.plan_id,
                "strategy": "replacement",
                "payload_hash": payload_hash,
            }
        ),
        plan_id=plan.plan_id,
        request_id=plan.request_id,
        provider_format=provider_format,
        payload=payload,
        token_estimate=materialized_tokens,
        plan_hash="sha256:plan:" + _sha(plan.as_dict()),
        original_payload_hash="sha256:raw:" + raw_hash,
        materialized_payload_hash="sha256:mat:" + payload_hash,
        cache_prefix_hash=None,
        changed_paths=("/messages",),
        changed_blocks=selected_card_ids,
        omitted_refs=_omitted_message_refs(raw_payload, materialized_indices),
        diff_summary={
            "original_tokens": original_tokens,
            "mandatory_tokens": mandatory_tokens,
            "materialized_tokens": materialized_tokens,
            "target_context_tokens": target_tokens,
            "estimated_tokens_saved": original_tokens - materialized_tokens,
            "estimated_token_growth": max(0, token_growth),
        },
        validation={"status": "ok", "errors": []},
        fallback={"state": "none", "reason": None, "fallback_payload_hash": None},
        metadata={
            "assembly_mode": plan.mode,
            "generated_by": "auto_memory",
            "materialization_strategy": "replacement",
            "manifest_plan": manifest_plan.as_dict(),
            "assembly_plan": plan.as_dict(),
            "selected_card_ids": list(selected_card_ids),
            "extra_section_count": len(extra_sections),
            "no_token_savings_allowed": no_token_savings_allowed,
            "mandatory_policy": dict(policy),
            "mandatory_message_indices": list(mandatory_indices),
            "materialized_message_indices": list(materialized_indices),
            "provider_graph": graph.as_dict(),
            "card_lineage": _card_lineage(selected_card_ids, card_by_id),
        },
    )
    return AssemblyMaterialization(
        payload=payload,
        materialized_payload=materialized,
        selected_card_ids=selected_card_ids,
        manifest_plan=manifest_plan,
    )


def _replacement_payload(
    raw_payload: dict,
    provider_format: str,
    graph: ProviderGraph,
    *,
    memory_text: str,
    mandatory_policy: Mapping[str, object],
) -> tuple[dict, tuple[int, ...]]:
    messages = raw_payload.get("messages")
    if not isinstance(messages, list):
        raise ReplacementMaterializationError("provider payload has no messages list")
    current_user_index = graph.current_user_index
    if current_user_index is None:
        raise ReplacementMaterializationError("current_user_message_missing")
    if current_user_index >= len(messages):
        raise ReplacementMaterializationError("current_user_message_out_of_range")

    payload = copy.deepcopy(raw_payload)
    mandatory_indices = _mandatory_message_indices(
        messages,
        provider_format,
        graph,
        current_user_index=current_user_index,
        recent_complete_turns=int(mandatory_policy.get("recent_complete_turns") or 0),
    )
    memory_message = _memory_context_message(provider_format, memory_text) if memory_text else None
    before_current = [idx for idx in mandatory_indices if idx < current_user_index]
    at_or_after_current = [idx for idx in mandatory_indices if idx >= current_user_index]
    replacement_messages = [copy.deepcopy(messages[idx]) for idx in before_current]
    if memory_message is not None:
        replacement_messages.append(memory_message)
    replacement_messages.extend(copy.deepcopy(messages[idx]) for idx in at_or_after_current)
    payload["messages"] = replacement_messages
    materialized_indices = tuple((*before_current, *at_or_after_current))
    return payload, materialized_indices


def _mandatory_message_indices(
    messages: list,
    provider_format: str,
    graph: ProviderGraph,
    *,
    current_user_index: int,
    recent_complete_turns: int,
) -> tuple[int, ...]:
    indices: set[int] = set()
    indices.update(_provider_prompt_indices(messages, provider_format))
    indices.add(current_user_index)
    indices.update(_open_tool_chain_indices(graph, current_user_index, len(messages)))
    indices.update(_recent_complete_turn_indices(messages, graph, current_user_index, recent_complete_turns))
    return tuple(sorted(idx for idx in indices if 0 <= idx < len(messages)))


def _provider_prompt_indices(messages: list, provider_format: str) -> tuple[int, ...]:
    if provider_format != "openai-chat":
        return ()
    return tuple(
        index
        for index, message in enumerate(messages)
        if isinstance(message, dict) and message.get("role") in {"system", "developer"}
    )


def _open_tool_chain_indices(
    graph: ProviderGraph,
    current_user_index: int,
    message_count: int,
) -> tuple[int, ...]:
    indices: set[int] = set()
    for link in graph.tool_links:
        if link.complete:
            continue
        end = max(current_user_index, link.use_message_index)
        indices.update(range(link.use_message_index, min(end + 1, message_count)))
    return tuple(sorted(indices))


def _recent_complete_turn_indices(
    messages: list,
    graph: ProviderGraph,
    current_user_index: int,
    count: int,
) -> tuple[int, ...]:
    if count <= 0 or current_user_index <= 0:
        return ()
    selected: set[int] = set()
    end = current_user_index
    for start in range(current_user_index - 1, -1, -1):
        message = messages[start]
        if not _is_plain_user_message(message):
            continue
        if _is_complete_turn_slice(messages, graph, start, end):
            selected.update(range(start, end))
            count -= 1
            if count <= 0:
                break
        end = start
    return tuple(sorted(selected))


def _is_complete_turn_slice(
    messages: list,
    graph: ProviderGraph,
    start: int,
    end: int,
) -> bool:
    if start >= end:
        return False
    slice_indices = set(range(start, end))
    has_assistant = any(
        isinstance(messages[index], dict) and messages[index].get("role") == "assistant"
        for index in slice_indices
    )
    if not has_assistant:
        return False
    for link in graph.tool_links:
        result = link.result_message_index
        use_in = link.use_message_index in slice_indices
        result_in = result in slice_indices if result is not None else False
        if use_in != result_in:
            return False
        if use_in and not link.complete:
            return False
    return True


def _is_plain_user_message(message: Any) -> bool:
    if not isinstance(message, dict) or message.get("role") != "user":
        return False
    content = message.get("content")
    if not isinstance(content, list):
        return True
    return not any(
        isinstance(block, dict) and block.get("type") == "tool_result" for block in content
    )


def _memory_context_message(provider_format: str, memory_text: str) -> dict:
    fmt = get_format(provider_format)
    if fmt is None or not hasattr(fmt, "memory_context_message"):
        raise ReplacementMaterializationError(f"unsupported provider format {provider_format}")
    return fmt.memory_context_message(memory_text)


def _normalized_policy(policy: Mapping[str, object] | None) -> dict[str, object]:
    normalized = {"recent_complete_turns": 0}
    normalized.update(dict(policy or {}))
    normalized["recent_complete_turns"] = max(0, int(normalized.get("recent_complete_turns") or 0))
    return normalized


def _card_lineage(
    selected_card_ids: tuple[str, ...],
    card_by_id: dict[str, ProjectedCard],
) -> dict[str, dict[str, object]]:
    lineage: dict[str, dict[str, object]] = {}
    for card_id in selected_card_ids:
        card = card_by_id.get(card_id)
        if card is None:
            continue
        lineage[card_id] = {
            "card_kind": card.card_kind,
            "origin_event_id": card.origin_event_id,
            "source_refs": list(card.source_refs),
            "backing_turn_ids": list(card.backing_turn_ids),
            "full_text_ref": card.full_text_ref,
        }
    return lineage


def _omitted_message_refs(raw_payload: dict, materialized_indices: tuple[int, ...]) -> tuple[str, ...]:
    messages = raw_payload.get("messages")
    if not isinstance(messages, list):
        return ()
    kept = set(materialized_indices)
    return tuple(f"/messages/{index}" for index in range(len(messages)) if index not in kept)


def _stable_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def _sha(value: object) -> str:
    raw = value if isinstance(value, str) else _stable_json(value)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
