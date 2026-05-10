"""Lightweight model price registry for cache warning estimates."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CachePrice:
    cache_creation_per_mtok: float
    cache_read_per_mtok: float

    def invalidation_delta_usd(self, tokens: int) -> float:
        delta = max(0.0, self.cache_creation_per_mtok - self.cache_read_per_mtok)
        return tokens * delta / 1_000_000


_PRICES: tuple[tuple[str, str, CachePrice], ...] = (
    # Anthropic pricing docs, checked 2026-05-10.
    ("anthropic", "claude-opus", CachePrice(18.75, 1.50)),
    ("anthropic", "claude-sonnet", CachePrice(3.75, 0.30)),
    ("anthropic", "claude-3-5-haiku", CachePrice(1.00, 0.08)),
    ("anthropic", "claude-haiku", CachePrice(0.30, 0.03)),
    # OpenAI pricing docs, checked 2026-05-10.  OpenAI has cached-input
    # pricing rather than explicit cache-write pricing, so input is used as
    # the miss/creation side of the delta.
    ("openai-compatible", "gpt-5", CachePrice(1.25, 0.125)),
    ("openai-compatible", "gpt-5-mini", CachePrice(0.25, 0.025)),
    ("openai-compatible", "gpt-4.1", CachePrice(2.00, 0.50)),
    ("openai-compatible", "gpt-4.1-mini", CachePrice(0.40, 0.10)),
    ("openai-compatible", "gpt-4o-mini", CachePrice(0.15, 0.075)),
    # DeepSeek official API pricing, checked 2026-05-10.
    ("deepseek", "deepseek-chat", CachePrice(0.27, 0.07)),
    ("deepseek", "deepseek-reasoner", CachePrice(0.55, 0.14)),
)


def cache_price_for(provider: str, model: str) -> CachePrice | None:
    model_l = model.lower()
    provider_l = provider.lower()
    for pfx_provider, pfx_model, price in _PRICES:
        if provider_l == pfx_provider and model_l.startswith(pfx_model):
            return price
    return None
