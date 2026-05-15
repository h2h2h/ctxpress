"""Shared color palette for the ctxpress Rich TUI."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TuiTheme:
    main_bg: str = "#191919"
    main_fg: str = "#cccccc"
    title: str = "#eeeeee"
    hi_fg: str = "#b54040"
    selected_bg: str = "#6a2f2f"
    selected_fg: str = "#eeeeee"
    inactive_fg: str = "#606060"
    graph_text: str = "#606060"
    meter_bg: str = "#404040"
    proc_misc: str = "#0de756"
    div_line: str = "#303030"
    warning_fg: str = "#dca032"
    context_box: str = "#556d59"
    traffic_box: str = "#5c588d"
    compression_box: str = "#6c6c4b"
    assembly_box: str = "#5c588d"
    health_box: str = "#0de756"
    signals_box: str = "#805252"

    @property
    def app_style(self) -> str:
        return f"{self.main_fg} on {self.main_bg}"


THEME = TuiTheme()
APP_STYLE = THEME.app_style
