"""SqliteStore: schema versioning, WAL mode, secret scrubbing, dual-write,
cross-restart recovery.

Required by RFC 0002 § 6 / M1 completion definition.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from ctxpress.blocks.summarizer import SummaryRecord
from ctxpress.feedback.model import (
    CacheImpact,
    FeedbackEvent,
    SavedRecipe,
    SemanticBlock,
    SemanticCandidate,
    StagedPlan,
    SummaryArtifact,
)
from ctxpress.memory.models import (
    BoundaryAnchor,
    BoundaryCandidate,
    BoundaryDecision,
    CanonicalTurn,
    EmbeddingRecord,
    EventRetrievalIndex,
    EventSummary,
    MemoryEvent,
    RawEventContextRef,
    TurnTopicSignal,
)
from ctxpress.observe.events import (
    CacheHint,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    TokenUsage,
)
from ctxpress.store.memory import MemoryStore
from ctxpress.store.sqlite import SqliteStore, WriteAheadStore, _scrub_secrets


def _analysis(**overrides) -> PayloadAnalysis:
    defaults = dict(
        total_tokens=10,
        system_tokens=4,
        tool_definitions_tokens=2,
        history_messages_tokens=3,
        current_message_tokens=1,
        history_message_count=2,
        cache_hint=CacheHint(),
    )
    defaults.update(overrides)
    return PayloadAnalysis(**defaults)


def _start(rid: str = "r1", sid: str = "s1", **overrides) -> RequestStart:
    defaults = dict(
        request_id=rid,
        timestamp=1.0,
        session_id=sid,
        upstream_url="https://api.test/v1/messages",
        format="anthropic",
        model="claude-x",
        is_streaming=True,
        payload_analysis=_analysis(),
    )
    defaults.update(overrides)
    return RequestStart(**defaults)


def _end(rid: str = "r1", **overrides) -> RequestEnd:
    defaults = dict(
        request_id=rid,
        timestamp=2.0,
        duration_ms=42.0,
        status_code=200,
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        response_text_chars=100,
    )
    defaults.update(overrides)
    return RequestEnd(**defaults)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "test.db"


@pytest.fixture
def store(db_path: Path) -> SqliteStore:
    s = SqliteStore(db_path)
    yield s
    s.close()


def test_fresh_db_creates_v11_schema(store: SqliteStore, db_path: Path) -> None:
    assert store.user_version() == 11
    assert store.journal_mode().lower() == "wal"
    count = store._conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type='table' AND name IN "
        "('events','sessions','canonical_turns','_schema_version','recipes','summary_cache',"
        "'segments','segment_atoms','source_refs','source_spans','context_blocks',"
        "'block_sources','block_descriptors','summary_cache_refs','assembly_plans',"
        "'assembly_items','materialized_payloads','feedback_events','summary_artifacts',"
        "'semantic_candidates','semantic_blocks','saved_recipes','staged_plans','semantic_units',"
            "'turn_topic_signals','memory_events','memory_event_turns','boundary_candidates',"
            "'boundary_decisions','boundary_anchors','event_summaries','raw_event_context_refs',"
            "'embedding_records','forwarded_payloads','memory_event_relations','fact_revisions',"
            "'event_retrieval_indexes')"
        ).fetchone()[0]
    assert count == 37
    vrow = store._conn.execute("SELECT version FROM _schema_version WHERE version = 11").fetchone()
    assert vrow is not None


def test_fresh_db_recipes_table_exists(store: SqliteStore) -> None:
    cols = store._conn.execute("PRAGMA table_info(recipes)").fetchall()
    col_names = {c[1] for c in cols}
    assert col_names == {
        "recipe_id",
        "request_id",
        "base_request_id",
        "session_id",
        "conversation_id",
        "source",
        "proposed_at",
        "finalized_at",
        "estimated_tokens_in",
        "estimated_tokens_saved",
        "apply_status",
        "recipe_json",
    }


def test_recipes_notnull_constraints(store: SqliteStore) -> None:
    cols = store._conn.execute("PRAGMA table_info(recipes)").fetchall()
    col_info = {c[1]: c[3] for c in cols}
    assert col_info["estimated_tokens_in"] == 1
    assert col_info["estimated_tokens_saved"] == 1
    assert col_info["recipe_json"] == 1
    assert col_info["conversation_id"] == 0
    assert col_info["finalized_at"] == 0


def test_fresh_db_memory_event_tables_exist(store: SqliteStore) -> None:
    canonical_cols = store._conn.execute("PRAGMA table_info(canonical_turns)").fetchall()
    canonical_names = {c[1] for c in canonical_cols}
    assert {
        "turn_id",
        "session_id",
        "turn_index",
        "timestamp",
        "request_id",
        "conversation_id",
        "response_id",
        "user_text",
        "assistant_text",
        "tool_outline",
        "source_refs_json",
        "content_hash",
        "metadata_json",
        "created_at",
    } <= canonical_names

    for table in (
        "turn_topic_signals",
        "memory_events",
        "memory_event_turns",
        "boundary_candidates",
        "boundary_decisions",
        "boundary_anchors",
        "event_summaries",
        "raw_event_context_refs",
    ):
        assert store._conn.execute(f"PRAGMA table_info({table})").fetchall(), table


def test_fresh_db_summary_cache_table_exists(store: SqliteStore) -> None:
    cols = store._conn.execute("PRAGMA table_info(summary_cache)").fetchall()
    col_names = {c[1] for c in cols}
    assert col_names == {
        "content_hash",
        "model_key",
        "block_kind",
        "summary_text",
        "tokens",
        "provider",
        "model",
        "generated_at",
    }
    pk_cols = [c[1] for c in cols if c[5]]
    assert pk_cols == ["content_hash", "model_key"]


def test_fresh_db_segment_tables_exist(store: SqliteStore) -> None:
    segment_cols = store._conn.execute("PRAGMA table_info(segments)").fetchall()
    segment_col_names = {c[1] for c in segment_cols}
    assert {
        "segment_id",
        "session_id",
        "label",
        "seq_index",
        "generated_at",
        "provider",
        "model",
        "manual_locked",
        "status",
        "boundary_confidence",
        "thread_id",
        "start_unit_id",
        "end_unit_id",
        "tokens",
        "metadata_json",
    } <= segment_col_names

    segment_atom_cols = store._conn.execute("PRAGMA table_info(segment_atoms)").fetchall()
    segment_atom_col_names = {c[1] for c in segment_atom_cols}
    assert segment_atom_col_names == {"segment_id", "atom_id", "seq_index"}
    pk_cols = [c[1] for c in segment_atom_cols if c[5]]
    assert pk_cols == ["segment_id", "atom_id"]


def test_v1_db_migrates_to_v11(db_path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS _schema_version "
        "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);"
        "CREATE TABLE IF NOT EXISTS events "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, "
        "session_id TEXT NOT NULL, kind TEXT NOT NULL, timestamp REAL NOT NULL, "
        "payload TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS sessions "
        "(session_id TEXT PRIMARY KEY, first_seen REAL NOT NULL, "
        "last_seen REAL NOT NULL, turn_count INTEGER NOT NULL DEFAULT 0, "
        "fmt TEXT NOT NULL, model TEXT);"
        "CREATE TABLE IF NOT EXISTS canonical_turns "
        "(turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
        "turn_index INTEGER NOT NULL, timestamp REAL NOT NULL, "
        "raw_request_json TEXT, response_text TEXT, usage_json TEXT);"
        "INSERT INTO _schema_version (version, applied_at) VALUES (1, 0.0);"
        "PRAGMA user_version = 1;"
        "INSERT INTO events (request_id, session_id, kind, timestamp, payload) "
        "VALUES ('r_old', 's_old', 'request_start', 1.0, '{}');"
        "INSERT INTO sessions (session_id, first_seen, last_seen, turn_count, fmt, model) "
        "VALUES ('s_old', 1.0, 1.0, 0, 'anthropic', 'claude-x');"
    )
    conn.commit()
    conn.close()

    s = SqliteStore(db_path)
    assert s.user_version() == 11

    event_count = s._conn.execute("SELECT count(*) FROM events").fetchone()[0]
    assert event_count == 1

    recipe_cols = s._conn.execute("PRAGMA table_info(recipes)").fetchall()
    assert len(recipe_cols) > 0, "recipes table not created during migration"

    summary_cols = s._conn.execute("PRAGMA table_info(summary_cache)").fetchall()
    assert len(summary_cols) > 0, "summary_cache table not created during migration"
    segment_cols = s._conn.execute("PRAGMA table_info(segments)").fetchall()
    assert len(segment_cols) > 0, "segments table not created during migration"
    source_ref_cols = s._conn.execute("PRAGMA table_info(source_refs)").fetchall()
    assert len(source_ref_cols) > 0, "source_refs table not created during migration"
    feedback_cols = s._conn.execute("PRAGMA table_info(feedback_events)").fetchall()
    assert len(feedback_cols) > 0, "feedback_events table not created during migration"

    vrow = s._conn.execute("SELECT version FROM _schema_version WHERE version = 11").fetchone()
    assert vrow is not None
    s.close()


def test_v2_db_migrates_to_v11_preserves_recipes(db_path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS _schema_version "
        "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);"
        "CREATE TABLE IF NOT EXISTS events "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, "
        "session_id TEXT NOT NULL, kind TEXT NOT NULL, timestamp REAL NOT NULL, "
        "payload TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS sessions "
        "(session_id TEXT PRIMARY KEY, first_seen REAL NOT NULL, "
        "last_seen REAL NOT NULL, turn_count INTEGER NOT NULL DEFAULT 0, "
        "fmt TEXT NOT NULL, model TEXT);"
        "CREATE TABLE IF NOT EXISTS canonical_turns "
        "(turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
        "turn_index INTEGER NOT NULL, timestamp REAL NOT NULL, "
        "raw_request_json TEXT, response_text TEXT, usage_json TEXT);"
        "CREATE TABLE IF NOT EXISTS recipes "
        "(recipe_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, "
        "base_request_id TEXT NOT NULL, session_id TEXT NOT NULL, conversation_id TEXT, "
        "source TEXT NOT NULL, proposed_at REAL NOT NULL, finalized_at REAL, "
        "estimated_tokens_in INTEGER NOT NULL, estimated_tokens_saved INTEGER NOT NULL, "
        "apply_status TEXT NOT NULL, recipe_json TEXT NOT NULL);"
        "INSERT INTO _schema_version (version, applied_at) VALUES (2, 0.0);"
        "PRAGMA user_version = 2;"
        "INSERT INTO recipes "
        "(recipe_id, request_id, base_request_id, session_id, conversation_id, "
        "source, proposed_at, finalized_at, estimated_tokens_in, "
        "estimated_tokens_saved, apply_status, recipe_json) "
        "VALUES ('recipe-old', 'r1', 'r1', 's1', NULL, 'auto', 1.0, NULL, "
        "100, 20, 'not_applied', '{}');"
    )
    conn.commit()
    conn.close()

    s = SqliteStore(db_path)
    assert s.user_version() == 11
    recipe_count = s._conn.execute("SELECT count(*) FROM recipes").fetchone()[0]
    assert recipe_count == 1
    summary_cols = s._conn.execute("PRAGMA table_info(summary_cache)").fetchall()
    assert len(summary_cols) > 0
    segment_cols = s._conn.execute("PRAGMA table_info(segments)").fetchall()
    assert len(segment_cols) > 0
    plan_cols = s._conn.execute("PRAGMA table_info(assembly_plans)").fetchall()
    assert len(plan_cols) > 0
    feedback_cols = s._conn.execute("PRAGMA table_info(feedback_events)").fetchall()
    assert len(feedback_cols) > 0
    s.close()


def test_existing_v3_db_backfills_architecture_contract_tables(db_path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS _schema_version "
        "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);"
        "CREATE TABLE IF NOT EXISTS events "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, "
        "session_id TEXT NOT NULL, kind TEXT NOT NULL, timestamp REAL NOT NULL, "
        "payload TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS sessions "
        "(session_id TEXT PRIMARY KEY, first_seen REAL NOT NULL, "
        "last_seen REAL NOT NULL, turn_count INTEGER NOT NULL DEFAULT 0, "
        "fmt TEXT NOT NULL, model TEXT);"
        "CREATE TABLE IF NOT EXISTS canonical_turns "
        "(turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
        "turn_index INTEGER NOT NULL, timestamp REAL NOT NULL, "
        "raw_request_json TEXT, response_text TEXT, usage_json TEXT);"
        "CREATE TABLE IF NOT EXISTS recipes "
        "(recipe_id TEXT PRIMARY KEY, request_id TEXT NOT NULL, "
        "base_request_id TEXT NOT NULL, session_id TEXT NOT NULL, conversation_id TEXT, "
        "source TEXT NOT NULL, proposed_at REAL NOT NULL, finalized_at REAL, "
        "estimated_tokens_in INTEGER NOT NULL, estimated_tokens_saved INTEGER NOT NULL, "
        "apply_status TEXT NOT NULL, recipe_json TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS summary_cache "
        "(content_hash TEXT NOT NULL, model_key TEXT NOT NULL, block_kind TEXT NOT NULL, "
        "summary_text TEXT NOT NULL, tokens INTEGER NOT NULL, provider TEXT NOT NULL, "
        "model TEXT NOT NULL, generated_at REAL NOT NULL, "
        "PRIMARY KEY (content_hash, model_key));"
        "INSERT INTO _schema_version (version, applied_at) VALUES (3, 0.0);"
        "PRAGMA user_version = 3;"
    )
    conn.commit()
    conn.close()

    s = SqliteStore(db_path)
    assert s.user_version() == 11
    assert s._conn.execute("PRAGMA table_info(segments)").fetchall()
    assert s._conn.execute("PRAGMA table_info(segment_atoms)").fetchall()
    assert s._conn.execute("PRAGMA table_info(source_refs)").fetchall()
    assert s._conn.execute("PRAGMA table_info(block_descriptors)").fetchall()
    assert s._conn.execute("PRAGMA table_info(assembly_plans)").fetchall()
    assert s._conn.execute("PRAGMA table_info(staged_plans)").fetchall()
    s.close()


def test_existing_v4_db_backfills_m6_feedback_tables(db_path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS _schema_version "
        "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);"
        "INSERT INTO _schema_version (version, applied_at) VALUES (4, 0.0);"
        "PRAGMA user_version = 4;"
    )
    conn.commit()
    conn.close()

    s = SqliteStore(db_path)
    assert s.user_version() == 11
    assert s._conn.execute("PRAGMA table_info(feedback_events)").fetchall()
    assert s._conn.execute("PRAGMA table_info(summary_artifacts)").fetchall()
    assert s._conn.execute("PRAGMA table_info(semantic_candidates)").fetchall()
    assert s._conn.execute("PRAGMA table_info(semantic_blocks)").fetchall()
    assert s._conn.execute("PRAGMA table_info(saved_recipes)").fetchall()
    assert s._conn.execute("PRAGMA table_info(staged_plans)").fetchall()
    s.close()


def test_existing_v6_db_backfills_memory_event_tables(db_path: Path) -> None:
    import sqlite3

    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        "CREATE TABLE IF NOT EXISTS _schema_version "
        "(version INTEGER PRIMARY KEY, applied_at REAL NOT NULL);"
        "CREATE TABLE IF NOT EXISTS events "
        "(id INTEGER PRIMARY KEY AUTOINCREMENT, request_id TEXT NOT NULL, "
        "session_id TEXT NOT NULL, kind TEXT NOT NULL, timestamp REAL NOT NULL, "
        "payload TEXT NOT NULL);"
        "CREATE TABLE IF NOT EXISTS sessions "
        "(session_id TEXT PRIMARY KEY, first_seen REAL NOT NULL, "
        "last_seen REAL NOT NULL, turn_count INTEGER NOT NULL DEFAULT 0, "
        "fmt TEXT NOT NULL, model TEXT);"
        "CREATE TABLE IF NOT EXISTS canonical_turns "
        "(turn_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, "
        "turn_index INTEGER NOT NULL, timestamp REAL NOT NULL, "
        "raw_request_json TEXT, response_text TEXT, usage_json TEXT);"
        "INSERT INTO canonical_turns "
        "(turn_id, session_id, turn_index, timestamp) VALUES ('turn-old', 'sess-old', 0, 1.0);"
        "INSERT INTO _schema_version (version, applied_at) VALUES (6, 0.0);"
        "PRAGMA user_version = 6;"
    )
    conn.commit()
    conn.close()

    s = SqliteStore(db_path)
    assert s.user_version() == 11
    assert s._conn.execute("PRAGMA table_info(memory_events)").fetchall()
    canonical_cols = {row[1] for row in s._conn.execute("PRAGMA table_info(canonical_turns)")}
    assert "request_id" in canonical_cols
    assert "metadata_json" in canonical_cols
    turn = s.get_canonical_turn("turn-old")
    assert turn is not None
    assert turn.request_id == "turn-old"
    assert turn.created_at == 1.0
    s.close()


def test_concurrent_writes_serialized(store: SqliteStore) -> None:
    n = 50
    errors: list[Exception] = []

    def writer(prefix: str) -> None:
        try:
            for i in range(n):
                rid = f"{prefix}_{i}"
                store.write_event(_start(rid, sid="s_concurrent"))
                store.write_event(_end(rid))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(f"t{t}",)) for t in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join(timeout=10)

    assert not errors
    assert store.event_count() == n * 2 * 4

    turn_count = store._conn.execute(
        "SELECT turn_count FROM sessions WHERE session_id = 's_concurrent'"
    ).fetchone()[0]
    assert turn_count == n * 4


def test_summary_cache_round_trip(store: SqliteStore) -> None:
    summary = SummaryRecord(
        content_hash="hash-a",
        model_key="static:static-summary-v1",
        block_kind="USER_MSG",
        summary_text="User asked about auth flow.",
        tokens=7,
        provider="static",
        model="static-summary-v1",
        generated_at=123.0,
    )

    store.write_summary(summary)

    cached = store.get_summary("hash-a", "static:static-summary-v1")
    assert cached == summary


def test_summary_cache_same_hash_separate_model_keys(store: SqliteStore) -> None:
    first = SummaryRecord(
        content_hash="hash-a",
        model_key="static:one",
        block_kind="USER_MSG",
        summary_text="one",
        tokens=1,
        provider="static",
        model="one",
        generated_at=1.0,
    )
    second = SummaryRecord(
        content_hash="hash-a",
        model_key="static:two",
        block_kind="USER_MSG",
        summary_text="two",
        tokens=1,
        provider="static",
        model="two",
        generated_at=2.0,
    )

    store.write_summary(first)
    store.write_summary(second)

    assert store.get_summary("hash-a", "static:one") == first
    assert store.get_summary("hash-a", "static:two") == second


def test_summary_cache_upserts_same_hash_and_model(store: SqliteStore) -> None:
    old = SummaryRecord(
        content_hash="hash-a",
        model_key="static:model",
        block_kind="USER_MSG",
        summary_text="old",
        tokens=1,
        provider="static",
        model="model",
        generated_at=1.0,
    )
    new = SummaryRecord(
        content_hash="hash-a",
        model_key="static:model",
        block_kind="USER_MSG",
        summary_text="new",
        tokens=2,
        provider="static",
        model="model",
        generated_at=2.0,
    )

    store.write_summary(old)
    store.write_summary(new)

    assert store.get_summary("hash-a", "static:model") == new


def test_memory_event_repository_round_trip(store: SqliteStore) -> None:
    turn1 = CanonicalTurn(
        turn_id="turn-1",
        session_id="sess-memory",
        conversation_id="conv-memory",
        request_id="req-1",
        turn_index=0,
        timestamp=1.0,
        user_text="先熟悉 ctxpress 项目",
        assistant_text="已阅读项目结构",
        tool_outline="Read ctxpress/cli.py",
        source_refs=("src:readme",),
        content_hash="hash-turn-1",
        metadata={"provider": "anthropic"},
        created_at=1.0,
    )
    turn2 = CanonicalTurn(
        turn_id="turn-2",
        session_id="sess-memory",
        conversation_id="conv-memory",
        request_id="req-2",
        turn_index=1,
        timestamp=2.0,
        user_text="讨论 Retrieve 细节",
        assistant_text="拆解了 ES-Mem retrieval",
        source_refs=("src:doc",),
        content_hash="hash-turn-2",
        created_at=2.0,
    )
    signal = TurnTopicSignal(
        signal_id="signal-1",
        turn_id="turn-1",
        topic="ctxpress refactor",
        keywords=("memory", "retrieval", "assembly"),
        topic_text="ctxpress refactor memory retrieval assembly",
        embedding_ref="emb:signal-1",
        extractor_model="test-topic",
        prompt_version="topic-v1",
        content_hash="hash-signal-1",
        created_at=1.1,
    )
    embedding = EmbeddingRecord(
        embedding_ref="emb:signal-1",
        provider="test",
        model="test-embed",
        dims=3,
        vector=(0.1, 0.2, 0.3),
        text_hash="hash-embedding-1",
        created_at=1.05,
    )
    candidate = BoundaryCandidate(
        candidate_id="bc-1",
        session_id="sess-memory",
        left_turn_id="turn-1",
        right_turn_id="turn-2",
        mi_score=0.12,
        quantile_threshold=0.20,
        created_at=2.1,
    )
    decision = BoundaryDecision(
        decision_id="bd-1",
        candidate_id="bc-1",
        high_label="Topic_Shift",
        high_prob=0.87,
        low_label="Direct_Resp",
        low_prob=0.10,
        boundary_probability=0.885,
        accepted=True,
        model="test-boundary",
        prompt_version="boundary-v1",
        created_at=2.2,
    )
    event = MemoryEvent(
        event_id="event-1",
        session_id="sess-memory",
        conversation_id="conv-memory",
        event_index=0,
        start_turn_id="turn-1",
        end_turn_id="turn-2",
        start_ts=1.0,
        end_ts=2.0,
        status="closed",
        summary_id="summary-1",
        boundary_anchor_id="anchor-1",
        raw_context_ref_id="rawctx-1",
        created_at=1.0,
        updated_at=2.3,
    )
    anchor = BoundaryAnchor(
        boundary_anchor_id="anchor-1",
        from_event_id=None,
        to_event_id="event-1",
        text="从项目熟悉切换到 Retrieve 方案讨论。",
        embedding_ref="emb:anchor-1",
        boundary_turn_ids=("turn-1", "turn-2"),
        model="test-anchor",
        prompt_version="anchor-v1",
        created_at=2.4,
    )
    summary = EventSummary(
        summary_id="summary-1",
        event_id="event-1",
        text="讨论 ctxpress 的 memory/retrieval/assembly 重构。",
        keywords=("ctxpress", "MemoryEvent", "Card"),
        embedding_ref="emb:summary-1",
        model="test-summary",
        prompt_version="summary-v1",
        content_hash="hash-summary-1",
        created_at=2.5,
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="rawctx-1",
        event_id="event-1",
        canonical_turn_ids=("turn-1", "turn-2"),
        source_refs=("src:readme", "src:doc"),
        atom_ids=("atom:1",),
        payload_refs=("payload:req-1",),
        created_at=2.6,
    )
    retrieval_index = EventRetrievalIndex(
        event_id="event-1",
        summary_id="summary-1",
        content_hash="hash-summary-1",
        source_fact_ids=("fact-1", "fact-2"),
        retrieval_text_hash="hash-retrieval-text",
        embedding_ref="emb:signal-1",
        created_at=2.7,
        updated_at=2.8,
    )

    store.write_canonical_turn(turn1)
    store.write_canonical_turn(turn2)
    store.write_embedding_record(embedding)
    store.write_turn_topic_signal(signal)
    store.write_boundary_candidate(candidate)
    store.write_boundary_decision(decision)
    store.write_memory_event(event, turn_ids=("turn-1", "turn-2"))
    store.write_boundary_anchor(anchor)
    store.write_event_summary(summary)
    store.write_event_retrieval_index(retrieval_index)
    store.write_raw_event_context_ref(raw_ref)

    assert store.get_canonical_turn("turn-1") == turn1
    assert store.list_canonical_turns("sess-memory") == [turn1, turn2]
    assert store.get_embedding_record("emb:signal-1") == embedding
    assert store.get_turn_topic_signal("signal-1") == signal
    assert store.list_turn_topic_signals("sess-memory") == [signal]
    assert store.list_boundary_candidates("sess-memory") == [candidate]
    assert store.get_boundary_decision("bd-1") == decision
    assert store.get_memory_event("event-1") == event
    assert store.list_memory_events("sess-memory") == [event]
    assert store.list_memory_event_turn_ids("event-1") == ("turn-1", "turn-2")
    assert store.get_boundary_anchor("anchor-1") == anchor
    assert store.get_event_summary("summary-1") == summary
    assert store.get_event_retrieval_index("event-1") == retrieval_index
    assert store.list_event_retrieval_indexes("sess-memory") == [retrieval_index]
    assert store.get_raw_event_context_ref("rawctx-1") == raw_ref


def test_delete_sessions_cleans_memory_event_artifacts(store: SqliteStore) -> None:
    turn = CanonicalTurn(
        turn_id="turn-delete",
        session_id="sess-delete-memory",
        turn_index=0,
        timestamp=1.0,
    )
    signal = TurnTopicSignal(
        signal_id="signal-delete",
        turn_id="turn-delete",
        topic="delete memory",
        embedding_ref="emb-delete",
    )
    embedding = EmbeddingRecord(
        embedding_ref="emb-delete",
        provider="test",
        model="test-embed",
        dims=2,
        vector=(1.0, 0.0),
        text_hash="hash-delete",
    )
    candidate = BoundaryCandidate(
        candidate_id="bc-delete",
        session_id="sess-delete-memory",
        left_turn_id="turn-delete",
        right_turn_id="turn-delete",
        mi_score=0.1,
        quantile_threshold=0.2,
    )
    decision = BoundaryDecision(
        decision_id="bd-delete",
        candidate_id="bc-delete",
        high_label="Topic_Shift",
        high_prob=0.9,
        low_label="Direct_Resp",
        low_prob=0.1,
        boundary_probability=0.9,
        accepted=True,
    )
    event = MemoryEvent(
        event_id="event-delete",
        session_id="sess-delete-memory",
        conversation_id=None,
        event_index=0,
        start_turn_id="turn-delete",
        end_turn_id="turn-delete",
    )
    anchor = BoundaryAnchor(
        boundary_anchor_id="anchor-delete",
        from_event_id=None,
        to_event_id="event-delete",
        text="bootstrap event",
    )
    summary = EventSummary(
        summary_id="summary-delete",
        event_id="event-delete",
        text="delete session memory",
    )
    raw_ref = RawEventContextRef(
        raw_context_ref_id="raw-delete",
        event_id="event-delete",
        canonical_turn_ids=("turn-delete",),
    )
    retrieval_index = EventRetrievalIndex(
        event_id="event-delete",
        summary_id="summary-delete",
        content_hash="hash-delete",
        source_fact_ids=(),
        retrieval_text_hash="hash-delete-index",
        embedding_ref="emb-delete",
    )

    store.write_canonical_turn(turn)
    store.write_embedding_record(embedding)
    store.write_turn_topic_signal(signal)
    store.write_boundary_candidate(candidate)
    store.write_boundary_decision(decision)
    store.write_memory_event(event, turn_ids=("turn-delete",))
    store.write_boundary_anchor(anchor)
    store.write_event_summary(summary)
    store.write_event_retrieval_index(retrieval_index)
    store.write_raw_event_context_ref(raw_ref)

    store.delete_sessions(["sess-delete-memory"])

    assert store.get_canonical_turn("turn-delete") is None
    assert store.get_embedding_record("emb-delete") is None
    assert store.get_turn_topic_signal("signal-delete") is None
    assert store.list_boundary_candidates("sess-delete-memory") == []
    assert store.get_boundary_decision("bd-delete") is None
    assert store.get_memory_event("event-delete") is None
    assert store.list_memory_event_turn_ids("event-delete") == ()
    assert store.get_boundary_anchor("anchor-delete") is None
    assert store.get_event_summary("summary-delete") is None
    assert store.get_event_retrieval_index("event-delete") is None
    assert store.get_raw_event_context_ref("raw-delete") is None


def test_pipeline_trace_record_lists_round_trip(store: SqliteStore) -> None:
    from dataclasses import replace

    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import EstimateCounter
    from ctxpress.recipe.materializer import materialize_recipe_payload
    from ctxpress.recipe.model import (
        AssemblyItem,
        AssemblyPlan,
        Depth,
        Level,
        Recipe,
        RecipeMetadata,
    )

    raw = {
        "model": "claude-sonnet-4",
        "system": "You are helpful.",
        "messages": [{"role": "user", "content": "remember this"}],
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "anthropic", "req_trace", "sess_trace", counter)
    target = atoms[-1]
    plan = AssemblyPlan(
        plan_id="assembly:req_trace",
        request_id="req_trace",
        base_request_id="req_trace",
        session_id="sess_trace",
        conversation_id=None,
        items=(
            AssemblyItem(
                item_id="event:trace",
                block_id="event:trace",
                resolved_atom_ids=(target.atom_id,),
                depth=Depth.SUMMARY,
                placement="manifest",
                token_estimate=24,
            ),
        ),
    )
    recipe = Recipe(
        recipe_id="recipe:req_trace",
        request_id="req_trace",
        conversation_id=None,
        session_id="sess_trace",
        base_request_id="req_trace",
        block_levels={target.atom_id: Level.L3_FULL},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=1.0,
            finalized_at=2.0,
            estimated_tokens_in=24,
            estimated_tokens_saved=0,
            apply_status="applied",
        ),
    )
    materialized = replace(
        materialize_recipe_payload(raw, "anthropic", atoms, recipe, counter),
        plan_id=plan.plan_id,
        metadata={
            "candidate_set": {"candidate_cards": [{"card_id": "event:trace"}]},
            "assembly_plan": {"plan_id": plan.plan_id, "items": [{"card_id": "event:trace"}]},
        },
    )

    store.write_assembly_plan(plan)
    store.write_materialized_payload(materialized, session_id="sess_trace")

    plans = store.list_assembly_plan_records(request_id="req_trace")
    payloads = store.list_materialized_payload_records(request_id="req_trace")
    assert plans[0]["plan_id"] == "assembly:req_trace"
    assert plans[0]["items"][0]["item_id"] == "event:trace"
    assert payloads[0]["plan_id"] == "assembly:req_trace"
    assert payloads[0]["metadata"]["candidate_set"]["candidate_cards"][0]["card_id"] == "event:trace"


def test_forwarded_payload_round_trip(store: SqliteStore) -> None:
    payload = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "hello"}],
    }
    store.write_forwarded_payload(
        request_id="req_forwarded",
        session_id="sess_forwarded",
        provider_format="anthropic",
        payload=payload,
        body_bytes=128,
        payload_hash="sha256:forwarded",
        source="auto_memory",
        created_at=12.5,
    )

    record = store.get_forwarded_payload("req_forwarded")

    assert record is not None
    assert record["request_id"] == "req_forwarded"
    assert record["session_id"] == "sess_forwarded"
    assert record["provider_format"] == "anthropic"
    assert record["payload"] == payload
    assert record["body_bytes"] == 128
    assert record["payload_hash"] == "sha256:forwarded"
    assert record["source"] == "auto_memory"
    assert record["scrubbed"] is True
    assert record["created_at"] == 12.5


def test_m6_feedback_artifacts_round_trip(store: SqliteStore) -> None:
    event = FeedbackEvent(
        event_id="fb1",
        event_type="edit_summary",
        request_id="req1",
        session_id="sess1",
        conversation_id="conv1",
        target_type="block",
        target_id="atom:1",
        target_content_hash="hash1",
        payload_before={"summary": "old"},
        payload_after={"summary": "new"},
        created_at=1.0,
    )
    summary = SummaryArtifact(
        summary_id="sum1",
        target_block_id="atom:1",
        resolved_atom_ids=("atom:1",),
        content_hash="hash1",
        summary_text="human summary",
        created_at=1.0,
        updated_at=2.0,
        source_refs=("ref1",),
        request_id="req1",
        session_id="sess1",
        conversation_id="conv1",
    )
    candidate = SemanticCandidate(
        candidate_id="cand1",
        kind="constraint",
        text="must keep raw available",
        state="candidate",
        source="rule",
        confidence=0.8,
        target_block_id="atom:1",
        resolved_atom_ids=("atom:1",),
        content_hash="hash1",
        source_refs=("ref1",),
        rationale="test",
        created_at=1.0,
        updated_at=1.0,
        request_id="req1",
        session_id="sess1",
        conversation_id="conv1",
    )
    semantic = SemanticBlock(
        block_id="sem1",
        block_type="constraint",
        semantic_id="semid1",
        candidate_id="cand1",
        text="must keep raw available",
        trust_level="human_confirmed",
        strength="guideline",
        status="active",
        resolved_atom_ids=("atom:1",),
        content_hash="hash1",
        source_refs=("ref1",),
        created_at=2.0,
        updated_at=2.0,
        request_id="req1",
        session_id="sess1",
        conversation_id="conv1",
    )
    saved = SavedRecipe(
        saved_recipe_id="saved1",
        name="Conversation default",
        scope="conversation",
        status="active",
        source_plan_id="plan1",
        recipe_compat={"block_levels": {"atom:1": "L1_PREVIEW"}},
        selectors={"kind": "conversation"},
        created_at=1.0,
        updated_at=1.0,
        request_id="req1",
        session_id="sess1",
        conversation_id="conv1",
    )
    staged = StagedPlan(
        staged_plan_id="stage1",
        plan_id="plan1",
        request_id="req1",
        base_request_id="req1",
        session_id="sess1",
        conversation_id="conv1",
        status="staged",
        recipe_compat={"block_levels": {"atom:1": "L1_PREVIEW"}},
        cache_impact=CacheImpact(
            strategy="balanced",
            risk="safe",
            invalidated_cached_tokens=0,
            confidence="high",
        ),
        created_at=1.0,
    )

    store.write_feedback_event(event)
    store.write_summary_artifact(summary)
    store.write_semantic_candidate(candidate)
    store.write_semantic_block(semantic)
    store.write_saved_recipe(saved)
    store.write_staged_plan(staged)

    assert store.list_feedback_events(request_id="req1")[0] == event
    assert store.get_effective_summary_for_atom("atom:1", "hash1") == summary
    assert store.get_semantic_candidate("cand1") == candidate
    assert store.list_semantic_blocks(conversation_id="conv1")[0] == semantic
    assert store.list_saved_recipes(scope="conversation")[0] == saved
    assert store.get_staged_plan("stage1") == staged
    store.set_staged_plan_status("stage1", "applied")
    assert store.get_staged_plan("stage1").status == "applied"


def test_delete_sessions_cleans_architecture_derived_artifacts(store: SqliteStore) -> None:
    from ctxpress.blocks.descriptors import contract_blocks_from_atoms
    from ctxpress.blocks.grouper import group_atoms
    from ctxpress.observe.tokens import EstimateCounter
    from ctxpress.recipe.materializer import materialize_recipe_payload
    from ctxpress.recipe.model import (
        AssemblyItem,
        AssemblyPlan,
        Depth,
        Level,
        Recipe,
        RecipeMetadata,
    )

    raw = {
        "model": "claude-sonnet-4",
        "system": "You are helpful.",
        "messages": [
            {"role": "user", "content": "old question"},
            {"role": "assistant", "content": "old answer"},
            {"role": "user", "content": "current"},
        ],
        "max_tokens": 16,
    }
    counter = EstimateCounter()
    atoms = group_atoms(raw, "anthropic", "req_del", "sess_del", counter)
    blocks, descriptors, refs, spans = contract_blocks_from_atoms(
        atoms,
        provider_format="anthropic",
        turn_id="req_del",
    )
    store.write_source_refs(refs, spans, session_id="sess_del")
    store.write_block_descriptors(
        blocks,
        descriptors,
        session_id="sess_del",
        request_id="req_del",
    )

    target = [atom for atom in atoms if not atom.protected][0]
    recipe = Recipe(
        recipe_id="recipe:delete",
        request_id="req_del",
        conversation_id=None,
        session_id="sess_del",
        base_request_id="req_del",
        block_levels={target.atom_id: Level.L1_PREVIEW},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=1.0,
            finalized_at=2.0,
            estimated_tokens_in=10,
            estimated_tokens_saved=1,
            apply_status="applied",
        ),
    )
    store.write_recipe(recipe)
    plan = AssemblyPlan(
        plan_id="plan_delete",
        request_id="req_del",
        base_request_id="req_del",
        session_id="sess_del",
        conversation_id=None,
        items=(
            AssemblyItem(
                item_id="item_delete",
                block_id=str(target.atom_id),
                resolved_atom_ids=(target.atom_id,),
                depth=Depth.PREVIEW,
            ),
        ),
    )
    store.write_assembly_plan(plan)
    mat = materialize_recipe_payload(raw, "anthropic", atoms, recipe, counter)
    store.write_materialized_payload(mat, session_id="sess_del")
    store.write_forwarded_payload(
        request_id="req_del",
        session_id="sess_del",
        provider_format="anthropic",
        payload=raw,
        body_bytes=64,
        payload_hash="sha256:delete-forwarded",
        source="transparent",
        created_at=1.0,
    )

    deleted_summary = SummaryRecord(
        content_hash="hash-del",
        model_key="static:model",
        block_kind="USER_MSG",
        summary_text="delete me",
        tokens=2,
        provider="static",
        model="model",
        generated_at=1.0,
    )
    kept_summary = SummaryRecord(
        content_hash="hash-keep",
        model_key="static:model",
        block_kind="USER_MSG",
        summary_text="keep me",
        tokens=2,
        provider="static",
        model="model",
        generated_at=1.0,
    )
    store.write_summary(deleted_summary, session_id="sess_del", block_id="blk_del")
    store.write_summary(kept_summary, session_id="sess_keep", block_id="blk_keep")
    store.write_feedback_event(
        FeedbackEvent(
            event_id="fb_del",
            event_type="edit_summary",
            request_id="req_del",
            session_id="sess_del",
            conversation_id=None,
            target_type="block",
            target_id="blk_del",
            target_content_hash="hash-del",
            payload_after={"summary": "delete"},
            created_at=1.0,
        )
    )
    store.write_summary_artifact(
        SummaryArtifact(
            summary_id="sum_del",
            target_block_id="blk_del",
            resolved_atom_ids=("atom_del",),
            content_hash="hash-del",
            summary_text="delete human summary",
            request_id="req_del",
            session_id="sess_del",
        )
    )
    store.write_semantic_candidate(
        SemanticCandidate(
            candidate_id="cand_del",
            kind="constraint",
            text="delete candidate",
            state="candidate",
            source="rule",
            confidence=0.9,
            target_block_id="blk_del",
            resolved_atom_ids=("atom_del",),
            content_hash="hash-del",
            source_refs=(),
            rationale="test",
            created_at=1.0,
            updated_at=1.0,
            request_id="req_del",
            session_id="sess_del",
        )
    )
    store.write_semantic_block(
        SemanticBlock(
            block_id="sem_del",
            block_type="constraint",
            semantic_id="sem_id_del",
            candidate_id="cand_del",
            text="delete semantic",
            trust_level="human_confirmed",
            strength="guideline",
            status="active",
            session_id="sess_del",
        )
    )
    store.write_saved_recipe(
        SavedRecipe(
            saved_recipe_id="saved_del",
            name="delete recipe",
            scope="conversation",
            status="active",
            source_plan_id=None,
            recipe_compat={"block_levels": {"atom_del": "L1_PREVIEW"}},
            session_id="sess_del",
        )
    )
    store.write_staged_plan(
        StagedPlan(
            staged_plan_id="stage_del",
            plan_id="plan_del",
            request_id="req_del",
            base_request_id="req_del",
            session_id="sess_del",
            conversation_id=None,
            status="staged",
            recipe_compat={"block_levels": {"atom_del": "L1_PREVIEW"}},
            cache_impact=CacheImpact(),
            created_at=1.0,
        )
    )

    store.delete_sessions(["sess_del"])

    assert store._conn.execute("SELECT count(*) FROM source_refs").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM source_spans").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM context_blocks").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM block_descriptors").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM assembly_plans").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM materialized_payloads").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM forwarded_payloads").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM feedback_events").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM summary_artifacts").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM semantic_candidates").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM semantic_blocks").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM semantic_units").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM saved_recipes").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM staged_plans").fetchone()[0] == 0
    assert store._conn.execute("SELECT count(*) FROM recipes").fetchone()[0] == 0
    assert store.get_summary("hash-del", "static:model") is None
    assert store.get_summary("hash-keep", "static:model") == kept_summary


def test_segments_round_trip_and_replace(store: SqliteStore) -> None:
    from ctxpress.blocks.model import Segment, SegmentId
    from ctxpress.recipe.model import AtomId

    first = [
        Segment(
            segment_id=SegmentId("seg:one"),
            session_id="sess_seg",
            label="Auth flow",
            position=0,
            atom_ids=(AtomId("atom:a"), AtomId("atom:b")),
            generated_at=10.0,
            provider="anthropic",
            model="claude-haiku",
            status="frozen",
            boundary_confidence=0.91,
            thread_id="thread:auth",
            start_unit_id="unit:a",
            end_unit_id="unit:b",
            tokens=123,
            metadata={"boundary_reason": "high_confidence_shift"},
        )
    ]
    store.write_segments("sess_seg", first)
    assert store.get_segments("sess_seg") == first

    second = [
        Segment(
            segment_id=SegmentId("seg:two"),
            session_id="sess_seg",
            label="Tests",
            position=0,
            atom_ids=(AtomId("atom:c"),),
            generated_at=11.0,
            provider="fallback",
            model="compact-v1",
            manual_locked=True,
        )
    ]
    store.write_segments("sess_seg", second)
    assert store.get_segments("sess_seg") == second


def test_semantic_units_round_trip(store: SqliteStore) -> None:
    from types import SimpleNamespace

    unit = SimpleNamespace(
        unit_id="unit:one",
        position=0,
        atom_ids=("atom:a", "atom:b"),
        role_mix="USER_MSG+ASSISTANT_MSG",
        text_hash="hash-text",
        tokens=42,
        embedding_ref=None,
        metadata={"intent": "discussion"},
    )

    store.write_semantic_units("sess_units", [unit])

    assert store.get_semantic_units("sess_units") == [
        {
            "unit_id": "unit:one",
            "session_id": "sess_units",
            "position": 0,
            "atom_ids": ["atom:a", "atom:b"],
            "role_mix": "USER_MSG+ASSISTANT_MSG",
            "text_hash": "hash-text",
            "tokens": 42,
            "embedding_ref": None,
            "metadata": {"intent": "discussion"},
        }
    ]


def test_segment_rewrite_does_not_change_saved_recipe(store: SqliteStore) -> None:
    from ctxpress.blocks.model import Segment, SegmentId
    from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

    recipe = Recipe(
        recipe_id="recipe:stable",
        request_id="req_seg",
        conversation_id=None,
        session_id="sess_seg_recipe",
        base_request_id="req_seg",
        block_levels={AtomId("atom:a"): Level.L4_STUB},
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=1.0,
            finalized_at=2.0,
            estimated_tokens_in=100,
            estimated_tokens_saved=40,
            apply_status="applied",
        ),
    )
    store.write_recipe(recipe)
    store.write_segments(
        "sess_seg_recipe",
        [
            Segment(
                segment_id=SegmentId("seg:old"),
                session_id="sess_seg_recipe",
                label="Old",
                position=0,
                atom_ids=(AtomId("atom:a"),),
                generated_at=1.0,
                provider="fallback",
                model="compact-v1",
            )
        ],
    )

    store.write_segments(
        "sess_seg_recipe",
        [
            Segment(
                segment_id=SegmentId("seg:new"),
                session_id="sess_seg_recipe",
                label="New",
                position=0,
                atom_ids=(AtomId("atom:a"),),
                generated_at=2.0,
                provider="anthropic",
                model="claude-haiku",
            )
        ],
    )

    saved = store.get_recipe_for_request("req_seg")
    assert saved is not None
    assert saved.block_levels == {AtomId("atom:a"): Level.L4_STUB}
    assert saved.recipe_id == "recipe:stable"


def test_wal_mode_enabled(store: SqliteStore) -> None:
    assert store.journal_mode().lower() == "wal"


def test_secrets_scrubbed(store: SqliteStore) -> None:
    """Scrubbing covers: Authorization, X-Api-Key, anthropic-api-key, api-key
    header keys (case-insensitive) and sk-ant-*/sk-proj-*/sk-* body prefixes
    with word boundaries."""
    body = {
        "model": "claude-x",
        "messages": [{"role": "user", "content": "hi"}],
        "headers": {
            "Authorization": "Bearer sk-ant-api03-abc123def456",
            "X-Api-Key": "sk-proj-xyz789ghi012",
            "anthropic-api-key": "sk-ant-special-key-here",
            "api-key": "sk-regular-key-value",
            "Content-Type": "application/json",
        },
        "nested": {
            "token": "sk-ant-nested-key-123456",
            "safe": "hello world",
        },
    }
    store.write_event(_start("r_secret"), body=body)
    row = store._conn.execute(
        "SELECT raw_request_json FROM canonical_turns WHERE turn_id = 'r_secret'"
    ).fetchone()
    assert row is not None
    stored = json.loads(row[0])
    h = stored["headers"]
    assert h["Authorization"] == "[REDACTED]"
    assert h["X-Api-Key"] == "[REDACTED]"
    assert h["anthropic-api-key"] == "[REDACTED]"
    assert h["api-key"] == "[REDACTED]"
    assert h["Content-Type"] == "application/json"
    assert stored["nested"]["safe"] == "hello world"
    assert stored["nested"]["token"] == "[REDACTED]"


def test_cross_restart_recovery(db_path: Path) -> None:
    s1 = SqliteStore(db_path)
    s1.write_event(_start("r1", sid="s1"))
    s1.write_event(_end("r1"))
    s1.write_event(_start("r2", sid="s1"))
    s1.write_event(_end("r2"))
    s1.close()

    s2 = SqliteStore(db_path)
    events = s2.iter_recent_events(limit=100)
    s2.close()

    assert len(events) == 4
    assert isinstance(events[0], RequestStart)
    assert isinstance(events[1], RequestEnd)
    assert events[0].request_id == "r1"
    assert events[1].request_id == "r1"
    assert events[2].request_id == "r2"


def test_scrub_secrets_unit() -> None:
    raw = {
        "Authorization": "Bearer sk-ant-api03-abc",
        "x-api-key": "sk-proj-xyz",
        "Anthropic-Api-Key": "sk-ant-foo",
        "Api-Key": "sk-bar",
        "safe_key": "sk-ant-embedded-in-value",
    }
    scrubbed = _scrub_secrets(raw)
    assert scrubbed["Authorization"] == "[REDACTED]"
    assert scrubbed["x-api-key"] == "[REDACTED]"
    assert scrubbed["Anthropic-Api-Key"] == "[REDACTED]"
    assert scrubbed["Api-Key"] == "[REDACTED]"
    assert scrubbed["safe_key"] == "[REDACTED]"


def test_scrub_preserves_safe_values() -> None:
    raw = {
        "Content-Type": "application/json",
        "model": "claude-sonnet-4-20250514",
        "message": "Hello, world! sk- is short.",
    }
    scrubbed = _scrub_secrets(raw)
    assert scrubbed["Content-Type"] == "application/json"
    assert scrubbed["model"] == "claude-sonnet-4-20250514"
    assert scrubbed["message"] == "Hello, world! sk- is short."


def test_future_schema_version_rejected(db_path: Path) -> None:
    s = SqliteStore(db_path)
    s._conn.execute("PRAGMA user_version = 999")
    s._conn.commit()
    s.close()

    with pytest.raises(RuntimeError, match="newer than supported"):
        SqliteStore(db_path)


def test_write_ahead_store_dual_write(db_path: Path) -> None:
    mem = MemoryStore()
    sqlite = SqliteStore(db_path)
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)

    was.handle(_start("r1", sid="s1"))
    was.handle(_end("r1"))

    time.sleep(0.3)

    assert len(mem.list_sessions()) == 1
    assert mem.total_turns() == 1
    assert sqlite.event_count() == 2

    was.close()


def test_write_ahead_flush_waits_for_sqlite_queue(db_path: Path) -> None:
    mem = MemoryStore()
    sqlite = SqliteStore(db_path)
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)

    was.handle(_start("r1", sid="s1"))
    was.handle(_end("r1"))
    was.flush()

    assert sqlite.event_count() == 2
    assert sqlite.get_canonical_turn("r1") is not None

    was.close()


def test_write_ahead_store_cold_start(db_path: Path) -> None:
    sqlite = SqliteStore(db_path)
    sqlite.write_event(_start("r1", sid="s1"))
    sqlite.write_event(_end("r1"))
    sqlite.write_event(_start("r2", sid="s1"))
    sqlite.write_event(_end("r2"))
    sqlite.close()

    mem = MemoryStore()
    sqlite2 = SqliteStore(db_path)
    was = WriteAheadStore(mem=mem, sqlite=sqlite2, warmup_events=100)

    sessions = mem.list_sessions()
    assert len(sessions) == 1
    assert sessions[0].turn_count == 2

    was.close()


def test_sessions_and_turns_populated(store: SqliteStore) -> None:
    body = {
        "model": "claude-x",
        "messages": [
            {"role": "user", "content": "old"},
            {
                "role": "assistant",
                "content": [
                    {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}}
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "file body"}
                ],
            },
            {"role": "user", "content": "current canonical request"},
        ],
    }
    store.write_event(
        _start("r1", sid="s1", format="anthropic", model="claude-x"),
        body=body,
    )
    store.write_event(_end("r1"))

    sess = store._conn.execute("SELECT session_id, turn_count, fmt, model FROM sessions").fetchone()
    assert sess == ("s1", 1, "anthropic", "claude-x")

    turns = store._conn.execute(
        "SELECT turn_id, session_id, turn_index, request_id, user_text, tool_outline, "
        "source_refs_json, content_hash FROM canonical_turns"
    ).fetchall()
    assert len(turns) == 1
    assert turns[0][0:5] == ("r1", "s1", 0, "r1", "current canonical request")
    assert turns[0][5] == ""
    assert json.loads(turns[0][6])
    assert turns[0][7]

    store.write_event(_start("r2", sid="s1"))
    store.write_event(_end("r2"))

    turns = store._conn.execute(
        "SELECT turn_id, turn_index FROM canonical_turns ORDER BY turn_index"
    ).fetchall()
    assert len(turns) == 2
    assert turns[0][1] == 0
    assert turns[1][1] == 1


def test_end_updates_canonical_turn(store: SqliteStore) -> None:
    store.write_event(_start("r1", sid="s1"))
    before = store.get_canonical_turn("r1")
    assert before is not None
    store.write_event(
        _end(
            "r1",
            usage=TokenUsage(input_tokens=100, output_tokens=50),
            response_text="assistant answer full",
            response_preview="assistant answer",
            response_text_chars=len("assistant answer full"),
        )
    )

    row = store._conn.execute(
        "SELECT usage_json, assistant_text, response_id, content_hash, response_text, metadata_json "
        "FROM canonical_turns WHERE turn_id = 'r1'"
    ).fetchone()
    usage = json.loads(row[0])
    assert usage["input_tokens"] == 100
    assert usage["output_tokens"] == 50
    assert row[1] == "assistant answer full"
    assert row[2] == "r1"
    assert row[3] != before.content_hash
    assert row[4] == "assistant answer full"
    metadata = json.loads(row[5])
    assert metadata["assistant_preview"] == "assistant answer"
    assert metadata["assistant_full_chars"] == len("assistant answer full")
    assert metadata["assistant_truncated"] is False
    payload = store._conn.execute(
        "SELECT payload FROM events WHERE kind = 'request_end' AND request_id = 'r1'"
    ).fetchone()[0]
    assert "assistant answer full" not in payload
    assert "response_text" not in json.loads(payload)


def test_auxiliary_title_request_is_observation_only_canonical_turn(
    store: SqliteStore,
) -> None:
    body = {
        "model": "mimo-v2.5-pro",
        "messages": [
            {"role": "system", "content": "You are a title generator."},
            {"role": "user", "content": "Generate a title for this conversation:"},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": "介绍这个项目"},
                    {
                        "type": "text",
                        "text": "<system-reminder>\n# Plan Mode\n</system-reminder>",
                    },
                ],
            },
        ],
    }
    store.write_event(
        _start("r_title", sid="s_title", format="openai-chat", model="mimo-v2.5-pro"),
        body=body,
    )
    store.write_event(
        _end(
            "r_title",
            response_text="项目介绍",
            response_preview="项目介绍",
            response_text_chars=len("项目介绍"),
        )
    )

    turn = store.get_canonical_turn("r_title")
    assert turn is not None
    assert turn.user_text == "介绍这个项目"
    assert turn.assistant_text == "项目介绍"
    assert turn.metadata["request_kind"] == "auxiliary"
    assert turn.metadata["memory_kind"] == "observation_only"
    assert turn.metadata["logical_turn_status"] == "auxiliary"


def test_tool_call_provider_request_becomes_logical_turn_only_on_final_answer(
    store: SqliteStore,
) -> None:
    first_body = {
        "model": "claude-x",
        "messages": [{"role": "user", "content": "定位 pytest 失败原因"}],
    }
    store.write_event(
        _start("r_tool", sid="s_tool", format="anthropic", model="claude-x"),
        body=first_body,
    )
    store.write_event(
        _end(
            "r_tool",
            response_tool_call_count=1,
            response_tool_names=("Read",),
        )
    )

    tool_turn = store.get_canonical_turn("r_tool")
    assert tool_turn is not None
    assert tool_turn.metadata["memory_kind"] == "provider_request"
    assert tool_turn.metadata["logical_turn_status"] == "open_tool_call"
    assert tool_turn.metadata["response_tool_call_count"] == 1

    final_body = {
        "model": "claude-x",
        "messages": [
            {"role": "user", "content": "定位 pytest 失败原因"},
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {}}],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": "FAILED tests/test_user.py",
                    }
                ],
            },
        ],
    }
    store.write_event(
        _start("r_final", sid="s_tool", format="anthropic", model="claude-x"),
        body=final_body,
    )
    store.write_event(
        _end(
            "r_final",
            response_text="fixture 初始化顺序导致测试失败。",
            response_preview="fixture 初始化顺序导致测试失败。",
            response_text_chars=len("fixture 初始化顺序导致测试失败。"),
        )
    )

    final_turn = store.get_canonical_turn("r_final")
    assert final_turn is not None
    assert final_turn.user_text == "定位 pytest 失败原因"
    assert "tool_use Read (toolu_1)" in final_turn.tool_outline
    assert "tool_result FAILED tests/test_user.py (toolu_1)" in final_turn.tool_outline
    assert final_turn.assistant_text == "fixture 初始化顺序导致测试失败。"
    assert final_turn.metadata["memory_kind"] == "logical_turn"
    assert final_turn.metadata["logical_turn_status"] == "closed"
    assert final_turn.metadata["logical_final_request_id"] == "r_final"


def test_end_falls_back_to_preview_for_legacy_response_events(store: SqliteStore) -> None:
    store.write_event(_start("r_preview", sid="s1"))

    store.write_event(_end("r_preview", response_preview="preview only"))

    row = store._conn.execute(
        "SELECT response_text, assistant_text FROM canonical_turns WHERE turn_id = 'r_preview'"
    ).fetchone()
    assert row[0] == "preview only"
    assert row[1] == "preview only"


def test_end_caps_persisted_response_text_when_configured(db_path: Path) -> None:
    store = SqliteStore(db_path, response_text_max_chars=8)
    try:
        store.write_event(_start("r_cap", sid="s1"))
        store.write_event(
            _end(
                "r_cap",
                response_text="assistant answer full",
                response_preview="assistant answer",
                response_text_chars=len("assistant answer full"),
            )
        )

        row = store._conn.execute(
            "SELECT response_text, assistant_text, metadata_json "
            "FROM canonical_turns WHERE turn_id = 'r_cap'"
        ).fetchone()
        assert row[0] == "assistan"
        assert row[1] == "assistan"
        metadata = json.loads(row[2])
        assert metadata["assistant_full_chars"] == len("assistant answer full")
        assert metadata["assistant_truncated"] is True
    finally:
        store.close()


def test_event_serialization_roundtrip(store: SqliteStore) -> None:
    start = _start("r_round", sid="s_round", payload_analysis=_analysis())
    store.write_event(start)
    events = store.iter_recent_events(limit=10)
    assert len(events) == 1
    recovered = events[0]
    assert isinstance(recovered, RequestStart)
    assert recovered.request_id == "r_round"
    assert recovered.session_id == "s_round"
    assert recovered.payload_analysis.total_tokens == 10


def test_request_end_has_session_id(store: SqliteStore) -> None:
    store.write_event(_start("r1", sid="s_my_session"))
    store.write_event(_end("r1"))

    rows = store._conn.execute("SELECT session_id, kind FROM events ORDER BY id").fetchall()
    assert rows[0] == ("s_my_session", "request_start")
    assert rows[1][0] == "s_my_session"
    assert rows[1][1] == "request_end"


def test_close_drains_pending_writes(db_path: Path) -> None:
    mem = MemoryStore()
    sqlite = SqliteStore(db_path)
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)

    n = 20
    for i in range(n):
        rid = f"r_{i}"
        was.handle(_start(rid, sid="s1"))
        was.handle(_end(rid))

    was.close()

    verify = SqliteStore(db_path)
    assert verify.event_count() == n * 2
    verify.close()


def test_delete_sessions_persists_across_reopen(db_path: Path) -> None:
    s = SqliteStore(db_path)
    s.write_event(_start("r1", sid="s_del"))
    s.write_event(_end("r1"))
    s.write_event(_start("r2", sid="s_keep"))
    s.write_event(_end("r2"))

    assert s.event_count() == 4

    s.delete_sessions(["s_del"])
    assert s.event_count() == 2

    row = s._conn.execute(
        "SELECT count(*) FROM canonical_turns WHERE session_id = 's_del'"
    ).fetchone()
    assert row[0] == 0

    s.close()

    verify = SqliteStore(db_path)
    assert verify.event_count() == 2
    row = verify._conn.execute(
        "SELECT count(*) FROM canonical_turns WHERE session_id = 's_del'"
    ).fetchone()
    assert row[0] == 0
    row = verify._conn.execute(
        "SELECT count(*) FROM canonical_turns WHERE session_id = 's_keep'"
    ).fetchone()
    assert row[0] == 1
    verify.close()


def test_write_ahead_delete_sessions_barrier(db_path: Path) -> None:
    mem = MemoryStore()
    sqlite = SqliteStore(db_path)
    was = WriteAheadStore(mem=mem, sqlite=sqlite, warmup_events=100)

    was.handle(_start("r1", sid="s_del"))
    was.handle(_end("r1"))
    was.handle(_start("r2", sid="s_keep"))
    was.handle(_end("r2"))

    time.sleep(0.05)

    was.delete_sessions(["s_del"])

    assert was.get_raw_body("r1") is None
    assert mem.get_session("s_del") is None

    was.close()

    verify_store = SqliteStore(db_path)
    assert verify_store.event_count() == 2
    row = verify_store._conn.execute(
        "SELECT count(*) FROM canonical_turns WHERE session_id = 's_del'"
    ).fetchone()
    assert row[0] == 0
    row = verify_store._conn.execute(
        "SELECT count(*) FROM canonical_turns WHERE session_id = 's_keep'"
    ).fetchone()
    assert row[0] == 1
    verify_store.close()


def test_write_recipe_applied(store: SqliteStore) -> None:
    from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

    recipe = Recipe(
        recipe_id="rcp:test001",
        request_id="req001",
        conversation_id=None,
        session_id="sess001",
        base_request_id="req001",
        block_levels={AtomId("atom:a1"): Level.L4_STUB, AtomId("atom:a2"): Level.L3_FULL},
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=1000.0,
            finalized_at=1001.0,
            estimated_tokens_in=500,
            estimated_tokens_saved=200,
            apply_status="applied",
        ),
        pinned_atoms=set(),
        operations=[],
    )
    store.write_recipe(recipe)

    row = store._conn.execute(
        "SELECT * FROM recipes WHERE recipe_id = ?", ("rcp:test001",)
    ).fetchone()
    assert row is not None

    cols = [desc[0] for desc in store._conn.execute("SELECT * FROM recipes LIMIT 0").description]
    d = dict(zip(cols, row, strict=True))
    assert d["request_id"] == "req001"
    assert d["source"] == "hitl_user"
    assert d["apply_status"] == "applied"
    assert d["estimated_tokens_in"] == 500
    assert d["estimated_tokens_saved"] == 200

    rj = json.loads(d["recipe_json"])
    assert "atom:a1" in rj["block_levels"]
    assert rj["block_levels"]["atom:a1"] == 4


def test_write_recipe_round_trips_materialized_payload(store: SqliteStore) -> None:
    from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

    payload = {
        "model": "claude-sonnet-4",
        "messages": [{"role": "user", "content": "<ctxpress_selected_context>"}],
    }
    recipe = Recipe(
        recipe_id="rcp:context-materialized",
        request_id="req_context_materialized",
        conversation_id=None,
        session_id="sess_context_materialized",
        base_request_id="req_context_materialized",
        block_levels={AtomId("atom:a1"): Level.L3_FULL},
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=1000.0,
            finalized_at=1001.0,
            estimated_tokens_in=500,
            estimated_tokens_saved=0,
            apply_status="applied",
        ),
        materialized_payload=payload,
    )

    store.write_recipe(recipe)

    saved = store.get_recipe_for_request("req_context_materialized")
    assert saved is not None
    assert saved.materialized_payload == payload


def test_write_recipe_fallback_transparent(store: SqliteStore) -> None:
    from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

    recipe = Recipe(
        recipe_id="rcp:test002",
        request_id="req002",
        conversation_id=None,
        session_id="sess002",
        base_request_id="req002",
        block_levels={AtomId("atom:b1"): Level.L3_FULL},
        metadata=RecipeMetadata(
            source="hitl_fallback",
            proposed_at=2000.0,
            finalized_at=2003.0,
            estimated_tokens_in=1000,
            estimated_tokens_saved=0,
            apply_status="fallback_transparent",
        ),
        pinned_atoms=set(),
        operations=[],
    )
    store.write_recipe(recipe)

    row = store._conn.execute(
        "SELECT apply_status, estimated_tokens_saved FROM recipes WHERE recipe_id = ?",
        ("rcp:test002",),
    ).fetchone()
    assert row is not None
    assert row[0] == "fallback_transparent"
    assert row[1] == 0


def test_write_recipe_upsert(store: SqliteStore) -> None:
    import dataclasses as dc

    from ctxpress.recipe.model import Recipe, RecipeMetadata

    recipe = Recipe(
        recipe_id="rcp:upsert",
        request_id="req_upsert",
        conversation_id=None,
        session_id="sess_upsert",
        base_request_id="req_upsert",
        block_levels={},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=3000.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    store.write_recipe(recipe)

    updated = dc.replace(
        recipe,
        metadata=dc.replace(
            recipe.metadata,
            finalized_at=3001.0,
            apply_status="applied",
            estimated_tokens_saved=50,
        ),
    )
    store.write_recipe(updated)

    row = store._conn.execute(
        "SELECT apply_status, finalized_at, estimated_tokens_saved FROM recipes WHERE recipe_id = ?",
        ("rcp:upsert",),
    ).fetchone()
    assert row[0] == "applied"
    assert row[1] == 3001.0
    assert row[2] == 50


def test_get_recipe_for_request_latest_finalized(store: SqliteStore) -> None:
    from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

    draft = Recipe(
        recipe_id="rcp:latest:draft",
        request_id="req_latest",
        conversation_id=None,
        session_id="sess_latest",
        base_request_id="req_latest",
        block_levels={AtomId("atom:draft"): Level.L4_STUB},
        metadata=RecipeMetadata(
            source="auto",
            proposed_at=10.0,
            finalized_at=None,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="not_applied",
        ),
    )
    applied = Recipe(
        recipe_id="rcp:latest:applied",
        request_id="req_latest",
        conversation_id=None,
        session_id="sess_latest",
        base_request_id="req_latest",
        block_levels={AtomId("atom:applied"): Level.L0_METADATA},
        metadata=RecipeMetadata(
            source="hitl_user",
            proposed_at=11.0,
            finalized_at=12.0,
            estimated_tokens_in=80,
            estimated_tokens_saved=20,
            apply_status="applied",
        ),
    )
    fallback = Recipe(
        recipe_id="rcp:latest:fallback",
        request_id="req_latest",
        conversation_id=None,
        session_id="sess_latest",
        base_request_id="req_latest",
        block_levels={AtomId("atom:fallback"): Level.L1_PREVIEW},
        metadata=RecipeMetadata(
            source="hitl_fallback",
            proposed_at=13.0,
            finalized_at=14.0,
            estimated_tokens_in=100,
            estimated_tokens_saved=0,
            apply_status="fallback_transparent",
        ),
    )

    store.write_recipe(draft)
    store.write_recipe(applied)
    store.write_recipe(fallback)

    recipe = store.get_recipe_for_request("req_latest")

    assert recipe is not None
    assert recipe.recipe_id == "rcp:latest:fallback"
    assert recipe.metadata.apply_status == "fallback_transparent"
    assert recipe.block_levels[AtomId("atom:fallback")] == Level.L1_PREVIEW
