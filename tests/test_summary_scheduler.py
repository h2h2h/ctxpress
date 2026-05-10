from __future__ import annotations

import asyncio
from pathlib import Path

from ctxpress.blocks.model import Atom, AtomKind, RawRequestRef
from ctxpress.blocks.summarizer import StaticSummaryProvider
from ctxpress.blocks.summary_scheduler import SummaryScheduler
from ctxpress.config import BlocksConfig, Config, ContextWindowConfig, SummaryConfig
from ctxpress.observe.bus import EventBus
from ctxpress.observe.events import CacheHint, PayloadAnalysis, RequestEnd, RequestStart
from ctxpress.observe.tokens import EstimateCounter
from ctxpress.recipe.model import AtomId
from ctxpress.store.sqlite import SqliteStore


def _atom(**overrides) -> Atom:
    defaults = dict(
        atom_id=AtomId("a_old"),
        content_hash="hash-old",
        request_id="req-1",
        conversation_id=None,
        session_id="sess-1",
        position=0,
        raw_ref=RawRequestRef(request_id="req-1", json_paths=("/messages/0",)),
        json_paths=("/messages/0",),
        kind=AtomKind.ASSISTANT_MSG,
        tokens=100,
        summary_l1="old assistant answer",
        protected=False,
    )
    defaults.update(overrides)
    return Atom(**defaults)


def _raw_body() -> dict:
    return {
        "model": "claude-test",
        "messages": [
            {"role": "assistant", "content": "old assistant answer with useful details"},
            {"role": "user", "content": "current question"},
        ],
    }


def _config(**summary_overrides) -> Config:
    summary_defaults = dict(
        enabled=True,
        provider="static",
        model="static-summary-v1",
        eager_threshold=0.5,
        protected_recent_atoms=0,
        daily_budget_usd=1.0,
    )
    summary_defaults.update(summary_overrides)
    return Config(
        context_window=ContextWindowConfig(default=100),
        blocks=BlocksConfig(summarizer=SummaryConfig(**summary_defaults)),
    )


async def _drain_scheduler(scheduler: SummaryScheduler) -> None:
    for _ in range(20):
        tasks = list(scheduler._tasks.values())
        if not tasks:
            return
        await asyncio.gather(*tasks, return_exceptions=True)
        await asyncio.sleep(0)


class SlowSummaryProvider(StaticSummaryProvider):
    async def summarize(self, request):
        await asyncio.sleep(0.2)
        return await super().summarize(request)


