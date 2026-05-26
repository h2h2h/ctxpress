"""Embedding providers and ES-Mem similarity helpers."""

from __future__ import annotations

import asyncio
import hashlib
import math
import re
import threading
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Protocol

from ctxpress.config import MemoryEmbeddingConfig
from ctxpress.memory.models import EmbeddingRecord

_TOKEN_RE = re.compile(r"[\w./#:-]{2,}", re.UNICODE)
_EPSILON = 1e-12


class EmbeddingProviderError(Exception):
    pass


class EmbeddingProviderUnavailable(EmbeddingProviderError):
    pass


class EmbeddingProvider(Protocol):
    provider: str
    model: str
    model_key: str

    async def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        """Return one embedding per input text."""


class HashingEmbeddingProvider:
    """Small deterministic embedding provider used for tests and offline mode."""

    provider = "hashing"

    def __init__(self, *, model: str = "hashing-embedding-v1", dim: int = 128) -> None:
        if dim <= 0:
            raise ValueError(f"dim must be positive, got {dim}")
        self.model = model
        self.dim = dim
        self.model_key = f"{self.provider}:{model}:{dim}"

    async def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return [normalize_vector(_hashing_vector(text, self.dim)) for text in texts]


class SentenceTransformersEmbeddingProvider:
    """Optional local provider for bge-m3 or another sentence-transformers model."""

    provider = "sentence-transformers"

    def __init__(
        self,
        *,
        model_path: str,
        model: str | None = None,
        device: str | None = None,
        normalize: bool = True,
    ) -> None:
        if not model_path.strip():
            raise ValueError("model_path must not be empty")
        self.model_path = str(Path(model_path).expanduser())
        self.model = model or self.model_path
        self.device = device
        self.normalize = normalize
        self.model_key = f"{self.provider}:{self.model}"
        self._model = None
        self._model_lock = threading.Lock()
        self._encode_lock = threading.Lock()

    async def embed(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return await asyncio.to_thread(self._embed_sync, list(texts))

    def _embed_sync(self, texts: list[str]) -> list[tuple[float, ...]]:
        model = self._load_model()
        with self._encode_lock:
            vectors = model.encode(
                texts,
                normalize_embeddings=self.normalize,
                show_progress_bar=False,
            )
        return [tuple(float(x) for x in vector) for vector in vectors]

    def _load_model(self):
        model = self._model
        if model is not None:
            return model
        with self._model_lock:
            model = self._model
            if model is not None:
                return model
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise EmbeddingProviderUnavailable(
                    "sentence-transformers is not installed; install it in the runtime "
                    "environment or use memory.embedding.provider=hashing"
                ) from exc
            kwargs = {"device": self.device} if self.device else {}
            model = SentenceTransformer(self.model_path, **kwargs)
            self._model = model
            return model


def build_embedding_provider(config: MemoryEmbeddingConfig) -> EmbeddingProvider:
    if config.provider == "sentence-transformers":
        model_path = config.model_path or config.model
        return SentenceTransformersEmbeddingProvider(
            model_path=model_path,
            model=config.model,
            device=config.device,
            normalize=config.normalize,
        )
    return HashingEmbeddingProvider(model=config.model, dim=config.dim)


def make_embedding_record(
    *,
    text: str,
    vector: Sequence[float],
    provider: str,
    model: str,
    created_at: float | None = None,
) -> EmbeddingRecord:
    text_hash = text_sha256(text)
    model_hash = hashlib.sha256(f"{provider}:{model}:{text_hash}".encode()).hexdigest()
    cleaned = tuple(float(v) for v in vector)
    return EmbeddingRecord(
        embedding_ref=f"emb:{model_hash[:24]}",
        provider=provider,
        model=model,
        dims=len(cleaned),
        vector=cleaned,
        text_hash=text_hash,
        created_at=time.time() if created_at is None else created_at,
    )


def text_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or not right:
        return 0.0
    n = min(len(left), len(right))
    dot = sum(float(left[i]) * float(right[i]) for i in range(n))
    lnorm = math.sqrt(sum(float(left[i]) * float(left[i]) for i in range(n)))
    rnorm = math.sqrt(sum(float(right[i]) * float(right[i]) for i in range(n)))
    if lnorm <= _EPSILON or rnorm <= _EPSILON:
        return 0.0
    return _clamp(dot / (lnorm * rnorm), -1.0, 1.0)


def pearson_correlation(left: Sequence[float], right: Sequence[float]) -> float:
    if not left or not right:
        return 0.0
    n = min(len(left), len(right))
    if n <= 1:
        return 0.0
    lvals = [float(left[i]) for i in range(n)]
    rvals = [float(right[i]) for i in range(n)]
    lmean = sum(lvals) / n
    rmean = sum(rvals) / n
    lcenter = [v - lmean for v in lvals]
    rcenter = [v - rmean for v in rvals]
    denom = math.sqrt(sum(v * v for v in lcenter) * sum(v * v for v in rcenter))
    if denom <= _EPSILON:
        return 0.0
    return _clamp(sum(a * b for a, b in zip(lcenter, rcenter, strict=False)) / denom, -1.0, 1.0)


def gaussian_mutual_information(left: Sequence[float], right: Sequence[float]) -> float:
    """Approximate MI from Pearson correlation, as used by ES-Mem-style gating."""

    rho = _clamp(pearson_correlation(left, right), -0.999999, 0.999999)
    return max(0.0, -0.5 * math.log(max(_EPSILON, 1.0 - rho * rho)))


def quantile(values: Sequence[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    pos = _clamp(q, 0.0, 1.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    weight = pos - lo
    return ordered[lo] * (1.0 - weight) + ordered[hi] * weight


def normalize_vector(vector: Sequence[float]) -> tuple[float, ...]:
    vals = [float(v) for v in vector]
    norm = math.sqrt(sum(v * v for v in vals))
    if norm <= _EPSILON:
        return tuple(0.0 for _ in vals)
    return tuple(v / norm for v in vals)


def _hashing_vector(text: str, dim: int) -> tuple[float, ...]:
    vector = [0.0] * dim
    tokens = _tokens(text)
    if not tokens:
        tokens = ["empty"]
    for token in tokens:
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[bucket] += sign
    return tuple(vector)


def _tokens(text: str) -> list[str]:
    return [match.group(0).lower() for match in _TOKEN_RE.finditer(text)]


def _clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))
