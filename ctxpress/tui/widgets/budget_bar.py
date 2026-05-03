"""Context window usage bar.

Displays "X / Y tokens (Z%)" plus a colored progress bar with three thresholds:
  - green   <70%
  - yellow  70-85%
  - red     >85%
"""

from __future__ import annotations

from rich.text import Text
from textual.widgets import Static

from ctxpress.tui.format_utils import (
    DEFAULT_CONTEXT_WINDOW,
    fmt_tokens,
    horizontal_bar,
)


class BudgetBar(Static):
    DEFAULT_CSS = """
    BudgetBar {
        height: 4;
        border: round $primary;
        padding: 0 1;
    }
    """

    def __init__(self) -> None:
        super().__init__("", id="budget-bar")
        self.border_title = "Context Window"
        self._used = 0
        self._budget = DEFAULT_CONTEXT_WINDOW
        self._source = "estimate"  # "estimate" | "upstream"
        self._model = ""

    def update_budget(
        self,
        used: int,
        budget: int | None = None,
        *,
        source: str = "estimate",
        model: str = "",
    ) -> None:
        self._used = used
        if budget and budget > 0:
            self._budget = budget
        self._source = source
        self._model = model
        self._redraw()

    def on_mount(self) -> None:
        self._redraw()

    def _redraw(self) -> None:
        ratio = self._used / self._budget if self._budget else 0.0
        if ratio >= 0.85:
            colour = "red"
        elif ratio >= 0.70:
            colour = "yellow"
        else:
            colour = "green"

        bar = horizontal_bar(self._used, self._budget, width=40)
        line1 = Text()
        line1.append(f"{fmt_tokens(self._used)}", style=f"bold {colour}")
        line1.append(" / ", style="dim")
        line1.append(f"{fmt_tokens(self._budget)}", style="bold")
        line1.append("   ", style="dim")
        line1.append(f"{ratio*100:5.1f}%", style=f"bold {colour}")

        # Trailing source / model meta. Upstream-truth gets ✓; estimate gets ~.
        if self._source == "upstream":
            line1.append("   ✓ upstream", style="green dim")
        else:
            line1.append("   ~ estimate", style="dim")
        if self._model:
            line1.append(f"  {self._model}", style="dim italic")

        line2 = Text(bar, style=colour)
        self.update(Text("\n").join([line1, line2]))
