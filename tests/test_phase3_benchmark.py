from __future__ import annotations

import time

from ctxpress.blocks.compact import build_compact_view
from ctxpress.blocks.grouper import group_atoms
from ctxpress.blocks.segmenter import fallback_segments_from_compact_groups
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.recipe.apply import apply_recipe
from ctxpress.recipe.cache import safe_rewrite_atom_ids
from ctxpress.recipe.model import Level
from ctxpress.recipe.propose import propose_recipe


def _anthropic_100k_payload() -> dict:
    messages = []
    for i in range(80):
        role = "assistant" if i % 2 == 0 else "user"
        messages.append(
            {
                "role": role,
                "content": f"history message {i}\n" + (f"payload-{i % 7} " * 700),
            }
        )
    messages.append({"role": "user", "content": "current request"})
    return {
        "model": "claude-sonnet-4",
        "system": "You are helping with a large ctxpress Phase 3 benchmark.",
        "messages": messages,
        "max_tokens": 512,
    }


def test_phase3_synthetic_100k_cached_l2_benchmark() -> None:
    payload = _anthropic_100k_payload()
    counter = EstimateCounter()
    started = time.perf_counter()

    atoms = group_atoms(payload, "anthropic", "bench-100k", "bench-session", counter)
    total_tokens = sum(atom.tokens for atom in atoms)
    compact_groups = build_compact_view(atoms)
    segments = fallback_segments_from_compact_groups("bench-session", compact_groups)
    safe_atom_ids = safe_rewrite_atom_ids(payload, "anthropic", atoms, "claude-sonnet-4")

    recent_ids = {atom.atom_id for atom in sorted(atoms, key=lambda atom: atom.position)[-6:]}
    l2_summaries = {
        atom.atom_id: f"Cached synthetic summary for atom {index}."
        for index, atom in enumerate(atoms)
        if not atom.protected and atom.atom_id not in recent_ids and atom.atom_id in safe_atom_ids
    }
    levels = propose_recipe(
        atoms,
        context_window=int(total_tokens / 0.90),
        counter=counter,
        threshold_hard=0.85,
        threshold_soft=0.70,
        eligible_atom_ids=safe_atom_ids,
        allow_l2_summary=True,
        l2_summaries=l2_summaries,
    )
    result = apply_recipe(payload, "anthropic", atoms, levels, set(), counter, l2_summaries)
    elapsed_ms = (time.perf_counter() - started) * 1000.0

    l2_count = sum(1 for level in levels.values() if level == Level.L2_SUMMARY)
    print(
        "phase3_100k_benchmark "
        f"atoms={len(atoms)} segments={len(segments)} "
        f"tokens={total_tokens} rewritten={result.rewritten_tokens} "
        f"l2_atoms={l2_count} elapsed_ms={elapsed_ms:.1f}"
    )

    assert total_tokens >= 100_000
    assert len(segments) > 0
    assert l2_count > 0
    assert result.rewritten_tokens < total_tokens
    assert elapsed_ms < 5_000.0
