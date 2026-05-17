"""Tests for ctxpress CLI argument wiring."""

from __future__ import annotations

from ctxpress.cli import build_parser
from ctxpress.tui.app import _bounded_ui_fps


def test_tui_parser_accepts_redraw_fps() -> None:
    args = build_parser().parse_args(["tui", "--fps", "6.5", "--interval", "1.5"])

    assert args.fps == 6.5
    assert args.interval == 1.5


def test_tui_redraw_fps_is_bounded() -> None:
    assert _bounded_ui_fps(0) == 8.0
    assert _bounded_ui_fps(0.5) == 1.0
    assert _bounded_ui_fps(120) == 30.0
