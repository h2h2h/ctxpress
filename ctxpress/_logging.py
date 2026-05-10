"""Logging setup. Uses rich for colorized console output."""

from __future__ import annotations

import logging
import sys

from rich.console import Console
from rich.logging import RichHandler

_DEFAULT_FORMAT = "%(message)s"
_console: Console | None = None
_configured = False


def get_console() -> Console:
    global _console
    if _console is None:
        _console = Console(stderr=True)
    return _console


def configure(level: str = "INFO", *, force: bool = False) -> None:
    """Configure root logger with a single rich handler."""
    global _configured
    if _configured and not force:
        return

    root = logging.getLogger()
    for h in list(root.handlers):
        root.removeHandler(h)

    handler = RichHandler(
        console=get_console(),
        rich_tracebacks=True,
        show_time=True,
        show_path=False,
        markup=False,
    )
    handler.setFormatter(logging.Formatter(_DEFAULT_FORMAT))
    root.addHandler(handler)
    root.setLevel(level.upper())

    # Tame noisy libraries.
    for name in ("httpx", "httpcore", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)

    _configured = True


def get_logger(name: str | None = None) -> logging.Logger:
    return logging.getLogger(name if name else "ctxpress")


def emergency_print(msg: str) -> None:
    """Last-resort stderr print for cases where logging isn't usable yet."""
    print(msg, file=sys.stderr, flush=True)
