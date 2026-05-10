"""Cache frontier analysis for recipe SET_LEVEL operations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ctxpress.blocks.model import Atom, AtomKind
from ctxpress.observe.events import TokenUsage
from ctxpress.recipe.model import AtomId, Level
from ctxpress.recipe.model_registry import cache_price_for

CacheRiskKind = Literal["safe", "breaking", "unknown"]
CacheConfidence = Literal["high", "medium", "low", "unknown"]


@dataclass(frozen=True)
class CacheFrontier:
    provider: str
    frontier_position: int | None
    cached_tokens: int
    confidence: CacheConfidence
    reason: str


@dataclass(frozen=True)
class CacheRisk:
    atom_id: AtomId
    level: Level
    risk: CacheRiskKind
    confidence: CacheConfidence
    invalidated_cached_tokens: int
    estimated_extra_cost_usd: float | None
    reason: str


@dataclass(frozen=True)
class CacheRiskReport:
    provider: str
    model: str
    frontier: CacheFrontier
    operations: tuple[CacheRisk, ...]


def infer_cache_frontier(
    raw_body: dict,
    fmt_name: str,
    atoms: list[Atom],
    model: str,
    usage_history: list[TokenUsage] | None = None,
) -> CacheFrontier:
    provider = provider_for_cache(fmt_name, model)
    if provider == "anthropic":
        return _anthropic_frontier(raw_body, atoms)
    return _best_effort_frontier(provider, atoms, usage_history or [])


def analyze_cache_risk(
    raw_body: dict,
    fmt_name: str,
    atoms: list[Atom],
    block_levels: dict[AtomId, Level],
    model: str,
    usage_history: list[TokenUsage] | None = None,
) -> CacheRiskReport:
    provider = provider_for_cache(fmt_name, model)
    frontier = infer_cache_frontier(raw_body, fmt_name, atoms, model, usage_history)
    risks = tuple(
        classify_set_level(atom, level, atoms, frontier, model)
        for atom in atoms
        if (level := block_levels.get(atom.atom_id, Level.L3_FULL)) != Level.L3_FULL
    )
    return CacheRiskReport(provider=provider, model=model, frontier=frontier, operations=risks)


def safe_rewrite_atom_ids(
    raw_body: dict,
    fmt_name: str,
    atoms: list[Atom],
    model: str,
    usage_history: list[TokenUsage] | None = None,
) -> set[AtomId]:
    frontier = infer_cache_frontier(raw_body, fmt_name, atoms, model, usage_history)
    safe: set[AtomId] = set()
    for atom in atoms:
        risk = classify_set_level(atom, Level.L4_STUB, atoms, frontier, model)
        if risk.risk == "safe":
            safe.add(atom.atom_id)
    return safe


def classify_set_level(
    atom: Atom,
    level: Level,
    atoms: list[Atom],
    frontier: CacheFrontier,
    model: str,
) -> CacheRisk:
    if level == Level.L3_FULL:
        return CacheRisk(atom.atom_id, level, "safe", "high", 0, 0.0, "identity")
    if frontier.frontier_position is None:
        return CacheRisk(
            atom.atom_id,
            level,
            "unknown",
            frontier.confidence,
            0,
            None,
            frontier.reason,
        )
    if frontier.frontier_position < 0:
        return CacheRisk(atom.atom_id, level, "safe", frontier.confidence, 0, 0.0, frontier.reason)
    if atom.position <= frontier.frontier_position:
        invalidated = _invalidated_tokens(atom, atoms, frontier.frontier_position)
        price = cache_price_for(frontier.provider, model)
        cost = price.invalidation_delta_usd(invalidated) if price is not None else None
        return CacheRisk(
            atom.atom_id,
            level,
            "breaking",
            frontier.confidence,
            invalidated,
            cost,
            "atom is inside provider cache frontier",
        )
    return CacheRisk(atom.atom_id, level, "safe", frontier.confidence, 0, 0.0, "after frontier")


def provider_for_cache(fmt_name: str, model: str) -> str:
    if fmt_name == "anthropic":
        return "anthropic"
    if model.lower().startswith("deepseek"):
        return "deepseek"
    return "openai-compatible"


def _anthropic_frontier(raw_body: dict, atoms: list[Atom]) -> CacheFrontier:
    positions: list[int] = []
    if _system_has_cache_control(raw_body):
        positions.extend(atom.position for atom in atoms if atom.kind == AtomKind.SYSTEM_PROMPT)
    if _tools_have_cache_control(raw_body):
        positions.extend(atom.position for atom in atoms if atom.kind == AtomKind.TOOLS_DEF)
    positions.extend(_message_cache_positions(raw_body, atoms))
    if not positions:
        return CacheFrontier("anthropic", -1, 0, "high", "no Anthropic cache_control")
    frontier_position = max(positions)
    return CacheFrontier(
        "anthropic",
        frontier_position,
        _tokens_through(atoms, frontier_position),
        "high",
        "Anthropic cache_control breakpoint",
    )


def _best_effort_frontier(
    provider: str,
    atoms: list[Atom],
    usage_history: list[TokenUsage],
) -> CacheFrontier:
    cache_read = max((u.cache_read_input_tokens for u in usage_history if u is not None), default=0)
    cache_create = max(
        (u.cache_creation_input_tokens for u in usage_history if u is not None), default=0
    )
    if cache_read > 0:
        return CacheFrontier(
            provider,
            _position_for_cached_tokens(atoms, cache_read),
            cache_read,
            "medium",
            "best-effort cache hit history",
        )
    if cache_create > 0:
        return CacheFrontier(
            provider,
            _position_for_cached_tokens(atoms, cache_create),
            cache_create,
            "low",
            "best-effort cache creation history",
        )
    return CacheFrontier(provider, None, 0, "unknown", "no cache signal")


def _system_has_cache_control(raw_body: dict) -> bool:
    system = raw_body.get("system")
    return isinstance(system, list) and any(
        isinstance(block, dict) and bool(block.get("cache_control")) for block in system
    )


def _tools_have_cache_control(raw_body: dict) -> bool:
    tools = raw_body.get("tools")
    return isinstance(tools, list) and any(
        isinstance(tool, dict) and bool(tool.get("cache_control")) for tool in tools
    )


def _message_cache_positions(raw_body: dict, atoms: list[Atom]) -> list[int]:
    messages = raw_body.get("messages")
    if not isinstance(messages, list):
        return []
    positions = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        if not _message_has_cache_control(message):
            continue
        path = f"/messages/{index}"
        positions.extend(atom.position for atom in atoms if path in atom.json_paths)
    return positions


def _message_has_cache_control(message: dict) -> bool:
    if message.get("cache_control"):
        return True
    content = message.get("content")
    return isinstance(content, list) and any(
        isinstance(block, dict) and bool(block.get("cache_control")) for block in content
    )


def _tokens_through(atoms: list[Atom], frontier_position: int) -> int:
    return sum(atom.tokens for atom in atoms if atom.position <= frontier_position)


def _invalidated_tokens(atom: Atom, atoms: list[Atom], frontier_position: int) -> int:
    return sum(item.tokens for item in atoms if atom.position <= item.position <= frontier_position)


def _position_for_cached_tokens(atoms: list[Atom], cached_tokens: int) -> int | None:
    total = 0
    position: int | None = None
    for atom in sorted(atoms, key=lambda item: item.position):
        total += atom.tokens
        if total <= cached_tokens:
            position = atom.position
        else:
            break
    return position
