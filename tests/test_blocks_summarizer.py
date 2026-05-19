from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef
from ctxpress.blocks.summarizer import (
    AnthropicSummaryProvider,
    DailySummaryBudget,
    DeepSeekSummaryProvider,
    OpenAICompatibleSummaryProvider,
    StaticSummaryProvider,
    SummaryProviderError,
    SummaryProviderResponseError,
    SummaryProviderUnavailable,
    SummaryRequest,
    build_summary_provider,
    build_summary_record,
    render_summary_prompt,
    summary_model_key,
)
from ctxpress.config import SummaryConfig
from ctxpress.recipe.model import AtomId


def _atom(**overrides) -> Atom:
    defaults = dict(
        atom_id=AtomId("atom-1"),
        content_hash="hash-1",
        request_id="req-1",
        conversation_id="conv-1",
        session_id="session-1",
        position=0,
        raw_ref=RawRequestRef(request_id="req-1", json_paths=("/messages/0",)),
        json_paths=("/messages/0",),
        kind=AtomKind.USER_MSG,
        tokens=42,
        summary_l1="Asked for a focused auth review.",
        protected=False,
    )
    defaults.update(overrides)
    return Atom(**defaults)


def test_summary_model_key_is_provider_and_model() -> None:
    assert summary_model_key("anthropic", "claude-haiku-4-5") == "anthropic:claude-haiku-4-5"


def test_build_summary_record_from_atom() -> None:
    atom = _atom()

    record = build_summary_record(
        source=atom,
        summary_text="Short auth review request.",
        tokens=5,
        provider="static",
        model="static-summary-v1",
        generated_at=123.0,
    )

    assert record.content_hash == "hash-1"
    assert record.model_key == "static:static-summary-v1"
    assert record.block_kind == "USER_MSG"
    assert record.summary_text == "Short auth review request."
    assert record.tokens == 5
    assert record.generated_at == 123.0


def test_summary_request_from_atom_includes_raw_text() -> None:
    atom = _atom()

    request = SummaryRequest.from_atom(
        atom,
        text="Full raw atom text.",
        context_hint="old context",
    )

    assert request.atom_id == AtomId("atom-1")
    assert request.content_hash == "hash-1"
    assert request.block_kind == "USER_MSG"
    assert request.text == "Full raw atom text."
    assert request.preview == "Asked for a focused auth review."
    assert request.context_hint == "old context"


async def test_static_summary_provider_is_deterministic_and_zero_network() -> None:
    atom = _atom()
    request = SummaryRequest.from_atom(atom, text="", context_hint="HITL preview")
    provider = StaticSummaryProvider()

    summary = await provider.summarize(request)

    assert provider.provider == "static"
    assert provider.model_key == "static:static-summary-v1"
    assert summary == "USER_MSG atom atom-1 (HITL preview): Asked for a focused auth review."


async def test_static_summary_provider_handles_missing_preview() -> None:
    atom = _atom(summary_l1="")
    request = SummaryRequest.from_atom(atom, text="")
    provider = StaticSummaryProvider(model="fixture")

    summary = await provider.summarize(request)

    assert provider.model_key == "static:fixture"
    assert summary == "USER_MSG atom atom-1: no preview available"


def test_render_summary_prompt_uses_raw_text_and_metadata() -> None:
    atom = _atom(tokens=99)
    request = SummaryRequest.from_atom(atom, text="raw code output", context_hint="file cluster")

    prompt = render_summary_prompt(request)

    assert "Atom id: atom-1" in prompt
    assert "Kind: USER_MSG" in prompt
    assert "Estimated tokens: 99" in prompt
    assert "Context hint: file cluster" in prompt
    assert "raw code output" in prompt


def test_render_summary_prompt_truncates_large_atom_body() -> None:
    request = SummaryRequest.from_atom(_atom(tokens=20_000), text="x" * 20_000)

    prompt = render_summary_prompt(request)

    assert len(prompt) < 13_500
    assert "truncated summary input" in prompt
    assert "characters omitted" in prompt


