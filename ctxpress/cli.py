"""Command-line entry point.

  ctxpress              # default: proxy + TUI in one terminal
  ctxpress proxy        # proxy only (no UI — daemon-friendly)
  ctxpress version      # print version and exit

Common flags:
  -c, --config FILE
  --listen HOST:PORT
  --upstream URL
  --log-level {debug,info,warning,error}
  --no-tui              # disable TUI even when default subcommand is used
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path

import uvicorn

from ctxpress import _logging as ctx_logging
from ctxpress.config import Config, load_config
from ctxpress.observe.bus import EventBus
from ctxpress.proxy.server import create_app
from ctxpress.store.memory import MemoryStore
from ctxpress.version import __version__

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------


def _add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "-c", "--config", help="Path to ctxpress.yaml (optional).", default=None
    )
    p.add_argument("--listen", help="HOST:PORT (overrides config).", default=None)
    p.add_argument("--upstream", help="Upstream URL (overrides config).", default=None)
    p.add_argument(
        "--log-level",
        choices=["debug", "info", "warning", "error"],
        default=None,
    )
    p.add_argument(
        "--no-tui",
        action="store_true",
        help="Run only the proxy, no TUI (overrides default subcommand).",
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

    sub = parser.add_subparsers(dest="command")

    proxy_p = sub.add_parser("proxy", help="Run only the proxy (no TUI).")
    _add_common_flags(proxy_p)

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


# ---------------------------------------------------------------------------
# Runners
# ---------------------------------------------------------------------------


async def _run_proxy_only(cfg: Config, bus: EventBus, store: MemoryStore) -> None:
    """Run uvicorn until interrupted. Bridge events into the store."""
    app = create_app(cfg, bus)
    sub_q = bus.subscribe(maxsize=512)

    async def bridge() -> None:
        while True:
            ev = await sub_q.get()
            try:
                store.handle(ev)
            except Exception:
                logging.getLogger("ctxpress.bridge").exception(
                    "store.handle failed"
                )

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

    # Print a friendly ready banner now that we know the bind succeeded
    # (uvicorn will log its own line, but ours summarizes ctxpress state).
    log = ctx_logging.get_logger("ctxpress")
    log.info(
        "proxy listening on http://%s:%d → %s",
        cfg.listen.host,
        cfg.listen.port,
        cfg.upstream.url,
    )

    try:
        await server.serve()
    finally:
        bridge_task.cancel()
        try:
            await bridge_task
        except (asyncio.CancelledError, Exception):
            pass


async def _run_proxy_and_tui(cfg: Config, bus: EventBus, store: MemoryStore) -> None:
    """Run proxy + TUI in the same event loop."""
    # Lazy import — TUI deps shouldn't load for `ctxpress proxy` mode.
    try:
        from ctxpress.tui.app import MonitorApp
    except Exception as exc:  # pragma: no cover
        ctx_logging.emergency_print(f"TUI unavailable ({exc}); falling back to --no-tui")
        await _run_proxy_only(cfg, bus, store)
        return

    app = create_app(cfg, bus)
    server_config = uvicorn.Config(
        app,
        host=cfg.listen.host,
        port=cfg.listen.port,
        log_level=cfg.log_level.lower(),
        access_log=False,
        loop="asyncio",
    )
    server = uvicorn.Server(server_config)
    server.install_signal_handlers = lambda: None  # TUI owns Ctrl-C

    sub_q = bus.subscribe(maxsize=512)

    async def bridge() -> None:
        while True:
            ev = await sub_q.get()
            try:
                store.handle(ev)
            except Exception:
                logging.getLogger("ctxpress.bridge").exception(
                    "store.handle failed"
                )

    bridge_task = asyncio.create_task(bridge(), name="ctxpress-bridge")
    server_task = asyncio.create_task(server.serve(), name="ctxpress-uvicorn")

    tui = MonitorApp(config=cfg, bus=bus, store=store)
    try:
        await tui.run_async()
    finally:
        # TUI exited — shut down server + bridge cleanly.
        server.should_exit = True
        try:
            await asyncio.wait_for(server_task, timeout=5.0)
        except (TimeoutError, asyncio.CancelledError):
            server_task.cancel()
        bridge_task.cancel()
        try:
            await bridge_task
        except (asyncio.CancelledError, Exception):
            pass


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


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
    ctx_logging.configure(level=cfg.log_level)

    bus = EventBus()
    store = MemoryStore(max_turns_per_session=cfg.observe.max_requests_in_memory)

    proxy_only = args.command == "proxy" or args.no_tui or not cfg.tui.enabled

    pid_file = Path(args.pid_file).expanduser().resolve() if args.pid_file else None
    with _pid_file_guard(pid_file):
        try:
            if proxy_only:
                asyncio.run(_run_proxy_only(cfg, bus, store))
            else:
                asyncio.run(_run_proxy_and_tui(cfg, bus, store))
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
