"""Provider-shape graph used by the HITL Context IDE compiler."""

from __future__ import annotations

from dataclasses import dataclass, field

from ctxpress.blocks.model import Atom
from ctxpress.recipe.cache import infer_cache_frontier


@dataclass(frozen=True)
class ToolLink:
    tool_use_id: str
    use_message_index: int
    result_message_index: int | None
    tool_name: str = ""

    @property
    def complete(self) -> bool:
        return self.result_message_index is not None


@dataclass(frozen=True)
class ToolCluster:
    cluster_id: str
    tool_name: str
    tool_use_atoms: tuple[str, ...]
    tool_result_atoms: tuple[str, ...]
    related_atom_ids: tuple[str, ...]
    owning_segment_ids: tuple[str, ...] = ()
    source_refs: tuple[str, ...] = ()

    @property
    def complete(self) -> bool:
        return bool(self.tool_use_atoms and self.tool_result_atoms)

    def as_dict(self) -> dict[str, object]:
        return {
            "cluster_id": self.cluster_id,
            "tool_name": self.tool_name,
            "tool_use_atoms": list(self.tool_use_atoms),
            "tool_result_atoms": list(self.tool_result_atoms),
            "related_atom_ids": list(self.related_atom_ids),
            "owning_segment_ids": list(self.owning_segment_ids),
            "source_refs": list(self.source_refs),
            "complete": self.complete,
        }


@dataclass(frozen=True)
class SafeInsertionSlot:
    kind: str
    message_index: int | None
    reason: str

    def as_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "message_index": self.message_index,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ProviderGraph:
    provider_format: str
    message_count: int
    current_user_index: int | None
    cache_frontier_position: int | None
    protected_atom_ids: tuple[str, ...]
    tool_links: tuple[ToolLink, ...] = ()
    safe_insertion_slots: tuple[SafeInsertionSlot, ...] = ()
    atom_message_indices: dict[str, tuple[int, ...]] = field(default_factory=dict)

    def preferred_manifest_slot(self) -> SafeInsertionSlot | None:
        for slot in self.safe_insertion_slots:
            if slot.kind == "before_current_user":
                return slot
        for slot in self.safe_insertion_slots:
            if slot.kind == "prepend_current_user":
                return slot
        return None

    def as_dict(self) -> dict[str, object]:
        return {
            "provider_format": self.provider_format,
            "message_count": self.message_count,
            "current_user_index": self.current_user_index,
            "cache_frontier_position": self.cache_frontier_position,
            "protected_atom_ids": list(self.protected_atom_ids),
            "tool_links": [
                {
                    "tool_use_id": link.tool_use_id,
                    "use_message_index": link.use_message_index,
                    "result_message_index": link.result_message_index,
                    "tool_name": link.tool_name,
                    "complete": link.complete,
                }
                for link in self.tool_links
            ],
            "safe_insertion_slots": [slot.as_dict() for slot in self.safe_insertion_slots],
            "atom_message_indices": {
                atom_id: list(indices) for atom_id, indices in self.atom_message_indices.items()
            },
        }


def build_provider_graph(
    raw_payload: dict,
    provider_format: str,
    atoms: list[Atom],
    model: str,
) -> ProviderGraph:
    messages = raw_payload.get("messages")
    if not isinstance(messages, list):
        messages = []
    current_user = _last_user_index(messages)
    frontier = infer_cache_frontier(raw_payload, provider_format, atoms, model)
    atom_indices = {
        str(atom.atom_id): tuple(
            index for path in atom.json_paths if (index := _message_index(path)) is not None
        )
        for atom in atoms
    }
    protected = tuple(str(atom.atom_id) for atom in atoms if atom.protected)
    links = (
        _anthropic_tool_links(messages)
        if provider_format == "anthropic"
        else _openai_tool_links(messages)
        if provider_format == "openai-chat"
        else ()
    )
    slots = _safe_slots(
        messages,
        provider_format,
        current_user,
        links,
        frontier.frontier_position,
        atoms,
    )
    return ProviderGraph(
        provider_format=provider_format,
        message_count=len(messages),
        current_user_index=current_user,
        cache_frontier_position=frontier.frontier_position,
        protected_atom_ids=protected,
        tool_links=links,
        safe_insertion_slots=slots,
        atom_message_indices=atom_indices,
    )


def validate_tool_cluster(graph: ProviderGraph, cluster: ToolCluster) -> str | None:
    if not cluster.complete:
        return "tool_cluster_incomplete"
    selected = set(cluster.related_atom_ids)
    selected_indices: set[int] = set()
    for atom_id in selected:
        selected_indices.update(graph.atom_message_indices.get(atom_id, ()))
    for link in graph.tool_links:
        if link.use_message_index in selected_indices and link.result_message_index is None:
            return "tool_cluster_incomplete"
        if (
            link.result_message_index in selected_indices
            and link.use_message_index not in selected_indices
        ):
            return "tool_cluster_orphan_result"
        if (
            link.use_message_index in selected_indices
            and link.result_message_index is not None
            and link.result_message_index not in selected_indices
        ):
            return "tool_cluster_orphan_use"
    return None


