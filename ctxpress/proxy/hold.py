"""HITL hold coordination — pending registry, one-shot latch, release/cancel.

M6 scope: pure coordination infrastructure. No payload rewrite, no apply calls,
no SSE ping injection. Those belong to M7/M8.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Literal

from ctxpress.recipe.model import Recipe

_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class HoldTarget:
    """Target scope for hold-next. M6: global only. Structure preserves
    conversation-scoped extension without over-engineering."""

    scope: Literal["global"] = "global"

    @classmethod
    def global_(cls) -> HoldTarget:
        return cls(scope="global")


class HoldNextLatch:
    """Global one-shot latch for manual hold-next.

    ``arm()`` primes the latch. The first ``consume()`` returns the
    ``HoldTarget`` and auto-disarms. Subsequent ``consume()`` calls return
    ``None`` until re-armed.
    """

    def __init__(self) -> None:
        self._target: HoldTarget | None = None

    def arm(self, target: HoldTarget | None = None) -> None:
        self._target = target if target is not None else HoldTarget.global_()

    def disarm(self) -> None:
        self._target = None

    def consume(self) -> HoldTarget | None:
        """One-shot: return and clear the armed target, or None if disarmed."""
        t = self._target
        self._target = None
        return t

    @property
    def status(self) -> Literal["armed", "disarmed"]:
        return "armed" if self._target is not None else "disarmed"

    @property
    def target(self) -> HoldTarget | None:
        return self._target


@dataclass(frozen=True)
class PendingEntry:
    """Read-only snapshot of a currently held request."""

    request_id: str
    session_id: str
    conversation_id: str | None
    proposed_recipe_id: str
    held_at: float
    held_at_monotonic: float
    timeout_seconds: float


class HoldCoordinator:
    """Manages pending hold futures. Pure coordination — no rewrite/apply."""

    def __init__(self) -> None:
        self._pending: dict[str, asyncio.Future[Recipe]] = {}
        self._entries: dict[str, PendingEntry] = {}

    async def hold(
        self,
        request_id: str,
        session_id: str,
        conversation_id: str | None,
        proposed_recipe: Recipe,
        timeout_s: float,
    ) -> Recipe:
        """Block until release/cancel or timeout. Returns *proposed_recipe* on
        timeout or cancel."""
        if request_id in self._pending:
            raise ValueError(f"duplicate hold for request {request_id}")

        fut: asyncio.Future[Recipe] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = fut
        self._entries[request_id] = PendingEntry(
            request_id=request_id,
            session_id=session_id,
            conversation_id=conversation_id,
            proposed_recipe_id=proposed_recipe.recipe_id,
            held_at=time.time(),
            held_at_monotonic=time.monotonic(),
            timeout_seconds=timeout_s,
        )

        try:
            return await asyncio.wait_for(fut, timeout=timeout_s)
        except TimeoutError:
            _log.warning("HITL timeout for %s, falling back to proposed", request_id)
            return proposed_recipe
        finally:
            self._pending.pop(request_id, None)
            self._entries.pop(request_id, None)

    def release(self, request_id: str, recipe: Recipe) -> bool:
        """Resolve a held request with *recipe*. Returns False if not pending
        or if recipe.request_id does not match the held request."""
        fut = self._pending.get(request_id)
        if fut is None or fut.done():
            return False
        if recipe.request_id != request_id:
            return False
        fut.set_result(recipe)
        return True

    def cancel(self, request_id: str, proposed_recipe: Recipe) -> None:
        """Client disconnect: resolve with proposed so the awaiter unblocks."""
        fut = self._pending.get(request_id)
        if fut is not None and not fut.done():
            fut.set_result(proposed_recipe)

    def snapshot(self) -> list[PendingEntry]:
        """Active pending entries for API consumption."""
        return list(self._entries.values())

    def snapshot_with_elapsed(self) -> list[dict]:
        """Active pending entries with computed elapsed_seconds."""
        now = time.monotonic()
        result = []
        for e in self._entries.values():
            result.append(
                {
                    "request_id": e.request_id,
                    "session_id": e.session_id,
                    "conversation_id": e.conversation_id,
                    "proposed_recipe_id": e.proposed_recipe_id,
                    "held_at": e.held_at,
                    "timeout_seconds": e.timeout_seconds,
                    "elapsed_seconds": round(now - e.held_at_monotonic, 1),
                }
            )
        return result

    async def cleanup(self) -> None:
        """Lifespan shutdown: resolve all pending futures with their proposed
        recipes so no coroutine is left hanging."""
        for req_id, fut in list(self._pending.items()):
            if not fut.done():
                _log.warning("cleanup: cancelling pending hold for %s", req_id)
                fut.cancel()
        self._pending.clear()
        self._entries.clear()