async def test_on_demand_writes_summary_and_emits_status(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    bus = EventBus()
    events = []
    bus.add_callback(events.append)
    scheduler = SummaryScheduler(_config(), StaticSummaryProvider(), store, EstimateCounter(), bus)
    atom = _atom()

    scheduler.enqueue_on_demand(_raw_body(), [atom], "req-1", "sess-1")
    await _drain_scheduler(scheduler)

    cached = store.get_summary("hash-old", "static:static-summary-v1")
    assert cached is not None
    assert "old assistant answer" in cached.summary_text
    assert scheduler.status_for_atom(atom).status == "ready"
    assert [type(e).__name__ for e in events] == [
        "SummaryStatusUpdated",
        "SummaryStatusUpdated",
        "SummaryStatusUpdated",
    ]
    assert events[-1].status == "ready"
    store.close()


async def test_request_end_eager_queues_after_threshold(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    bus = EventBus()
    scheduler = SummaryScheduler(_config(), StaticSummaryProvider(), store, EstimateCounter(), bus)
    bus.add_callback(scheduler.handle_event)

    start = RequestStart(
        request_id="req-1",
        timestamp=1.0,
        session_id="sess-1",
        upstream_url="https://api.test/v1/messages",
        format="anthropic",
        model="test-model",
        is_streaming=False,
        payload_analysis=PayloadAnalysis(
            total_tokens=100,
            system_tokens=0,
            tool_definitions_tokens=0,
            history_messages_tokens=90,
            current_message_tokens=10,
            history_message_count=2,
            cache_hint=CacheHint(),
        ),
        raw_body=_raw_body(),
    )
    end = RequestEnd(request_id="req-1", timestamp=2.0, duration_ms=10.0, status_code=200)

    bus.emit(start)
    bus.emit(end)
    await asyncio.sleep(0.05)
    await _drain_scheduler(scheduler)

    count = store._conn.execute("SELECT count(*) FROM summary_cache").fetchone()[0]
    assert count >= 1
    store.close()


async def test_eager_budget_zero_stops_but_on_demand_runs(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    bus = EventBus()
    scheduler = SummaryScheduler(
        _config(daily_budget_usd=0.0),
        StaticSummaryProvider(),
        store,
        EstimateCounter(),
        bus,
    )
    atom = _atom()

    scheduler.enqueue_many(_raw_body(), [atom], "req-1", "sess-1", "eager")
    await _drain_scheduler(scheduler)
    assert store.get_summary("hash-old", "static:static-summary-v1") is None

    scheduler.enqueue_on_demand(_raw_body(), [atom], "req-1", "sess-1")
    await _drain_scheduler(scheduler)
    assert store.get_summary("hash-old", "static:static-summary-v1") is not None
    store.close()


def test_eager_eligible_atoms_skip_protected_and_recent(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    scheduler = SummaryScheduler(
        _config(protected_recent_atoms=1),
        StaticSummaryProvider(),
        store,
        EstimateCounter(),
        EventBus(),
    )
    protected = _atom(
        atom_id=AtomId("a_prot"), content_hash="hash-prot", position=0, protected=True
    )
    old_free = _atom(atom_id=AtomId("a_old"), content_hash="hash-old", position=1)
    recent_free = _atom(atom_id=AtomId("a_recent"), content_hash="hash-recent", position=2)

    eligible = scheduler._eligible_eager_atoms([protected, old_free, recent_free])

    assert [a.atom_id for a in eligible] == [AtomId("a_old")]
    store.close()


async def test_duplicate_summary_job_is_not_queued(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    scheduler = SummaryScheduler(
        _config(), StaticSummaryProvider(), store, EstimateCounter(), EventBus()
    )
    atom = _atom()

    scheduler.enqueue_on_demand(_raw_body(), [atom], "req-1", "sess-1")
    scheduler.enqueue_on_demand(_raw_body(), [atom], "req-1", "sess-1")

    assert len(scheduler._tasks) == 1
    for task in list(scheduler._tasks.values()):
        task.cancel()
    await asyncio.gather(*scheduler._tasks.values(), return_exceptions=True)
    store.close()


async def test_auto_eager_wait_has_strict_timeout(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    scheduler = SummaryScheduler(
        _config(),
        SlowSummaryProvider(),
        store,
        EstimateCounter(),
        EventBus(),
    )
    atom = _atom()

    started = asyncio.get_running_loop().time()
    await scheduler.enqueue_eager_and_wait(
        _raw_body(),
        [atom],
        "req-1",
        "sess-1",
        timeout_s=0.01,
    )
    elapsed = asyncio.get_running_loop().time() - started

    assert elapsed < 0.10
    assert store.get_summary("hash-old", "static:static-summary-v1") is None

    await _drain_scheduler(scheduler)
    assert store.get_summary("hash-old", "static:static-summary-v1") is not None
    store.close()


def test_missing_provider_status_is_unavailable(tmp_path: Path) -> None:
    store = SqliteStore(tmp_path / "summary.db")
    scheduler = SummaryScheduler(
        _config(provider="anthropic"), None, store, EstimateCounter(), EventBus()
    )

    status = scheduler.status_for_atom(_atom())

    assert status.status == "unavailable"
    assert status.error == "summary provider unavailable"
    store.close()
