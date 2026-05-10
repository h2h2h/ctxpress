"""Pure-function auto proposal — compute block_levels for cache-friendly rewrite.

No I/O, no side effects.  Given atoms, a context window budget, and auto-policy
thresholds, returns a ``{atom_id: Level}`` mapping.  The caller (route layer) is
responsible for building a full ``Recipe`` and calling ``apply_recipe`` to get
precise token estimates.
"""

from __future__ import annotations

from collections.abc import Mapping

from ctxpress.blocks.model import Atom
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId, Level


def propose_recipe(
    atoms: list[Atom],
    context_window: int,
    counter: TokenCounter,
    *,
    threshold_hard: float = 0.85,
    threshold_soft: float = 0.70,
    protected_window: int = 6,
    eligible_atom_ids: set[AtomId] | None = None,
    allow_l2_summary: bool = False,
    l2_summaries: Mapping[AtomId, str] | None = None,
) -> dict[AtomId, Level]:
    """Compute block_levels for minimal auto proposal.

    Identity (all L3_FULL) when usage < threshold_hard.
    Oldest-first downgrade when above, stopping at threshold_soft. If L2 is
    explicitly allowed and a cached summary is supplied for an eligible atom,
    prefer L2_SUMMARY; otherwise keep the Phase 2 L4_STUB fallback.
    Protected atoms and the last ``protected_window`` atoms are never downgraded.
    """
    levels: dict[AtomId, Level] = {a.atom_id: Level.L3_FULL for a in atoms}
    if not atoms:
        return levels

    used = sum(a.tokens for a in atoms)
    if context_window <= 0:
        return levels

    usage_ratio = used / context_window
    if usage_ratio < threshold_hard:
        return levels

    target = threshold_soft * context_window

    sorted_atoms = sorted(atoms, key=lambda a: a.position)

    recent_ids: set[AtomId] = set()
    if protected_window > 0:
        for a in sorted_atoms[-protected_window:]:
            recent_ids.add(a.atom_id)

    eligible = [
        a
        for a in sorted_atoms
        if not a.protected
        and a.atom_id not in recent_ids
        and (eligible_atom_ids is None or a.atom_id in eligible_atom_ids)
    ]

    for a in eligible:
        if used <= target:
            break
        level, rewritten_tokens = _candidate_level_for_atom(
            a,
            counter,
            allow_l2_summary=allow_l2_summary,
            l2_summaries=l2_summaries,
        )
        if rewritten_tokens >= a.tokens:
            continue
        used -= a.tokens - rewritten_tokens
        levels[a.atom_id] = level

    return levels


def _stub_text_for_estimate(atom: Atom) -> str:
    return f"[ctxpress stub: atom={atom.atom_id}, tokens={atom.tokens}, hash={atom.content_hash}]"


def _summary_text_for_estimate(atom: Atom, summary_text: str) -> str:
    return (
        f"[ctxpress summary: atom={atom.atom_id}, tokens={atom.tokens}, "
        f"hash={atom.content_hash}]\n{summary_text}"
    )


def _candidate_level_for_atom(
    atom: Atom,
    counter: TokenCounter,
    *,
    allow_l2_summary: bool,
    l2_summaries: Mapping[AtomId, str] | None,
) -> tuple[Level, int]:
    if allow_l2_summary and l2_summaries:
        summary_text = l2_summaries.get(atom.atom_id)
        if summary_text and summary_text.strip():
            rewritten = _summary_text_for_estimate(atom, summary_text)
            return Level.L2_SUMMARY, counter.count_text(rewritten)
    stub_text = _stub_text_for_estimate(atom)
    return Level.L4_STUB, counter.count_text(stub_text)
