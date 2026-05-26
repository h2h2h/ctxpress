from __future__ import annotations

import asyncio

from ctxpress.memory.scheduler import MemoryEventScheduler
from ctxpress.observe.events import CacheHint, PayloadAnalysis, RequestEnd, RequestStart


class FakeBuilder:
    def __init__(self) -> None:
        self.store = object()
        self.sessions: list[str] = []

    async def process_session(self, session_id: str):
        self.sessions.append(session_id)
        return type(
            "Processed",
            (),
            {
                "events": (),
                "signals": (),
                "candidates": (),
                "decisions": (),
            },
        )()


def _analysis() -> PayloadAnalysis:
    return PayloadAnalysis(
        total_tokens=10,
        system_tokens=1,
        tool_definitions_tokens=0,
        history_messages_tokens=4,
        current_message_tokens=5,
        history_message_count=1,
        cache_hint=CacheHint(),
    )


def _aux_title_body() -> dict:
    return {
        "model": "mimo-v2.5-pro",
        "messages": [
            {"role": "system", "content": "You are a title generator."},
            {"role": "user", "content": "Generate a title for this conversation:"},
            {"role": "user", "content": "介绍这个项目"},
        ],
    }


def _main_body() -> dict:
    return {
        "model": "mimo-v2.5-pro",
        "tools": [{"type": "function", "function": {"name": "Read", "parameters": {}}}],
        "messages": [{"role": "user", "content": "介绍这个项目"}],
    }


async def test_memory_scheduler_skips_auxiliary_title_requests() -> None:
    builder = FakeBuilder()
    scheduler = MemoryEventScheduler(builder)

    scheduler.handle_event(
        RequestStart(
            request_id="req-title",
            timestamp=1.0,
            session_id="sess-title",
            upstream_url="https://api.test/v1/chat/completions",
            format="openai-chat",
            model="mimo-v2.5-pro",
            is_streaming=True,
            payload_analysis=_analysis(),
            raw_body=_aux_title_body(),
        )
    )
    scheduler.handle_event(
        RequestEnd(
            request_id="req-title",
            timestamp=2.0,
            duration_ms=10.0,
            status_code=200,
            response_text="项目介绍",
        )
    )
    await asyncio.sleep(0)

    assert builder.sessions == []


async def test_memory_scheduler_runs_for_main_requests() -> None:
    builder = FakeBuilder()
    scheduler = MemoryEventScheduler(builder)

    scheduler.handle_event(
        RequestStart(
            request_id="req-main",
            timestamp=1.0,
            session_id="sess-main",
            upstream_url="https://api.test/v1/chat/completions",
            format="openai-chat",
            model="mimo-v2.5-pro",
            is_streaming=True,
            payload_analysis=_analysis(),
            raw_body=_main_body(),
        )
    )
    scheduler.handle_event(
        RequestEnd(
            request_id="req-main",
            timestamp=2.0,
            duration_ms=10.0,
            status_code=200,
            response_text="done",
        )
    )
    await scheduler.wait_idle("sess-main", timeout_s=1.0)

    assert builder.sessions == ["sess-main"]
