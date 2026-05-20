from __future__ import annotations

import pytest

from ctxpress.memory.embeddings import (
    HashingEmbeddingProvider,
    cosine_similarity,
    gaussian_mutual_information,
    make_embedding_record,
    quantile,
)


@pytest.mark.asyncio
async def test_hashing_embedding_provider_is_deterministic() -> None:
    provider = HashingEmbeddingProvider(dim=32)
    first, second, third = await provider.embed(
        ["memory retrieval assembly", "memory retrieval assembly", "unrelated deployment"]
    )

    assert first == second
    assert len(first) == 32
    assert cosine_similarity(first, second) > 0.99
    assert gaussian_mutual_information(first, second) > 1.0
    assert cosine_similarity(first, third) < 0.99


def test_embedding_record_ref_is_stable_for_text_and_model() -> None:
    one = make_embedding_record(
        text="ctxpress memory",
        vector=(0.1, 0.2),
        provider="test",
        model="model-a",
        created_at=1.0,
    )
    two = make_embedding_record(
        text="ctxpress memory",
        vector=(0.1, 0.2),
        provider="test",
        model="model-a",
        created_at=2.0,
    )

    assert one.embedding_ref == two.embedding_ref
    assert one.dims == 2
    assert one.vector == (0.1, 0.2)


def test_quantile_interpolates_scores() -> None:
    assert quantile([1.0, 2.0, 3.0], 0.5) == 2.0
    assert quantile([1.0, 3.0], 0.5) == 2.0
