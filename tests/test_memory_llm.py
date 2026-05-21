from __future__ import annotations

import httpx
import pytest

from ctxpress.memory.llm import (
    MemoryLLMProviderError,
    MemoryLLMProviderResponseError,
    OpenAICompatibleMemoryLLMProvider,
)


@pytest.mark.asyncio
async def test_memory_provider_logs_request_start_and_ok(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"topic":"Go language introduction","keywords":["go"]}'
                        }
                    }
                ]
            },
        )

    provider = OpenAICompatibleMemoryLLMProvider(
        api_key="key",
        model="gpt-memory",
        base_url="https://memory.test/v1",
        transport=httpx.MockTransport(handler),
    )

    caplog.set_level("INFO", logger="ctxpress.memory.llm")
    result = await provider.complete_json(
        "介绍 Go 语言",
        system="Extract compact topic signals for ctxpress memory segmentation. Return only JSON.",
    )

    assert result["topic"] == "Go language introduction"
    assert "memory provider request start provider=openai-compatible" in caplog.text
    assert "task=topic_signal" in caplog.text
    assert "base_url=https://memory.test/v1 path=/chat/completions" in caplog.text
    assert "memory provider request ok provider=openai-compatible" in caplog.text
    assert "memory provider raw response provider=openai-compatible" in caplog.text
    assert "memory provider JSON parsed provider=openai-compatible" in caplog.text
    assert 'extracted_text="{\\"topic\\":\\"Go language introduction\\",\\"keywords\\":[\\"go\\"]}"' in caplog.text


@pytest.mark.asyncio
async def test_memory_provider_logs_failure_details_and_cause(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        try:
            raise OSError("dns lookup failed")
        except OSError as exc:
            raise httpx.ConnectError("connect failed") from exc

    provider = OpenAICompatibleMemoryLLMProvider(
        api_key="key",
        model="gpt-memory",
        base_url="https://memory.test/v1",
        timeout_s=12.0,
        transport=httpx.MockTransport(handler),
    )

    caplog.set_level("INFO", logger="ctxpress.memory.llm")
    with pytest.raises(MemoryLLMProviderError) as exc:
        await provider.complete_json(
            "turn text",
            system="Summarize a MemoryEvent for retrieval. Return only JSON.",
        )

    assert "ConnectError: connect failed" in str(exc.value)
    assert "memory provider request failed provider=openai-compatible" in caplog.text
    assert "task=event_summary" in caplog.text
    assert "timeout_s=12.0" in caplog.text
    assert "error=ConnectError: connect failed" in caplog.text
    assert "cause=OSError: dns lookup failed" in caplog.text


@pytest.mark.asyncio
async def test_memory_provider_logs_json_parse_failure_response_text(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "not-json-at-all"}}]},
        )

    provider = OpenAICompatibleMemoryLLMProvider(
        api_key="key",
        model="gpt-memory",
        base_url="https://memory.test/v1",
        transport=httpx.MockTransport(handler),
    )

    caplog.set_level("INFO", logger="ctxpress.memory.llm")
    with pytest.raises(MemoryLLMProviderResponseError):
        await provider.complete_json(
            "turn text",
            system="Write a boundary anchor for a MemoryEvent. Return only JSON.",
        )

    assert "memory provider raw response provider=openai-compatible" in caplog.text
    assert "task=boundary_anchor" in caplog.text
    assert "memory provider JSON parse failed provider=openai-compatible" in caplog.text
    assert 'response_text="not-json-at-all"' in caplog.text
