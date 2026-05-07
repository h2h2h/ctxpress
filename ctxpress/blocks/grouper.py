"""Rule-based atomization of raw LLM request payloads into Atoms.

Public API: ``group_atoms(body, fmt_name, ...)`` dispatches to format-specific
helpers that walk the raw payload and emit a deterministic ``list[Atom]``.

No LLM calls, no payload mutation, no side effects.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence

from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId, Level

_AVAILABLE_LEVELS = frozenset({Level.L0_METADATA, Level.L1_PREVIEW, Level.L3_FULL, Level.L4_STUB})

_FILE_READ_NAMES = frozenset({"read", "read_file", "cat"})
_GREP_NAMES = frozenset({"grep", "rg", "ripgrep", "search", "search_files"})

_CLUSTER_MIN = 3
_SUMMARY_L1_MAX = 120


def group_atoms(
    body: dict,
    fmt_name: str,
    request_id: str,
    session_id: str,
    counter: TokenCounter,
    conversation_id: str | None = None,
) -> list[Atom]:
    if fmt_name == "anthropic":
        return _group_anthropic(body, request_id, session_id, counter, conversation_id)
    if fmt_name == "openai-chat":
        return _group_openai(body, request_id, session_id, counter, conversation_id)
    return []


def _content_hash(kind: str, content: str) -> str:
    normalized = json.dumps(
        {"k": kind, "c": content},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(normalized.encode()).hexdigest()[:24]


def _atom_id(request_id: str, kind: str, json_paths: Sequence[str], chash: str) -> AtomId:
    raw = f"{request_id}:{kind}:{':'.join(json_paths)}:{chash}"
    return AtomId("atom:" + hashlib.sha256(raw.encode()).hexdigest()[:16])


def _count_tokens(counter: TokenCounter, text: str) -> int:
    return counter.count_text(text) if text else 0


def _summary_l1(text: str) -> str:
    if len(text) <= _SUMMARY_L1_MAX:
        return text
    return text[:_SUMMARY_L1_MAX]


def _classify_tool_name(name: str) -> AtomKind | None:
    low = name.lower()
    if low in _FILE_READ_NAMES:
        return AtomKind.FILE_READ_CLUSTER
    if low in _GREP_NAMES:
        return AtomKind.GREP_CLUSTER
    return None


def _classify_tool_run(names: list[str]) -> AtomKind:
    if not names:
        return AtomKind.TOOL_USE_CLUSTER
    first_classified = _classify_tool_name(names[0])
    if first_classified is None:
        return AtomKind.TOOL_USE_CLUSTER
    for n in names[1:]:
        if _classify_tool_name(n) != first_classified:
            return AtomKind.TOOL_USE_CLUSTER
    return first_classified


def _make_atom(
    *,
    kind: AtomKind,
    position: int,
    content: str,
    json_paths: tuple[str, ...],
    request_id: str,
    session_id: str,
    conversation_id: str | None,
    counter: TokenCounter,
    protected: bool,
) -> Atom:
    chash = _content_hash(kind, content)
    aid = _atom_id(request_id, kind, json_paths, chash)
    tokens = _count_tokens(counter, content)
    return Atom(
        atom_id=aid,
        content_hash=chash,
        request_id=request_id,
        conversation_id=conversation_id,
        session_id=session_id,
        position=position,
        json_paths=json_paths,
        kind=kind,
        tokens=tokens,
        available_levels=_AVAILABLE_LEVELS,
        summary_l1=_summary_l1(content),
        raw_ref=RawRequestRef(request_id=request_id, json_paths=json_paths),
        protected=protected,
    )


def _extract_anthropic_block_text(block: dict) -> str:
    t = block.get("type", "text")
    if t == "text":
        return block.get("text", "")
    if t == "tool_use":
        name = block.get("name", "")
        inp = block.get("input")
        parts = [f"<tool_use:{name}>"]
        if inp is not None:
            parts.append(json.dumps(inp, ensure_ascii=False, sort_keys=True))
        return " ".join(parts)
    if t == "tool_result":
        inner = block.get("content", "")
        if isinstance(inner, str):
            return inner
        if isinstance(inner, list):
            parts = []
            for sub in inner:
                if isinstance(sub, dict):
                    parts.append(sub.get("text", ""))
                elif isinstance(sub, str):
                    parts.append(sub)
            return " ".join(parts)
        return str(inner)
    if t == "thinking":
        return block.get("thinking", "")
    return json.dumps(block, ensure_ascii=False, sort_keys=True)


def _extract_anthropic_msg_content(msg: dict) -> str:
    content = msg.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for blk in content:
            if isinstance(blk, str):
                parts.append(blk)
            elif isinstance(blk, dict):
                parts.append(_extract_anthropic_block_text(blk))
        return " ".join(parts)
    return ""


def _anthropic_system_text(system: object) -> str:
    if isinstance(system, str):
        return system
    if isinstance(system, list):
        parts = []
        for blk in system:
            if isinstance(blk, dict):
                parts.append(blk.get("text", ""))
            elif isinstance(blk, str):
                parts.append(blk)
        return "\n".join(parts)
    return ""


def _last_user_msg_index(messages: list[dict], user_role: str) -> int:
    for i in range(len(messages) - 1, -1, -1):
        m = messages[i]
        if isinstance(m, dict) and m.get("role") == user_role:
            return i
    return -1


_ToolEntry = tuple[int, dict, list[str]]


def _flush_tool_run(
    entries: list[_ToolEntry],
    atoms: list[Atom],
    pos: int,
    request_id: str,
    session_id: str,
    conversation_id: str | None,
    counter: TokenCounter,
    extract_fn,
) -> int:
    if not entries:
        return pos

    all_names = [n for _, _, names in entries for n in names]
    tool_call_count = sum(len(names) for _, msg, names in entries if msg.get("role") == "assistant")
    if not tool_call_count:
        tool_call_count = len(entries)

    if tool_call_count >= _CLUSTER_MIN:
        cluster_kind = _classify_tool_run(all_names)
    else:
        cluster_kind = AtomKind.TOOL_USE_CLUSTER

    if tool_call_count >= _CLUSTER_MIN:
        combined = " ".join(extract_fn(msg) for _, msg, _ in entries)
        json_paths = tuple(f"/messages/{idx}" for idx, _, _ in entries)
        atoms.append(
            _make_atom(
                kind=cluster_kind,
                position=pos,
                content=combined,
                json_paths=json_paths,
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=False,
            )
        )
        return pos + 1
    for j, (idx, msg, _) in enumerate(entries):
        atoms.append(
            _make_atom(
                kind=AtomKind.TOOL_USE_CLUSTER,
                position=pos + j,
                content=extract_fn(msg),
                json_paths=(f"/messages/{idx}",),
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=False,
            )
        )
    return pos + len(entries)


def _group_anthropic(
    body: dict,
    request_id: str,
    session_id: str,
    counter: TokenCounter,
    conversation_id: str | None,
) -> list[Atom]:
    atoms: list[Atom] = []
    pos = 0

    system = body.get("system")
    if system is not None:
        sys_text = _anthropic_system_text(system)
        atoms.append(
            _make_atom(
                kind=AtomKind.SYSTEM_PROMPT,
                position=pos,
                content=sys_text,
                json_paths=("/system",),
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=True,
            )
        )
        pos += 1

    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        tools_text = json.dumps(tools, ensure_ascii=False, sort_keys=True)
        atoms.append(
            _make_atom(
                kind=AtomKind.TOOLS_DEF,
                position=pos,
                content=tools_text,
                json_paths=("/tools",),
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=True,
            )
        )
        pos += 1

    messages = body.get("messages", [])
    if not isinstance(messages, list):
        return atoms

    last_user_idx = _last_user_msg_index(messages, "user")

    tool_use_by_id: dict[str, dict] = {}
    for m in messages:
        if m.get("role") == "assistant" and isinstance(m.get("content"), list):
            for blk in m["content"]:
                if isinstance(blk, dict) and blk.get("type") == "tool_use":
                    tid = blk.get("id", "")
                    if tid:
                        tool_use_by_id[tid] = blk

    pending: list[_ToolEntry] = []

    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role", "")
        content = msg.get("content", "")

        if i == last_user_idx:
            pos = _flush_tool_run(
                pending,
                atoms,
                pos,
                request_id,
                session_id,
                conversation_id,
                counter,
                _extract_anthropic_msg_content,
            )
            pending.clear()
            c_text = _extract_anthropic_msg_content(msg)
            atoms.append(
                _make_atom(
                    kind=AtomKind.USER_MSG,
                    position=pos,
                    content=c_text,
                    json_paths=(f"/messages/{i}",),
                    request_id=request_id,
                    session_id=session_id,
                    conversation_id=conversation_id,
                    counter=counter,
                    protected=True,
                )
            )
            pos += 1
            continue

        if role == "assistant" and isinstance(content, list):
            tool_uses = [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]
            if tool_uses:
                names = [b.get("name", "") for b in tool_uses]
                pending.append((i, msg, names))
                continue

        if role == "user" and isinstance(content, list):
            tool_results = [
                b for b in content if isinstance(b, dict) and b.get("type") == "tool_result"
            ]
            if tool_results:
                names = []
                for tr in tool_results:
                    tid = tr.get("tool_use_id", "")
                    tu = tool_use_by_id.get(tid, {})
                    names.append(tu.get("name", ""))
                pending.append((i, msg, names))
                continue

        pos = _flush_tool_run(
            pending,
            atoms,
            pos,
            request_id,
            session_id,
            conversation_id,
            counter,
            _extract_anthropic_msg_content,
        )
        pending.clear()

        atom_kind = AtomKind.USER_MSG if role == "user" else AtomKind.ASSISTANT_MSG
        c_text = _extract_anthropic_msg_content(msg)
        atoms.append(
            _make_atom(
                kind=atom_kind,
                position=pos,
                content=c_text,
                json_paths=(f"/messages/{i}",),
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=False,
            )
        )
        pos += 1

    _flush_tool_run(
        pending,
        atoms,
        pos,
        request_id,
        session_id,
        conversation_id,
        counter,
        _extract_anthropic_msg_content,
    )

    return atoms


def _openai_msg_text(msg: dict) -> str:
    parts: list[str] = []
    content = msg.get("content")
    if isinstance(content, str) and content:
        parts.append(content)
    elif isinstance(content, list):
        for blk in content:
            if isinstance(blk, dict):
                parts.append(blk.get("text", ""))
            elif isinstance(blk, str):
                parts.append(blk)
    tool_calls = msg.get("tool_calls")
    if isinstance(tool_calls, list):
        for tc in tool_calls:
            if isinstance(tc, dict):
                fn = tc.get("function", {})
                if isinstance(fn, dict):
                    name = fn.get("name", "")
                    args = fn.get("arguments", "")
                    if name:
                        parts.append(f"<tool_call:{name}>")
                    if args:
                        parts.append(args)
    return " ".join(p for p in parts if p)


def _group_openai(
    body: dict,
    request_id: str,
    session_id: str,
    counter: TokenCounter,
    conversation_id: str | None,
) -> list[Atom]:
    atoms: list[Atom] = []
    pos = 0

    messages = body.get("messages", [])
    if not isinstance(messages, list):
        return atoms

    tools = body.get("tools")
    if isinstance(tools, list) and tools:
        tools_text = json.dumps(tools, ensure_ascii=False, sort_keys=True)
        atoms.append(
            _make_atom(
                kind=AtomKind.TOOLS_DEF,
                position=pos,
                content=tools_text,
                json_paths=("/tools",),
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=True,
            )
        )
        pos += 1

    tool_call_names: dict[str, str] = {}
    for msg in messages:
        if not isinstance(msg, dict):
            continue
        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if isinstance(tc, dict):
                    tc_id = tc.get("id", "")
                    fn = tc.get("function", {})
                    name = fn.get("name", "") if isinstance(fn, dict) else ""
                    if tc_id:
                        tool_call_names[tc_id] = name

    last_user_idx = _last_user_msg_index(messages, "user")

    pending: list[_ToolEntry] = []

    for i, msg in enumerate(messages):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role", "")

        if role == "system":
            content = msg.get("content", "")
            if isinstance(content, list):
                parts = []
                for blk in content:
                    if isinstance(blk, dict):
                        parts.append(blk.get("text", ""))
                content = " ".join(parts)
            elif not isinstance(content, str):
                content = str(content)
            atoms.append(
                _make_atom(
                    kind=AtomKind.SYSTEM_PROMPT,
                    position=pos,
                    content=content,
                    json_paths=(f"/messages/{i}",),
                    request_id=request_id,
                    session_id=session_id,
                    conversation_id=conversation_id,
                    counter=counter,
                    protected=True,
                )
            )
            pos += 1
            continue

        if i == last_user_idx:
            pos = _flush_tool_run(
                pending,
                atoms,
                pos,
                request_id,
                session_id,
                conversation_id,
                counter,
                _openai_msg_text,
            )
            pending.clear()
            atoms.append(
                _make_atom(
                    kind=AtomKind.USER_MSG,
                    position=pos,
                    content=_openai_msg_text(msg),
                    json_paths=(f"/messages/{i}",),
                    request_id=request_id,
                    session_id=session_id,
                    conversation_id=conversation_id,
                    counter=counter,
                    protected=True,
                )
            )
            pos += 1
            continue

        if role == "assistant" and isinstance(msg.get("tool_calls"), list):
            tool_calls = msg["tool_calls"]
            names = []
            for tc in tool_calls:
                if isinstance(tc, dict):
                    fn = tc.get("function", {})
                    if isinstance(fn, dict):
                        names.append(fn.get("name", ""))
            pending.append((i, msg, names))
            continue

        if role == "tool":
            tc_id = msg.get("tool_call_id", "")
            tool_name = tool_call_names.get(tc_id, "")
            pending.append((i, msg, [tool_name] if tool_name else []))
            continue

        pos = _flush_tool_run(
            pending,
            atoms,
            pos,
            request_id,
            session_id,
            conversation_id,
            counter,
            _openai_msg_text,
        )
        pending.clear()

        atom_kind = AtomKind.USER_MSG if role == "user" else AtomKind.ASSISTANT_MSG
        atoms.append(
            _make_atom(
                kind=atom_kind,
                position=pos,
                content=_openai_msg_text(msg),
                json_paths=(f"/messages/{i}",),
                request_id=request_id,
                session_id=session_id,
                conversation_id=conversation_id,
                counter=counter,
                protected=False,
            )
        )
        pos += 1

    _flush_tool_run(
        pending,
        atoms,
        pos,
        request_id,
        session_id,
        conversation_id,
        counter,
        _openai_msg_text,
    )

    return atoms