async def test_anthropic_provider_uses_messages_api_with_mock_transport() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["api_key"] = request.headers.get("x-api-key")
        body = json.loads(request.content.decode())
        seen["body"] = body
        return httpx.Response(
            200,
            json={
                "content": [
                    {"type": "text", "text": "Summarized Anthropic atom."},
                ]
            },
        )

    provider = AnthropicSummaryProvider(
        api_key="anthropic-key",
        model="claude-haiku-4-5",
        base_url="https://api.anthropic.test",
        transport=httpx.MockTransport(handler),
    )

    summary = await provider.summarize(
        SummaryRequest.from_atom(_atom(), text="raw anthropic content")
    )

    assert summary == "Summarized Anthropic atom."
    assert seen["method"] == "POST"
    assert seen["path"] == "/v1/messages"
    assert seen["api_key"] == "anthropic-key"
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["model"] == "claude-haiku-4-5"
    assert "raw anthropic content" in body["messages"][0]["content"][0]["text"]


async def test_openai_compatible_provider_uses_chat_completions_with_mock_transport() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Summarized OpenAI atom."}}]},
        )

    provider = OpenAICompatibleSummaryProvider(
        api_key="openai-key",
        model="gpt-4.1-mini",
        base_url="https://openai-compatible.test/v1",
        transport=httpx.MockTransport(handler),
    )

    summary = await provider.summarize(SummaryRequest.from_atom(_atom(), text="raw openai text"))

    assert summary == "Summarized OpenAI atom."
    assert provider.model_key == "openai-compatible:gpt-4.1-mini"
    assert seen["method"] == "POST"
    assert seen["path"] == "/v1/chat/completions"
    assert seen["auth"] == "Bearer openai-key"
    body = seen["body"]
    assert isinstance(body, dict)
    assert body["model"] == "gpt-4.1-mini"
    assert "raw openai text" in body["messages"][1]["content"]


async def test_openai_compatible_provider_complete_uses_prompt_and_max_tokens() -> None:
    seen: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"segments":[]}'}}]},
        )

    provider = OpenAICompatibleSummaryProvider(
        api_key="openai-key",
        model="gpt-4.1-mini",
        base_url="https://openai-compatible.test/v1",
        transport=httpx.MockTransport(handler),
    )

    result = await provider.complete(
        "Segment these atoms.",
        max_tokens=700,
        system="Segment ctxpress context.",
    )

    body = seen["body"]
    assert result == '{"segments":[]}'
    assert isinstance(body, dict)
    assert body["max_tokens"] == 700
    assert body["messages"][0]["content"] == "Segment ctxpress context."
    assert body["messages"][1]["content"] == "Segment these atoms."


async def test_openai_compatible_provider_logs_raw_llm_api_response(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Logged response text."}}]},
        )

    provider = OpenAICompatibleSummaryProvider(
        api_key="openai-key",
        model="gpt-4.1-mini",
        base_url="https://openai-compatible.test/v1",
        transport=httpx.MockTransport(handler),
    )

    caplog.set_level("INFO", logger="ctxpress.blocks.summarizer")
    result = await provider.complete("Summarize this.", max_tokens=64)

    assert result == "Logged response text."
    assert (
        "summary provider raw response provider=openai-compatible model=gpt-4.1-mini status=200"
    ) in caplog.text
    assert 'extracted_text="Logged response text."' in caplog.text
    assert "Logged response text." in caplog.text
    assert "openai-key" not in caplog.text


async def test_deepseek_provider_is_openai_compatible_with_distinct_model_key() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Summarized DeepSeek atom."}}]},
        )

    provider = DeepSeekSummaryProvider(
        api_key="deepseek-key",
        model="deepseek-chat",
        transport=httpx.MockTransport(handler),
    )

    summary = await provider.summarize(SummaryRequest.from_atom(_atom(), text="raw deepseek text"))

    assert summary == "Summarized DeepSeek atom."
    assert provider.provider == "deepseek"
    assert provider.model_key == "deepseek:deepseek-chat"


async def test_deepseek_provider_accepts_openai_content_parts() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": [
                                {"type": "text", "text": "Part one."},
                                {"type": "text", "text": "Part two."},
                            ]
                        }
                    }
                ]
            },
        )

    provider = DeepSeekSummaryProvider(
        api_key="deepseek-key",
        model="deepseek-chat",
        transport=httpx.MockTransport(handler),
    )

    summary = await provider.complete("Summarize this.", max_tokens=64)

    assert summary == "Part one.\nPart two."


async def test_openai_compatible_provider_accepts_legacy_choice_text() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"text": "Legacy text completion."}]})

    provider = OpenAICompatibleSummaryProvider(
        api_key="openai-key",
        model="openai-compatible-model",
        transport=httpx.MockTransport(handler),
    )

    summary = await provider.complete("Summarize this.", max_tokens=64)

    assert summary == "Legacy text completion."


