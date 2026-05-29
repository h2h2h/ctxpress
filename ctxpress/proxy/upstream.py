"""Upstream HTTP client.

Wraps a single httpx.AsyncClient with HTTP/2 enabled — virtual-context's
hard-won lesson is that HTTP/1.1 clients hang on chunked SSE responses from
Cloudflare-fronted endpoints (OpenRouter, Anthropic, etc.).

Header filtering keeps hop-by-hop fields off the wire in both directions.
"""

from __future__ import annotations

import httpx

# Hop-by-hop / connection-management headers that must NOT cross the proxy.
_HOP_BY_HOP_REQUEST = frozenset(
    {
        "host",
        "content-length",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)

_HOP_BY_HOP_RESPONSE = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        # We re-chunk into our own response stream — original length is wrong.
        "content-length",
    }
)

UPSTREAM_OVERRIDE_HEADER = "x-ctxpress-upstream"


class UpstreamClient:
    def __init__(
        self,
        default_url: str,
        timeout_s: float = 600.0,
        *,
        trust_env: bool = False,
    ) -> None:
        self._default = default_url.rstrip("/")
        self._client = httpx.AsyncClient(
            http2=True,
            timeout=httpx.Timeout(timeout_s),
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=100),
            trust_env=trust_env,
        )

    @property
    def client(self) -> httpx.AsyncClient:
        return self._client

    @property
    def default_url(self) -> str:
        return self._default

    async def aclose(self) -> None:
        await self._client.aclose()

    # --------------------------------------------------------- url & headers

    def target_for(self, path: str, header_value: str | None) -> str:
        upstream = (header_value or self._default).rstrip("/")
        if not path.startswith("/"):
            path = "/" + path
        return upstream + path

    @staticmethod
    def filter_request_headers(headers) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for k, v in _iter_pairs(headers):
            kl = k.lower()
            if kl in _HOP_BY_HOP_REQUEST:
                continue
            if kl == UPSTREAM_OVERRIDE_HEADER:
                continue
            out.append((k, v))
        return out

    @staticmethod
    def filter_response_headers(headers) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for k, v in _iter_pairs(headers):
            if k.lower() in _HOP_BY_HOP_RESPONSE:
                continue
            out.append((k, v))
        return out


def _iter_pairs(headers):
    """Yield (name, value) pairs from any of: dict, httpx.Headers, list."""
    if hasattr(headers, "multi_items"):  # httpx.Headers preserves duplicates
        return headers.multi_items()
    if hasattr(headers, "items"):  # dict-like
        return headers.items()
    return headers
