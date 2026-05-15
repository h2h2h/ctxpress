"""Responsive layout helpers for the Rich TUI."""

from __future__ import annotations

from typing import Literal

LayoutMode = Literal["desktop", "compact", "narrow", "too_small"]

TOO_SMALL_WIDTH = 60
TOO_SMALL_HEIGHT = 16
NARROW_WIDTH = 90
DESKTOP_WIDTH = 120


def layout_mode(width: int, height: int) -> LayoutMode:
    if width < TOO_SMALL_WIDTH or height < TOO_SMALL_HEIGHT:
        return "too_small"
    if width < NARROW_WIDTH:
        return "narrow"
    if width < DESKTOP_WIDTH:
        return "compact"
    return "desktop"


def clamp_index(index: int, count: int) -> int:
    if count <= 0:
        return 0
    return max(0, min(index, count - 1))
