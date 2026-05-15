"""Deterministic MaterializedPayload wrapper for Recipe/AssemblyPlan apply."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
from collections.abc import Iterable
from dataclasses import dataclass, field

from ctxpress.blocks.model import Atom
from ctxpress.observe.sources import source_ref_id_for_path
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.apply import ApplyResult, RecipeApplyError, apply_recipe
from ctxpress.recipe.model import AssemblyPlan, AtomId, Recipe, RecipeCompat


@dataclass(frozen=True)
class MaterializedPayload:
    materialized_payload_id: str
    plan_id: str
    request_id: str
    provider_format: str
    payload: dict
    token_estimate: int
    plan_hash: str
    original_payload_hash: str
    materialized_payload_hash: str
    cache_prefix_hash: str | None
    changed_paths: tuple[str, ...] = ()
    changed_blocks: tuple[str, ...] = ()
    omitted_refs: tuple[str, ...] = ()
    diff_summary: dict[str, int] = field(default_factory=dict)
    validation: dict[str, object] = field(default_factory=dict)
    fallback: dict[str, object] = field(default_factory=dict)
    metadata: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "materialized_payload_id": self.materialized_payload_id,
            "plan_id": self.plan_id,
            "request_id": self.request_id,
            "provider_format": self.provider_format,
            "payload": self.payload,
            "token_estimate": self.token_estimate,
            "plan_hash": self.plan_hash,
            "original_payload_hash": self.original_payload_hash,
            "materialized_payload_hash": self.materialized_payload_hash,
            "cache_prefix_hash": self.cache_prefix_hash,
            "changed_paths": list(self.changed_paths),
            "changed_blocks": list(self.changed_blocks),
            "omitted_refs": list(self.omitted_refs),
            "diff_summary": dict(self.diff_summary),
            "validation": dict(self.validation),
            "fallback": dict(self.fallback),
            "metadata": dict(self.metadata),
        }


def materialize_plan_payload(
    raw_payload: dict,
    provider_format: str,
    atoms: list[Atom],
    plan: AssemblyPlan,
    counter: TokenCounter,
    summaries: dict[AtomId, str] | None = None,
) -> MaterializedPayload:
    compat = plan.recipe_compat or RecipeCompat.from_items(plan.items)
    return _materialize_payload(
        raw_payload,
        provider_format,
        atoms,
        plan.to_recipe(proposed_at=plan.created_at),
        counter,
        summaries=summaries,
        plan_id=plan.plan_id,
        plan_hash=_assembly_plan_hash(plan, compat),
        omitted_atom_ids=compat.omitted_atom_ids,
        metadata={
            "assembly_mode": plan.mode,
            "assembly_status": plan.status,
            "generated_by": plan.generated_by,
            "recipe_compat": compat.as_wire(),
        },
    )


def materialize_recipe_payload(
    raw_payload: dict,
    provider_format: str,
    atoms: list[Atom],
    recipe: Recipe,
    counter: TokenCounter,
    summaries: dict[AtomId, str] | None = None,
    *,
    plan_id: str | None = None,
    omitted_atom_ids: Iterable[AtomId] = (),
    metadata: dict[str, object] | None = None,
) -> MaterializedPayload:
    return _materialize_payload(
        raw_payload,
        provider_format,
        atoms,
        recipe,
        counter,
        summaries=summaries,
        plan_id=plan_id,
        omitted_atom_ids=tuple(recipe.omitted_atoms) or tuple(omitted_atom_ids),
        metadata=metadata,
    )


def validate_omit_payload_safety(
    raw_payload: dict,
    provider_format: str,
    atoms: list[Atom],
    omitted_atom_ids: Iterable[AtomId],
) -> tuple[str, ...]:
    """Validate native omit without mutating the original raw payload."""
    omitted = _validate_omitted_atoms(atoms, omitted_atom_ids)
    payload = copy.deepcopy(raw_payload)
    return _omit_atoms_from_payload(payload, provider_format, atoms, omitted)


def _materialize_payload(
    raw_payload: dict,
    provider_format: str,
    atoms: list[Atom],
    recipe: Recipe,
    counter: TokenCounter,
    summaries: dict[AtomId, str] | None = None,
    *,
    plan_id: str | None = None,
    plan_hash: str | None = None,
    omitted_atom_ids: Iterable[AtomId] = (),
    metadata: dict[str, object] | None = None,
) -> MaterializedPayload:
    plan_id = plan_id or recipe.recipe_id
    plan_hash = plan_hash or _recipe_hash(recipe)
    original_hash = _payload_hash(raw_payload, prefix="raw")
    summaries = summaries or {}
    try:
        omitted = _validate_omitted_atoms(atoms, omitted_atom_ids)
        result = apply_recipe(
            raw_payload,
            provider_format,
            atoms,
            recipe.block_levels,
            recipe.pinned_atoms,
            counter,
            summaries,
        )
        payload = result.rewritten
        omitted_paths = _omit_atoms_from_payload(payload, provider_format, atoms, omitted)
        mat_hash = _payload_hash(payload, prefix="mat")
        validation = {"status": "ok", "errors": []}
        fallback = {"state": "none", "reason": None, "fallback_payload_hash": None}
        changed_atom_ids = _dedupe_atom_ids((*result.changed_atoms, *omitted))
        changed_paths = _dedupe_strings((*_changed_paths(atoms, result), *omitted_paths))
        changed_blocks = tuple(str(atom_id) for atom_id in changed_atom_ids)
        omitted_refs = _dedupe_strings(
            (*_omitted_refs(atoms, result.changed_atoms), *_omitted_refs(atoms, omitted))
        )
        token_estimate = _token_estimate_after_omit(result, atoms, omitted)
        diff_summary = {
            "original_tokens": result.original_tokens,
            "materialized_tokens": token_estimate,
            "estimated_tokens_saved": result.original_tokens - token_estimate,
        }
    except RecipeApplyError as exc:
        payload = copy.deepcopy(raw_payload)
        mat_hash = original_hash.replace("raw:", "mat:", 1)
        validation = {"status": "fallback", "errors": [f"{exc.code}: {exc.message}"]}
        fallback = {
            "state": "fallback_transparent",
            "reason": exc.message,
            "fallback_payload_hash": original_hash,
        }
        changed_paths = ()
        changed_blocks = ()
        omitted_refs = ()
        token_estimate = sum(atom.tokens for atom in atoms)
        diff_summary = {
            "original_tokens": token_estimate,
            "materialized_tokens": token_estimate,
            "estimated_tokens_saved": 0,
        }

    materialized_id = (
        "mat_"
        + hashlib.sha256(f"{recipe.request_id}:{plan_hash}:{mat_hash}".encode()).hexdigest()[:16]
    )
    return MaterializedPayload(
        materialized_payload_id=materialized_id,
        plan_id=plan_id,
        request_id=recipe.request_id,
        provider_format=provider_format,
        payload=payload,
        token_estimate=token_estimate,
        plan_hash=plan_hash,
        original_payload_hash=original_hash,
        materialized_payload_hash=mat_hash,
        cache_prefix_hash=_cache_prefix_hash(payload),
        changed_paths=changed_paths,
        changed_blocks=changed_blocks,
        omitted_refs=omitted_refs,
        diff_summary=diff_summary,
        validation=validation,
        fallback=fallback,
        metadata={
            "deterministic": True,
            "llm_calls": 0,
            **(metadata or {}),
        },
    )


def _validate_omitted_atoms(
    atoms: list[Atom], omitted_atom_ids: Iterable[AtomId]
) -> tuple[AtomId, ...]:
    atom_by_id = {atom.atom_id: atom for atom in atoms}
    omitted = _dedupe_atom_ids(tuple(omitted_atom_ids))
    for atom_id in omitted:
        atom = atom_by_id.get(atom_id)
        if atom is None:
            raise RecipeApplyError("unknown_atom", f"omitted atom {atom_id} not found in turn")
        if atom.protected:
            raise RecipeApplyError(
                "protected_atom_omit",
                f"atom {atom_id} ({atom.kind}) is protected and cannot be omitted",
            )
    return omitted


def _omit_atoms_from_payload(
    payload: dict,
    provider_format: str,
    atoms: list[Atom],
    omitted_atom_ids: tuple[AtomId, ...],
) -> tuple[str, ...]:
    if not omitted_atom_ids:
        return ()
    if provider_format not in {"anthropic", "openai-chat"}:
        raise RecipeApplyError("omit_schema_uncertain", f"unsupported format: {provider_format}")

    messages = payload.get("messages")
    if not isinstance(messages, list):
        raise RecipeApplyError("omit_schema_uncertain", "payload has no messages list to omit from")

    omitted_set = set(omitted_atom_ids)
    paths: list[str] = []
    indices: list[int] = []
    for atom in atoms:
        if atom.atom_id not in omitted_set:
            continue
        for path in atom.json_paths:
            index = _exact_message_index(path)
            if index is None:
                raise RecipeApplyError(
                    "omit_schema_uncertain",
                    f"cannot omit atom {atom.atom_id} at {path}; only whole message paths are supported",
                )
            if index >= len(messages) or not isinstance(messages[index], dict):
                raise RecipeApplyError(
                    "omit_schema_uncertain",
                    f"json_path {path} not found as a message in payload",
                )
            paths.append(path)
            indices.append(index)

    for index in sorted(set(indices), reverse=True):
        del messages[index]
    _validate_tool_message_links(payload, provider_format)
    return tuple(paths)


def _exact_message_index(path: str) -> int | None:
    prefix = "/messages/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix) :]
    if not rest.isdigit():
        return None
    return int(rest)


def _validate_tool_message_links(payload: dict, provider_format: str) -> None:
    messages = payload.get("messages", [])
    if provider_format == "anthropic":
        seen_tool_uses: set[str] = set()
        for message in messages:
            if not isinstance(message, dict):
                continue
            content = message.get("content")
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("id"):
                    seen_tool_uses.add(str(block["id"]))
                if block.get("type") == "tool_result":
                    tool_use_id = block.get("tool_use_id")
                    if tool_use_id and str(tool_use_id) not in seen_tool_uses:
                        raise RecipeApplyError(
                            "omit_schema_uncertain",
                            f"tool_result {tool_use_id} would be orphaned by omit",
                        )
        return

    if provider_format == "openai-chat":
        seen_tool_calls: set[str] = set()
        for message in messages:
            if not isinstance(message, dict):
                continue
            tool_calls = message.get("tool_calls")
            if isinstance(tool_calls, list):
                for tool_call in tool_calls:
                    if isinstance(tool_call, dict) and tool_call.get("id"):
                        seen_tool_calls.add(str(tool_call["id"]))
            if message.get("role") == "tool":
                tool_call_id = message.get("tool_call_id")
                if tool_call_id and str(tool_call_id) not in seen_tool_calls:
                    raise RecipeApplyError(
                        "omit_schema_uncertain",
                        f"tool message {tool_call_id} would be orphaned by omit",
                    )


def _token_estimate_after_omit(
    result: ApplyResult,
    atoms: list[Atom],
    omitted_atom_ids: tuple[AtomId, ...],
) -> int:
    if not omitted_atom_ids:
        return result.rewritten_tokens
    atom_tokens = {atom.atom_id: atom.tokens for atom in atoms}
    rewritten_tokens = {diff.atom_id: diff.rewritten_tokens for diff in result.per_atom_diff}
    omitted_tokens = sum(
        rewritten_tokens.get(atom_id, atom_tokens.get(atom_id, 0)) for atom_id in omitted_atom_ids
    )
    return max(0, result.rewritten_tokens - omitted_tokens)


def _changed_paths(atoms: list[Atom], result: ApplyResult) -> tuple[str, ...]:
    changed = set(result.changed_atoms)
    paths: list[str] = []
    for atom in atoms:
        if atom.atom_id in changed:
            paths.extend(atom.json_paths)
    return tuple(paths)


def _omitted_refs(atoms: list[Atom], changed_atom_ids: list[AtomId]) -> tuple[str, ...]:
    changed = set(changed_atom_ids)
    refs = []
    for atom in atoms:
        if atom.atom_id not in changed:
            continue
        first_path = atom.json_paths[0] if atom.json_paths else "/"
        refs.append(source_ref_id_for_path(atom.request_id, first_path))
    return tuple(refs)


def _dedupe_atom_ids(atom_ids: Iterable[AtomId]) -> tuple[AtomId, ...]:
    result: list[AtomId] = []
    seen: set[AtomId] = set()
    for atom_id in atom_ids:
        if atom_id in seen:
            continue
        seen.add(atom_id)
        result.append(atom_id)
    return tuple(result)


def _dedupe_strings(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _assembly_plan_hash(plan: AssemblyPlan, compat: RecipeCompat) -> str:
    payload = {
        "plan_id": plan.plan_id,
        "request_id": plan.request_id,
        "base_request_id": plan.base_request_id,
        "mode": plan.mode,
        "status": plan.status,
        "generated_by": plan.generated_by,
        "items": [
            {
                "item_id": item.item_id,
                "block_id": item.block_id,
                "resolved_atom_ids": [str(atom_id) for atom_id in item.resolved_atom_ids],
                "depth": item.depth.value,
                "placement": item.placement,
                "pinned": item.pinned,
                "protected": item.protected,
                "token_estimate": item.token_estimate,
                "cache_risk": item.cache_risk,
                "rationale": item.rationale,
                "fallback_depth": item.fallback_depth.value,
            }
            for item in plan.items
        ],
        "recipe_compat": compat.as_wire(),
    }
    digest = hashlib.sha256(_stable_json(payload).encode()).hexdigest()[:24]
    return f"sha256:plan:{digest}"


def _recipe_hash(recipe: Recipe) -> str:
    payload = {
        "recipe_id": recipe.recipe_id,
        "request_id": recipe.request_id,
        "base_request_id": recipe.base_request_id,
        "block_levels": {str(k): v.name for k, v in sorted(recipe.block_levels.items())},
        "pinned_atoms": sorted(str(atom_id) for atom_id in recipe.pinned_atoms),
        "omitted_atoms": sorted(str(atom_id) for atom_id in recipe.omitted_atoms),
    }
    digest = hashlib.sha256(_stable_json(payload).encode()).hexdigest()[:24]
    return f"sha256:plan:{digest}"


def _payload_hash(payload: dict, *, prefix: str) -> str:
    digest = hashlib.sha256(_stable_json(payload).encode()).hexdigest()[:24]
    return f"sha256:{prefix}:{digest}"


def _cache_prefix_hash(payload: dict) -> str | None:
    if not payload:
        return None
    prefix = {}
    for key in ("model", "system", "tools"):
        if key in payload:
            prefix[key] = payload[key]
    if not prefix:
        return None
    digest = hashlib.sha256(_stable_json(prefix).encode()).hexdigest()[:24]
    return f"sha256:prefix:{digest}"


def _stable_json(value: object) -> str:
    return json.dumps(
        dataclasses.asdict(value) if dataclasses.is_dataclass(value) else value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
