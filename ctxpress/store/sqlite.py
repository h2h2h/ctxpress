"""SQLite persistence layer for events, sessions, and canonical turns.

Uses the stdlib ``sqlite3`` module with WAL mode. All writes are serialized
by an internal ``threading.Lock`` so the single connection is safe to share
across threads. Reads are lock-free (WAL allows concurrent readers).

Phase 1.5 — M1 deliverable.  Refs: RFC 0002 § 4.2, § 6 / M1.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import logging
import re
import sqlite3
import threading
from pathlib import Path
from queue import Full, Queue
from threading import Semaphore
from typing import Any

from ctxpress.observe.events import (
    CacheHint,
    Event,
    MessageBreakdown,
    PayloadAnalysis,
    RequestEnd,
    RequestStart,
    SystemBlockBreakdown,
    TokenUsage,
    ToolBreakdown,
)
from ctxpress.store.memory import MemoryStore

_log = logging.getLogger(__name__)

_CURRENT_VERSION = 11
_JSON_RECORD_COLUMNS = {
    "assembly_plans": "plan_json",
    "materialized_payloads": "metadata_json",
}

_SCHEMA_V1 = """\
CREATE TABLE IF NOT EXISTS _schema_version (
    version INTEGER PRIMARY KEY,
    applied_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  TEXT NOT NULL,
    session_id  TEXT NOT NULL,
    kind        TEXT NOT NULL,
    timestamp   REAL NOT NULL,
    payload     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_session
    ON events(session_id, timestamp);
CREATE INDEX IF NOT EXISTS idx_events_request
    ON events(request_id);

CREATE TABLE IF NOT EXISTS sessions (
    session_id   TEXT PRIMARY KEY,
    first_seen   REAL NOT NULL,
    last_seen    REAL NOT NULL,
    turn_count   INTEGER NOT NULL DEFAULT 0,
    fmt          TEXT NOT NULL,
    model        TEXT
);

CREATE TABLE IF NOT EXISTS canonical_turns (
    turn_id          TEXT PRIMARY KEY,
    session_id       TEXT NOT NULL,
    turn_index       INTEGER NOT NULL,
    timestamp        REAL NOT NULL,
    raw_request_json TEXT,
    response_text    TEXT,
    usage_json       TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(session_id)
);

CREATE INDEX IF NOT EXISTS idx_turns_session
    ON canonical_turns(session_id, turn_index);
"""

_SCHEMA_V2_MIGRATION = """\
CREATE TABLE IF NOT EXISTS recipes (
    recipe_id             TEXT PRIMARY KEY,
    request_id            TEXT NOT NULL,
    base_request_id       TEXT NOT NULL,
    session_id            TEXT NOT NULL,
    conversation_id       TEXT,
    source                TEXT NOT NULL,
    proposed_at           REAL NOT NULL,
    finalized_at          REAL,
    estimated_tokens_in   INTEGER NOT NULL,
    estimated_tokens_saved INTEGER NOT NULL,
    apply_status          TEXT NOT NULL,
    recipe_json           TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recipes_request_id
    ON recipes(request_id);
CREATE INDEX IF NOT EXISTS idx_recipes_session_id
    ON recipes(session_id);
CREATE INDEX IF NOT EXISTS idx_recipes_conversation_id
    ON recipes(conversation_id);
"""

_SCHEMA_V3_MIGRATION = """\
CREATE TABLE IF NOT EXISTS summary_cache (
    content_hash  TEXT NOT NULL,
    model_key     TEXT NOT NULL,
    block_kind    TEXT NOT NULL,
    summary_text  TEXT NOT NULL,
    tokens        INTEGER NOT NULL,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    generated_at  REAL NOT NULL,
    PRIMARY KEY (content_hash, model_key)
);

CREATE INDEX IF NOT EXISTS idx_summary_cache_generated_at
    ON summary_cache(generated_at);

CREATE TABLE IF NOT EXISTS segments (
    segment_id    TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    label         TEXT NOT NULL,
    seq_index     INTEGER NOT NULL,
    generated_at  REAL NOT NULL,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    manual_locked INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_segments_session
    ON segments(session_id, seq_index);

CREATE TABLE IF NOT EXISTS segment_atoms (
    segment_id    TEXT NOT NULL,
    atom_id       TEXT NOT NULL,
    seq_index     INTEGER NOT NULL,
    PRIMARY KEY (segment_id, atom_id),
    FOREIGN KEY (segment_id) REFERENCES segments(segment_id)
);

CREATE INDEX IF NOT EXISTS idx_segment_atoms_atom
    ON segment_atoms(atom_id);
"""

_SCHEMA_V4_MIGRATION = """\
CREATE TABLE IF NOT EXISTS source_refs (
    source_ref_id  TEXT PRIMARY KEY,
    request_id     TEXT NOT NULL,
    turn_id        TEXT,
    session_id     TEXT,
    source_kind    TEXT NOT NULL,
    provider_format TEXT NOT NULL,
    raw_state      TEXT NOT NULL,
    content_hash   TEXT
);

CREATE INDEX IF NOT EXISTS idx_source_refs_session
    ON source_refs(session_id);
CREATE INDEX IF NOT EXISTS idx_source_refs_request
    ON source_refs(request_id);

CREATE TABLE IF NOT EXISTS source_spans (
    source_span_id TEXT PRIMARY KEY,
    source_ref_id  TEXT NOT NULL,
    json_path      TEXT NOT NULL,
    span_start     INTEGER,
    span_end       INTEGER,
    token_estimate INTEGER NOT NULL,
    preview        TEXT NOT NULL,
    FOREIGN KEY (source_ref_id) REFERENCES source_refs(source_ref_id)
);

CREATE INDEX IF NOT EXISTS idx_source_spans_ref
    ON source_spans(source_ref_id);

CREATE TABLE IF NOT EXISTS context_blocks (
    block_id          TEXT PRIMARY KEY,
    session_id        TEXT,
    conversation_id   TEXT,
    request_id        TEXT,
    block_type        TEXT NOT NULL,
    atom_ids_json     TEXT NOT NULL,
    content_hash      TEXT NOT NULL,
    created_from      TEXT NOT NULL,
    provenance_json   TEXT NOT NULL,
    raw_state         TEXT NOT NULL,
    created_at        REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_context_blocks_session
    ON context_blocks(session_id);
CREATE INDEX IF NOT EXISTS idx_context_blocks_request
    ON context_blocks(request_id);

CREATE TABLE IF NOT EXISTS block_sources (
    block_id      TEXT NOT NULL,
    source_ref_id TEXT NOT NULL,
    PRIMARY KEY (block_id, source_ref_id),
    FOREIGN KEY (block_id) REFERENCES context_blocks(block_id),
    FOREIGN KEY (source_ref_id) REFERENCES source_refs(source_ref_id)
);

CREATE TABLE IF NOT EXISTS block_descriptors (
    block_id        TEXT PRIMARY KEY,
    descriptor_json TEXT NOT NULL,
    updated_at      REAL NOT NULL,
    FOREIGN KEY (block_id) REFERENCES context_blocks(block_id)
);

CREATE TABLE IF NOT EXISTS summary_cache_refs (
    content_hash TEXT NOT NULL,
    model_key    TEXT NOT NULL,
    session_id   TEXT NOT NULL,
    block_id     TEXT NOT NULL,
    PRIMARY KEY (content_hash, model_key, session_id, block_id),
    FOREIGN KEY (content_hash, model_key)
        REFERENCES summary_cache(content_hash, model_key)
);

CREATE INDEX IF NOT EXISTS idx_summary_cache_refs_session
    ON summary_cache_refs(session_id);

CREATE TABLE IF NOT EXISTS assembly_plans (
    plan_id          TEXT PRIMARY KEY,
    request_id       TEXT NOT NULL,
    base_request_id  TEXT NOT NULL,
    session_id       TEXT NOT NULL,
    conversation_id  TEXT,
    mode             TEXT NOT NULL,
    status           TEXT NOT NULL,
    generated_by     TEXT NOT NULL,
    plan_json        TEXT NOT NULL,
    created_at       REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_assembly_plans_session
    ON assembly_plans(session_id);
CREATE INDEX IF NOT EXISTS idx_assembly_plans_request
    ON assembly_plans(request_id);

CREATE TABLE IF NOT EXISTS assembly_items (
    plan_id    TEXT NOT NULL,
    item_id    TEXT NOT NULL,
    block_id   TEXT NOT NULL,
    position   INTEGER NOT NULL,
    item_json  TEXT NOT NULL,
    PRIMARY KEY (plan_id, item_id),
    FOREIGN KEY (plan_id) REFERENCES assembly_plans(plan_id)
);

CREATE TABLE IF NOT EXISTS materialized_payloads (
    materialized_payload_id TEXT PRIMARY KEY,
    plan_id                 TEXT NOT NULL,
    request_id              TEXT NOT NULL,
    session_id              TEXT,
    provider_format         TEXT NOT NULL,
    payload_hash            TEXT NOT NULL,
    metadata_json           TEXT NOT NULL,
    created_at              REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_materialized_payloads_session
    ON materialized_payloads(session_id);
CREATE INDEX IF NOT EXISTS idx_materialized_payloads_request
    ON materialized_payloads(request_id);
"""

_SCHEMA_V5_MIGRATION = """\
CREATE TABLE IF NOT EXISTS feedback_events (
    event_id             TEXT PRIMARY KEY,
    event_type           TEXT NOT NULL,
    request_id           TEXT,
    session_id           TEXT,
    conversation_id      TEXT,
    target_type          TEXT NOT NULL,
    target_id            TEXT NOT NULL,
    target_content_hash  TEXT,
    actor                TEXT NOT NULL,
    source               TEXT NOT NULL,
    payload_before_json  TEXT NOT NULL,
    payload_after_json   TEXT NOT NULL,
    created_at           REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_feedback_events_session
    ON feedback_events(session_id);
CREATE INDEX IF NOT EXISTS idx_feedback_events_request
    ON feedback_events(request_id);
CREATE INDEX IF NOT EXISTS idx_feedback_events_conversation
    ON feedback_events(conversation_id);

CREATE TABLE IF NOT EXISTS summary_artifacts (
    summary_id             TEXT PRIMARY KEY,
    target_block_id        TEXT NOT NULL,
    resolved_atom_ids_json TEXT NOT NULL,
    content_hash           TEXT NOT NULL,
    summary_text           TEXT NOT NULL,
    source                 TEXT NOT NULL,
    trust_level            TEXT NOT NULL,
    status                 TEXT NOT NULL,
    freshness              TEXT NOT NULL,
    created_by             TEXT NOT NULL,
    created_at             REAL NOT NULL,
    updated_at             REAL NOT NULL,
    source_refs_json       TEXT NOT NULL,
    request_id             TEXT,
    session_id             TEXT,
    conversation_id        TEXT
);

CREATE INDEX IF NOT EXISTS idx_summary_artifacts_target
    ON summary_artifacts(target_block_id, content_hash, status, freshness);
CREATE INDEX IF NOT EXISTS idx_summary_artifacts_session
    ON summary_artifacts(session_id);

CREATE TABLE IF NOT EXISTS semantic_candidates (
    candidate_id           TEXT PRIMARY KEY,
    kind                   TEXT NOT NULL,
    text                   TEXT NOT NULL,
    state                  TEXT NOT NULL,
    source                 TEXT NOT NULL,
    confidence             REAL,
    target_block_id        TEXT,
    resolved_atom_ids_json TEXT NOT NULL,
    content_hash           TEXT NOT NULL,
    source_refs_json       TEXT NOT NULL,
    rationale              TEXT NOT NULL,
    created_at             REAL NOT NULL,
    updated_at             REAL NOT NULL,
    request_id             TEXT,
    session_id             TEXT,
    conversation_id        TEXT,
    suppression_key        TEXT
);

CREATE INDEX IF NOT EXISTS idx_semantic_candidates_target
    ON semantic_candidates(target_block_id, state);
CREATE INDEX IF NOT EXISTS idx_semantic_candidates_session
    ON semantic_candidates(session_id);

CREATE TABLE IF NOT EXISTS semantic_blocks (
    block_id               TEXT PRIMARY KEY,
    block_type             TEXT NOT NULL,
    semantic_id            TEXT NOT NULL,
    candidate_id           TEXT,
    text                   TEXT NOT NULL,
    trust_level            TEXT NOT NULL,
    strength               TEXT NOT NULL,
    status                 TEXT NOT NULL,
    resolved_atom_ids_json TEXT NOT NULL,
    content_hash           TEXT,
    source_refs_json       TEXT NOT NULL,
    created_at             REAL NOT NULL,
    updated_at             REAL NOT NULL,
    request_id             TEXT,
    session_id             TEXT,
    conversation_id        TEXT
);

CREATE INDEX IF NOT EXISTS idx_semantic_blocks_session
    ON semantic_blocks(session_id);
CREATE INDEX IF NOT EXISTS idx_semantic_blocks_conversation
    ON semantic_blocks(conversation_id, status);

CREATE TABLE IF NOT EXISTS fact_records (
    fact_id              TEXT PRIMARY KEY,
    subject              TEXT NOT NULL,
    verb                 TEXT NOT NULL,
    object               TEXT NOT NULL,
    what                 TEXT NOT NULL,
    fact_type            TEXT NOT NULL,
    status               TEXT NOT NULL,
    source               TEXT NOT NULL,
    confidence           REAL,
    importance           REAL,
    source_segment_id    TEXT,
    source_turn_ids_json TEXT NOT NULL,
    source_refs_json     TEXT NOT NULL,
    content_hash         TEXT NOT NULL,
    rationale            TEXT NOT NULL,
    superseded_by        TEXT,
    created_at           REAL NOT NULL,
    updated_at           REAL NOT NULL,
    request_id           TEXT,
    session_id           TEXT,
    conversation_id      TEXT
);

CREATE INDEX IF NOT EXISTS idx_fact_records_session
    ON fact_records(session_id, status);
CREATE INDEX IF NOT EXISTS idx_fact_records_conversation
    ON fact_records(conversation_id, status);
CREATE INDEX IF NOT EXISTS idx_fact_records_segment
    ON fact_records(source_segment_id, status);

CREATE TABLE IF NOT EXISTS fact_links (
    link_id        TEXT PRIMARY KEY,
    source_fact_id TEXT NOT NULL,
    target_fact_id TEXT NOT NULL,
    relation       TEXT NOT NULL,
    rationale      TEXT NOT NULL,
    confidence     REAL,
    created_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fact_links_source
    ON fact_links(source_fact_id, relation);
CREATE INDEX IF NOT EXISTS idx_fact_links_target
    ON fact_links(target_fact_id, relation);

CREATE TABLE IF NOT EXISTS saved_recipes (
    saved_recipe_id   TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    scope             TEXT NOT NULL,
    status            TEXT NOT NULL,
    source_plan_id    TEXT,
    recipe_compat_json TEXT NOT NULL,
    selectors_json    TEXT NOT NULL,
    created_by        TEXT NOT NULL,
    created_at        REAL NOT NULL,
    updated_at        REAL NOT NULL,
    request_id        TEXT,
    session_id        TEXT,
    conversation_id   TEXT,
    auto_apply        INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_saved_recipes_scope
    ON saved_recipes(scope, status);
CREATE INDEX IF NOT EXISTS idx_saved_recipes_session
    ON saved_recipes(session_id);

CREATE TABLE IF NOT EXISTS staged_plans (
    staged_plan_id     TEXT PRIMARY KEY,
    plan_id            TEXT NOT NULL,
    request_id         TEXT,
    base_request_id    TEXT NOT NULL,
    session_id         TEXT NOT NULL,
    conversation_id    TEXT,
    status             TEXT NOT NULL,
    recipe_compat_json TEXT NOT NULL,
    cache_impact_json  TEXT NOT NULL,
    created_at         REAL NOT NULL,
    expires_at         REAL
);

CREATE INDEX IF NOT EXISTS idx_staged_plans_session
    ON staged_plans(session_id, status);
CREATE INDEX IF NOT EXISTS idx_staged_plans_request
    ON staged_plans(request_id, status);
CREATE INDEX IF NOT EXISTS idx_staged_plans_conversation
    ON staged_plans(conversation_id, status);
"""

_SCHEMA_V6_MIGRATION = """\
CREATE TABLE IF NOT EXISTS semantic_units (
    unit_id       TEXT PRIMARY KEY,
    session_id    TEXT NOT NULL,
    seq_index     INTEGER NOT NULL,
    atom_ids_json TEXT NOT NULL,
    role_mix      TEXT NOT NULL,
    text_hash     TEXT NOT NULL,
    tokens        INTEGER NOT NULL,
    embedding_ref TEXT,
    metadata_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_semantic_units_session
    ON semantic_units(session_id, seq_index);
CREATE INDEX IF NOT EXISTS idx_semantic_units_text_hash
    ON semantic_units(text_hash);
"""

_SCHEMA_V7_MIGRATION = """\
CREATE TABLE IF NOT EXISTS turn_topic_signals (
    signal_id       TEXT PRIMARY KEY,
    turn_id         TEXT NOT NULL,
    topic           TEXT NOT NULL,
    keywords_json   TEXT NOT NULL,
    topic_text      TEXT NOT NULL,
    embedding_ref   TEXT,
    extractor_model TEXT NOT NULL,
    prompt_version  TEXT NOT NULL,
    content_hash    TEXT NOT NULL,
    created_at      REAL NOT NULL,
    FOREIGN KEY (turn_id) REFERENCES canonical_turns(turn_id)
);

CREATE INDEX IF NOT EXISTS idx_turn_topic_signals_turn
    ON turn_topic_signals(turn_id);

CREATE TABLE IF NOT EXISTS memory_events (
    event_id           TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL,
    conversation_id    TEXT,
    event_index        INTEGER NOT NULL,
    start_turn_id      TEXT NOT NULL,
    end_turn_id        TEXT NOT NULL,
    start_ts           REAL NOT NULL,
    end_ts             REAL NOT NULL,
    status             TEXT NOT NULL,
    lifecycle_state    TEXT NOT NULL,
    summary_id         TEXT,
    boundary_anchor_id TEXT,
    raw_context_ref_id TEXT,
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_events_session
    ON memory_events(session_id, event_index);
CREATE INDEX IF NOT EXISTS idx_memory_events_conversation
    ON memory_events(conversation_id, event_index);

CREATE TABLE IF NOT EXISTS memory_event_turns (
    event_id TEXT NOT NULL,
    turn_id  TEXT NOT NULL,
    position INTEGER NOT NULL,
    PRIMARY KEY (event_id, turn_id),
    FOREIGN KEY (event_id) REFERENCES memory_events(event_id),
    FOREIGN KEY (turn_id) REFERENCES canonical_turns(turn_id)
);

CREATE INDEX IF NOT EXISTS idx_memory_event_turns_turn
    ON memory_event_turns(turn_id);

CREATE TABLE IF NOT EXISTS boundary_candidates (
    candidate_id       TEXT PRIMARY KEY,
    session_id         TEXT NOT NULL,
    left_turn_id       TEXT NOT NULL,
    right_turn_id      TEXT NOT NULL,
    mi_score           REAL NOT NULL,
    quantile_threshold REAL NOT NULL,
    candidate_reason   TEXT NOT NULL,
    state              TEXT NOT NULL,
    created_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_boundary_candidates_session
    ON boundary_candidates(session_id, created_at);

CREATE TABLE IF NOT EXISTS boundary_decisions (
    decision_id          TEXT PRIMARY KEY,
    candidate_id         TEXT NOT NULL,
    high_label           TEXT NOT NULL,
    high_prob            REAL NOT NULL,
    low_label            TEXT NOT NULL,
    low_prob             REAL NOT NULL,
    boundary_probability REAL NOT NULL,
    accepted             INTEGER NOT NULL,
    model                TEXT NOT NULL,
    prompt_version       TEXT NOT NULL,
    created_at           REAL NOT NULL,
    FOREIGN KEY (candidate_id) REFERENCES boundary_candidates(candidate_id)
);

CREATE INDEX IF NOT EXISTS idx_boundary_decisions_candidate
    ON boundary_decisions(candidate_id);

CREATE TABLE IF NOT EXISTS boundary_anchors (
    boundary_anchor_id TEXT PRIMARY KEY,
    from_event_id      TEXT,
    to_event_id        TEXT NOT NULL,
    text               TEXT NOT NULL,
    embedding_ref      TEXT,
    boundary_turn_ids_json TEXT NOT NULL,
    model              TEXT NOT NULL,
    prompt_version     TEXT NOT NULL,
    created_at         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_boundary_anchors_to_event
    ON boundary_anchors(to_event_id);

CREATE TABLE IF NOT EXISTS event_summaries (
    summary_id     TEXT PRIMARY KEY,
    event_id       TEXT NOT NULL,
    text           TEXT NOT NULL,
    keywords_json  TEXT NOT NULL,
    embedding_ref  TEXT,
    summary_status TEXT NOT NULL,
    model          TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    content_hash   TEXT NOT NULL,
    created_at     REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_event_summaries_event
    ON event_summaries(event_id);

CREATE TABLE IF NOT EXISTS raw_event_context_refs (
    raw_context_ref_id     TEXT PRIMARY KEY,
    event_id               TEXT NOT NULL,
    canonical_turn_ids_json TEXT NOT NULL,
    source_refs_json       TEXT NOT NULL,
    atom_ids_json          TEXT NOT NULL,
    payload_refs_json      TEXT NOT NULL,
    created_at             REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_raw_event_context_refs_event
    ON raw_event_context_refs(event_id);
"""

_SCHEMA_V8_MIGRATION = """\
CREATE TABLE IF NOT EXISTS embedding_records (
    embedding_ref TEXT PRIMARY KEY,
    provider      TEXT NOT NULL,
    model         TEXT NOT NULL,
    dims          INTEGER NOT NULL,
    vector_json   TEXT NOT NULL,
    text_hash     TEXT NOT NULL,
    created_at    REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_embedding_records_text_hash
    ON embedding_records(text_hash);
"""

_SCHEMA_V9_MIGRATION = """\
CREATE TABLE IF NOT EXISTS forwarded_payloads (
    request_id       TEXT PRIMARY KEY,
    session_id       TEXT,
    provider_format  TEXT NOT NULL,
    payload_json     TEXT,
    body_bytes       INTEGER NOT NULL,
    payload_hash     TEXT NOT NULL,
    source           TEXT NOT NULL,
    scrubbed         INTEGER NOT NULL DEFAULT 0,
    created_at       REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_forwarded_payloads_session
    ON forwarded_payloads(session_id);
CREATE INDEX IF NOT EXISTS idx_forwarded_payloads_created_at
    ON forwarded_payloads(created_at);
"""

_SCHEMA_V10_MIGRATION = """\
CREATE TABLE IF NOT EXISTS memory_event_relations (
    relation_id              TEXT PRIMARY KEY,
    source_event_id          TEXT NOT NULL,
    target_event_id          TEXT NOT NULL,
    session_id               TEXT NOT NULL,
    conversation_id          TEXT,
    relation_type            TEXT NOT NULL,
    direction                TEXT NOT NULL,
    relation_score           REAL NOT NULL,
    summary_similarity       REAL NOT NULL,
    tag_overlap_score        REAL NOT NULL,
    structured_overlap_score REAL NOT NULL,
    confidence               REAL NOT NULL,
    status                   TEXT NOT NULL,
    rationale                TEXT NOT NULL,
    model                    TEXT NOT NULL,
    prompt_version           TEXT NOT NULL,
    created_at               REAL NOT NULL,
    updated_at               REAL NOT NULL,
    FOREIGN KEY (source_event_id) REFERENCES memory_events(event_id),
    FOREIGN KEY (target_event_id) REFERENCES memory_events(event_id)
);

CREATE INDEX IF NOT EXISTS idx_memory_event_relations_source
    ON memory_event_relations(source_event_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_event_relations_target
    ON memory_event_relations(target_event_id, status);
CREATE INDEX IF NOT EXISTS idx_memory_event_relations_session
    ON memory_event_relations(session_id, status, updated_at);

CREATE TABLE IF NOT EXISTS fact_revisions (
    revision_id  TEXT PRIMARY KEY,
    relation_id  TEXT NOT NULL,
    old_fact_id  TEXT,
    new_fact_id  TEXT,
    operation    TEXT NOT NULL,
    confidence   REAL NOT NULL,
    status       TEXT NOT NULL,
    rationale    TEXT NOT NULL,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    FOREIGN KEY (relation_id) REFERENCES memory_event_relations(relation_id)
);

CREATE INDEX IF NOT EXISTS idx_fact_revisions_relation
    ON fact_revisions(relation_id, status);
CREATE INDEX IF NOT EXISTS idx_fact_revisions_old
    ON fact_revisions(old_fact_id, status);
CREATE INDEX IF NOT EXISTS idx_fact_revisions_new
    ON fact_revisions(new_fact_id, status);
"""

_SCHEMA_V11_MIGRATION = """\
CREATE TABLE IF NOT EXISTS event_retrieval_indexes (
    event_id             TEXT PRIMARY KEY,
    summary_id           TEXT NOT NULL,
    content_hash         TEXT NOT NULL,
    source_fact_ids_json TEXT NOT NULL,
    retrieval_text_hash  TEXT NOT NULL,
    embedding_ref        TEXT,
    created_at           REAL NOT NULL,
    updated_at           REAL NOT NULL,
    FOREIGN KEY (event_id) REFERENCES memory_events(event_id)
);

CREATE INDEX IF NOT EXISTS idx_event_retrieval_indexes_summary
    ON event_retrieval_indexes(summary_id);
CREATE INDEX IF NOT EXISTS idx_event_retrieval_indexes_hash
    ON event_retrieval_indexes(retrieval_text_hash);
"""

_SECRET_HEADERS = frozenset({"authorization", "x-api-key", "anthropic-api-key", "api-key"})

_KEY_PATTERNS = (
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bsk-proj-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}"),
)


def _ensure_segment_schema_v6(conn: sqlite3.Connection) -> None:
    """Add online segmentation metadata columns to older segment tables."""

    rows = conn.execute("PRAGMA table_info(segments)").fetchall()
    if not rows:
        conn.executescript(_SCHEMA_V3_MIGRATION)
        rows = conn.execute("PRAGMA table_info(segments)").fetchall()
    existing = {row[1] for row in rows}
    additions = {
        "status": "ALTER TABLE segments ADD COLUMN status TEXT NOT NULL DEFAULT 'committed'",
        "boundary_confidence": (
            "ALTER TABLE segments ADD COLUMN boundary_confidence REAL NOT NULL DEFAULT 1.0"
        ),
        "thread_id": "ALTER TABLE segments ADD COLUMN thread_id TEXT",
        "start_unit_id": "ALTER TABLE segments ADD COLUMN start_unit_id TEXT NOT NULL DEFAULT ''",
        "end_unit_id": "ALTER TABLE segments ADD COLUMN end_unit_id TEXT NOT NULL DEFAULT ''",
        "tokens": "ALTER TABLE segments ADD COLUMN tokens INTEGER NOT NULL DEFAULT 0",
        "metadata_json": "ALTER TABLE segments ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'",
    }
    for column, ddl in additions.items():
        if column not in existing:
            conn.execute(ddl)


def _ensure_memory_schema_v7(conn: sqlite3.Connection) -> None:
    """Add MemoryEvent-era columns to the legacy canonical_turns table."""

    rows = conn.execute("PRAGMA table_info(canonical_turns)").fetchall()
    if not rows:
        conn.executescript(_SCHEMA_V1)
        rows = conn.execute("PRAGMA table_info(canonical_turns)").fetchall()
    existing = {row[1] for row in rows}
    additions = {
        "request_id": "ALTER TABLE canonical_turns ADD COLUMN request_id TEXT",
        "conversation_id": "ALTER TABLE canonical_turns ADD COLUMN conversation_id TEXT",
        "response_id": "ALTER TABLE canonical_turns ADD COLUMN response_id TEXT",
        "user_text": "ALTER TABLE canonical_turns ADD COLUMN user_text TEXT NOT NULL DEFAULT ''",
        "assistant_text": (
            "ALTER TABLE canonical_turns ADD COLUMN assistant_text TEXT NOT NULL DEFAULT ''"
        ),
        "tool_outline": (
            "ALTER TABLE canonical_turns ADD COLUMN tool_outline TEXT NOT NULL DEFAULT ''"
        ),
        "source_refs_json": (
            "ALTER TABLE canonical_turns ADD COLUMN source_refs_json TEXT NOT NULL DEFAULT '[]'"
        ),
        "content_hash": (
            "ALTER TABLE canonical_turns ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''"
        ),
        "metadata_json": (
            "ALTER TABLE canonical_turns ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"
        ),
        "created_at": "ALTER TABLE canonical_turns ADD COLUMN created_at REAL NOT NULL DEFAULT 0",
    }
    for column, ddl in additions.items():
        if column not in existing:
            conn.execute(ddl)
    conn.execute(
        "UPDATE canonical_turns SET request_id = turn_id "
        "WHERE request_id IS NULL OR request_id = ''"
    )
    conn.execute(
        "UPDATE canonical_turns SET created_at = timestamp "
        "WHERE created_at IS NULL OR created_at = 0"
    )


def _ensure_embedding_schema_v8(conn: sqlite3.Connection) -> None:
    """Create the embedding record table for MemoryEvent indexes."""

    conn.executescript(_SCHEMA_V8_MIGRATION)


def _ensure_forwarded_payload_schema_v9(conn: sqlite3.Connection) -> None:
    """Create the recorded upstream request payload table."""

    conn.executescript(_SCHEMA_V9_MIGRATION)


def _ensure_relation_schema_v10(conn: sqlite3.Connection) -> None:
    """Create relation-aware memory evolution tables."""

    conn.executescript(_SCHEMA_V10_MIGRATION)


def _ensure_event_retrieval_index_schema_v11(conn: sqlite3.Connection) -> None:
    """Create facts-aware MemoryEvent retrieval indexes."""

    conn.executescript(_SCHEMA_V11_MIGRATION)


def _ensure_all_current_schema(conn: sqlite3.Connection) -> None:
    _ensure_segment_schema_v6(conn)
    _ensure_memory_schema_v7(conn)
    _ensure_embedding_schema_v8(conn)
    _ensure_forwarded_payload_schema_v9(conn)
    _ensure_relation_schema_v10(conn)
    _ensure_event_retrieval_index_schema_v11(conn)


class SqliteStore:
    def __init__(
        self,
        path: str | Path,
        scrub_secrets: bool = True,
        response_text_max_chars: int = 200_000,
    ) -> None:
        self._path = Path(path).expanduser()
        self._scrub = scrub_secrets
        self._response_text_max_chars = max(0, int(response_text_max_chars))
        self._lock = threading.Lock()
        self._conn = self._open()

    @property
    def path(self) -> Path:
        return self._path

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def write_event(self, event: Event, body: dict | None = None) -> None:
        with self._lock:
            if isinstance(event, RequestStart):
                self._write_start(event, body)
            elif isinstance(event, RequestEnd):
                self._write_end(event)

    def iter_recent_events(self, limit: int = 1000) -> list[Event]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT kind, payload FROM ("
                "  SELECT id, kind, payload FROM events ORDER BY id DESC LIMIT ?"
                ") sub ORDER BY id ASC",
                (limit,),
            ).fetchall()
        events: list[Event] = []
        for kind, payload_json in rows:
            try:
                events.append(_deserialize_event(kind, payload_json))
            except Exception:
                _log.warning("failed to deserialize event, skipping", exc_info=True)
        return events

    def delete_sessions(self, session_ids: list[str]) -> None:
        if not session_ids:
            return
        placeholders = ",".join("?" * len(session_ids))
        with self._lock:
            self._conn.execute(
                f"DELETE FROM feedback_events WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM semantic_units WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM raw_event_context_refs WHERE event_id IN ("
                f"SELECT event_id FROM memory_events WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM event_retrieval_indexes WHERE event_id IN ("
                f"SELECT event_id FROM memory_events WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM event_summaries WHERE event_id IN ("
                f"SELECT event_id FROM memory_events WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM boundary_anchors WHERE to_event_id IN ("
                f"SELECT event_id FROM memory_events WHERE session_id IN ({placeholders})"
                ") OR from_event_id IN ("
                f"SELECT event_id FROM memory_events WHERE session_id IN ({placeholders})"
                ")",
                [*session_ids, *session_ids],
            )
            self._conn.execute(
                "DELETE FROM boundary_decisions WHERE candidate_id IN ("
                f"SELECT candidate_id FROM boundary_candidates WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM boundary_candidates WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM fact_revisions WHERE relation_id IN ("
                f"SELECT relation_id FROM memory_event_relations WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM memory_event_relations WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM memory_event_turns WHERE event_id IN ("
                f"SELECT event_id FROM memory_events WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM memory_events WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM turn_topic_signals WHERE turn_id IN ("
                f"SELECT turn_id FROM canonical_turns WHERE session_id IN ({placeholders})"
                ")",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM embedding_records WHERE NOT EXISTS ("
                "  SELECT 1 FROM turn_topic_signals s "
                "  WHERE s.embedding_ref = embedding_records.embedding_ref"
                ") AND NOT EXISTS ("
                "  SELECT 1 FROM boundary_anchors a "
                "  WHERE a.embedding_ref = embedding_records.embedding_ref"
                ") AND NOT EXISTS ("
                "  SELECT 1 FROM event_summaries es "
                "  WHERE es.embedding_ref = embedding_records.embedding_ref"
                ") AND NOT EXISTS ("
                "  SELECT 1 FROM event_retrieval_indexes eri "
                "  WHERE eri.embedding_ref = embedding_records.embedding_ref"
                ")"
            )
            self._conn.execute(
                f"DELETE FROM summary_artifacts WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM semantic_candidates WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM semantic_blocks WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM fact_links WHERE source_fact_id IN "
                f"(SELECT fact_id FROM fact_records WHERE session_id IN ({placeholders})) "
                "OR target_fact_id IN "
                f"(SELECT fact_id FROM fact_records WHERE session_id IN ({placeholders}))",
                [*session_ids, *session_ids],
            )
            self._conn.execute(
                f"DELETE FROM fact_records WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM saved_recipes WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM staged_plans WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM assembly_items WHERE plan_id IN ("
                f"SELECT plan_id FROM assembly_plans WHERE session_id IN ({placeholders})"
                f")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM assembly_plans WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM materialized_payloads WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM forwarded_payloads WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM block_descriptors WHERE block_id IN ("
                f"SELECT block_id FROM context_blocks WHERE session_id IN ({placeholders})"
                f")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM block_sources WHERE block_id IN ("
                f"SELECT block_id FROM context_blocks WHERE session_id IN ({placeholders})"
                f")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM context_blocks WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM source_spans WHERE source_ref_id IN ("
                f"SELECT source_ref_id FROM source_refs WHERE session_id IN ({placeholders})"
                f")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM source_refs WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM summary_cache_refs WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                "DELETE FROM summary_cache "
                "WHERE NOT EXISTS ("
                "  SELECT 1 FROM summary_cache_refs r "
                "  WHERE r.content_hash = summary_cache.content_hash "
                "    AND r.model_key = summary_cache.model_key"
                ")"
            )
            self._conn.execute(
                f"DELETE FROM recipes WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM canonical_turns WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM events WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM segment_atoms WHERE segment_id IN ("
                f"SELECT segment_id FROM segments WHERE session_id IN ({placeholders})"
                f")",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM segments WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.execute(
                f"DELETE FROM sessions WHERE session_id IN ({placeholders})",
                session_ids,
            )
            self._conn.commit()

    def event_count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT count(*) FROM events").fetchone()[0]

    def get_raw_request(self, turn_id: str) -> dict | None:
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT raw_request_json FROM canonical_turns WHERE turn_id = ?",
                    (turn_id,),
                ).fetchone()
                if row and row[0]:
                    return json.loads(row[0])
            except Exception:
                pass
        return None

    def write_forwarded_payload(
        self,
        *,
        request_id: str,
        session_id: str | None,
        provider_format: str,
        payload: object | None,
        body_bytes: int,
        payload_hash: str,
        source: str,
        created_at: float | None = None,
    ) -> None:
        prepared_payload = _scrub_secrets(payload) if self._scrub and payload is not None else payload
        payload_json = (
            json.dumps(prepared_payload, ensure_ascii=False, sort_keys=False)
            if prepared_payload is not None
            else None
        )
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO forwarded_payloads "
                "(request_id, session_id, provider_format, payload_json, body_bytes, "
                "payload_hash, source, scrubbed, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    request_id,
                    session_id,
                    provider_format,
                    payload_json,
                    int(body_bytes),
                    payload_hash,
                    source,
                    1 if self._scrub and payload is not None else 0,
                    created_at or _now(),
                ),
            )
            self._conn.commit()

    def get_forwarded_payload(self, request_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT request_id, session_id, provider_format, payload_json, body_bytes, "
                "payload_hash, source, scrubbed, created_at "
                "FROM forwarded_payloads WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        if row is None:
            return None
        payload = None
        if row[3]:
            try:
                payload = json.loads(row[3])
            except Exception:
                payload = None
        return {
            "request_id": row[0],
            "session_id": row[1],
            "provider_format": row[2],
            "payload": payload,
            "body_bytes": row[4],
            "payload_hash": row[5],
            "source": row[6],
            "scrubbed": bool(row[7]),
            "created_at": row[8],
        }

    def write_recipe(self, recipe) -> None:
        from ctxpress.recipe.model import Recipe

        if not isinstance(recipe, Recipe):
            return
        md = recipe.metadata
        recipe_json = json.dumps(dataclasses.asdict(recipe), ensure_ascii=False, default=str)
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO recipes "
                "(recipe_id, request_id, base_request_id, session_id, conversation_id, "
                "source, proposed_at, finalized_at, estimated_tokens_in, "
                "estimated_tokens_saved, apply_status, recipe_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    recipe.recipe_id,
                    recipe.request_id,
                    recipe.base_request_id,
                    recipe.session_id,
                    recipe.conversation_id,
                    md.source,
                    md.proposed_at,
                    md.finalized_at,
                    md.estimated_tokens_in,
                    md.estimated_tokens_saved,
                    md.apply_status,
                    recipe_json,
                ),
            )
            self._conn.commit()

    def get_recipe_for_request(self, request_id: str):
        from ctxpress.recipe.model import AtomId, Level, Recipe, RecipeMetadata

        with self._lock:
            row = self._conn.execute(
                "SELECT recipe_id, request_id, base_request_id, session_id, conversation_id, "
                "source, proposed_at, finalized_at, estimated_tokens_in, "
                "estimated_tokens_saved, apply_status, recipe_json "
                "FROM recipes "
                "WHERE request_id = ? AND apply_status IN ('applied', 'fallback_transparent') "
                "ORDER BY COALESCE(finalized_at, proposed_at) DESC, proposed_at DESC "
                "LIMIT 1",
                (request_id,),
            ).fetchone()
        if row is None:
            return None

        (
            recipe_id,
            row_request_id,
            base_request_id,
            session_id,
            conversation_id,
            source,
            proposed_at,
            finalized_at,
            estimated_tokens_in,
            estimated_tokens_saved,
            apply_status,
            recipe_json,
        ) = row
        payload = json.loads(recipe_json)
        block_levels: dict[AtomId, Level] = {}
        for aid, raw_level in (payload.get("block_levels") or {}).items():
            if isinstance(raw_level, str):
                level = Level[raw_level] if raw_level.startswith("L") else Level(int(raw_level))
            else:
                level = Level(int(raw_level))
            block_levels[AtomId(str(aid))] = level

        pinned_atoms = _decode_atom_id_set(payload.get("pinned_atoms"))
        omitted_atoms = _decode_atom_id_set(payload.get("omitted_atoms"))
        operations = (
            payload.get("operations") if isinstance(payload.get("operations"), list) else []
        )

        return Recipe(
            recipe_id=recipe_id,
            request_id=row_request_id,
            conversation_id=conversation_id,
            session_id=session_id,
            base_request_id=base_request_id,
            block_levels=block_levels,
            metadata=RecipeMetadata(
                source=source,
                proposed_at=proposed_at,
                finalized_at=finalized_at,
                estimated_tokens_in=estimated_tokens_in,
                estimated_tokens_saved=estimated_tokens_saved,
                apply_status=apply_status,
            ),
            pinned_atoms=pinned_atoms,
            omitted_atoms=omitted_atoms,
            operations=operations,
            materialized_payload=payload.get("materialized_payload")
            if isinstance(payload.get("materialized_payload"), dict)
            else None,
        )

    def get_summary(self, content_hash: str, model_key: str):
        from ctxpress.blocks.summarizer import SummaryRecord

        with self._lock:
            row = self._conn.execute(
                "SELECT content_hash, model_key, block_kind, summary_text, tokens, "
                "provider, model, generated_at "
                "FROM summary_cache WHERE content_hash = ? AND model_key = ?",
                (content_hash, model_key),
            ).fetchone()
        if row is None:
            return None
        return SummaryRecord(
            content_hash=row[0],
            model_key=row[1],
            block_kind=row[2],
            summary_text=row[3],
            tokens=row[4],
            provider=row[5],
            model=row[6],
            generated_at=row[7],
        )

    def write_summary(
        self,
        summary,
        *,
        session_id: str | None = None,
        block_id: str | None = None,
    ) -> None:
        from ctxpress.blocks.summarizer import SummaryRecord

        if not isinstance(summary, SummaryRecord):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO summary_cache "
                "(content_hash, model_key, block_kind, summary_text, tokens, "
                "provider, model, generated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    summary.content_hash,
                    summary.model_key,
                    summary.block_kind,
                    summary.summary_text,
                    summary.tokens,
                    summary.provider,
                    summary.model,
                    summary.generated_at,
                ),
            )
            if session_id and block_id:
                self._conn.execute(
                    "INSERT OR REPLACE INTO summary_cache_refs "
                    "(content_hash, model_key, session_id, block_id) VALUES (?, ?, ?, ?)",
                    (summary.content_hash, summary.model_key, session_id, block_id),
                )
            self._conn.commit()

    def write_source_refs(
        self,
        source_refs,
        source_spans=(),
        *,
        session_id: str | None = None,
    ) -> None:
        from ctxpress.observe.sources import SourceRef, SourceSpan

        refs = list(source_refs)
        spans = list(source_spans)
        with self._lock:
            for ref in refs:
                if not isinstance(ref, SourceRef):
                    continue
                self._conn.execute(
                    "INSERT OR REPLACE INTO source_refs "
                    "(source_ref_id, request_id, turn_id, session_id, source_kind, "
                    "provider_format, raw_state, content_hash) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        ref.source_ref_id,
                        ref.request_id,
                        ref.turn_id,
                        session_id,
                        ref.source_kind.value,
                        ref.provider_format,
                        ref.raw_state.value,
                        ref.content_hash,
                    ),
                )
            for span in spans:
                if not isinstance(span, SourceSpan):
                    continue
                self._conn.execute(
                    "INSERT OR REPLACE INTO source_spans "
                    "(source_span_id, source_ref_id, json_path, span_start, span_end, "
                    "token_estimate, preview) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        span.source_span_id,
                        span.source_ref_id,
                        span.json_path,
                        span.span_start,
                        span.span_end,
                        span.token_estimate,
                        span.preview,
                    ),
                )
            self._conn.commit()

    def write_block_descriptors(
        self,
        blocks,
        descriptors,
        *,
        session_id: str | None = None,
        conversation_id: str | None = None,
        request_id: str | None = None,
    ) -> None:
        from ctxpress.blocks.model import BlockDescriptor, ContextBlock

        block_list = list(blocks)
        descriptor_by_id = {
            descriptor.block_id: descriptor
            for descriptor in descriptors
            if isinstance(descriptor, BlockDescriptor)
        }
        now = _now()
        with self._lock:
            for block in block_list:
                if not isinstance(block, ContextBlock):
                    continue
                self._conn.execute(
                    "INSERT OR REPLACE INTO context_blocks "
                    "(block_id, session_id, conversation_id, request_id, block_type, "
                    "atom_ids_json, content_hash, created_from, provenance_json, raw_state, "
                    "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        block.block_id,
                        session_id,
                        conversation_id,
                        request_id,
                        block.block_type,
                        json.dumps([str(atom_id) for atom_id in block.atom_ids]),
                        block.content_hash,
                        block.created_from,
                        json.dumps(block.provenance, ensure_ascii=False, default=str),
                        block.raw_state,
                        now,
                    ),
                )
                self._conn.execute(
                    "DELETE FROM block_sources WHERE block_id = ?",
                    (block.block_id,),
                )
                for source_ref_id in block.source_refs:
                    self._conn.execute(
                        "INSERT OR IGNORE INTO block_sources (block_id, source_ref_id) "
                        "VALUES (?, ?)",
                        (block.block_id, source_ref_id),
                    )
                descriptor = descriptor_by_id.get(block.block_id)
                if descriptor is not None:
                    self._conn.execute(
                        "INSERT OR REPLACE INTO block_descriptors "
                        "(block_id, descriptor_json, updated_at) VALUES (?, ?, ?)",
                        (
                            descriptor.block_id,
                            json.dumps(descriptor.as_dict(), ensure_ascii=False, default=str),
                            now,
                        ),
                    )
            self._conn.commit()

    def write_assembly_plan(self, plan) -> None:
        from ctxpress.recipe.model import AssemblyPlan

        if not isinstance(plan, AssemblyPlan):
            return
        created_at = plan.created_at or _now()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO assembly_plans "
                "(plan_id, request_id, base_request_id, session_id, conversation_id, mode, "
                "status, generated_by, plan_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    plan.plan_id,
                    plan.request_id,
                    plan.base_request_id,
                    plan.session_id,
                    plan.conversation_id,
                    plan.mode,
                    plan.status,
                    plan.generated_by,
                    json.dumps(dataclasses.asdict(plan), ensure_ascii=False, default=str),
                    created_at,
                ),
            )
            self._conn.execute("DELETE FROM assembly_items WHERE plan_id = ?", (plan.plan_id,))
            for index, item in enumerate(plan.items):
                self._conn.execute(
                    "INSERT INTO assembly_items (plan_id, item_id, block_id, position, item_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        plan.plan_id,
                        item.item_id,
                        item.block_id,
                        index,
                        json.dumps(dataclasses.asdict(item), ensure_ascii=False, default=str),
                    ),
                )
            self._conn.commit()

    def write_materialized_payload(self, payload, *, session_id: str | None = None) -> None:
        from ctxpress.recipe.materializer import MaterializedPayload

        if not isinstance(payload, MaterializedPayload):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO materialized_payloads "
                "(materialized_payload_id, plan_id, request_id, session_id, provider_format, "
                "payload_hash, metadata_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    payload.materialized_payload_id,
                    payload.plan_id,
                    payload.request_id,
                    session_id,
                    payload.provider_format,
                    payload.materialized_payload_hash,
                    json.dumps(payload.as_dict(), ensure_ascii=False, default=str),
                    _now(),
                ),
            )
            self._conn.commit()

    def list_assembly_plan_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        return self._list_json_records(
            table="assembly_plans",
            json_column="plan_json",
            request_id=request_id,
            session_id=session_id,
            limit=limit,
        )

    def list_materialized_payload_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        return self._list_json_records(
            table="materialized_payloads",
            json_column="metadata_json",
            request_id=request_id,
            session_id=session_id,
            limit=limit,
        )

    def _list_json_records(
        self,
        *,
        table: str,
        json_column: str,
        request_id: str | None = None,
        session_id: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        if _JSON_RECORD_COLUMNS.get(table) != json_column:
            raise ValueError(f"unsupported json record query: {table}.{json_column}")
        clauses: list[str] = []
        params: list[object] = []
        if request_id:
            clauses.append("request_id = ?")
            params.append(request_id)
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {json_column} FROM {table}{where} ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
        return [_json_dict(row[0]) for row in rows]

    def write_feedback_event(self, event) -> None:
        from ctxpress.feedback.model import FeedbackEvent

        if not isinstance(event, FeedbackEvent):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO feedback_events "
                "(event_id, event_type, request_id, session_id, conversation_id, target_type, "
                "target_id, target_content_hash, actor, source, payload_before_json, "
                "payload_after_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    event.event_type,
                    event.request_id,
                    event.session_id,
                    event.conversation_id,
                    event.target_type,
                    event.target_id,
                    event.target_content_hash,
                    event.actor,
                    event.source,
                    json.dumps(event.payload_before, ensure_ascii=False, default=str),
                    json.dumps(event.payload_after, ensure_ascii=False, default=str),
                    event.created_at,
                ),
            )
            self._conn.commit()

    def list_feedback_events(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        target_id: str | None = None,
        event_type: str | None = None,
    ) -> list:
        query = (
            "SELECT event_id, event_type, request_id, session_id, conversation_id, "
            "target_type, target_id, target_content_hash, actor, source, "
            "payload_before_json, payload_after_json, created_at FROM feedback_events"
        )
        clauses = []
        params: list[object] = []
        if request_id is not None:
            clauses.append("request_id = ?")
            params.append(request_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if target_id is not None:
            clauses.append("target_id = ?")
            params.append(target_id)
        if event_type is not None:
            clauses.append("event_type = ?")
            params.append(event_type)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_feedback_event_from_row(row) for row in rows]

    def write_summary_artifact(self, artifact) -> None:
        from ctxpress.feedback.model import SummaryArtifact

        if not isinstance(artifact, SummaryArtifact):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO summary_artifacts "
                "(summary_id, target_block_id, resolved_atom_ids_json, content_hash, "
                "summary_text, source, trust_level, status, freshness, created_by, "
                "created_at, updated_at, source_refs_json, request_id, session_id, "
                "conversation_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    artifact.summary_id,
                    artifact.target_block_id,
                    json.dumps(list(artifact.resolved_atom_ids)),
                    artifact.content_hash,
                    artifact.summary_text,
                    artifact.source,
                    artifact.trust_level,
                    artifact.status,
                    artifact.freshness,
                    artifact.created_by,
                    artifact.created_at,
                    artifact.updated_at,
                    json.dumps(list(artifact.source_refs)),
                    artifact.request_id,
                    artifact.session_id,
                    artifact.conversation_id,
                ),
            )
            self._conn.commit()

    def list_summary_artifacts(
        self,
        *,
        target_block_id: str | None = None,
        content_hash: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
    ) -> list:
        query = (
            "SELECT summary_id, target_block_id, resolved_atom_ids_json, content_hash, "
            "summary_text, source, trust_level, status, freshness, created_by, created_at, "
            "updated_at, source_refs_json, request_id, session_id, conversation_id "
            "FROM summary_artifacts"
        )
        clauses = []
        params: list[object] = []
        if target_block_id is not None:
            clauses.append("target_block_id = ?")
            params.append(target_block_id)
        if content_hash is not None:
            clauses.append("content_hash = ?")
            params.append(content_hash)
        if request_id is not None:
            clauses.append("request_id = ?")
            params.append(request_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC, created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_summary_artifact_from_row(row) for row in rows]

    def get_effective_summary_artifact(self, target_block_id: str, content_hash: str):
        rows = self.list_summary_artifacts(
            target_block_id=target_block_id, content_hash=content_hash
        )
        for artifact in rows:
            if (
                artifact.source == "human"
                and artifact.trust_level == "human_verified"
                and artifact.status == "active"
                and artifact.freshness == "fresh"
            ):
                return artifact
        return None

    def get_effective_summary_for_atom(self, atom_id: str, content_hash: str):
        direct = self.get_effective_summary_artifact(atom_id, content_hash)
        if direct is not None:
            return direct
        for artifact in self.list_summary_artifacts(content_hash=content_hash, status="active"):
            if (
                artifact.source == "human"
                and artifact.trust_level == "human_verified"
                and artifact.freshness == "fresh"
                and tuple(artifact.resolved_atom_ids) == (atom_id,)
            ):
                return artifact
        return None

    def write_semantic_candidate(self, candidate) -> None:
        from ctxpress.feedback.model import SemanticCandidate

        if not isinstance(candidate, SemanticCandidate):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO semantic_candidates "
                "(candidate_id, kind, text, state, source, confidence, target_block_id, "
                "resolved_atom_ids_json, content_hash, source_refs_json, rationale, "
                "created_at, updated_at, request_id, session_id, conversation_id, "
                "suppression_key) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    candidate.candidate_id,
                    candidate.kind,
                    candidate.text,
                    candidate.state,
                    candidate.source,
                    candidate.confidence,
                    candidate.target_block_id,
                    json.dumps(list(candidate.resolved_atom_ids)),
                    candidate.content_hash,
                    json.dumps(list(candidate.source_refs)),
                    candidate.rationale,
                    candidate.created_at,
                    candidate.updated_at,
                    candidate.request_id,
                    candidate.session_id,
                    candidate.conversation_id,
                    candidate.suppression_key,
                ),
            )
            self._conn.commit()

    def get_semantic_candidate(self, candidate_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT candidate_id, kind, text, state, source, confidence, target_block_id, "
                "resolved_atom_ids_json, content_hash, source_refs_json, rationale, "
                "created_at, updated_at, request_id, session_id, conversation_id, "
                "suppression_key FROM semantic_candidates WHERE candidate_id = ?",
                (candidate_id,),
            ).fetchone()
        return _semantic_candidate_from_row(row) if row else None

    def list_semantic_candidates(
        self,
        *,
        target_block_id: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        state: str | None = None,
    ) -> list:
        query = (
            "SELECT candidate_id, kind, text, state, source, confidence, target_block_id, "
            "resolved_atom_ids_json, content_hash, source_refs_json, rationale, "
            "created_at, updated_at, request_id, session_id, conversation_id, suppression_key "
            "FROM semantic_candidates"
        )
        clauses = []
        params: list[object] = []
        if target_block_id is not None:
            clauses.append("target_block_id = ?")
            params.append(target_block_id)
        if request_id is not None:
            clauses.append("request_id = ?")
            params.append(request_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if state is not None:
            clauses.append("state = ?")
            params.append(state)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC, created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_semantic_candidate_from_row(row) for row in rows]

    def write_semantic_block(self, block) -> None:
        from ctxpress.feedback.model import SemanticBlock

        if not isinstance(block, SemanticBlock):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO semantic_blocks "
                "(block_id, block_type, semantic_id, candidate_id, text, trust_level, "
                "strength, status, resolved_atom_ids_json, content_hash, source_refs_json, "
                "created_at, updated_at, request_id, session_id, conversation_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    block.block_id,
                    block.block_type,
                    block.semantic_id,
                    block.candidate_id,
                    block.text,
                    block.trust_level,
                    block.strength,
                    block.status,
                    json.dumps(list(block.resolved_atom_ids)),
                    block.content_hash,
                    json.dumps(list(block.source_refs)),
                    block.created_at,
                    block.updated_at,
                    block.request_id,
                    block.session_id,
                    block.conversation_id,
                ),
            )
            self._conn.commit()

    def list_semantic_blocks(
        self,
        *,
        conversation_id: str | None = None,
        session_id: str | None = None,
        status: str | None = "active",
    ) -> list:
        query = (
            "SELECT block_id, block_type, semantic_id, candidate_id, text, trust_level, "
            "strength, status, resolved_atom_ids_json, content_hash, source_refs_json, "
            "created_at, updated_at, request_id, session_id, conversation_id "
            "FROM semantic_blocks"
        )
        clauses = []
        params: list[object] = []
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC, created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_semantic_block_from_row(row) for row in rows]

    def write_fact_record(self, fact) -> None:
        from ctxpress.feedback.model import FactRecord

        if not isinstance(fact, FactRecord):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO fact_records "
                "(fact_id, subject, verb, object, what, fact_type, status, source, "
                "confidence, importance, source_segment_id, source_turn_ids_json, "
                "source_refs_json, content_hash, rationale, superseded_by, created_at, "
                "updated_at, request_id, session_id, conversation_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    fact.fact_id,
                    fact.subject,
                    fact.verb,
                    fact.object,
                    fact.what,
                    fact.fact_type,
                    fact.status,
                    fact.source,
                    fact.confidence,
                    fact.importance,
                    fact.source_segment_id,
                    json.dumps(list(fact.source_turn_ids)),
                    json.dumps(list(fact.source_refs)),
                    fact.content_hash,
                    fact.rationale,
                    fact.superseded_by,
                    fact.created_at,
                    fact.updated_at,
                    fact.request_id,
                    fact.session_id,
                    fact.conversation_id,
                ),
            )
            self._conn.commit()

    def get_fact_record(self, fact_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT fact_id, subject, verb, object, what, fact_type, status, source, "
                "confidence, importance, source_segment_id, source_turn_ids_json, "
                "source_refs_json, content_hash, rationale, superseded_by, created_at, "
                "updated_at, request_id, session_id, conversation_id "
                "FROM fact_records WHERE fact_id = ?",
                (fact_id,),
            ).fetchone()
        return _fact_record_from_row(row) if row else None

    def list_fact_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
        source_segment_id: str | None = None,
    ) -> list:
        query = (
            "SELECT fact_id, subject, verb, object, what, fact_type, status, source, "
            "confidence, importance, source_segment_id, source_turn_ids_json, "
            "source_refs_json, content_hash, rationale, superseded_by, created_at, "
            "updated_at, request_id, session_id, conversation_id "
            "FROM fact_records"
        )
        clauses = []
        params: list[object] = []
        if request_id is not None:
            clauses.append("request_id = ?")
            params.append(request_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if source_segment_id is not None:
            clauses.append("source_segment_id = ?")
            params.append(source_segment_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC, created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_fact_record_from_row(row) for row in rows]

    def write_fact_link(self, link) -> None:
        from ctxpress.feedback.model import FactLink

        if not isinstance(link, FactLink):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO fact_links "
                "(link_id, source_fact_id, target_fact_id, relation, rationale, "
                "confidence, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    link.link_id,
                    link.source_fact_id,
                    link.target_fact_id,
                    link.relation,
                    link.rationale,
                    link.confidence,
                    link.created_at,
                ),
            )
            self._conn.commit()

    def list_fact_links(
        self,
        *,
        source_fact_id: str | None = None,
        target_fact_id: str | None = None,
        relation: str | None = None,
    ) -> list:
        query = (
            "SELECT link_id, source_fact_id, target_fact_id, relation, rationale, "
            "confidence, created_at FROM fact_links"
        )
        clauses = []
        params: list[object] = []
        if source_fact_id is not None:
            clauses.append("source_fact_id = ?")
            params.append(source_fact_id)
        if target_fact_id is not None:
            clauses.append("target_fact_id = ?")
            params.append(target_fact_id)
        if relation is not None:
            clauses.append("relation = ?")
            params.append(relation)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_fact_link_from_row(row) for row in rows]

    def write_saved_recipe(self, recipe) -> None:
        from ctxpress.feedback.model import SavedRecipe

        if not isinstance(recipe, SavedRecipe):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO saved_recipes "
                "(saved_recipe_id, name, scope, status, source_plan_id, recipe_compat_json, "
                "selectors_json, created_by, created_at, updated_at, request_id, session_id, "
                "conversation_id, auto_apply) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    recipe.saved_recipe_id,
                    recipe.name,
                    recipe.scope,
                    recipe.status,
                    recipe.source_plan_id,
                    json.dumps(recipe.recipe_compat, ensure_ascii=False, default=str),
                    json.dumps(recipe.selectors, ensure_ascii=False, default=str),
                    recipe.created_by,
                    recipe.created_at,
                    recipe.updated_at,
                    recipe.request_id,
                    recipe.session_id,
                    recipe.conversation_id,
                    1 if recipe.auto_apply else 0,
                ),
            )
            self._conn.commit()

    def list_saved_recipes(
        self,
        *,
        scope: str | None = None,
        status: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
    ) -> list:
        query = (
            "SELECT saved_recipe_id, name, scope, status, source_plan_id, recipe_compat_json, "
            "selectors_json, created_by, created_at, updated_at, request_id, session_id, "
            "conversation_id, auto_apply FROM saved_recipes"
        )
        clauses = []
        params: list[object] = []
        if scope is not None:
            clauses.append("scope = ?")
            params.append(scope)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC, created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_saved_recipe_from_row(row) for row in rows]

    def write_staged_plan(self, plan) -> None:
        from ctxpress.feedback.model import StagedPlan

        if not isinstance(plan, StagedPlan):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO staged_plans "
                "(staged_plan_id, plan_id, request_id, base_request_id, session_id, "
                "conversation_id, status, recipe_compat_json, cache_impact_json, "
                "created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    plan.staged_plan_id,
                    plan.plan_id,
                    plan.request_id,
                    plan.base_request_id,
                    plan.session_id,
                    plan.conversation_id,
                    plan.status,
                    json.dumps(plan.recipe_compat, ensure_ascii=False, default=str),
                    json.dumps(plan.cache_impact.as_dict(), ensure_ascii=False, default=str),
                    plan.created_at,
                    plan.expires_at,
                ),
            )
            self._conn.commit()

    def get_staged_plan(self, staged_plan_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT staged_plan_id, plan_id, request_id, base_request_id, session_id, "
                "conversation_id, status, recipe_compat_json, cache_impact_json, created_at, "
                "expires_at FROM staged_plans WHERE staged_plan_id = ?",
                (staged_plan_id,),
            ).fetchone()
        return _staged_plan_from_row(row) if row else None

    def list_staged_plans(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
    ) -> list:
        query = (
            "SELECT staged_plan_id, plan_id, request_id, base_request_id, session_id, "
            "conversation_id, status, recipe_compat_json, cache_impact_json, created_at, "
            "expires_at FROM staged_plans"
        )
        clauses = []
        params: list[object] = []
        if request_id is not None:
            clauses.append("request_id = ?")
            params.append(request_id)
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if conversation_id is not None:
            clauses.append("conversation_id = ?")
            params.append(conversation_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_staged_plan_from_row(row) for row in rows]

    def set_staged_plan_status(self, staged_plan_id: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE staged_plans SET status = ? WHERE staged_plan_id = ?",
                (status, staged_plan_id),
            )
            self._conn.commit()

    def get_segments(self, session_id: str):
        from ctxpress.blocks.model import Segment, SegmentId
        from ctxpress.recipe.model import AtomId

        with self._lock:
            segment_rows = self._conn.execute(
                "SELECT segment_id, session_id, label, seq_index, generated_at, "
                "provider, model, manual_locked, status, boundary_confidence, thread_id, "
                "start_unit_id, end_unit_id, tokens, metadata_json "
                "FROM segments WHERE session_id = ? ORDER BY seq_index ASC",
                (session_id,),
            ).fetchall()
            atom_rows = self._conn.execute(
                "SELECT segment_id, atom_id FROM segment_atoms "
                "WHERE segment_id IN (SELECT segment_id FROM segments WHERE session_id = ?) "
                "ORDER BY segment_id ASC, seq_index ASC",
                (session_id,),
            ).fetchall()

        atom_ids_by_segment: dict[str, list[AtomId]] = {}
        for segment_id, atom_id in atom_rows:
            atom_ids_by_segment.setdefault(segment_id, []).append(AtomId(atom_id))

        return [
            Segment(
                segment_id=SegmentId(row[0]),
                session_id=row[1],
                label=row[2],
                position=row[3],
                atom_ids=tuple(atom_ids_by_segment.get(row[0], [])),
                generated_at=row[4],
                provider=row[5],
                model=row[6],
                manual_locked=bool(row[7]),
                status=row[8],
                boundary_confidence=float(row[9]),
                thread_id=row[10],
                start_unit_id=row[11] or "",
                end_unit_id=row[12] or "",
                tokens=int(row[13] or 0),
                metadata=_json_obj(row[14]),
            )
            for row in segment_rows
        ]

    def write_segments(self, session_id: str, segments) -> None:
        from ctxpress.blocks.model import Segment

        segment_list = list(segments)
        for segment in segment_list:
            if not isinstance(segment, Segment):
                return
            if segment.session_id != session_id:
                raise ValueError(
                    f"segment {segment.segment_id} belongs to {segment.session_id}, "
                    f"not {session_id}"
                )

        with self._lock:
            self._conn.execute(
                "DELETE FROM segment_atoms WHERE segment_id IN ("
                "SELECT segment_id FROM segments WHERE session_id = ?"
                ")",
                (session_id,),
            )
            self._conn.execute("DELETE FROM segments WHERE session_id = ?", (session_id,))
            for segment in segment_list:
                self._conn.execute(
                    "INSERT INTO segments "
                    "(segment_id, session_id, label, seq_index, generated_at, "
                    "provider, model, manual_locked, status, boundary_confidence, thread_id, "
                    "start_unit_id, end_unit_id, tokens, metadata_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        segment.segment_id,
                        segment.session_id,
                        segment.label,
                        segment.position,
                        segment.generated_at,
                        segment.provider,
                        segment.model,
                        1 if segment.manual_locked else 0,
                        segment.status,
                        segment.boundary_confidence,
                        segment.thread_id,
                        segment.start_unit_id,
                        segment.end_unit_id,
                        segment.tokens,
                        json.dumps(dict(segment.metadata), ensure_ascii=False, default=str),
                    ),
                )
                for index, atom_id in enumerate(segment.atom_ids):
                    self._conn.execute(
                        "INSERT INTO segment_atoms (segment_id, atom_id, seq_index) "
                        "VALUES (?, ?, ?)",
                        (segment.segment_id, atom_id, index),
                    )
            self._conn.commit()

    def put_segments(self, segments) -> None:
        segment_list = list(segments)
        if not segment_list:
            return
        self.write_segments(segment_list[0].session_id, segment_list)

    def get_semantic_units(self, session_id: str):
        with self._lock:
            rows = self._conn.execute(
                "SELECT unit_id, session_id, seq_index, atom_ids_json, role_mix, text_hash, "
                "tokens, embedding_ref, metadata_json FROM semantic_units "
                "WHERE session_id = ? ORDER BY seq_index ASC",
                (session_id,),
            ).fetchall()
        return [
            {
                "unit_id": row[0],
                "session_id": row[1],
                "position": row[2],
                "atom_ids": list(_json_list(row[3])),
                "role_mix": row[4],
                "text_hash": row[5],
                "tokens": row[6],
                "embedding_ref": row[7],
                "metadata": _json_obj(row[8]),
            }
            for row in rows
        ]

    def write_semantic_units(self, session_id: str, units) -> None:
        unit_list = list(units)
        with self._lock:
            self._conn.execute("DELETE FROM semantic_units WHERE session_id = ?", (session_id,))
            for unit in unit_list:
                self._conn.execute(
                    "INSERT OR REPLACE INTO semantic_units "
                    "(unit_id, session_id, seq_index, atom_ids_json, role_mix, text_hash, "
                    "tokens, embedding_ref, metadata_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(getattr(unit, "unit_id", "")),
                        session_id,
                        int(getattr(unit, "position", 0)),
                        json.dumps(
                            [str(atom_id) for atom_id in getattr(unit, "atom_ids", ())],
                            ensure_ascii=False,
                        ),
                        str(getattr(unit, "role_mix", "")),
                        str(getattr(unit, "text_hash", "")),
                        int(getattr(unit, "tokens", 0) or 0),
                        getattr(unit, "embedding_ref", None),
                        json.dumps(
                            dict(getattr(unit, "metadata", {}) or {}),
                            ensure_ascii=False,
                            default=str,
                        ),
                    ),
                )
            self._conn.commit()

    def write_canonical_turn(self, turn) -> None:
        from ctxpress.memory.models import CanonicalTurn

        if not isinstance(turn, CanonicalTurn):
            return
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (session_id, first_seen, last_seen, turn_count, fmt, model) "
                "VALUES (?, ?, ?, 0, ?, NULL) "
                "ON CONFLICT(session_id) DO UPDATE SET "
                "  first_seen = MIN(sessions.first_seen, excluded.first_seen), "
                "  last_seen = MAX(sessions.last_seen, excluded.last_seen)",
                (turn.session_id, turn.timestamp, turn.timestamp, "canonical"),
            )
            self._conn.execute(
                "INSERT OR REPLACE INTO canonical_turns "
                "(turn_id, session_id, turn_index, timestamp, raw_request_json, "
                "response_text, usage_json, request_id, conversation_id, response_id, "
                "user_text, assistant_text, tool_outline, source_refs_json, content_hash, "
                "metadata_json, created_at) "
                "VALUES (?, ?, ?, ?, COALESCE((SELECT raw_request_json FROM canonical_turns "
                "WHERE turn_id = ?), NULL), COALESCE((SELECT response_text FROM canonical_turns "
                "WHERE turn_id = ?), NULL), COALESCE((SELECT usage_json FROM canonical_turns "
                "WHERE turn_id = ?), NULL), ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    turn.turn_id,
                    turn.session_id,
                    turn.turn_index,
                    turn.timestamp,
                    turn.turn_id,
                    turn.turn_id,
                    turn.turn_id,
                    turn.request_id or turn.turn_id,
                    turn.conversation_id,
                    turn.response_id,
                    turn.user_text,
                    turn.assistant_text,
                    turn.tool_outline,
                    json.dumps(list(turn.source_refs), ensure_ascii=False),
                    turn.content_hash,
                    json.dumps(dict(turn.metadata), ensure_ascii=False, default=str),
                    turn.created_at,
                ),
            )
            self._conn.commit()

    def get_canonical_turn(self, turn_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT turn_id, session_id, turn_index, timestamp, request_id, "
                "conversation_id, response_id, user_text, assistant_text, tool_outline, "
                "source_refs_json, content_hash, metadata_json, created_at "
                "FROM canonical_turns WHERE turn_id = ?",
                (turn_id,),
            ).fetchone()
        return _canonical_turn_from_row(row) if row else None

    def list_canonical_turns(self, session_id: str) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_id, session_id, turn_index, timestamp, request_id, "
                "conversation_id, response_id, user_text, assistant_text, tool_outline, "
                "source_refs_json, content_hash, metadata_json, created_at "
                "FROM canonical_turns WHERE session_id = ? "
                "ORDER BY turn_index ASC, timestamp ASC, turn_id ASC",
                (session_id,),
            ).fetchall()
        return [_canonical_turn_from_row(row) for row in rows]

    def write_embedding_record(self, record) -> None:
        from ctxpress.memory.models import EmbeddingRecord

        if not isinstance(record, EmbeddingRecord):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO embedding_records "
                "(embedding_ref, provider, model, dims, vector_json, text_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    record.embedding_ref,
                    record.provider,
                    record.model,
                    record.dims,
                    json.dumps(list(record.vector), ensure_ascii=False),
                    record.text_hash,
                    record.created_at,
                ),
            )
            self._conn.commit()

    def get_embedding_record(self, embedding_ref: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT embedding_ref, provider, model, dims, vector_json, text_hash, "
                "created_at FROM embedding_records WHERE embedding_ref = ?",
                (embedding_ref,),
            ).fetchone()
        return _embedding_record_from_row(row) if row else None

    def write_turn_topic_signal(self, signal) -> None:
        from ctxpress.memory.models import TurnTopicSignal

        if not isinstance(signal, TurnTopicSignal):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO turn_topic_signals "
                "(signal_id, turn_id, topic, keywords_json, topic_text, embedding_ref, "
                "extractor_model, prompt_version, content_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    signal.signal_id,
                    signal.turn_id,
                    signal.topic,
                    json.dumps(list(signal.keywords), ensure_ascii=False),
                    signal.topic_text,
                    signal.embedding_ref,
                    signal.extractor_model,
                    signal.prompt_version,
                    signal.content_hash,
                    signal.created_at,
                ),
            )
            self._conn.commit()

    def get_turn_topic_signal(self, signal_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT signal_id, turn_id, topic, keywords_json, topic_text, embedding_ref, "
                "extractor_model, prompt_version, content_hash, created_at "
                "FROM turn_topic_signals WHERE signal_id = ?",
                (signal_id,),
            ).fetchone()
        return _turn_topic_signal_from_row(row) if row else None

    def list_turn_topic_signals(self, session_id: str) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT s.signal_id, s.turn_id, s.topic, s.keywords_json, s.topic_text, "
                "s.embedding_ref, s.extractor_model, s.prompt_version, s.content_hash, "
                "s.created_at FROM turn_topic_signals s "
                "JOIN canonical_turns t ON t.turn_id = s.turn_id "
                "WHERE t.session_id = ? ORDER BY t.turn_index ASC",
                (session_id,),
            ).fetchall()
        return [_turn_topic_signal_from_row(row) for row in rows]

    def write_boundary_candidate(self, candidate) -> None:
        from ctxpress.memory.models import BoundaryCandidate

        if not isinstance(candidate, BoundaryCandidate):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO boundary_candidates "
                "(candidate_id, session_id, left_turn_id, right_turn_id, mi_score, "
                "quantile_threshold, candidate_reason, state, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    candidate.candidate_id,
                    candidate.session_id,
                    candidate.left_turn_id,
                    candidate.right_turn_id,
                    candidate.mi_score,
                    candidate.quantile_threshold,
                    candidate.candidate_reason,
                    candidate.state,
                    candidate.created_at,
                ),
            )
            self._conn.commit()

    def list_boundary_candidates(self, session_id: str, *, state: str | None = None) -> list:
        query = (
            "SELECT candidate_id, session_id, left_turn_id, right_turn_id, mi_score, "
            "quantile_threshold, candidate_reason, state, created_at "
            "FROM boundary_candidates WHERE session_id = ?"
        )
        params: list[object] = [session_id]
        if state is not None:
            query += " AND state = ?"
            params.append(state)
        query += " ORDER BY created_at ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_boundary_candidate_from_row(row) for row in rows]

    def write_boundary_decision(self, decision) -> None:
        from ctxpress.memory.models import BoundaryDecision

        if not isinstance(decision, BoundaryDecision):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO boundary_decisions "
                "(decision_id, candidate_id, high_label, high_prob, low_label, low_prob, "
                "boundary_probability, accepted, model, prompt_version, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    decision.decision_id,
                    decision.candidate_id,
                    decision.high_label,
                    decision.high_prob,
                    decision.low_label,
                    decision.low_prob,
                    decision.boundary_probability,
                    1 if decision.accepted else 0,
                    decision.model,
                    decision.prompt_version,
                    decision.created_at,
                ),
            )
            self._conn.commit()

    def get_boundary_decision(self, decision_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT decision_id, candidate_id, high_label, high_prob, low_label, "
                "low_prob, boundary_probability, accepted, model, prompt_version, created_at "
                "FROM boundary_decisions WHERE decision_id = ?",
                (decision_id,),
            ).fetchone()
        return _boundary_decision_from_row(row) if row else None

    def write_memory_event(self, event, *, turn_ids=()) -> None:
        from ctxpress.memory.models import MemoryEvent

        if not isinstance(event, MemoryEvent):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO memory_events "
                "(event_id, session_id, conversation_id, event_index, start_turn_id, "
                "end_turn_id, start_ts, end_ts, status, lifecycle_state, summary_id, "
                "boundary_anchor_id, raw_context_ref_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    event.event_id,
                    event.session_id,
                    event.conversation_id,
                    event.event_index,
                    event.start_turn_id,
                    event.end_turn_id,
                    event.start_ts,
                    event.end_ts,
                    event.status,
                    event.lifecycle_state,
                    event.summary_id,
                    event.boundary_anchor_id,
                    event.raw_context_ref_id,
                    event.created_at,
                    event.updated_at,
                ),
            )
            if turn_ids:
                self._conn.execute(
                    "DELETE FROM memory_event_turns WHERE event_id = ?",
                    (event.event_id,),
                )
                for position, turn_id in enumerate(turn_ids):
                    self._conn.execute(
                        "INSERT OR REPLACE INTO memory_event_turns "
                        "(event_id, turn_id, position) VALUES (?, ?, ?)",
                        (event.event_id, str(turn_id), position),
                    )
            self._conn.commit()

    def get_memory_event(self, event_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT event_id, session_id, conversation_id, event_index, start_turn_id, "
                "end_turn_id, start_ts, end_ts, status, lifecycle_state, summary_id, "
                "boundary_anchor_id, raw_context_ref_id, created_at, updated_at "
                "FROM memory_events WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return _memory_event_from_row(row) if row else None

    def list_memory_events(self, session_id: str) -> list:
        with self._lock:
            rows = self._conn.execute(
                "SELECT event_id, session_id, conversation_id, event_index, start_turn_id, "
                "end_turn_id, start_ts, end_ts, status, lifecycle_state, summary_id, "
                "boundary_anchor_id, raw_context_ref_id, created_at, updated_at "
                "FROM memory_events WHERE session_id = ? ORDER BY event_index ASC",
                (session_id,),
            ).fetchall()
        return [_memory_event_from_row(row) for row in rows]

    def list_memory_event_turn_ids(self, event_id: str) -> tuple[str, ...]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT turn_id FROM memory_event_turns WHERE event_id = ? "
                "ORDER BY position ASC",
                (event_id,),
            ).fetchall()
        return tuple(str(row[0]) for row in rows)

    def write_boundary_anchor(self, anchor) -> None:
        from ctxpress.memory.models import BoundaryAnchor

        if not isinstance(anchor, BoundaryAnchor):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO boundary_anchors "
                "(boundary_anchor_id, from_event_id, to_event_id, text, embedding_ref, "
                "boundary_turn_ids_json, model, prompt_version, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    anchor.boundary_anchor_id,
                    anchor.from_event_id,
                    anchor.to_event_id,
                    anchor.text,
                    anchor.embedding_ref,
                    json.dumps(list(anchor.boundary_turn_ids), ensure_ascii=False),
                    anchor.model,
                    anchor.prompt_version,
                    anchor.created_at,
                ),
            )
            self._conn.commit()

    def get_boundary_anchor(self, boundary_anchor_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT boundary_anchor_id, from_event_id, to_event_id, text, embedding_ref, "
                "boundary_turn_ids_json, model, prompt_version, created_at "
                "FROM boundary_anchors WHERE boundary_anchor_id = ?",
                (boundary_anchor_id,),
            ).fetchone()
        return _boundary_anchor_from_row(row) if row else None

    def write_event_summary(self, summary) -> None:
        from ctxpress.memory.models import EventSummary

        if not isinstance(summary, EventSummary):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO event_summaries "
                "(summary_id, event_id, text, keywords_json, embedding_ref, summary_status, "
                "model, prompt_version, content_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    summary.summary_id,
                    summary.event_id,
                    summary.text,
                    json.dumps(list(summary.keywords), ensure_ascii=False),
                    summary.embedding_ref,
                    summary.summary_status,
                    summary.model,
                    summary.prompt_version,
                    summary.content_hash,
                    summary.created_at,
                ),
            )
            self._conn.commit()

    def get_event_summary(self, summary_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT summary_id, event_id, text, keywords_json, embedding_ref, "
                "summary_status, model, prompt_version, content_hash, created_at "
                "FROM event_summaries WHERE summary_id = ?",
                (summary_id,),
            ).fetchone()
        return _event_summary_from_row(row) if row else None

    def write_event_retrieval_index(self, index) -> None:
        from ctxpress.memory.models import EventRetrievalIndex

        if not isinstance(index, EventRetrievalIndex):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO event_retrieval_indexes "
                "(event_id, summary_id, content_hash, source_fact_ids_json, "
                "retrieval_text_hash, embedding_ref, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    index.event_id,
                    index.summary_id,
                    index.content_hash,
                    json.dumps(list(index.source_fact_ids), ensure_ascii=False),
                    index.retrieval_text_hash,
                    index.embedding_ref,
                    index.created_at,
                    index.updated_at,
                ),
            )
            self._conn.commit()

    def get_event_retrieval_index(self, event_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT event_id, summary_id, content_hash, source_fact_ids_json, "
                "retrieval_text_hash, embedding_ref, created_at, updated_at "
                "FROM event_retrieval_indexes WHERE event_id = ?",
                (event_id,),
            ).fetchone()
        return _event_retrieval_index_from_row(row) if row else None

    def list_event_retrieval_indexes(self, session_id: str | None = None) -> list:
        query = (
            "SELECT eri.event_id, eri.summary_id, eri.content_hash, "
            "eri.source_fact_ids_json, eri.retrieval_text_hash, eri.embedding_ref, "
            "eri.created_at, eri.updated_at FROM event_retrieval_indexes eri"
        )
        params: list[object] = []
        if session_id is not None:
            query += " JOIN memory_events me ON me.event_id = eri.event_id WHERE me.session_id = ?"
            params.append(session_id)
        query += " ORDER BY eri.updated_at DESC, eri.created_at DESC, eri.event_id ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_event_retrieval_index_from_row(row) for row in rows]

    def write_raw_event_context_ref(self, ref) -> None:
        from ctxpress.memory.models import RawEventContextRef

        if not isinstance(ref, RawEventContextRef):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO raw_event_context_refs "
                "(raw_context_ref_id, event_id, canonical_turn_ids_json, source_refs_json, "
                "atom_ids_json, payload_refs_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    ref.raw_context_ref_id,
                    ref.event_id,
                    json.dumps(list(ref.canonical_turn_ids), ensure_ascii=False),
                    json.dumps(list(ref.source_refs), ensure_ascii=False),
                    json.dumps(list(ref.atom_ids), ensure_ascii=False),
                    json.dumps(list(ref.payload_refs), ensure_ascii=False),
                    ref.created_at,
                ),
            )
            self._conn.commit()

    def get_raw_event_context_ref(self, raw_context_ref_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT raw_context_ref_id, event_id, canonical_turn_ids_json, "
                "source_refs_json, atom_ids_json, payload_refs_json, created_at "
                "FROM raw_event_context_refs WHERE raw_context_ref_id = ?",
                (raw_context_ref_id,),
            ).fetchone()
        return _raw_event_context_ref_from_row(row) if row else None

    def write_memory_event_relation(self, relation) -> None:
        from ctxpress.memory.models import MemoryEventRelation

        if not isinstance(relation, MemoryEventRelation):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO memory_event_relations "
                "(relation_id, source_event_id, target_event_id, session_id, conversation_id, "
                "relation_type, direction, relation_score, summary_similarity, "
                "tag_overlap_score, structured_overlap_score, confidence, status, rationale, "
                "model, prompt_version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    relation.relation_id,
                    relation.source_event_id,
                    relation.target_event_id,
                    relation.session_id,
                    relation.conversation_id,
                    relation.relation_type,
                    relation.direction,
                    relation.relation_score,
                    relation.summary_similarity,
                    relation.tag_overlap_score,
                    relation.structured_overlap_score,
                    relation.confidence,
                    relation.status,
                    relation.rationale,
                    relation.model,
                    relation.prompt_version,
                    relation.created_at,
                    relation.updated_at,
                ),
            )
            self._conn.commit()

    def get_memory_event_relation(self, relation_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT relation_id, source_event_id, target_event_id, session_id, "
                "conversation_id, relation_type, direction, relation_score, "
                "summary_similarity, tag_overlap_score, structured_overlap_score, "
                "confidence, status, rationale, model, prompt_version, created_at, updated_at "
                "FROM memory_event_relations WHERE relation_id = ?",
                (relation_id,),
            ).fetchone()
        return _memory_event_relation_from_row(row) if row else None

    def list_memory_event_relations(
        self,
        *,
        session_id: str | None = None,
        source_event_id: str | None = None,
        target_event_id: str | None = None,
        status: str | None = None,
    ) -> list:
        query = (
            "SELECT relation_id, source_event_id, target_event_id, session_id, "
            "conversation_id, relation_type, direction, relation_score, summary_similarity, "
            "tag_overlap_score, structured_overlap_score, confidence, status, rationale, "
            "model, prompt_version, created_at, updated_at FROM memory_event_relations"
        )
        clauses = []
        params: list[object] = []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if source_event_id is not None:
            clauses.append("source_event_id = ?")
            params.append(source_event_id)
        if target_event_id is not None:
            clauses.append("target_event_id = ?")
            params.append(target_event_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY relation_score DESC, updated_at DESC, relation_id ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_memory_event_relation_from_row(row) for row in rows]

    def write_fact_revision(self, revision) -> None:
        from ctxpress.memory.models import FactRevision

        if not isinstance(revision, FactRevision):
            return
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO fact_revisions "
                "(revision_id, relation_id, old_fact_id, new_fact_id, operation, "
                "confidence, status, rationale, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    revision.revision_id,
                    revision.relation_id,
                    revision.old_fact_id,
                    revision.new_fact_id,
                    revision.operation,
                    revision.confidence,
                    revision.status,
                    revision.rationale,
                    revision.created_at,
                    revision.updated_at,
                ),
            )
            self._conn.commit()

    def list_fact_revisions(
        self,
        *,
        relation_id: str | None = None,
        old_fact_id: str | None = None,
        new_fact_id: str | None = None,
        status: str | None = None,
    ) -> list:
        query = (
            "SELECT revision_id, relation_id, old_fact_id, new_fact_id, operation, "
            "confidence, status, rationale, created_at, updated_at FROM fact_revisions"
        )
        clauses = []
        params: list[object] = []
        if relation_id is not None:
            clauses.append("relation_id = ?")
            params.append(relation_id)
        if old_fact_id is not None:
            clauses.append("old_fact_id = ?")
            params.append(old_fact_id)
        if new_fact_id is not None:
            clauses.append("new_fact_id = ?")
            params.append(new_fact_id)
        if status is not None:
            clauses.append("status = ?")
            params.append(status)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY updated_at DESC, created_at DESC, revision_id ASC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_fact_revision_from_row(row) for row in rows]

    def journal_mode(self) -> str:
        with self._lock:
            return self._conn.execute("PRAGMA journal_mode").fetchone()[0]

    def user_version(self) -> int:
        with self._lock:
            return self._conn.execute("PRAGMA user_version").fetchone()[0]

    def _open(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        self._init_schema(conn)
        return conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == 0:
            conn.executescript(_SCHEMA_V1)
            conn.executescript(_SCHEMA_V2_MIGRATION)
            conn.executescript(_SCHEMA_V3_MIGRATION)
            conn.executescript(_SCHEMA_V4_MIGRATION)
            conn.executescript(_SCHEMA_V5_MIGRATION)
            conn.executescript(_SCHEMA_V6_MIGRATION)
            conn.executescript(_SCHEMA_V7_MIGRATION)
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 1:
            conn.executescript(_SCHEMA_V2_MIGRATION)
            conn.executescript(_SCHEMA_V3_MIGRATION)
            conn.executescript(_SCHEMA_V4_MIGRATION)
            conn.executescript(_SCHEMA_V5_MIGRATION)
            conn.executescript(_SCHEMA_V6_MIGRATION)
            conn.executescript(_SCHEMA_V7_MIGRATION)
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version in (2, 3, 4):
            conn.executescript(_SCHEMA_V3_MIGRATION)
            conn.executescript(_SCHEMA_V4_MIGRATION)
            conn.executescript(_SCHEMA_V5_MIGRATION)
            conn.executescript(_SCHEMA_V6_MIGRATION)
            conn.executescript(_SCHEMA_V7_MIGRATION)
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 5:
            conn.executescript(_SCHEMA_V6_MIGRATION)
            conn.executescript(_SCHEMA_V7_MIGRATION)
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 6:
            conn.executescript(_SCHEMA_V7_MIGRATION)
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 7:
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 8:
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 9:
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == 10:
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == _CURRENT_VERSION:
            conn.executescript(_SCHEMA_V3_MIGRATION)
            conn.executescript(_SCHEMA_V4_MIGRATION)
            conn.executescript(_SCHEMA_V5_MIGRATION)
            conn.executescript(_SCHEMA_V6_MIGRATION)
            conn.executescript(_SCHEMA_V7_MIGRATION)
            conn.executescript(_SCHEMA_V8_MIGRATION)
            conn.executescript(_SCHEMA_V9_MIGRATION)
            conn.executescript(_SCHEMA_V10_MIGRATION)
            conn.executescript(_SCHEMA_V11_MIGRATION)
            _ensure_all_current_schema(conn)
            conn.commit()
        elif version < _CURRENT_VERSION:
            raise RuntimeError(
                f"DB schema v{version} migration to v{_CURRENT_VERSION} not implemented"
            )
        elif version > _CURRENT_VERSION:
            raise RuntimeError(f"DB schema v{version} is newer than supported v{_CURRENT_VERSION}")

    def _write_start(self, ev: RequestStart, body: dict | None) -> None:
        payload = _serialize_event(ev)
        self._conn.execute(
            "INSERT INTO events (request_id, session_id, kind, timestamp, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            (ev.request_id, ev.session_id, "request_start", ev.timestamp, payload),
        )
        self._conn.execute(
            "INSERT INTO sessions (session_id, first_seen, last_seen, turn_count, fmt, model) "
            "VALUES (?, ?, ?, 0, ?, ?) "
            "ON CONFLICT(session_id) DO UPDATE SET "
            "  last_seen = excluded.last_seen, "
            "  model = COALESCE(excluded.model, sessions.model)",
            (ev.session_id, ev.timestamp, ev.timestamp, ev.format, ev.model),
        )
        turn_index = self._next_turn_index(ev.session_id)
        prepared_body = _scrub_secrets(body) if body and self._scrub else body
        raw_json = (
            json.dumps(prepared_body, ensure_ascii=False, sort_keys=False)
            if prepared_body
            else None
        )
        from ctxpress.memory.canonical_turns import canonical_turn_from_request

        turn = canonical_turn_from_request(
            turn_id=ev.request_id,
            session_id=ev.session_id,
            turn_index=turn_index,
            timestamp=ev.timestamp,
            provider_format=ev.format,
            raw_body=prepared_body,
            request_id=ev.request_id,
            created_at=ev.timestamp,
        )
        request_kind = _request_kind_for_body(prepared_body, ev.format)
        logical_status = "auxiliary" if request_kind == "auxiliary" else "pending_response"
        memory_kind = "observation_only" if request_kind == "auxiliary" else "provider_request"
        turn = dataclasses.replace(
            turn,
            metadata={
                **dict(turn.metadata),
                "request_kind": request_kind,
                "memory_kind": memory_kind,
                "logical_turn_status": logical_status,
            },
        )
        self._conn.execute(
            "INSERT INTO canonical_turns "
            "(turn_id, session_id, turn_index, timestamp, raw_request_json, request_id, "
            "conversation_id, response_id, user_text, assistant_text, tool_outline, "
            "source_refs_json, content_hash, metadata_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                turn.turn_id,
                turn.session_id,
                turn.turn_index,
                turn.timestamp,
                raw_json,
                turn.request_id,
                turn.conversation_id,
                turn.response_id,
                turn.user_text,
                turn.assistant_text,
                turn.tool_outline,
                json.dumps(list(turn.source_refs), ensure_ascii=False),
                turn.content_hash,
                json.dumps(dict(turn.metadata), ensure_ascii=False, default=str),
                turn.created_at,
            ),
        )
        self._conn.commit()

    def _write_end(self, ev: RequestEnd) -> None:
        payload = _serialize_event(ev)
        sid_row = self._conn.execute(
            "SELECT session_id FROM canonical_turns WHERE turn_id = ?",
            (ev.request_id,),
        ).fetchone()
        sid = sid_row[0] if sid_row else ""
        turn_row = self._conn.execute(
            "SELECT turn_id, session_id, turn_index, timestamp, request_id, "
            "conversation_id, response_id, user_text, assistant_text, tool_outline, "
            "source_refs_json, content_hash, metadata_json, created_at "
            "FROM canonical_turns WHERE turn_id = ?",
            (ev.request_id,),
        ).fetchone()
        self._conn.execute(
            "INSERT INTO events (request_id, session_id, kind, timestamp, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            (ev.request_id, sid, "request_end", ev.timestamp, payload),
        )
        resp_preview = getattr(ev, "response_preview", None) or ""
        response_text, response_truncated = self._bounded_response_text(
            getattr(ev, "response_text", None) or resp_preview,
            bool(getattr(ev, "response_text_truncated", False)),
        )
        content_hash = ""
        metadata_json = None
        if turn_row is not None:
            from ctxpress.memory.canonical_turns import canonical_turn_with_response

            updated_turn = canonical_turn_with_response(
                _canonical_turn_from_row(turn_row),
                assistant_text=response_text,
                response_id=ev.request_id,
                response_preview=resp_preview,
                response_text_chars=getattr(ev, "response_text_chars", None),
                response_text_truncated=response_truncated,
            )
            response_tool_call_count = max(
                0,
                int(getattr(ev, "response_tool_call_count", 0) or 0),
            )
            response_tool_names = tuple(
                str(name)
                for name in (getattr(ev, "response_tool_names", ()) or ())
                if str(name)
            )
            updated_metadata = dict(updated_turn.metadata)
            updated_metadata["response_tool_call_count"] = response_tool_call_count
            if response_tool_names:
                updated_metadata["response_tool_names"] = list(response_tool_names)
            if updated_metadata.get("request_kind") == "auxiliary":
                updated_metadata["memory_kind"] = "observation_only"
                updated_metadata["logical_turn_status"] = "auxiliary"
            elif response_tool_call_count > 0:
                updated_metadata["memory_kind"] = "provider_request"
                updated_metadata["logical_turn_status"] = "open_tool_call"
            elif response_text.strip() and updated_metadata.get("logical_turn_key"):
                updated_metadata["memory_kind"] = "logical_turn"
                updated_metadata["logical_turn_status"] = "closed"
                updated_metadata["logical_final_request_id"] = ev.request_id
            else:
                updated_metadata["memory_kind"] = "provider_request"
                updated_metadata["logical_turn_status"] = "empty_response"
            updated_turn = dataclasses.replace(updated_turn, metadata=updated_metadata)
            content_hash = updated_turn.content_hash
            metadata_json = json.dumps(dict(updated_turn.metadata), ensure_ascii=False, default=str)
        self._conn.execute(
            "UPDATE canonical_turns SET response_text = ?, assistant_text = ?, response_id = ?, "
            "usage_json = ?, content_hash = COALESCE(NULLIF(?, ''), content_hash), "
            "metadata_json = COALESCE(?, metadata_json) "
            "WHERE turn_id = ?",
            (
                response_text,
                response_text,
                ev.request_id,
                _usage_json(ev.usage),
                content_hash,
                metadata_json,
                ev.request_id,
            ),
        )
        self._conn.execute(
            "UPDATE sessions SET last_seen = ?, turn_count = turn_count + 1 "
            "WHERE session_id = ("
            "  SELECT session_id FROM canonical_turns WHERE turn_id = ?"
            ")",
            (ev.timestamp, ev.request_id),
        )
        self._conn.commit()

    def _bounded_response_text(self, text: str, already_truncated: bool) -> tuple[str, bool]:
        if self._response_text_max_chars <= 0:
            return "", bool(already_truncated or text)
        if len(text) <= self._response_text_max_chars:
            return text, already_truncated
        return text[: self._response_text_max_chars], True

    def _next_turn_index(self, session_id: str) -> int:
        row = self._conn.execute(
            "SELECT COALESCE(MAX(turn_index), -1) + 1 FROM canonical_turns WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        return row[0]

    def _prepare_raw_request(self, body: dict) -> str:
        if self._scrub:
            body = _scrub_secrets(body)
        return json.dumps(body, ensure_ascii=False, sort_keys=False)


class WriteAheadStore:
    """Dual-write store: writes to MemoryStore (hot-path) + SqliteStore (disk).

    Reads always go to MemoryStore.  A background daemon thread drains a
    ``queue.Queue`` into SqliteStore so the caller (the bridge task) never
    blocks on disk I/O.

    Cold start: on ``__init__``, the most recent *warmup_events* are loaded
    from SqliteStore into MemoryStore so the Web UI is not blank after a
    restart.
    """

    def __init__(
        self,
        mem: MemoryStore,
        sqlite: SqliteStore,
        warmup_events: int = 1000,
    ) -> None:
        self._mem = mem
        self._sqlite = sqlite
        self._queue: Queue[Event] = Queue(maxsize=4096)
        self._writer = threading.Thread(
            target=self._writer_loop, name="ctxpress-sqlite-writer", daemon=True
        )
        self._writer.start()
        self._warmup(warmup_events)

    def close(self) -> None:
        self._queue.put(None)
        self._writer.join(timeout=5.0)
        self._sqlite.close()

    def handle(self, event: Event) -> None:
        self._mem.handle(event)
        try:
            self._queue.put_nowait(event)
        except Full:
            _log.warning("sqlite write queue full, dropping event")

    def list_sessions(self):
        return self._mem.list_sessions()

    def get_session(self, session_id: str):
        return self._mem.get_session(session_id)

    def total_turns(self) -> int:
        return self._mem.total_turns()

    @property
    def total_requests(self) -> int:
        return self._mem.total_requests

    @property
    def untracked_requests(self) -> int:
        return self._mem.untracked_requests

    def all_turns(self):
        return self._mem.all_turns()

    def get_raw_body(self, request_id: str) -> dict | None:
        return self._mem.get_raw_body(request_id)

    def get_raw_request(self, turn_id: str) -> dict | None:
        raw = self._mem.get_raw_body(turn_id)
        if raw is not None:
            return raw
        return self._sqlite.get_raw_request(turn_id)

    def write_forwarded_payload(self, **payload) -> None:
        self._mem.write_forwarded_payload(**payload)
        try:
            self._sqlite.write_forwarded_payload(**payload)
        except Exception:
            _log.exception(
                "sqlite write_forwarded_payload failed for %s",
                payload.get("request_id", "?"),
            )

    def get_forwarded_payload(self, request_id: str) -> dict | None:
        record = self._mem.get_forwarded_payload(request_id)
        if record is not None:
            return record
        return self._sqlite.get_forwarded_payload(request_id)

    def write_recipe(self, recipe) -> None:
        try:
            self._sqlite.write_recipe(recipe)
        except Exception:
            _log.exception("sqlite write_recipe failed for %s", getattr(recipe, "recipe_id", "?"))

    def get_recipe_for_request(self, request_id: str):
        return self._sqlite.get_recipe_for_request(request_id)

    def get_summary(self, content_hash: str, model_key: str):
        return self._sqlite.get_summary(content_hash, model_key)

    def write_summary(
        self,
        summary,
        *,
        session_id: str | None = None,
        block_id: str | None = None,
    ) -> None:
        try:
            self._sqlite.write_summary(summary, session_id=session_id, block_id=block_id)
        except Exception:
            _log.exception(
                "sqlite write_summary failed for %s",
                getattr(summary, "content_hash", "?"),
            )

    def get_segments(self, session_id: str):
        return self._sqlite.get_segments(session_id)

    def write_segments(self, session_id: str, segments) -> None:
        try:
            self._sqlite.write_segments(session_id, segments)
        except Exception:
            _log.exception("sqlite write_segments failed for %s", session_id)

    def put_segments(self, segments) -> None:
        segment_list = list(segments)
        if not segment_list:
            return
        self.write_segments(segment_list[0].session_id, segment_list)

    def get_semantic_units(self, session_id: str):
        return self._sqlite.get_semantic_units(session_id)

    def write_semantic_units(self, session_id: str, units) -> None:
        try:
            self._sqlite.write_semantic_units(session_id, units)
        except Exception:
            _log.exception("sqlite write_semantic_units failed for %s", session_id)

    def write_source_refs(self, source_refs, source_spans=(), *, session_id: str | None = None):
        try:
            self._sqlite.write_source_refs(source_refs, source_spans, session_id=session_id)
        except Exception:
            _log.exception("sqlite write_source_refs failed")

    def write_block_descriptors(
        self,
        blocks,
        descriptors,
        *,
        session_id: str | None = None,
        conversation_id: str | None = None,
        request_id: str | None = None,
    ) -> None:
        try:
            self._sqlite.write_block_descriptors(
                blocks,
                descriptors,
                session_id=session_id,
                conversation_id=conversation_id,
                request_id=request_id,
            )
        except Exception:
            _log.exception("sqlite write_block_descriptors failed")

    def write_assembly_plan(self, plan) -> None:
        try:
            self._sqlite.write_assembly_plan(plan)
        except Exception:
            _log.exception(
                "sqlite write_assembly_plan failed for %s", getattr(plan, "plan_id", "?")
            )

    def write_materialized_payload(self, payload, *, session_id: str | None = None) -> None:
        try:
            self._sqlite.write_materialized_payload(payload, session_id=session_id)
        except Exception:
            _log.exception(
                "sqlite write_materialized_payload failed for %s",
                getattr(payload, "materialized_payload_id", "?"),
            )

    def list_assembly_plan_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        return self._sqlite.list_assembly_plan_records(
            request_id=request_id,
            session_id=session_id,
            limit=limit,
        )

    def list_materialized_payload_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        return self._sqlite.list_materialized_payload_records(
            request_id=request_id,
            session_id=session_id,
            limit=limit,
        )

    def write_feedback_event(self, event) -> None:
        try:
            self._sqlite.write_feedback_event(event)
        except Exception:
            _log.exception(
                "sqlite write_feedback_event failed for %s",
                getattr(event, "event_id", "?"),
            )

    def list_feedback_events(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        target_id: str | None = None,
        event_type: str | None = None,
    ) -> list:
        return self._sqlite.list_feedback_events(
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            target_id=target_id,
            event_type=event_type,
        )

    def write_summary_artifact(self, artifact) -> None:
        try:
            self._sqlite.write_summary_artifact(artifact)
        except Exception:
            _log.exception(
                "sqlite write_summary_artifact failed for %s",
                getattr(artifact, "summary_id", "?"),
            )

    def list_summary_artifacts(
        self,
        *,
        target_block_id: str | None = None,
        content_hash: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
    ) -> list:
        return self._sqlite.list_summary_artifacts(
            target_block_id=target_block_id,
            content_hash=content_hash,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
        )

    def get_effective_summary_artifact(self, target_block_id: str, content_hash: str):
        return self._sqlite.get_effective_summary_artifact(target_block_id, content_hash)

    def get_effective_summary_for_atom(self, atom_id: str, content_hash: str):
        return self._sqlite.get_effective_summary_for_atom(atom_id, content_hash)

    def write_semantic_candidate(self, candidate) -> None:
        try:
            self._sqlite.write_semantic_candidate(candidate)
        except Exception:
            _log.exception(
                "sqlite write_semantic_candidate failed for %s",
                getattr(candidate, "candidate_id", "?"),
            )

    def get_semantic_candidate(self, candidate_id: str):
        return self._sqlite.get_semantic_candidate(candidate_id)

    def list_semantic_candidates(
        self,
        *,
        target_block_id: str | None = None,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        state: str | None = None,
    ) -> list:
        return self._sqlite.list_semantic_candidates(
            target_block_id=target_block_id,
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            state=state,
        )

    def write_semantic_block(self, block) -> None:
        try:
            self._sqlite.write_semantic_block(block)
        except Exception:
            _log.exception(
                "sqlite write_semantic_block failed for %s",
                getattr(block, "block_id", "?"),
            )

    def list_semantic_blocks(
        self,
        *,
        conversation_id: str | None = None,
        session_id: str | None = None,
        status: str | None = "active",
    ) -> list:
        return self._sqlite.list_semantic_blocks(
            conversation_id=conversation_id,
            session_id=session_id,
            status=status,
        )

    def write_fact_record(self, fact) -> None:
        try:
            self._sqlite.write_fact_record(fact)
        except Exception:
            _log.exception(
                "sqlite write_fact_record failed for %s",
                getattr(fact, "fact_id", "?"),
            )

    def get_fact_record(self, fact_id: str):
        return self._sqlite.get_fact_record(fact_id)

    def list_fact_records(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
        source_segment_id: str | None = None,
    ) -> list:
        return self._sqlite.list_fact_records(
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
            source_segment_id=source_segment_id,
        )

    def write_fact_link(self, link) -> None:
        try:
            self._sqlite.write_fact_link(link)
        except Exception:
            _log.exception(
                "sqlite write_fact_link failed for %s",
                getattr(link, "link_id", "?"),
            )

    def list_fact_links(
        self,
        *,
        source_fact_id: str | None = None,
        target_fact_id: str | None = None,
        relation: str | None = None,
    ) -> list:
        return self._sqlite.list_fact_links(
            source_fact_id=source_fact_id,
            target_fact_id=target_fact_id,
            relation=relation,
        )

    def write_saved_recipe(self, recipe) -> None:
        try:
            self._sqlite.write_saved_recipe(recipe)
        except Exception:
            _log.exception(
                "sqlite write_saved_recipe failed for %s",
                getattr(recipe, "saved_recipe_id", "?"),
            )

    def list_saved_recipes(
        self,
        *,
        scope: str | None = None,
        status: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
    ) -> list:
        return self._sqlite.list_saved_recipes(
            scope=scope,
            status=status,
            session_id=session_id,
            conversation_id=conversation_id,
        )

    def write_staged_plan(self, plan) -> None:
        try:
            self._sqlite.write_staged_plan(plan)
        except Exception:
            _log.exception(
                "sqlite write_staged_plan failed for %s",
                getattr(plan, "staged_plan_id", "?"),
            )

    def get_staged_plan(self, staged_plan_id: str):
        return self._sqlite.get_staged_plan(staged_plan_id)

    def list_staged_plans(
        self,
        *,
        request_id: str | None = None,
        session_id: str | None = None,
        conversation_id: str | None = None,
        status: str | None = None,
    ) -> list:
        return self._sqlite.list_staged_plans(
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            status=status,
        )

    def set_staged_plan_status(self, staged_plan_id: str, status: str) -> None:
        try:
            self._sqlite.set_staged_plan_status(staged_plan_id, status)
        except Exception:
            _log.exception("sqlite set_staged_plan_status failed for %s", staged_plan_id)

    def write_canonical_turn(self, turn) -> None:
        try:
            self._sqlite.write_canonical_turn(turn)
        except Exception:
            _log.exception(
                "sqlite write_canonical_turn failed for %s", getattr(turn, "turn_id", "?")
            )

    def get_canonical_turn(self, turn_id: str):
        return self._sqlite.get_canonical_turn(turn_id)

    def list_canonical_turns(self, session_id: str) -> list:
        return self._sqlite.list_canonical_turns(session_id)

    def write_embedding_record(self, record) -> None:
        try:
            self._sqlite.write_embedding_record(record)
        except Exception:
            _log.exception(
                "sqlite write_embedding_record failed for %s",
                getattr(record, "embedding_ref", "?"),
            )

    def get_embedding_record(self, embedding_ref: str):
        return self._sqlite.get_embedding_record(embedding_ref)

    def write_turn_topic_signal(self, signal) -> None:
        try:
            self._sqlite.write_turn_topic_signal(signal)
        except Exception:
            _log.exception(
                "sqlite write_turn_topic_signal failed for %s",
                getattr(signal, "signal_id", "?"),
            )

    def get_turn_topic_signal(self, signal_id: str):
        return self._sqlite.get_turn_topic_signal(signal_id)

    def list_turn_topic_signals(self, session_id: str) -> list:
        return self._sqlite.list_turn_topic_signals(session_id)

    def write_boundary_candidate(self, candidate) -> None:
        try:
            self._sqlite.write_boundary_candidate(candidate)
        except Exception:
            _log.exception(
                "sqlite write_boundary_candidate failed for %s",
                getattr(candidate, "candidate_id", "?"),
            )

    def list_boundary_candidates(self, session_id: str, *, state: str | None = None) -> list:
        return self._sqlite.list_boundary_candidates(session_id, state=state)

    def write_boundary_decision(self, decision) -> None:
        try:
            self._sqlite.write_boundary_decision(decision)
        except Exception:
            _log.exception(
                "sqlite write_boundary_decision failed for %s",
                getattr(decision, "decision_id", "?"),
            )

    def get_boundary_decision(self, decision_id: str):
        return self._sqlite.get_boundary_decision(decision_id)

    def write_memory_event(self, event, *, turn_ids=()) -> None:
        try:
            self._sqlite.write_memory_event(event, turn_ids=turn_ids)
        except Exception:
            _log.exception(
                "sqlite write_memory_event failed for %s", getattr(event, "event_id", "?")
            )

    def get_memory_event(self, event_id: str):
        return self._sqlite.get_memory_event(event_id)

    def list_memory_events(self, session_id: str) -> list:
        return self._sqlite.list_memory_events(session_id)

    def list_memory_event_turn_ids(self, event_id: str) -> tuple[str, ...]:
        return self._sqlite.list_memory_event_turn_ids(event_id)

    def write_boundary_anchor(self, anchor) -> None:
        try:
            self._sqlite.write_boundary_anchor(anchor)
        except Exception:
            _log.exception(
                "sqlite write_boundary_anchor failed for %s",
                getattr(anchor, "boundary_anchor_id", "?"),
            )

    def get_boundary_anchor(self, boundary_anchor_id: str):
        return self._sqlite.get_boundary_anchor(boundary_anchor_id)

    def write_event_summary(self, summary) -> None:
        try:
            self._sqlite.write_event_summary(summary)
        except Exception:
            _log.exception(
                "sqlite write_event_summary failed for %s", getattr(summary, "summary_id", "?")
            )

    def get_event_summary(self, summary_id: str):
        return self._sqlite.get_event_summary(summary_id)

    def write_event_retrieval_index(self, index) -> None:
        try:
            self._sqlite.write_event_retrieval_index(index)
        except Exception:
            _log.exception(
                "sqlite write_event_retrieval_index failed for %s",
                getattr(index, "event_id", "?"),
            )

    def get_event_retrieval_index(self, event_id: str):
        return self._sqlite.get_event_retrieval_index(event_id)

    def list_event_retrieval_indexes(self, session_id: str | None = None) -> list:
        return self._sqlite.list_event_retrieval_indexes(session_id)

    def write_raw_event_context_ref(self, ref) -> None:
        try:
            self._sqlite.write_raw_event_context_ref(ref)
        except Exception:
            _log.exception(
                "sqlite write_raw_event_context_ref failed for %s",
                getattr(ref, "raw_context_ref_id", "?"),
            )

    def get_raw_event_context_ref(self, raw_context_ref_id: str):
        return self._sqlite.get_raw_event_context_ref(raw_context_ref_id)

    def write_memory_event_relation(self, relation) -> None:
        try:
            self._sqlite.write_memory_event_relation(relation)
        except Exception:
            _log.exception(
                "sqlite write_memory_event_relation failed for %s",
                getattr(relation, "relation_id", "?"),
            )

    def get_memory_event_relation(self, relation_id: str):
        return self._sqlite.get_memory_event_relation(relation_id)

    def list_memory_event_relations(
        self,
        *,
        session_id: str | None = None,
        source_event_id: str | None = None,
        target_event_id: str | None = None,
        status: str | None = None,
    ) -> list:
        return self._sqlite.list_memory_event_relations(
            session_id=session_id,
            source_event_id=source_event_id,
            target_event_id=target_event_id,
            status=status,
        )

    def write_fact_revision(self, revision) -> None:
        try:
            self._sqlite.write_fact_revision(revision)
        except Exception:
            _log.exception(
                "sqlite write_fact_revision failed for %s",
                getattr(revision, "revision_id", "?"),
            )

    def list_fact_revisions(
        self,
        *,
        relation_id: str | None = None,
        old_fact_id: str | None = None,
        new_fact_id: str | None = None,
        status: str | None = None,
    ) -> list:
        return self._sqlite.list_fact_revisions(
            relation_id=relation_id,
            old_fact_id=old_fact_id,
            new_fact_id=new_fact_id,
            status=status,
        )

    def clear(self) -> None:
        self._mem.clear()

    def delete_sessions(self, session_ids: list[str]) -> None:
        if not session_ids:
            return
        self.flush()
        self._sqlite.delete_sessions(session_ids)
        self._mem.delete_sessions(session_ids)

    def flush(self) -> None:
        barrier = Semaphore(0)
        self._queue.put(("__barrier__", barrier))
        barrier.acquire()

    def _writer_loop(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            if isinstance(item, tuple) and len(item) == 2 and item[0] == "__barrier__":
                item[1].release()
                continue
            event = item
            body = None
            if isinstance(event, RequestStart):
                body = event.raw_body
            try:
                self._sqlite.write_event(event, body=body)
            except Exception:
                _log.exception("sqlite write failed for %s", type(event).__name__)

    def _warmup(self, limit: int) -> None:
        try:
            events = self._sqlite.iter_recent_events(limit)
        except Exception:
            _log.warning("sqlite warmup failed", exc_info=True)
            return
        for ev in events:
            try:
                self._mem.handle(ev)
            except Exception:
                _log.debug("warmup: skipping event", exc_info=True)


def _now() -> float:
    import time

    return time.time()


def _decode_atom_id_set(raw) -> set:
    from ctxpress.recipe.model import AtomId

    if raw is None:
        return set()
    if isinstance(raw, (list, tuple, set)):
        return {AtomId(str(a)) for a in raw}
    if isinstance(raw, str):
        if raw in ("", "set()"):
            return set()
        try:
            parsed = ast.literal_eval(raw)
        except (SyntaxError, ValueError):
            return {AtomId(raw)}
        if isinstance(parsed, (list, tuple, set)):
            return {AtomId(str(a)) for a in parsed}
        if isinstance(parsed, str):
            return {AtomId(parsed)}
    return set()


def _request_kind_for_body(body: dict | None, fmt_name: str) -> str:
    if not isinstance(body, dict):
        return "unknown"
    try:
        from ctxpress.proxy.formats import get_format
        from ctxpress.proxy.session import classify_request

        fmt = get_format(fmt_name)
        if fmt is None:
            return "unknown"
        request_kind, _content_key = classify_request(body, fmt)
        return request_kind
    except Exception:
        _log.debug("sqlite request classification failed", exc_info=True)
        return "unknown"


def _serialize_event(event: Event) -> str:
    d = dataclasses.asdict(event)
    d.pop("raw_body", None)
    d.pop("response_text", None)
    return json.dumps(d, ensure_ascii=False, default=str)


def _json_dict(value: str | bytes | None) -> dict:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _usage_json(usage: TokenUsage | None) -> str | None:
    if usage is None:
        return None
    return json.dumps(dataclasses.asdict(usage))


def _deserialize_event(kind: str, payload_json: str) -> Event:
    data: dict[str, Any] = json.loads(payload_json)
    if kind == "request_start":
        pa = data.pop("payload_analysis", {})
        pa = _reconstruct_analysis(pa)
        return RequestStart(payload_analysis=pa, **data)
    if kind == "request_end":
        raw_usage = data.pop("usage", None)
        usage = TokenUsage(**raw_usage) if raw_usage else None
        return RequestEnd(usage=usage, **data)
    raise ValueError(f"unknown event kind: {kind}")


def _reconstruct_analysis(data: dict[str, Any]) -> PayloadAnalysis:
    per_msg = tuple(MessageBreakdown(**_str_keys(m)) for m in data.pop("per_message", []))
    sys_blocks = tuple(SystemBlockBreakdown(**_str_keys(b)) for b in data.pop("system_blocks", []))
    tools = tuple(ToolBreakdown(**_str_keys(t)) for t in data.pop("tools", []))
    ch = data.pop("cache_hint", {})
    cache_hint = CacheHint(**_str_keys(ch))
    return PayloadAnalysis(
        per_message=per_msg,
        system_blocks=sys_blocks,
        tools=tools,
        cache_hint=cache_hint,
        **_str_keys(data),
    )


def _str_keys(d: dict) -> dict:
    return {str(k): v for k, v in d.items()}


def _scrub_secrets(obj: Any) -> Any:
    """Recursively scrub secrets from a JSON-serializable structure.

    Scrubbing strategy (conservative, M1):
      * Dict keys matching known secret header names (case-insensitive) are
        replaced with ``[REDACTED]``.
      * String values matching known API-key prefixes (``sk-ant-``, ``sk-proj-``,
        ``sk-`` with word boundary) are replaced with ``[REDACTED]``.
    """
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in _SECRET_HEADERS:
                out[k] = "[REDACTED]"
            else:
                out[k] = _scrub_secrets(v)
        return out
    if isinstance(obj, list):
        return [_scrub_secrets(item) for item in obj]
    if isinstance(obj, str):
        for pat in _KEY_PATTERNS:
            obj = pat.sub("[REDACTED]", obj)
        return obj
    return obj


def _json_obj(raw: str | None) -> dict[str, object]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return ()
    if not isinstance(parsed, list):
        return ()
    return tuple(str(item) for item in parsed)


def _json_number_list(raw: str | None) -> tuple[float, ...]:
    if not raw:
        return ()
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError, json.JSONDecodeError):
        return ()
    if not isinstance(parsed, list):
        return ()
    out = []
    for item in parsed:
        try:
            out.append(float(item))
        except (TypeError, ValueError):
            continue
    return tuple(out)


def _canonical_turn_from_row(row):
    from ctxpress.memory.models import CanonicalTurn

    return CanonicalTurn(
        turn_id=row[0],
        session_id=row[1],
        turn_index=int(row[2]),
        timestamp=float(row[3]),
        request_id=row[4] or row[0],
        conversation_id=row[5],
        response_id=row[6],
        user_text=row[7] or "",
        assistant_text=row[8] or "",
        tool_outline=row[9] or "",
        source_refs=_json_list(row[10]),
        content_hash=row[11] or "",
        metadata=_json_obj(row[12]),
        created_at=float(row[13] or 0.0),
    )


def _embedding_record_from_row(row):
    from ctxpress.memory.models import EmbeddingRecord

    return EmbeddingRecord(
        embedding_ref=row[0],
        provider=row[1],
        model=row[2],
        dims=int(row[3]),
        vector=tuple(float(item) for item in _json_number_list(row[4])),
        text_hash=row[5],
        created_at=float(row[6] or 0.0),
    )


def _turn_topic_signal_from_row(row):
    from ctxpress.memory.models import TurnTopicSignal

    return TurnTopicSignal(
        signal_id=row[0],
        turn_id=row[1],
        topic=row[2],
        keywords=_json_list(row[3]),
        topic_text=row[4],
        embedding_ref=row[5],
        extractor_model=row[6],
        prompt_version=row[7],
        content_hash=row[8],
        created_at=row[9],
    )


def _boundary_candidate_from_row(row):
    from ctxpress.memory.models import BoundaryCandidate

    return BoundaryCandidate(
        candidate_id=row[0],
        session_id=row[1],
        left_turn_id=row[2],
        right_turn_id=row[3],
        mi_score=float(row[4]),
        quantile_threshold=float(row[5]),
        candidate_reason=row[6],
        state=row[7],
        created_at=row[8],
    )


def _boundary_decision_from_row(row):
    from ctxpress.memory.models import BoundaryDecision

    return BoundaryDecision(
        decision_id=row[0],
        candidate_id=row[1],
        high_label=row[2],
        high_prob=float(row[3]),
        low_label=row[4],
        low_prob=float(row[5]),
        boundary_probability=float(row[6]),
        accepted=bool(row[7]),
        model=row[8],
        prompt_version=row[9],
        created_at=row[10],
    )


def _memory_event_from_row(row):
    from ctxpress.memory.models import MemoryEvent

    return MemoryEvent(
        event_id=row[0],
        session_id=row[1],
        conversation_id=row[2],
        event_index=int(row[3]),
        start_turn_id=row[4],
        end_turn_id=row[5],
        start_ts=float(row[6]),
        end_ts=float(row[7]),
        status=row[8],
        lifecycle_state=row[9],
        summary_id=row[10],
        boundary_anchor_id=row[11],
        raw_context_ref_id=row[12],
        created_at=row[13],
        updated_at=row[14],
    )


def _boundary_anchor_from_row(row):
    from ctxpress.memory.models import BoundaryAnchor

    return BoundaryAnchor(
        boundary_anchor_id=row[0],
        from_event_id=row[1],
        to_event_id=row[2],
        text=row[3],
        embedding_ref=row[4],
        boundary_turn_ids=_json_list(row[5]),
        model=row[6],
        prompt_version=row[7],
        created_at=row[8],
    )


def _event_summary_from_row(row):
    from ctxpress.memory.models import EventSummary

    return EventSummary(
        summary_id=row[0],
        event_id=row[1],
        text=row[2],
        keywords=_json_list(row[3]),
        embedding_ref=row[4],
        summary_status=row[5],
        model=row[6],
        prompt_version=row[7],
        content_hash=row[8],
        created_at=row[9],
    )


def _event_retrieval_index_from_row(row):
    from ctxpress.memory.models import EventRetrievalIndex

    return EventRetrievalIndex(
        event_id=row[0],
        summary_id=row[1],
        content_hash=row[2],
        source_fact_ids=_json_list(row[3]),
        retrieval_text_hash=row[4],
        embedding_ref=row[5],
        created_at=row[6],
        updated_at=row[7],
    )


def _raw_event_context_ref_from_row(row):
    from ctxpress.memory.models import RawEventContextRef

    return RawEventContextRef(
        raw_context_ref_id=row[0],
        event_id=row[1],
        canonical_turn_ids=_json_list(row[2]),
        source_refs=_json_list(row[3]),
        atom_ids=_json_list(row[4]),
        payload_refs=_json_list(row[5]),
        created_at=row[6],
    )


def _memory_event_relation_from_row(row):
    from ctxpress.memory.models import MemoryEventRelation

    return MemoryEventRelation(
        relation_id=row[0],
        source_event_id=row[1],
        target_event_id=row[2],
        session_id=row[3],
        conversation_id=row[4],
        relation_type=row[5],
        direction=row[6],
        relation_score=float(row[7]),
        summary_similarity=float(row[8]),
        tag_overlap_score=float(row[9]),
        structured_overlap_score=float(row[10]),
        confidence=float(row[11]),
        status=row[12],
        rationale=row[13],
        model=row[14],
        prompt_version=row[15],
        created_at=row[16],
        updated_at=row[17],
    )


def _fact_revision_from_row(row):
    from ctxpress.memory.models import FactRevision

    return FactRevision(
        revision_id=row[0],
        relation_id=row[1],
        old_fact_id=row[2],
        new_fact_id=row[3],
        operation=row[4],
        confidence=float(row[5]),
        status=row[6],
        rationale=row[7],
        created_at=row[8],
        updated_at=row[9],
    )


def _feedback_event_from_row(row):
    from ctxpress.feedback.model import FeedbackEvent

    return FeedbackEvent(
        event_id=row[0],
        event_type=row[1],
        request_id=row[2],
        session_id=row[3],
        conversation_id=row[4],
        target_type=row[5],
        target_id=row[6],
        target_content_hash=row[7],
        actor=row[8],
        source=row[9],
        payload_before=_json_obj(row[10]),
        payload_after=_json_obj(row[11]),
        created_at=row[12],
    )


def _summary_artifact_from_row(row):
    from ctxpress.feedback.model import SummaryArtifact

    return SummaryArtifact(
        summary_id=row[0],
        target_block_id=row[1],
        resolved_atom_ids=_json_list(row[2]),
        content_hash=row[3],
        summary_text=row[4],
        source=row[5],
        trust_level=row[6],
        status=row[7],
        freshness=row[8],
        created_by=row[9],
        created_at=row[10],
        updated_at=row[11],
        source_refs=_json_list(row[12]),
        request_id=row[13],
        session_id=row[14],
        conversation_id=row[15],
    )


def _semantic_candidate_from_row(row):
    from ctxpress.feedback.model import SemanticCandidate

    return SemanticCandidate(
        candidate_id=row[0],
        kind=row[1],
        text=row[2],
        state=row[3],
        source=row[4],
        confidence=row[5],
        target_block_id=row[6],
        resolved_atom_ids=_json_list(row[7]),
        content_hash=row[8],
        source_refs=_json_list(row[9]),
        rationale=row[10],
        created_at=row[11],
        updated_at=row[12],
        request_id=row[13],
        session_id=row[14],
        conversation_id=row[15],
        suppression_key=row[16],
    )


def _semantic_block_from_row(row):
    from ctxpress.feedback.model import SemanticBlock

    return SemanticBlock(
        block_id=row[0],
        block_type=row[1],
        semantic_id=row[2],
        candidate_id=row[3],
        text=row[4],
        trust_level=row[5],
        strength=row[6],
        status=row[7],
        resolved_atom_ids=_json_list(row[8]),
        content_hash=row[9],
        source_refs=_json_list(row[10]),
        created_at=row[11],
        updated_at=row[12],
        request_id=row[13],
        session_id=row[14],
        conversation_id=row[15],
    )


def _fact_record_from_row(row):
    from ctxpress.feedback.model import FactRecord

    return FactRecord(
        fact_id=row[0],
        subject=row[1],
        verb=row[2],
        object=row[3],
        what=row[4],
        fact_type=row[5],
        status=row[6],
        source=row[7],
        confidence=row[8],
        importance=row[9],
        source_segment_id=row[10],
        source_turn_ids=_json_list(row[11]),
        source_refs=_json_list(row[12]),
        content_hash=row[13],
        rationale=row[14],
        superseded_by=row[15],
        created_at=row[16],
        updated_at=row[17],
        request_id=row[18],
        session_id=row[19],
        conversation_id=row[20],
    )


def _fact_link_from_row(row):
    from ctxpress.feedback.model import FactLink

    return FactLink(
        link_id=row[0],
        source_fact_id=row[1],
        target_fact_id=row[2],
        relation=row[3],
        rationale=row[4],
        confidence=row[5],
        created_at=row[6],
    )


def _saved_recipe_from_row(row):
    from ctxpress.feedback.model import SavedRecipe

    return SavedRecipe(
        saved_recipe_id=row[0],
        name=row[1],
        scope=row[2],
        status=row[3],
        source_plan_id=row[4],
        recipe_compat=_json_obj(row[5]),
        selectors=_json_obj(row[6]),
        created_by=row[7],
        created_at=row[8],
        updated_at=row[9],
        request_id=row[10],
        session_id=row[11],
        conversation_id=row[12],
        auto_apply=bool(row[13]),
    )


def _staged_plan_from_row(row):
    from ctxpress.feedback.model import CacheImpact, StagedPlan

    cache_payload = _json_obj(row[8])
    crossing = cache_payload.get("crossing_blocks", [])
    if not isinstance(crossing, list):
        crossing = []
    estimated_extra_cost = cache_payload.get("estimated_extra_cost_usd")
    if not isinstance(estimated_extra_cost, int | float):
        estimated_extra_cost = None
    return StagedPlan(
        staged_plan_id=row[0],
        plan_id=row[1],
        request_id=row[2],
        base_request_id=row[3],
        session_id=row[4],
        conversation_id=row[5],
        status=row[6],
        recipe_compat=_json_obj(row[7]),
        cache_impact=CacheImpact(
            strategy=str(cache_payload.get("strategy") or "balanced"),
            risk=str(cache_payload.get("risk") or "unknown"),
            frontier_position=cache_payload.get("frontier_position")
            if isinstance(cache_payload.get("frontier_position"), int)
            else None,
            invalidated_cached_tokens=int(cache_payload.get("invalidated_cached_tokens") or 0),
            estimated_extra_cost_usd=estimated_extra_cost,
            crossing_blocks=tuple(str(item) for item in crossing),
            requires_confirmation=bool(cache_payload.get("requires_confirmation")),
            confidence=str(cache_payload.get("confidence") or "unknown"),
        ),
        created_at=row[9],
        expires_at=row[10],
    )
