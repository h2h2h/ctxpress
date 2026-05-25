"""Conversation lineage helpers for memory construction.

Sub-agent delegation is represented by normal provider traffic: the parent
assistant calls a ``task`` tool, and the child agent starts a separate session
whose first user message is the task prompt.  The memory layer uses this helper
to keep those child sessions out of the top-level MemoryEvent stream.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SubagentLineageEdge:
    parent_session_id: str
    child_session_id: str
    parent_request_id: str
    child_content_key: str
    prompt_preview: str = ""


def subagent_child_session_ids(store) -> set[str]:
    """Return session ids that are children of ``task`` delegations."""

    return {edge.child_session_id for edge in subagent_lineage_edges(store)}


def subagent_lineage_edges(store) -> tuple[SubagentLineageEdge, ...]:
    if not _store_supports_lineage_scan(store):
        return ()

    from ctxpress.proxy.formats.detector import get_format
    from ctxpress.proxy.session import classify_request, extract_task_lineage_details

    session_groups: dict[str, list[dict[str, object]]] = {}
    session_raws: dict[str, list[dict[str, object]]] = {}

    for session in store.list_sessions() or ():
        session_id = str(getattr(session, "session_id", "") or "")
        if not session_id:
            continue
        turns = list(getattr(session, "turns", ()) or ())
        if not turns:
            continue
        latest_raw = _raw_for_turn(store, turns[-1])
        fmt_name = str(getattr(session, "format", "") or "")
        model = str(getattr(session, "model", "") or "")
        request_kind = "unknown"
        content_key = ""
        fmt = get_format(fmt_name)
        if isinstance(latest_raw, dict) and fmt is not None:
            request_kind, content_key = classify_request(latest_raw, fmt)
        if request_kind in {"main", "auxiliary"} and content_key:
            group_key = f"{content_key}:{model}:{fmt_name}"
        else:
            group_key = f"__sid__{session_id}"
        session_groups.setdefault(group_key, []).append(
            {
                "session_id": session_id,
                "request_kind": request_kind,
                "content_key": content_key,
                "model": model,
                "fmt": fmt_name,
            }
        )

        raws: list[dict[str, object]] = []
        previous_turn = None
        for turn in turns:
            raw = _raw_for_turn(store, turn)
            if isinstance(raw, dict):
                parent_turn = previous_turn or turn
                raws.append(
                    {
                        "request_id": str(getattr(turn, "request_id", "") or ""),
                        "parent_request_id": str(
                            getattr(parent_turn, "request_id", "") or ""
                        ),
                        "raw": raw,
                    }
                )
            previous_turn = turn
        if raws:
            session_raws[session_id] = raws

    child_candidates: dict[str, set[str]] = {}
    for group_key, members in session_groups.items():
        for member in members:
            if member["request_kind"] in {"main", "auxiliary"}:
                child_candidates.setdefault(str(member["content_key"]), set()).add(group_key)

    edges: dict[tuple[str, str, str], SubagentLineageEdge] = {}
    for parent_group_key, members in session_groups.items():
        for parent in members:
            parent_session_id = str(parent["session_id"])
            fmt = get_format(str(parent["fmt"]))
            if fmt is None:
                continue
            for raw_entry in session_raws.get(parent_session_id, ()):
                for task in extract_task_lineage_details(raw_entry["raw"]):
                    prompt_key = str(task.get("content_key") or "")
                    if not prompt_key:
                        continue
                    child_group_key = _resolve_child_group(
                        child_candidates.get(prompt_key, set()),
                        session_groups,
                        parent_group_key=parent_group_key,
                        model=str(parent["model"]),
                        fmt=str(parent["fmt"]),
                    )
                    if child_group_key is None:
                        continue
                    for child in session_groups.get(child_group_key, ()):
                        child_session_id = str(child["session_id"])
                        if child_session_id == parent_session_id:
                            continue
                        edge_key = (parent_session_id, child_session_id, prompt_key)
                        edges.setdefault(
                            edge_key,
                            SubagentLineageEdge(
                                parent_session_id=parent_session_id,
                                child_session_id=child_session_id,
                                parent_request_id=str(raw_entry.get("parent_request_id") or ""),
                                child_content_key=prompt_key,
                                prompt_preview=str(task.get("prompt_preview") or ""),
                            ),
                        )
    return tuple(edges.values())


def _resolve_child_group(
    candidates: set[str],
    session_groups: dict[str, list[dict[str, object]]],
    *,
    parent_group_key: str,
    model: str,
    fmt: str,
) -> str | None:
    filtered = [candidate for candidate in candidates if candidate != parent_group_key]
    if len(filtered) == 1:
        return filtered[0]
    if len(filtered) <= 1:
        return None
    exact = [
        candidate
        for candidate in filtered
        if any(
            str(member.get("model") or "") == model and str(member.get("fmt") or "") == fmt
            for member in session_groups.get(candidate, ())
        )
    ]
    return exact[0] if len(exact) == 1 else None


def _raw_for_turn(store, turn) -> dict | None:
    request_id = str(getattr(turn, "request_id", "") or "")
    if not request_id:
        return None
    for method_name in ("get_raw_body", "get_raw_request"):
        method = getattr(store, method_name, None)
        if method is None:
            continue
        try:
            raw = method(request_id)
        except Exception:
            continue
        if isinstance(raw, dict):
            return raw
    return None


def _store_supports_lineage_scan(store) -> bool:
    return bool(store is not None and hasattr(store, "list_sessions"))
