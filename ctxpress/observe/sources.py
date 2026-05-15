"""RFC0005 source references for recoverable Layer 0 material."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import StrEnum


class RawState(StrEnum):
    AVAILABLE = "available"
    RAW_REQUEST_UNAVAILABLE = "raw_request_unavailable"
    REDACTED = "redacted"


class SourceKind(StrEnum):
    RAW_REQUEST = "raw_request"
    RAW_RESPONSE = "raw_response"
    REWRITTEN_REQUEST = "rewritten_request"


@dataclass(frozen=True)
class SourceRef:
    source_ref_id: str
    request_id: str
    turn_id: str | None
    source_kind: SourceKind = SourceKind.RAW_REQUEST
    provider_format: str = "unknown"
    raw_state: RawState = RawState.AVAILABLE
    content_hash: str | None = None

    def as_dict(self) -> dict:
        return {
            "source_ref_id": self.source_ref_id,
            "request_id": self.request_id,
            "turn_id": self.turn_id,
            "source_kind": self.source_kind.value,
            "provider_format": self.provider_format,
            "raw_state": self.raw_state.value,
            "content_hash": self.content_hash,
        }


@dataclass(frozen=True)
class SourceSpan:
    source_span_id: str
    source_ref_id: str
    json_path: str
    span_start: int | None
    span_end: int | None
    token_estimate: int
    preview: str

    def as_dict(self) -> dict:
        return {
            "source_span_id": self.source_span_id,
            "source_ref_id": self.source_ref_id,
            "json_path": self.json_path,
            "span_start": self.span_start,
            "span_end": self.span_end,
            "token_estimate": self.token_estimate,
            "preview": self.preview,
        }


def source_ref_id_for_path(
    request_id: str, json_path: str, source_kind: str = "raw_request"
) -> str:
    digest = hashlib.sha256(f"{request_id}:{source_kind}:{json_path}".encode()).hexdigest()[:16]
    return f"src_{digest}"


def source_span_id_for_path(request_id: str, json_path: str) -> str:
    digest = hashlib.sha256(f"{request_id}:{json_path}:span".encode()).hexdigest()[:16]
    return f"span_{digest}"


def raw_unavailable_ref(
    request_id: str,
    *,
    turn_id: str | None = None,
    provider_format: str = "unknown",
) -> SourceRef:
    return SourceRef(
        source_ref_id=f"src_{request_id}_raw_unavailable",
        request_id=request_id,
        turn_id=turn_id,
        source_kind=SourceKind.RAW_REQUEST,
        provider_format=provider_format,
        raw_state=RawState.RAW_REQUEST_UNAVAILABLE,
        content_hash=None,
    )


def source_ref_for_atom(atom, provider_format: str, turn_id: str | None = None) -> SourceRef:
    first_path = atom.json_paths[0] if atom.json_paths else "/"
    return SourceRef(
        source_ref_id=source_ref_id_for_path(atom.request_id, first_path),
        request_id=atom.request_id,
        turn_id=turn_id or atom.request_id,
        source_kind=SourceKind.RAW_REQUEST,
        provider_format=provider_format,
        raw_state=RawState.AVAILABLE,
        content_hash=atom.content_hash,
    )


def source_spans_for_atom(atom, source_ref_id: str) -> tuple[SourceSpan, ...]:
    paths = atom.json_paths or tuple(atom.raw_ref.json_paths)
    if not paths:
        return ()
    per_path_tokens = max(0, atom.tokens // max(1, len(paths)))
    return tuple(
        SourceSpan(
            source_span_id=source_span_id_for_path(atom.request_id, path),
            source_ref_id=source_ref_id,
            json_path=path,
            span_start=None,
            span_end=None,
            token_estimate=per_path_tokens,
            preview=atom.summary_l1,
        )
        for path in paths
    )