def tool_clusters_from_atoms(
    raw_payload: dict,
    provider_format: str,
    atoms: list[Atom],
) -> tuple[ToolCluster, ...]:
    graph = build_provider_graph(raw_payload, provider_format, atoms, model="")
    atom_by_index: dict[int, list[Atom]] = {}
    for atom in atoms:
        for path in atom.json_paths:
            index = _message_index(path)
            if index is not None:
                atom_by_index.setdefault(index, []).append(atom)
    clusters: list[ToolCluster] = []
    for link in graph.tool_links:
        if not link.complete:
            continue
        use_atoms = tuple(
            str(atom.atom_id) for atom in atom_by_index.get(link.use_message_index, [])
        )
        result_atoms = tuple(
            str(atom.atom_id) for atom in atom_by_index.get(link.result_message_index or -1, [])
        )
        related = tuple(dict.fromkeys((*use_atoms, *result_atoms)))
        if not related:
            continue
        cluster_id = f"tool_cluster:{link.tool_use_id}"
        clusters.append(
            ToolCluster(
                cluster_id=cluster_id,
                tool_name=link.tool_name or "tool",
                tool_use_atoms=use_atoms,
                tool_result_atoms=result_atoms,
                related_atom_ids=related,
                source_refs=tuple(
                    _source_ref(atom) for atom in atoms if str(atom.atom_id) in related
                ),
            )
        )
    return tuple(clusters)


def _safe_slots(
    messages: list,
    provider_format: str,
    current_user: int | None,
    links: tuple[ToolLink, ...],
    cache_frontier_position: int | None,
    atoms: list[Atom],
) -> tuple[SafeInsertionSlot, ...]:
    if current_user is None:
        return ()
    unsafe = _unsafe_slots(links)
    cache_frontier_message = _cache_frontier_message(cache_frontier_position, atoms)
    before_current = current_user
    slots: list[SafeInsertionSlot] = []
    if before_current not in unsafe and (
        cache_frontier_message is None or before_current > cache_frontier_message
    ):
        slots.append(
            SafeInsertionSlot(
                kind="before_current_user",
                message_index=before_current,
                reason="after cache frontier and before current user",
            )
        )
    if provider_format in {"anthropic", "openai-chat"} and (
        cache_frontier_message is None or current_user > cache_frontier_message
    ):
        slots.append(
            SafeInsertionSlot(
                kind="prepend_current_user",
                message_index=current_user,
                reason="fallback prepend to current user content",
            )
        )
    return tuple(slots)


def _unsafe_slots(links: tuple[ToolLink, ...]) -> set[int]:
    unsafe: set[int] = set()
    for link in links:
        if link.result_message_index is None:
            unsafe.add(link.use_message_index + 1)
            continue
        start = min(link.use_message_index, link.result_message_index)
        end = max(link.use_message_index, link.result_message_index)
        unsafe.update(range(start + 1, end + 1))
    return unsafe


def _cache_frontier_message(frontier_position: int | None, atoms: list[Atom]) -> int | None:
    if frontier_position is None or frontier_position < 0:
        return None
    indices: list[int] = []
    for atom in atoms:
        if atom.position > frontier_position:
            continue
        for path in atom.json_paths:
            index = _message_index(path)
            if index is not None:
                indices.append(index)
    return max(indices) if indices else None


def _anthropic_tool_links(messages: list) -> tuple[ToolLink, ...]:
    open_links: dict[str, ToolLink] = {}
    complete: list[ToolLink] = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("id"):
                tool_id = str(block["id"])
                open_links[tool_id] = ToolLink(
                    tool_use_id=tool_id,
                    use_message_index=index,
                    result_message_index=None,
                    tool_name=str(block.get("name") or "tool"),
                )
            elif block.get("type") == "tool_result" and block.get("tool_use_id"):
                tool_id = str(block["tool_use_id"])
                link = open_links.pop(tool_id, None)
                if link is not None:
                    complete.append(
                        ToolLink(
                            tool_use_id=tool_id,
                            use_message_index=link.use_message_index,
                            result_message_index=index,
                            tool_name=link.tool_name,
                        )
                    )
    return tuple([*complete, *open_links.values()])


def _openai_tool_links(messages: list) -> tuple[ToolLink, ...]:
    open_links: dict[str, ToolLink] = {}
    complete: list[ToolLink] = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        tool_calls = message.get("tool_calls")
        if isinstance(tool_calls, list):
            for tool_call in tool_calls:
                if not isinstance(tool_call, dict) or not tool_call.get("id"):
                    continue
                tool_id = str(tool_call["id"])
                fn = (
                    tool_call.get("function") if isinstance(tool_call.get("function"), dict) else {}
                )
                open_links[tool_id] = ToolLink(
                    tool_use_id=tool_id,
                    use_message_index=index,
                    result_message_index=None,
                    tool_name=str(fn.get("name") or "tool"),
                )
        if message.get("role") == "tool" and message.get("tool_call_id"):
            tool_id = str(message["tool_call_id"])
            link = open_links.pop(tool_id, None)
            if link is not None:
                complete.append(
                    ToolLink(
                        tool_use_id=tool_id,
                        use_message_index=link.use_message_index,
                        result_message_index=index,
                        tool_name=link.tool_name,
                    )
                )
    return tuple([*complete, *open_links.values()])


def _last_user_index(messages: list) -> int | None:
    if not messages:
        return None
    index = len(messages) - 1
    message = messages[index]
    if isinstance(message, dict) and message.get("role") == "user" and not _is_tool_result(message):
        return index
    return None


def _is_tool_result(message: dict) -> bool:
    content = message.get("content")
    if not isinstance(content, list):
        return False
    return any(isinstance(block, dict) and block.get("type") == "tool_result" for block in content)


def _message_index(path: str) -> int | None:
    prefix = "/messages/"
    if not path.startswith(prefix):
        return None
    rest = path[len(prefix) :].split("/", 1)[0]
    return int(rest) if rest.isdigit() else None


def _source_ref(atom: Atom) -> str:
    path = atom.json_paths[0] if atom.json_paths else "/"
    return f"source:{atom.request_id}:{path}"
