"""LLM providers for MemoryEvent construction."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import os
import re
import time
import uuid
from collections.abc import Mapping
from typing import Any, Protocol

import httpx

from ctxpress.config import MemoryLLMConfig

_log = logging.getLogger(__name__)

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)
MAX_LOGGED_MEMORY_RESPONSE_CHARS = 4000
_LLM_LOG_CONTEXT: contextvars.ContextVar[dict[str, object] | None] = contextvars.ContextVar(
    "ctxpress_memory_llm_log_context",
    default=None,
)


@contextlib.contextmanager
def memory_llm_log_context(**fields: object):
    """Attach non-sensitive correlation fields to memory LLM logs."""

    parent = dict(_LLM_LOG_CONTEXT.get() or {})
    for key, value in fields.items():
        if value is None:
            continue
        parent[str(key)] = value
    token = _LLM_LOG_CONTEXT.set(parent)
    try:
        yield
    finally:
        _LLM_LOG_CONTEXT.reset(token)


class MemoryLLMProviderError(Exception):
    pass


class MemoryLLMProviderUnavailable(MemoryLLMProviderError):
    pass


class MemoryLLMProviderResponseError(MemoryLLMProviderError):
    pass


class MemoryLLMProvider(Protocol):
    provider: str
    model: str
    model_key: str

    async def complete_json(
        self,
        prompt: str,
        *,
        system: str,
        max_tokens: int = 512,
    ) -> dict[str, Any]:
        """Return a parsed JSON object."""


class StaticMemoryLLMProvider:
    provider = "static"

    def __init__(self, model: str = "static-memory-v1") -> None:
        self.model = model
        self.model_key = f"{self.provider}:{self.model}"

    async def complete_json(
        self,
        prompt: str,
        *,
        system: str,
        max_tokens: int = 512,
    ) -> dict[str, Any]:
        lowered = prompt.lower()
        if "boundary" in lowered or "边界" in prompt:
            return {
                "high_label": "Topic_Shift" if "new topic" in lowered else "Same_Topic",
                "high_prob": 0.55,
                "low_label": "Loose_Continuation",
                "low_prob": 0.55,
            }
        if "summary" in lowered or "摘要" in prompt:
            return {"summary": _first_nonempty_line(prompt), "keywords": []}
        if "anchor" in lowered or "锚点" in prompt:
            return {"anchor": _first_nonempty_line(prompt)}
        return {"topic": _first_nonempty_line(prompt), "keywords": []}


class OpenAICompatibleMemoryLLMProvider:
    provider = "openai-compatible"

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        timeout_s: float = 30.0,
        max_concurrent: int = 2,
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
        self.model_key = f"{self.provider}:{self.model}"
        self._semaphore = asyncio.Semaphore(max_concurrent)

    async def complete_json(
        self,
        prompt: str,
        *,
        system: str,
        max_tokens: int = 512,
    ) -> dict[str, Any]:
        task = _memory_task_from_system(system)
        content, call_id = await self._complete(
            prompt,
            system=system,
            max_tokens=max_tokens,
            task=task,
        )
        try:
            parsed = parse_json_object(content)
        except MemoryLLMProviderResponseError as exc:
            _log.info(
                "memory provider JSON parse failed provider=%s model=%s task=%s call_id=%s "
                "context=%s error=%s response_text=%s",
                self.provider,
                self.model,
                task,
                call_id,
                _log_context(),
                exc,
                _log_literal(content),
            )
            raise
        _log.info(
            "memory provider JSON parsed provider=%s model=%s task=%s call_id=%s "
            "context=%s keys=%s",
            self.provider,
            self.model,
            task,
            call_id,
            _log_context(),
            sorted(parsed.keys()),
        )
        return parsed

    async def _complete(
        self,
        prompt: str,
        *,
        system: str,
        max_tokens: int,
        task: str,
    ) -> tuple[str, str]:
        if not self.api_key:
            raise MemoryLLMProviderUnavailable(f"missing {self.provider} memory API key")
        call_id = _new_llm_call_id()
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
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
            response = await _post_json(
                client,
                "/chat/completions",
                payload,
                headers,
                provider=self.provider,
                model=self.model,
                base_url=self.base_url,
                timeout_s=self.timeout_s,
                task=task,
                max_tokens=max_tokens,
                prompt_chars=len(prompt),
                call_id=call_id,
                trust_env=self.trust_env,
            )
        data = _json_response(response, provider=self.provider, model=self.model, task=task)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            _log.info(
                "memory provider response invalid provider=%s model=%s task=%s call_id=%s "
                "context=%s reason=missing_choices status=%s body=%s",
                self.provider,
                self.model,
                task,
                call_id,
                _log_context(),
                response.status_code,
                _log_literal(response.text),
            )
            raise MemoryLLMProviderResponseError(f"{self.provider} response missing choices")
        content = _choice_text(choices[0])
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        _log.info(
            "memory provider raw response provider=%s model=%s task=%s call_id=%s "
            "context=%s status=%s finish_reason=%s usage=%s extracted_text=%s body=%s",
            self.provider,
            self.model,
            task,
            call_id,
            _log_context(),
            response.status_code,
            _choice_finish_reason(choices[0]),
            _log_json(usage),
            _log_literal(content),
            _log_literal(response.text),
        )
        if not content:
            raise MemoryLLMProviderResponseError(f"{self.provider} response contained no text")
        return content, call_id


class DeepSeekMemoryLLMProvider(OpenAICompatibleMemoryLLMProvider):
    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        base_url: str = "https://api.deepseek.com",
        timeout_s: float = 30.0,
        max_concurrent: int = 2,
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


def build_memory_llm_provider(
    config: MemoryLLMConfig,
    environ: Mapping[str, str] | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> MemoryLLMProvider:
    if config.provider == "static":
        return StaticMemoryLLMProvider(model=config.model)
    environ = os.environ if environ is None else environ
    api_key = environ.get(config.api_key_env or "")
    if config.provider == "deepseek":
        return DeepSeekMemoryLLMProvider(
            api_key=api_key,
            model=config.model,
            base_url=config.base_url or "https://api.deepseek.com",
            timeout_s=config.timeout_s,
            max_concurrent=config.max_concurrent,
            trust_env=config.trust_env,
            transport=transport,
        )
    return OpenAICompatibleMemoryLLMProvider(
        api_key=api_key,
        model=config.model,
        base_url=config.base_url or "https://api.openai.com/v1",
        timeout_s=config.timeout_s,
        max_concurrent=config.max_concurrent,
        trust_env=config.trust_env,
        transport=transport,
    )


def parse_json_object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    fence = _JSON_FENCE_RE.search(stripped)
    if fence:
        stripped = fence.group(1).strip()
    try:
        parsed = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            raise MemoryLLMProviderResponseError(
                "memory provider returned no JSON object"
            ) from None
        try:
            parsed = json.loads(stripped[start : end + 1])
        except json.JSONDecodeError as exc:
            raise MemoryLLMProviderResponseError("memory provider returned invalid JSON") from exc
    if not isinstance(parsed, dict):
        raise MemoryLLMProviderResponseError("memory provider JSON must be an object")
    return parsed


async def _post_json(
    client: httpx.AsyncClient,
    path: str,
    payload: dict[str, Any],
    headers: dict[str, str],
    *,
    provider: str,
    model: str,
    base_url: str,
    timeout_s: float,
    task: str,
    max_tokens: int,
    prompt_chars: int,
    call_id: str,
    trust_env: bool,
) -> httpx.Response:
    started = time.monotonic()
    _log.info(
        "memory provider request start provider=%s model=%s task=%s call_id=%s "
        "context=%s base_url=%s path=%s timeout_s=%s max_tokens=%s prompt_chars=%s env=%s",
        provider,
        model,
        task,
        call_id,
        _log_context(),
        base_url,
        path,
        timeout_s,
        max_tokens,
        prompt_chars,
        _log_json(_network_env_summary(trust_env=trust_env)),
    )
    try:
        response = await client.post(path, json=payload, headers=headers)
        elapsed_ms = _elapsed_ms(started)
        try:
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = response.text.strip().replace("\n", " ")[:500]
            message = f"HTTP {response.status_code}"
            if detail:
                message += f": {detail}"
            _log.info(
                "memory provider request failed provider=%s model=%s task=%s call_id=%s "
                "context=%s base_url=%s path=%s timeout_s=%s elapsed_ms=%s status=%s "
                "headers=%s error=%s",
                provider,
                model,
                task,
                call_id,
                _log_context(),
                base_url,
                path,
                timeout_s,
                elapsed_ms,
                response.status_code,
                _log_json(_response_header_summary(response)),
                message,
            )
            raise MemoryLLMProviderError(message) from exc
        _log.info(
            "memory provider request ok provider=%s model=%s task=%s call_id=%s "
            "context=%s base_url=%s path=%s status=%s elapsed_ms=%s response_bytes=%s "
            "headers=%s",
            provider,
            model,
            task,
            call_id,
            _log_context(),
            base_url,
            path,
            response.status_code,
            elapsed_ms,
            len(response.content or b""),
            _log_json(_response_header_summary(response)),
        )
        return response
    except httpx.HTTPError as exc:
        elapsed_ms = _elapsed_ms(started)
        _log.info(
            "memory provider request failed provider=%s model=%s task=%s call_id=%s "
            "context=%s base_url=%s path=%s timeout_s=%s elapsed_ms=%s error=%s "
            "cause=%s exception_chain=%s env=%s",
            provider,
            model,
            task,
            call_id,
            _log_context(),
            base_url,
            path,
            timeout_s,
            elapsed_ms,
            _http_error_message(exc),
            _exception_cause_message(exc),
            _log_json(_exception_chain(exc)),
            _log_json(_network_env_summary(trust_env=trust_env)),
        )
        _log.debug("memory provider request failed with traceback", exc_info=True)
        raise MemoryLLMProviderError(_http_error_message(exc)) from exc


def _json_response(
    response: httpx.Response,
    *,
    provider: str,
    model: str,
    task: str,
) -> dict[str, Any]:
    try:
        data = response.json()
    except ValueError as exc:
        _log.info(
            "memory provider response invalid provider=%s model=%s task=%s "
            "reason=invalid_http_json status=%s body=%s",
            provider,
            model,
            task,
            response.status_code,
            _log_literal(response.text),
        )
        raise MemoryLLMProviderResponseError("memory provider returned invalid JSON") from exc
    if not isinstance(data, dict):
        _log.info(
            "memory provider response invalid provider=%s model=%s task=%s "
            "reason=non_object_http_json status=%s body=%s",
            provider,
            model,
            task,
            response.status_code,
            _log_literal(response.text),
        )
        raise MemoryLLMProviderResponseError("memory provider returned non-object JSON")
    return data


def _choice_text(choice: object) -> str:
    if not isinstance(choice, dict):
        return ""
    message = choice.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content.strip()
        if isinstance(content, list):
            parts = []
            for item in content:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(str(item["text"]))
            return "\n".join(part.strip() for part in parts if part.strip())
    text = choice.get("text")
    return text.strip() if isinstance(text, str) else ""


def _choice_finish_reason(choice: object) -> str:
    if not isinstance(choice, dict):
        return ""
    reason = choice.get("finish_reason")
    return str(reason) if reason is not None else ""


def _http_error_message(exc: httpx.HTTPError) -> str:
    detail = str(exc).strip()
    if detail:
        return f"{type(exc).__name__}: {detail}"
    return type(exc).__name__


def _exception_cause_message(exc: BaseException) -> str:
    cause = exc.__cause__ or exc.__context__
    if cause is None:
        return "-"
    detail = str(cause).strip()
    if detail:
        return f"{type(cause).__name__}: {detail}"
    return type(cause).__name__


def _new_llm_call_id() -> str:
    return f"memllm:{uuid.uuid4().hex[:12]}"


def _elapsed_ms(started: float) -> float:
    return round((time.monotonic() - started) * 1000.0, 3)


def _log_context() -> str:
    return _log_json(_LLM_LOG_CONTEXT.get() or {})


def _log_json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _network_env_summary(*, trust_env: bool) -> dict[str, object]:
    return {
        "http_proxy_set": _env_any("HTTP_PROXY", "http_proxy"),
        "https_proxy_set": _env_any("HTTPS_PROXY", "https_proxy"),
        "all_proxy_set": _env_any("ALL_PROXY", "all_proxy"),
        "no_proxy_set": _env_any("NO_PROXY", "no_proxy"),
        "trust_env": trust_env,
    }


def _env_any(*names: str) -> bool:
    return any(bool(os.environ.get(name)) for name in names)


def _response_header_summary(response: httpx.Response) -> dict[str, str]:
    interesting = (
        "x-request-id",
        "x-ds-request-id",
        "cf-ray",
        "server",
        "content-type",
    )
    return {
        key: response.headers[key]
        for key in interesting
        if key in response.headers
    }


def _exception_chain(exc: BaseException) -> list[dict[str, str]]:
    chain: list[dict[str, str]] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen and len(chain) < 8:
        seen.add(id(current))
        chain.append(
            {
                "type": type(current).__name__,
                "message": str(current),
                "repr": repr(current),
            }
        )
        current = current.__cause__ or current.__context__
    return chain


def _memory_task_from_system(system: str) -> str:
    lowered = system.lower()
    if "compact topic signals" in lowered:
        return "topic_signal"
    if "separate memoryevents" in lowered or "split into separate" in lowered:
        return "boundary_decision"
    if "summarize a memoryevent" in lowered:
        return "event_summary"
    if "boundary anchor" in lowered:
        return "boundary_anchor"
    return "memory_completion"


def _log_literal(text: str) -> str:
    return json.dumps(_truncate_logged_response(text), ensure_ascii=False)


def _truncate_logged_response(text: str) -> str:
    if len(text) <= MAX_LOGGED_MEMORY_RESPONSE_CHARS:
        return text
    omitted = len(text) - MAX_LOGGED_MEMORY_RESPONSE_CHARS
    return (
        text[:MAX_LOGGED_MEMORY_RESPONSE_CHARS]
        + f"\n[ctxpress: truncated logged memory LLM response; {omitted} characters omitted]"
    )


def _first_nonempty_line(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:180]
    return ""
