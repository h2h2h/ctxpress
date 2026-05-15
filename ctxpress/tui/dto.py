"""DTO helpers for the ctxpress TUI.

The TUI intentionally treats backend payloads as dictionaries. These aliases
keep the type hints readable without importing backend domain models.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

JsonDict = dict[str, Any]
JsonList = list[Any]
Snapshot = dict[str, Any]

REQUIRED_STATE_CODES = (
    "raw_request_unavailable",
    "summary_missing",
    "summary_stale",
    "rewrite_unavailable",
    "fallback_transparent",
    "cache_risk_unknown",
    "store_unavailable",
    "upstream_error",
    "omit_schema_uncertain",
    "protected_atom",
)


def as_dict(value: Any) -> JsonDict:
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    return str(value)


def number(value: Any, default: float = 0.0) -> float:
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def integer(value: Any, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def collect_state_codes(value: Any) -> list[str]:
    """Return required state code strings found anywhere inside *value*."""

    found: set[str] = set()

    def visit(item: Any) -> None:
        if isinstance(item, str):
            for code in REQUIRED_STATE_CODES:
                if code in item:
                    found.add(code)
            return
        if isinstance(item, Mapping):
            for key, nested in item.items():
                visit(key)
                visit(nested)
            return
        if isinstance(item, list | tuple | set):
            for nested in item:
                visit(nested)

    visit(value)
    return [code for code in REQUIRED_STATE_CODES if code in found]
