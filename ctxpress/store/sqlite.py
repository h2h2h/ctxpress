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

_CURRENT_VERSION = 4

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

_SECRET_HEADERS = frozenset({"authorization", "x-api-key", "anthropic-api-key", "api-key"})

_KEY_PATTERNS = (
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bsk-proj-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{10,}"),
)


class SqliteStore:
    def __init__(
        self,
        path: str | Path,
        scrub_secrets: bool = True,
    ) -> None:
        self._path = Path(path).expanduser()
        self._scrub = scrub_secrets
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

    def get_segments(self, session_id: str):
        from ctxpress.blocks.model import Segment, SegmentId
        from ctxpress.recipe.model import AtomId

        with self._lock:
            segment_rows = self._conn.execute(
                "SELECT segment_id, session_id, label, seq_index, generated_at, "
                "provider, model, manual_locked "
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
                    "provider, model, manual_locked) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        segment.segment_id,
                        segment.session_id,
                        segment.label,
                        segment.position,
                        segment.generated_at,
                        segment.provider,
                        segment.model,
                        1 if segment.manual_locked else 0,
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
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version in (2, 3):
            conn.executescript(_SCHEMA_V3_MIGRATION)
            conn.executescript(_SCHEMA_V4_MIGRATION)
            conn.execute(
                "INSERT INTO _schema_version (version, applied_at) VALUES (?, ?)",
                (_CURRENT_VERSION, _now()),
            )
            conn.execute(f"PRAGMA user_version = {_CURRENT_VERSION}")
            conn.commit()
        elif version == _CURRENT_VERSION:
            conn.executescript(_SCHEMA_V3_MIGRATION)
            conn.executescript(_SCHEMA_V4_MIGRATION)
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
        raw_json = self._prepare_raw_request(body) if body else None
        self._conn.execute(
            "INSERT INTO canonical_turns "
            "(turn_id, session_id, turn_index, timestamp, raw_request_json) "
            "VALUES (?, ?, ?, ?, ?)",
            (ev.request_id, ev.session_id, turn_index, ev.timestamp, raw_json),
        )
        self._conn.commit()

    def _write_end(self, ev: RequestEnd) -> None:
        payload = _serialize_event(ev)
        sid_row = self._conn.execute(
            "SELECT session_id FROM canonical_turns WHERE turn_id = ?",
            (ev.request_id,),
        ).fetchone()
        sid = sid_row[0] if sid_row else ""
        self._conn.execute(
            "INSERT INTO events (request_id, session_id, kind, timestamp, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            (ev.request_id, sid, "request_end", ev.timestamp, payload),
        )
        resp_preview = getattr(ev, "response_preview", None)
        self._conn.execute(
            "UPDATE canonical_turns SET response_text = ?, usage_json = ? WHERE turn_id = ?",
            (resp_preview, _usage_json(ev.usage), ev.request_id),
        )
        self._conn.execute(
            "UPDATE sessions SET last_seen = ?, turn_count = turn_count + 1 "
            "WHERE session_id = ("
            "  SELECT session_id FROM canonical_turns WHERE turn_id = ?"
            ")",
            (ev.timestamp, ev.request_id),
        )
        self._conn.commit()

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

    def clear(self) -> None:
        self._mem.clear()

    def delete_sessions(self, session_ids: list[str]) -> None:
        if not session_ids:
            return
        barrier = Semaphore(0)
        self._queue.put(("__barrier__", barrier))
        barrier.acquire()
        self._sqlite.delete_sessions(session_ids)
        self._mem.delete_sessions(session_ids)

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


def _serialize_event(event: Event) -> str:
    d = dataclasses.asdict(event)
    d.pop("raw_body", None)
    return json.dumps(d, ensure_ascii=False, default=str)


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
