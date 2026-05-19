"""Command-line entry point.

ctxpress              # proxy + web + auto-open browser
ctxpress proxy        # proxy + web backend, no browser
ctxpress proxy --status  # same, with ANSI status line
ctxpress tui          # terminal UI for a running ctxpress backend
ctxpress tui --demo   # terminal UI with stable demo DTOs
ctxpress version      # print version and exit
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
import webbrowser
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from ctxpress import _logging as ctx_logging
from ctxpress.config import Config, load_config, validate_persistence_gate
from ctxpress.observe.bus import EventBus
from ctxpress.proxy.server import create_app
from ctxpress.store import create_store
from ctxpress.version import __version__


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("-c", "--config", help="Path to ctxpress.yaml (optional).", default=None)
    p.add_argument("--listen", help="HOST:PORT (overrides config).", default=None)
    p.add_argument("--upstream", help="Upstream URL (overrides config).", default=None)
    p.add_argument(
        "--log-level",
        choices=["debug", "info", "warning", "error"],
        default=None,
    )
    p.add_argument(
        "--pid-file",
        default=None,
        metavar="PATH",
        help=(
            "Write the proxy's PID to this file at startup, remove on exit. "
            "Useful for running ctxpress as a launchd / systemd service."
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ctxpress",
        description="Lightweight, proxy-mode context observability for LLM agents.",
    )
    _add_common_flags(parser)
    parser.add_argument(
        "--no-open",
        action="store_true",
        help="Do not auto-open the browser (default command only).",
    )

    sub = parser.add_subparsers(dest="command")

    proxy_p = sub.add_parser("proxy", help="Run proxy + web backend (no browser).")
    _add_common_flags(proxy_p)
    proxy_p.add_argument(
        "--status",
        action="store_true",
        help="Show an ANSI status line in the terminal.",
    )

    tui_p = sub.add_parser("tui", help="Run the Rich terminal UI.")
    _add_common_flags(tui_p)
    tui_p.add_argument(
        "--demo",
        action="store_true",
        help="Render stable demo DTOs without connecting to a backend.",
    )
    tui_p.add_argument(
        "--base-url",
        default=None,
        help="ctxpress backend URL. Defaults to the configured listen address.",
    )
    tui_p.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="Polling interval in seconds for live mode.",
    )
    tui_p.add_argument(
        "--fps",
        type=float,
        default=8.0,
        help="Target TUI redraw FPS. Lower values reduce CPU and terminal churn.",
    )
    tui_p.add_argument(
        "--once",
        action="store_true",
        help="Render one frame and exit. Intended for smoke tests.",
    )
    tui_p.add_argument(
        "--size",
        default=None,
        metavar="WIDTHxHEIGHT",
        help="Render size for --once smoke output.",
    )

    sub.add_parser("version", help="Print version and exit.")

    return parser


def _split_listen(value: str) -> tuple[str, int]:
    if ":" not in value:
        raise SystemExit(f"--listen must be HOST:PORT, got: {value!r}")
    host, port_str = value.rsplit(":", 1)
    try:
        return host, int(port_str)
    except ValueError as e:
        raise SystemExit(f"invalid port in --listen: {port_str!r}") from e


def _apply_overrides(cfg: Config, args: argparse.Namespace) -> Config:
    data = cfg.model_dump()
    if args.listen:
        host, port = _split_listen(args.listen)
        data["listen"] = {"host": host, "port": port}
    if args.upstream:
        data.setdefault("upstream", {})["url"] = args.upstream
    if args.log_level:
        data["log_level"] = args.log_level.upper()
    return Config(**data)


async def _run_server(
    cfg: Config,
    bus: EventBus,
    store,
    *,
    open_browser: bool = False,
    show_status: bool = False,
) -> None:
    app = create_app(cfg, bus, store)
    sub_q = bus.subscribe(maxsize=512)

    async def bridge() -> None:
        while True:
            ev = await sub_q.get()
            try:
                store.handle(ev)
            except Exception:
                logging.getLogger("ctxpress.bridge").exception("store.handle failed")

    bridge_task = asyncio.create_task(bridge(), name="ctxpress-bridge")

    server_config = uvicorn.Config(
        app,
        host=cfg.listen.host,
        port=cfg.listen.port,
        log_level=cfg.log_level.lower(),
        access_log=False,
        loop="asyncio",
    )
    server = uvicorn.Server(server_config)

    log = ctx_logging.get_logger("ctxpress")
    log.info(
        "proxy listening on http://%s:%d → %s",
        cfg.listen.host,
        cfg.listen.port,
        cfg.upstream.url,
    )

    status_task: asyncio.Task | None = None
    if show_status:
        from ctxpress.status_line import run_status_line

        mem = store._mem if hasattr(store, "_mem") else store
        status_task = asyncio.create_task(run_status_line(cfg, mem), name="ctxpress-status")

    opened = False

    async def _maybe_open() -> None:
        nonlocal opened
        if opened:
            return
        await asyncio.sleep(0.5)
        if server.started and not opened:
            opened = True
            webbrowser.open(f"http://{cfg.listen.host}:{cfg.listen.port}/_ui/")

    open_task: asyncio.Task | None = None
    if open_browser:
        open_task = asyncio.create_task(_maybe_open(), name="ctxpress-browser")

    try:
        await server.serve()
    finally:
        if status_task:
            status_task.cancel()
            try:
                await status_task
            except asyncio.CancelledError:
                pass
        if open_task:
            open_task.cancel()
            try:
                await open_task
            except asyncio.CancelledError:
                pass
        bridge_task.cancel()
        try:
            await bridge_task
        except (asyncio.CancelledError, Exception):
            pass
        if hasattr(store, "close"):
            store.close()


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "version":
        print(f"ctxpress {__version__}")
        return 0

    try:
        cfg = load_config(args.config)
    except (FileNotFoundError, ValueError) as e:
        ctx_logging.emergency_print(f"config error: {e}")
        return 2

    cfg = _apply_overrides(cfg, args)
    ctx_logging.configure(
        level=cfg.log_level,
        file_enabled=cfg.logging.file_enabled,
        file_path=cfg.logging.file_path,
        file_max_bytes=cfg.logging.file_max_bytes,
        file_backup_count=cfg.logging.file_backup_count,
    )

    try:
        validate_persistence_gate(cfg)
    except ValueError as e:
        ctx_logging.emergency_print(f"config error: {e}")
        return 2

    if args.command == "tui":
        from ctxpress.tui.app import parse_size, run_tui

        try:
            size = parse_size(args.size)
        except ValueError as e:
            ctx_logging.emergency_print(str(e))
            return 2
        base_url = args.base_url or f"http://{cfg.listen.host}:{cfg.listen.port}"
        return run_tui(
            demo=args.demo,
            base_url=base_url,
            interval_s=args.interval,
            ui_fps=args.fps,
            once=args.once,
            size=size,
        )

    bus = EventBus()
    store = create_store(cfg)

    open_browser = args.command != "proxy" and not args.no_open
    show_status = getattr(args, "status", False)

    pid_file = Path(args.pid_file).expanduser().resolve() if args.pid_file else None
    with _pid_file_guard(pid_file):
        try:
            asyncio.run(
                _run_server(cfg, bus, store, open_browser=open_browser, show_status=show_status)
            )
        except KeyboardInterrupt:
            return 130
        except Exception as e:
            logging.getLogger("ctxpress").exception("fatal error: %s", e)
            return 1
    return 0


@contextlib.contextmanager
def _pid_file_guard(path: Path | None):
    if path is None:
        yield
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(str(os.getpid()), encoding="utf-8")
    except OSError as e:
        ctx_logging.emergency_print(f"failed to write pid file {path}: {e}")
        yield
        return
    try:
        yield
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
