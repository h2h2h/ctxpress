"""Pure-function auto proposal — compute block_levels for cache-friendly rewrite.

No I/O, no side effects.  Given atoms, a context window budget, and auto-policy
thresholds, returns a ``{atom_id: Level}`` mapping.  The caller (route layer) is
responsible for building a full ``Recipe`` and calling ``apply_recipe`` to get
precise token estimates.
"""

from __future__ import annotations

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
) -> dict[AtomId, Level]:
    """Compute block_levels for minimal auto proposal.

    Identity (all L3_FULL) when usage < threshold_hard.
    Oldest-first L4_STUB downgrade when above, stopping at threshold_soft.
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

    eligible = [a for a in sorted_atoms if not a.protected and a.atom_id not in recent_ids]

    for a in eligible:
        if used <= target:
            break
        stub_text = _stub_text_for_estimate(a)
        stub_tokens = counter.count_text(stub_text)
        if stub_tokens >= a.tokens:
            continue
        used -= a.tokens - stub_tokens
        levels[a.atom_id] = Level.L4_STUB

    return levels


def _stub_text_for_estimate(atom: Atom) -> str:
    return f"[ctxpress stub: atom={atom.atom_id}, tokens={atom.tokens}, hash={atom.content_hash}]"
