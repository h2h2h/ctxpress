"""Structured stage logging for request and memory pipelines."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Mapping

_LOG = logging.getLogger("ctxpress.pipeline")
_MAX_VALUE_CHARS = 240


def log_stage(
    *,
    pipeline: str,
    stage: str,
    status: str,
    request_id: str | None = None,
    session_id: str | None = None,
    started_at: float | None = None,
    level: int = logging.INFO,
    **fields: object,
) -> None:
    """Emit one parseable, low-cardinality log row for a pipeline stage."""

    data: dict[str, object] = {
        "pipeline": pipeline,
        "stage": stage,
        "status": status,
    }
    if request_id:
        data["request_id"] = request_id
    if session_id:
        data["session_id"] = session_id
    if started_at is not None:
        data["duration_ms"] = round((time.monotonic() - started_at) * 1000.0, 3)
    for key, value in fields.items():
        if value is not None:
            data[key] = value
    if not _LOG.isEnabledFor(level):
        return
    _LOG.log(level, " ".join(f"{key}={_format_value(value)}" for key, value in data.items()))


def stage_started_at() -> float:
    return time.monotonic()


def _format_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, Mapping | list | tuple | set):
        text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    else:
        text = str(value)
    text = " ".join(text.split())
    if len(text) > _MAX_VALUE_CHARS:
        text = text[: _MAX_VALUE_CHARS - 3].rstrip() + "..."
    if not text or any(ch.isspace() for ch in text) or "=" in text:
        return json.dumps(text, ensure_ascii=False)
    return text
