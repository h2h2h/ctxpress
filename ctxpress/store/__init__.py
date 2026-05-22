"""Session & turn record store."""

from __future__ import annotations

from ctxpress.store.memory import MemoryStore, SessionState, TurnRecord

__all__ = [
    "MemoryStore",
    "SessionState",
    "TurnRecord",
    "WriteAheadStore",
    "SqliteStore",
    "create_store",
]


def create_store(cfg, bus=None) -> MemoryStore:
    """Factory: return a WriteAheadStore if persistence is enabled, else MemoryStore."""
    if cfg.observe.persist.enabled:
        from ctxpress.store.sqlite import SqliteStore, WriteAheadStore

        mem = MemoryStore(max_turns_per_session=cfg.observe.max_requests_in_memory)
        sqlite = SqliteStore(
            path=cfg.observe.persist.path,
            scrub_secrets=cfg.observe.persist.scrub_secrets,
            response_text_max_chars=cfg.observe.persist.response_text_max_chars,
        )
        return WriteAheadStore(
            mem=mem,
            sqlite=sqlite,
            warmup_events=cfg.observe.persist.warmup_events,
        )
    return MemoryStore(max_turns_per_session=cfg.observe.max_requests_in_memory)
