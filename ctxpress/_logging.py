"""Logging setup. Uses rich for colorized console output."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

_DEFAULT_FORMAT = "%(message)s"
_FILE_FORMAT = "%(asctime)s %(levelname)s [%(name)s] %(message)s"
_console: Console | None = None
_configured = False


def get_console() -> Console:
    global _console
    if _console is None:
        _console = Console(stderr=True)
    return _console


def configure(
    level: str = "INFO",
    *,
    force: bool = False,
    file_enabled: bool = True,
    file_path: str | None = "~/.ctxpress/logs/ctxpress.log",
    file_max_bytes: int = 5_000_000,
    file_backup_count: int = 3,
) -> None:
    """Configure root logger with Rich console output and optional file logging."""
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

    if file_enabled and file_path:
        file_handler = _file_handler(file_path, file_max_bytes, file_backup_count)
        if file_handler is not None:
            root.addHandler(file_handler)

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


def _file_handler(
    file_path: str,
    max_bytes: int,
    backup_count: int,
) -> RotatingFileHandler | None:
    try:
        path = Path(file_path).expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            path,
            maxBytes=max(1, int(max_bytes)),
            backupCount=max(0, int(backup_count)),
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(_FILE_FORMAT))
        return handler
    except OSError as exc:
        emergency_print(f"failed to initialize log file {file_path}: {exc}")
        return None
