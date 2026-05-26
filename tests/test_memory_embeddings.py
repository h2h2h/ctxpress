from __future__ import annotations

import asyncio
import sys
import threading
import time
import types

import pytest

from ctxpress.memory.embeddings import (
    HashingEmbeddingProvider,
    SentenceTransformersEmbeddingProvider,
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


@pytest.mark.asyncio
async def test_sentence_transformer_load_is_thread_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    load_calls: list[tuple[str, dict[str, str]]] = []
    encode_active = 0
    max_encode_active = 0
    encode_lock = threading.Lock()

    class FakeSentenceTransformer:
        def __init__(self, model_path: str, **kwargs: str) -> None:
            load_calls.append((model_path, kwargs))
            time.sleep(0.02)

        def encode(
            self,
            texts: list[str],
            *,
            normalize_embeddings: bool,
            show_progress_bar: bool,
        ) -> list[list[float]]:
            nonlocal encode_active, max_encode_active
            assert normalize_embeddings is True
            assert show_progress_bar is False
            with encode_lock:
                encode_active += 1
                max_encode_active = max(max_encode_active, encode_active)
            time.sleep(0.01)
            with encode_lock:
                encode_active -= 1
            return [[float(len(text)), 1.0] for text in texts]

    fake_module = types.SimpleNamespace(SentenceTransformer=FakeSentenceTransformer)
    monkeypatch.setitem(sys.modules, "sentence_transformers", fake_module)

    provider = SentenceTransformersEmbeddingProvider(
        model_path="/tmp/fake-bge-m3",
        device="cpu",
        normalize=True,
    )
    results = await asyncio.gather(
        *(provider.embed([f"ctxpress memory {idx}"]) for idx in range(12))
    )

    assert len(load_calls) == 1
    assert load_calls[0] == ("/tmp/fake-bge-m3", {"device": "cpu"})
    assert all(len(batch) == 1 for batch in results)
    assert max_encode_active == 1
