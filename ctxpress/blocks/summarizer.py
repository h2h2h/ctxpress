"""L2 summary domain model, HTTP providers, and budget guard."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Literal, Protocol, Self

import httpx

from ctxpress.blocks.model import Atom
from ctxpress.config import SummaryConfig
from ctxpress.recipe.model import AtomId

_log = logging.getLogger(__name__)

MAX_SUMMARY_INPUT_CHARS = 12_000
MAX_LOGGED_LLM_RESPONSE_CHARS = 20_000
SUMMARY_LLM_MAX_TOKENS = 1024

SummaryJobKind = Literal["eager", "on_demand"]


@dataclass(frozen=True)
class SummaryRecord:
    content_hash: str
    model_key: str
    block_kind: str
    summary_text: str
    tokens: int
    provider: str
    model: str
    generated_at: float


@dataclass(frozen=True)
class SummaryRequest:
    atom_id: AtomId
    content_hash: str
    block_kind: str
    tokens: int
    text: str
    preview: str = ""
    context_hint: str = ""

    @classmethod
    def from_atom(
        cls,
        atom: Atom,
        text: str,
        context_hint: str = "",
    ) -> Self:
        return cls(
            atom_id=atom.atom_id,
            content_hash=atom.content_hash,
            block_kind=str(atom.kind),
            tokens=atom.tokens,
            text=text,
            preview=atom.summary_l1,
            context_hint=context_hint,
        )


class SummaryProvider(Protocol):
    provider: str
    model: str
    model_key: str

    async def summarize(self, request: SummaryRequest) -> str:
        """Return a summary for an atom without mutating the original content."""


class SummaryProviderError(Exception):
    pass


class SummaryProviderUnavailable(SummaryProviderError):
    pass


class SummaryProviderResponseError(SummaryProviderError):
    pass


def summary_model_key(provider: str, model: str) -> str:
    return f"{provider}:{model}"


def build_summary_record(
    source: Atom | SummaryRequest,
    summary_text: str,
    tokens: int,
    provider: str,
    model: str,
    generated_at: float | None = None,
) -> SummaryRecord:
    content_hash = source.content_hash
    block_kind = str(source.kind) if isinstance(source, Atom) else source.block_kind
    return SummaryRecord(
        content_hash=content_hash,
        model_key=summary_model_key(provider, model),
        block_kind=block_kind,
        summary_text=summary_text,
        tokens=tokens,
        provider=provider,
        model=model,
        generated_at=time.time() if generated_at is None else generated_at,
    )


class StaticSummaryProvider:
    provider = "static"

    def __init__(self, model: str = "static-summary-v1") -> None:
        self.model = model
        self.model_key = summary_model_key(self.provider, model)

    async def summarize(self, request: SummaryRequest) -> str:
        hint = f" ({request.context_hint.strip()})" if request.context_hint.strip() else ""
        preview = request.preview.strip() or request.text.strip() or "no preview available"
        return f"{request.block_kind} atom {request.atom_id}{hint}: {preview}"


class DailySummaryBudget:
    def __init__(
        self,
        daily_budget_usd: float,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if daily_budget_usd < 0.0:
            raise ValueError(f"daily_budget_usd must be non-negative, got {daily_budget_usd}")
        self.daily_budget_usd = daily_budget_usd
        self._clock = clock or time.time
        self._day = self._today()
        self._spent_usd = 0.0

    @property
    def spent_usd(self) -> float:
        self._reset_if_needed()
        return self._spent_usd

    def can_run(self, kind: SummaryJobKind) -> bool:
        self._reset_if_needed()
        if kind == "on_demand":
            return True
        return self.daily_budget_usd > 0.0 and self._spent_usd < self.daily_budget_usd

    def reserve(self, estimated_usd: float, kind: SummaryJobKind) -> bool:
        if estimated_usd < 0.0:
            raise ValueError(f"estimated_usd must be non-negative, got {estimated_usd}")
        self._reset_if_needed()
        if kind == "eager":
            if self.daily_budget_usd <= 0.0:
                return False
            if self._spent_usd + estimated_usd > self.daily_budget_usd:
                return False
        self._spent_usd += estimated_usd
        return True

    def _reset_if_needed(self) -> None:
        today = self._today()
        if today != self._day:
            self._day = today
            self._spent_usd = 0.0

    def _today(self) -> dt.date:
        return dt.datetime.fromtimestamp(self._clock(), tz=dt.UTC).date()


class AnthropicSummaryProvider:
    provider = "anthropic"

    def __init__(
        self,
        api_key: str | None,
        model: str,
        base_url: str = "https://api.anthropic.com",
        timeout_s: float = 30.0,
        max_concurrent: int = 3,
        trust_env: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if max_concurrent <= 0:
            raise ValueError(f"max_concurrent must be positive, got {max_concurrent}")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.trust_env = trust_env
        self.transport = transport
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self.model_key = summary_model_key(self.provider, model)

    async def summarize(self, request: SummaryRequest) -> str:
        if not self.api_key:
            raise SummaryProviderUnavailable("missing Anthropic summary API key")
        return await self.complete(render_summary_prompt(request), max_tokens=SUMMARY_LLM_MAX_TOKENS)

    async def complete(self, prompt: str, *, max_tokens: int = 512) -> str:
        if not self.api_key:
            raise SummaryProviderUnavailable("missing Anthropic summary API key")
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": prompt}],
                }
            ],
        }
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        async with (
            self._semaphore,
            httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_s,
                trust_env=self.trust_env,
                transport=self.transport,
            ) as client,
        ):
            response = await _post_json(client, "/v1/messages", payload, headers)
        data = _json_response(response, provider=self.provider, model=self.model)
        content = data.get("content")
        summary = ""
        if isinstance(content, list):
            texts = [part.get("text", "") for part in content if isinstance(part, dict)]
            summary = "\n".join(t.strip() for t in texts if t.strip())
        _log_llm_api_response(
            provider=self.provider,
            model=self.model,
            response=response,
            extracted_text=summary,
        )
        if not isinstance(content, list):
            raise SummaryProviderResponseError("Anthropic summary response missing content")
        if not summary:
            raise SummaryProviderResponseError("Anthropic summary response contained no text")
        return summary


class OpenAICompatibleSummaryProvider:
    provider = "openai-compatible"

    def __init__(
        self,
        api_key: str | None,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 30.0,
        max_concurrent: int = 3,
        trust_env: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        provider: str | None = None,
    ) -> None:
        if max_concurrent <= 0:
            raise ValueError(f"max_concurrent must be positive, got {max_concurrent}")
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.trust_env = trust_env
        self.transport = transport
        self.provider = provider or self.provider
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self.model_key = summary_model_key(self.provider, model)

    async def summarize(self, request: SummaryRequest) -> str:
        if not self.api_key:
            raise SummaryProviderUnavailable(f"missing {self.provider} summary API key")
        return await self.complete(
            render_summary_prompt(request),
            max_tokens=SUMMARY_LLM_MAX_TOKENS,
            system="Summarize ctxpress context atoms for HITL editing.",
        )

    async def complete(
        self,
        prompt: str,
        *,
        max_tokens: int = 512,
        system: str = "Organize ctxpress context for HITL editing.",
    ) -> str:
        if not self.api_key:
            raise SummaryProviderUnavailable(f"missing {self.provider} summary API key")
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {
                    "role": "system",
                    "content": system,
                },
                {"role": "user", "content": prompt},
            ],
        }
        headers = {
            "authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
        }
        async with (
            self._semaphore,
            httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_s,
                trust_env=self.trust_env,
                transport=self.transport,
            ) as client,
        ):
            response = await _post_json(client, "/chat/completions", payload, headers)
        data = _json_response(response, provider=self.provider, model=self.model)
        choices = data.get("choices")
        content = ""
        if isinstance(choices, list) and choices:
            content = _openai_choice_text(choices[0])
        _log_llm_api_response(
            provider=self.provider,
            model=self.model,
            response=response,
            extracted_text=content,
        )
        if not isinstance(choices, list) or not choices:
            raise SummaryProviderResponseError(f"{self.provider} summary response missing choices")
        if not content:
            raise SummaryProviderResponseError(
                f"{self.provider} summary response contained no text"
            )
        return content


class DeepSeekSummaryProvider(OpenAICompatibleSummaryProvider):
    def __init__(
        self,
        api_key: str | None,
        model: str,
        base_url: str = "https://api.deepseek.com/v1",
        timeout_s: float = 30.0,
        max_concurrent: int = 3,
        trust_env: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url,
            timeout_s=timeout_s,
            max_concurrent=max_concurrent,
            trust_env=trust_env,
            transport=transport,
            provider="deepseek",
        )


def build_summary_provider(
    config: SummaryConfig,
    environ: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SummaryProvider | None:
    if not config.enabled:
        return None
    if config.provider == "static":
        return StaticSummaryProvider(model=config.model)

    environ = os.environ if environ is None else environ
    api_key = environ.get(config.api_key_env or "")
    if not api_key:
        return None
    if config.provider == "anthropic":
        return AnthropicSummaryProvider(
            api_key=api_key,
            model=config.model,
            base_url=config.base_url or "https://api.anthropic.com",
            timeout_s=config.timeout_s,
            max_concurrent=config.max_concurrent,
            trust_env=config.trust_env,
            transport=transport,
        )
    if config.provider == "deepseek":
        return DeepSeekSummaryProvider(
            api_key=api_key,
            model=config.model,
            base_url=config.base_url or "https://api.deepseek.com/v1",
            timeout_s=config.timeout_s,
            max_concurrent=config.max_concurrent,
            trust_env=config.trust_env,
            transport=transport,
        )
    return OpenAICompatibleSummaryProvider(
        api_key=api_key,
        model=config.model,
        base_url=config.base_url or "https://api.openai.com/v1",
        timeout_s=config.timeout_s,
        max_concurrent=config.max_concurrent,
        trust_env=config.trust_env,
        transport=transport,
    )


def render_summary_prompt(request: SummaryRequest) -> str:
    body = request.text.strip() or request.preview.strip() or "(empty atom content)"
    body = _truncate_summary_body(body)
    hint = request.context_hint.strip() or "none"
    preview = request.preview.strip() or "none"
    return (
        "Summarize this ctxpress context atom for a human HITL context editor.\n"
        "Keep the summary factual, concise, and useful for deciding whether to "
        "keep, summarize, or stub the atom.\n\n"
        f"Atom id: {request.atom_id}\n"
        f"Kind: {request.block_kind}\n"
        f"Estimated tokens: {request.tokens}\n"
        f"Context hint: {hint}\n"
        f"L1 preview: {preview}\n\n"
        "Atom content:\n"
        f"{body}\n\n"
        "Output <= 80 words."
    )


def _truncate_summary_body(body: str) -> str:
    if len(body) <= MAX_SUMMARY_INPUT_CHARS:
        return body
    omitted = len(body) - MAX_SUMMARY_INPUT_CHARS
    return (
        body[:MAX_SUMMARY_INPUT_CHARS]
        + "\n\n[ctxpress: truncated summary input; "
        + f"{omitted} characters omitted]"
    )


async def _post_json(
    client: httpx.AsyncClient,
    path: str,
    payload: dict,
    headers: dict[str, str],
) -> httpx.Response:
    try:
        response = await client.post(path, json=payload, headers=headers)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = response.text.strip().replace("\n", " ")[:500]
            status = response.status_code
            message = f"HTTP {status}"
            if detail:
                message += f": {detail}"
            raise SummaryProviderError(message) from exc
        return response
    except httpx.HTTPError as exc:
        message = _http_error_message(exc)
        _log.info("summary provider request failed: %s", message)
        _log.debug("summary provider request failed with traceback", exc_info=True)
        raise SummaryProviderError(message) from exc


def _json_response(
    response: httpx.Response,
    *,
    provider: str = "unknown",
    model: str = "unknown",
) -> dict:
    try:
        data = response.json()
    except ValueError as exc:
        _log_llm_api_response(
            provider=provider,
            model=model,
            response=response,
            extracted_text="",
        )
        raise SummaryProviderResponseError("summary provider returned invalid JSON") from exc
    if not isinstance(data, dict):
        _log_llm_api_response(
            provider=provider,
            model=model,
            response=response,
            extracted_text="",
        )
        raise SummaryProviderResponseError("summary provider returned non-object JSON")
    return data


def _http_error_message(exc: httpx.HTTPError) -> str:
    detail = str(exc).strip()
    if detail:
        return f"{type(exc).__name__}: {detail}"
    return type(exc).__name__


def _openai_choice_text(choice: object) -> str:
    if not isinstance(choice, dict):
        return ""
    message = choice.get("message")
    if isinstance(message, dict):
        content = _content_text(message.get("content"))
        if content:
            return content
    return _content_text(choice.get("text"))


def _content_text(content: object) -> str:
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str):
                    parts.append(text)
                elif item.get("type") == "text" and isinstance(item.get("content"), str):
                    parts.append(str(item.get("content")))
        return "\n".join(part.strip() for part in parts if part.strip())
    return ""


def _log_llm_api_response(
    *,
    provider: str,
    model: str,
    response: httpx.Response,
    extracted_text: str,
) -> None:
    _log.info(
        "summary provider raw response provider=%s model=%s status=%s extracted_text=%s body=%s",
        provider,
        model,
        response.status_code,
        _log_literal(extracted_text),
        _log_literal(response.text),
    )


def _log_literal(text: str) -> str:
    return json.dumps(_truncate_logged_response(text), ensure_ascii=False)


def _truncate_logged_response(text: str) -> str:
    if len(text) <= MAX_LOGGED_LLM_RESPONSE_CHARS:
        return text
    omitted = len(text) - MAX_LOGGED_LLM_RESPONSE_CHARS
    return (
        text[:MAX_LOGGED_LLM_RESPONSE_CHARS]
        + f"\n[ctxpress: truncated logged LLM response; {omitted} characters omitted]"
    )
