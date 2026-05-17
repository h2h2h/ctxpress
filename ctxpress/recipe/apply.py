"""Pure-function recipe apply — rewrite a raw LLM payload according to block levels.

No I/O, no side effects.  Deep-copies the input payload so the original is never
mutated.  Raises ``RecipeApplyError`` on validation failures or uncertain schema.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from dataclasses import dataclass

from ctxpress.blocks.model import Atom
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId, Level


class RecipeApplyError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclass(frozen=True)
class AtomDiff:
    atom_id: AtomId
    level: Level
    original_tokens: int
    rewritten_tokens: int
    changed: bool


@dataclass(frozen=True)
class ApplyResult:
    rewritten: dict
    original_tokens: int
    rewritten_tokens: int
    estimated_tokens_saved: int
    changed_atoms: list[AtomId]
    per_atom_diff: list[AtomDiff]


def _stub_text(atom: Atom) -> str:
    return f"[ctxpress stub: atom={atom.atom_id}, tokens={atom.tokens}, hash={atom.content_hash}]"


def _preview_text(atom: Atom) -> str:
    return f"[ctxpress preview: atom={atom.atom_id}, tokens={atom.tokens}, hash={atom.content_hash}]\n{atom.summary_l1}"


def _metadata_text(atom: Atom) -> str:
    return f"[ctxpress metadata: atom={atom.atom_id}, kind={atom.kind}, tokens={atom.tokens}, hash={atom.content_hash}]"


def _summary_text(atom: Atom, summary_text: str) -> str:
    return (
        f"[ctxpress summary: atom={atom.atom_id}, tokens={atom.tokens}, "
        f"hash={atom.content_hash}]\n{summary_text}"
    )


def _replacement_text(atom: Atom, level: Level, summary_text: str | None = None) -> str:
    if level == Level.L2_SUMMARY:
        if summary_text is None:
            raise RecipeApplyError("missing_summary", f"L2 summary missing for atom {atom.atom_id}")
        return _summary_text(atom, summary_text)
    if level == Level.L4_STUB:
        return _stub_text(atom)
    if level == Level.L1_PREVIEW:
        return _preview_text(atom)
    return _metadata_text(atom)


def replacement_text_for_level(
    atom: Atom, level: Level, summary_text: str | None = None
) -> str:
    """Return the exact textual replacement used when applying a non-full level."""
    return _replacement_text(atom, level, summary_text)


def _tool_metadata_dict(atom: Atom, level: Level, summary_text: str | None = None) -> dict:
    base: dict = {
        "_ctxpress": True,
        "atom": atom.atom_id,
        "tokens": atom.tokens,
        "hash": atom.content_hash,
    }
    if level == Level.L0_METADATA:
        base["kind"] = str(atom.kind)
    elif level == Level.L1_PREVIEW:
        base["preview"] = atom.summary_l1
    elif level == Level.L2_SUMMARY:
        base["summary"] = summary_text or ""
    return base


def _resolve_json_path(payload: dict, path: str):
    if not path.startswith("/"):
        return None
    parts = path.strip("/").split("/")
    cur = payload
    for p in parts:
        if isinstance(cur, dict):
            if p not in cur:
                return None
            cur = cur[p]
        elif isinstance(cur, list):
            if not p.isdigit():
                return None
            idx = int(p)
            if idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return cur


def _rewrite_anthropic_msg(
    msg: dict,
    atom: Atom,
    level: Level,
    summary_text: str | None = None,
) -> None:
    role = msg.get("role", "")
    content = msg.get("content")

    if role == "assistant" and isinstance(content, list):
        has_tool_use = any(isinstance(b, dict) and b.get("type") == "tool_use" for b in content)
        if has_tool_use:
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use":
                    b["input"] = _tool_metadata_dict(atom, level, summary_text)
                elif b.get("type") == "text":
                    b["text"] = _replacement_text(atom, level, summary_text)
            return
        msg["content"] = [{"type": "text", "text": _replacement_text(atom, level, summary_text)}]
        return

    if role == "user" and isinstance(content, list):
        has_tool_result = any(
            isinstance(b, dict) and b.get("type") == "tool_result" for b in content
        )
        if has_tool_result:
            for b in content:
                if isinstance(b, dict) and b.get("type") == "tool_result":
                    b["content"] = _replacement_text(atom, level, summary_text)
            return
        msg["content"] = [{"type": "text", "text": _replacement_text(atom, level, summary_text)}]
        return

    if isinstance(content, str):
        msg["content"] = _replacement_text(atom, level, summary_text)
        return

    if content is None:
        msg["content"] = _replacement_text(atom, level, summary_text)
        return

    raise RecipeApplyError("schema_uncertain", f"cannot rewrite anthropic message with role={role}")


def _rewrite_openai_msg(
    msg: dict,
    atom: Atom,
    level: Level,
    summary_text: str | None = None,
) -> None:
    role = msg.get("role", "")
    content = msg.get("content")
    replacement = _replacement_text(atom, level, summary_text)

    if role == "assistant" and isinstance(msg.get("tool_calls"), list):
        for tc in msg["tool_calls"]:
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function")
            if not isinstance(fn, dict):
                continue
            fn["arguments"] = json.dumps(
                _tool_metadata_dict(atom, level, summary_text), ensure_ascii=False
            )
        if isinstance(content, str):
            msg["content"] = replacement
        elif isinstance(content, list):
            msg["content"] = _rewrite_openai_text_parts(content, replacement)
        return

    if role == "tool":
        msg["content"] = replacement
        return

    if isinstance(content, str):
        msg["content"] = replacement
        return

    if isinstance(content, list):
        msg["content"] = _rewrite_openai_text_parts(content, replacement)
        return

    if content is None and role == "assistant":
        return

    raise RecipeApplyError("schema_uncertain", f"cannot rewrite openai message with role={role}")


def _rewrite_openai_text_parts(content: list, replacement: str) -> list[dict]:
    text_types = {"text", "input_text", "output_text"}
    first_type = "text"
    saw_text = False
    for part in content:
        if isinstance(part, str):
            saw_text = True
            continue
        if not isinstance(part, dict):
            raise RecipeApplyError(
                "schema_uncertain", "cannot rewrite openai non-text content part"
            )
        part_type = part.get("type", "text")
        if part_type not in text_types or not isinstance(part.get("text"), str):
            raise RecipeApplyError(
                "schema_uncertain",
                f"cannot rewrite openai non-text content part type={part_type}",
            )
        if not saw_text:
            first_type = part_type
        saw_text = True
    if not saw_text:
        raise RecipeApplyError("schema_uncertain", "cannot rewrite empty openai content parts")
    return [{"type": first_type, "text": replacement}]


def apply_recipe(
    payload: dict,
    fmt_name: str,
    atoms: list[Atom],
    block_levels: dict[AtomId, Level],
    pinned_atoms: set[AtomId],
    counter: TokenCounter,
    summaries: Mapping[AtomId, str] | None = None,
) -> ApplyResult:
    atom_by_id: dict[AtomId, Atom] = {a.atom_id: a for a in atoms}
    all_ids = set(atom_by_id.keys())

    for aid in block_levels:
        if aid not in all_ids:
            raise RecipeApplyError("unknown_atom", f"atom {aid} not found in turn")

    for aid in pinned_atoms:
        if aid not in all_ids:
            raise RecipeApplyError("unknown_atom", f"pinned atom {aid} not found in turn")

    effective: dict[AtomId, Level] = dict(block_levels)
    for aid in pinned_atoms:
        effective[aid] = Level.L3_FULL

    summaries = summaries or {}
    for aid, lev in effective.items():
        if lev == Level.L2_SUMMARY:
            summary = summaries.get(aid)
            if summary is None or not summary.strip():
                raise RecipeApplyError("missing_summary", f"L2 summary missing for atom {aid}")

    for aid, lev in effective.items():
        atom = atom_by_id[aid]
        if atom.protected and lev != Level.L3_FULL:
            raise RecipeApplyError(
                "protected_atom",
                f"atom {aid} ({atom.kind}) is protected and cannot be downgraded",
            )

    rewritten = copy.deepcopy(payload)
    original_total = sum(a.tokens for a in atoms)
    changed: list[AtomId] = []
    diffs: list[AtomDiff] = []
    rewritten_total = 0

    for atom in atoms:
        lev = effective.get(atom.atom_id, Level.L3_FULL)
        if lev == Level.L3_FULL:
            rewritten_total += atom.tokens
            diffs.append(
                AtomDiff(
                    atom_id=atom.atom_id,
                    level=Level.L3_FULL,
                    original_tokens=atom.tokens,
                    rewritten_tokens=atom.tokens,
                    changed=False,
                )
            )
            continue

        changed.append(atom.atom_id)
        summary_text = summaries.get(atom.atom_id) if lev == Level.L2_SUMMARY else None
        repl_text = _replacement_text(atom, lev, summary_text)
        per_path_tokens = counter.count_text(repl_text)
        new_tokens = per_path_tokens * len(atom.json_paths)

        for jp in atom.json_paths:
            target = _resolve_json_path(rewritten, jp)
            if target is None:
                raise RecipeApplyError("schema_uncertain", f"json_path {jp} not found in payload")

            if fmt_name == "anthropic":
                if jp == "/system":
                    raise RecipeApplyError(
                        "protected_atom",
                        f"system atom {atom.atom_id} should be protected",
                    )
                if jp == "/tools":
                    raise RecipeApplyError(
                        "protected_atom",
                        f"tools atom {atom.atom_id} should be protected",
                    )
                if not isinstance(target, dict) or "role" not in target:
                    raise RecipeApplyError("schema_uncertain", f"expected message dict at {jp}")
                _rewrite_anthropic_msg(target, atom, lev, summary_text)

            elif fmt_name == "openai-chat":
                if jp == "/tools":
                    raise RecipeApplyError(
                        "protected_atom",
                        f"tools atom {atom.atom_id} should be protected",
                    )
                if jp.startswith("/messages/"):
                    if not isinstance(target, dict):
                        raise RecipeApplyError("schema_uncertain", f"expected message dict at {jp}")
                    _rewrite_openai_msg(target, atom, lev, summary_text)
                else:
                    raise RecipeApplyError("schema_uncertain", f"unexpected json_path {jp}")
            else:
                raise RecipeApplyError("schema_uncertain", f"unsupported format: {fmt_name}")

        diffs.append(
            AtomDiff(
                atom_id=atom.atom_id,
                level=lev,
                original_tokens=atom.tokens,
                rewritten_tokens=new_tokens,
                changed=True,
            )
        )
        rewritten_total += new_tokens

    return ApplyResult(
        rewritten=rewritten,
        original_tokens=original_total,
        rewritten_tokens=rewritten_total,
        estimated_tokens_saved=original_total - rewritten_total,
        changed_atoms=changed,
        per_atom_diff=diffs,
    )


def validate_operations(
    operations: list[dict],
    block_levels: dict[AtomId, Level],
) -> dict[AtomId, Level]:
    effective = dict(block_levels)
    for op in operations:
        op_type = op.get("op")
        if op_type not in ("SET_LEVEL",):
            raise RecipeApplyError(
                "unsupported_operation",
                f"operation {op_type} is not supported in Phase 2",
            )
        aid = AtomId(op.get("atom_id", ""))
        args = op.get("args", {})
        level_str = args.get("level", "")
        try:
            lev = Level[level_str]
        except (KeyError, ValueError):
            raise RecipeApplyError(
                "invalid_recipe", f"invalid level '{level_str}' in operation"
            ) from None
        if aid in effective and effective[aid] != lev:
            raise RecipeApplyError(
                "operation_conflict",
                f"operation SET_LEVEL for {aid} conflicts with block_levels",
            )
        effective[aid] = lev
    return effective