async def test_provider_missing_key_raises_unavailable_without_network() -> None:
    provider = AnthropicSummaryProvider(api_key=None, model="claude-haiku-4-5")

    with pytest.raises(SummaryProviderUnavailable):
        await provider.summarize(SummaryRequest.from_atom(_atom(), text="raw text"))


async def test_provider_http_error_is_wrapped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate limited"})

    provider = OpenAICompatibleSummaryProvider(
        api_key="key",
        model="gpt-4.1-mini",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(SummaryProviderError) as exc:
        await provider.summarize(SummaryRequest.from_atom(_atom(), text="raw text"))

    message = str(exc.value)
    assert "HTTP 429" in message
    assert "rate limited" in message


async def test_provider_connect_error_is_wrapped_without_warning_stack(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("tls failed")

    provider = OpenAICompatibleSummaryProvider(
        api_key="key",
        model="gpt-4.1-mini",
        transport=httpx.MockTransport(handler),
    )

    caplog.set_level("INFO", logger="ctxpress.blocks.summarizer")
    with pytest.raises(SummaryProviderError) as exc:
        await provider.complete("Summarize this.", max_tokens=64)

    assert "ConnectError: tls failed" in str(exc.value)
    assert "summary provider request failed: ConnectError: tls failed" in caplog.text


async def test_provider_logs_raw_llm_api_response_when_json_invalid(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="{bad json")

    provider = OpenAICompatibleSummaryProvider(
        api_key="key",
        model="gpt-4.1-mini",
        transport=httpx.MockTransport(handler),
    )

    caplog.set_level("INFO", logger="ctxpress.blocks.summarizer")
    with pytest.raises(SummaryProviderResponseError):
        await provider.complete("Summarize this.", max_tokens=64)

    assert (
        "summary provider raw response provider=openai-compatible model=gpt-4.1-mini status=200"
    ) in caplog.text
    assert 'body="{bad json"' in caplog.text


async def test_http_provider_respects_max_concurrent_with_mock_transport() -> None:
    active = 0
    max_seen = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_seen
        active += 1
        max_seen = max(max_seen, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "summary"}}]},
        )

    provider = OpenAICompatibleSummaryProvider(
        api_key="key",
        model="gpt-4.1-mini",
        max_concurrent=1,
        transport=httpx.MockTransport(handler),
    )
    request = SummaryRequest.from_atom(_atom(), text="raw text")

    await asyncio.gather(provider.summarize(request), provider.summarize(request))

    assert max_seen == 1


def test_build_summary_provider_from_config_and_env() -> None:
    cfg = SummaryConfig(
        enabled=True,
        provider="deepseek",
        model="deepseek-chat",
        api_key_env="DEEPSEEK_API_KEY",
    )

    provider = build_summary_provider(cfg, environ={"DEEPSEEK_API_KEY": "key"})

    assert isinstance(provider, DeepSeekSummaryProvider)
    assert provider.model_key == "deepseek:deepseek-chat"


def test_build_summary_provider_missing_key_is_unavailable_not_fatal() -> None:
    cfg = SummaryConfig(
        enabled=True,
        provider="anthropic",
        model="claude-haiku-4-5",
        api_key_env="ANTHROPIC_API_KEY",
    )

    assert build_summary_provider(cfg, environ={}) is None


def test_build_summary_provider_disabled_returns_none() -> None:
    assert build_summary_provider(SummaryConfig(enabled=False), environ={}) is None


def test_daily_budget_stops_eager_but_allows_on_demand() -> None:
    budget = DailySummaryBudget(daily_budget_usd=1.0)

    assert budget.reserve(0.75, "eager") is True
    assert budget.reserve(0.30, "eager") is False
    assert budget.can_run("eager") is True
    assert budget.reserve(0.30, "on_demand") is True
    assert budget.reserve(0.01, "eager") is False


def test_daily_budget_resets_next_day() -> None:
    current = 1_700_000_000.0

    def clock() -> float:
        return current

    budget = DailySummaryBudget(daily_budget_usd=1.0, clock=clock)
    assert budget.reserve(1.0, "eager") is True
    assert budget.can_run("eager") is False

    current += 60 * 60 * 24

    assert budget.spent_usd == 0.0
    assert budget.can_run("eager") is True


def test_zero_daily_budget_disables_eager_only() -> None:
    budget = DailySummaryBudget(daily_budget_usd=0.0)

    assert budget.can_run("eager") is False
    assert budget.reserve(0.0, "eager") is False
    assert budget.reserve(0.50, "on_demand") is True
