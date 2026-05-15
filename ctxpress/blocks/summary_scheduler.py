"""Background lifecycle for L2 summary cache generation."""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import time
from dataclasses import dataclass
from typing import Literal

from ctxpress.blocks.model import Atom
from ctxpress.blocks.summarizer import (
    DailySummaryBudget,
    SummaryProvider,
    SummaryProviderError,
    SummaryRecord,
    SummaryRequest,
    build_summary_record,
)
from ctxpress.budget import context_window_for_model
from ctxpress.config import Config, SummaryConfig
from ctxpress.observe.events import RequestEnd, RequestStart, SummaryStatusUpdated
from ctxpress.observe.tokens import TokenCounter
from ctxpress.recipe.model import AtomId

_log = logging.getLogger(__name__)

SummaryRuntimeState = Literal["missing", "queued", "running", "ready", "error", "unavailable"]
SummarySource = Literal["cache", "eager", "on_demand", "config"]


@dataclass(frozen=True)
class SummaryStatus:
    atom_id: str
    content_hash: str
    model_key: str
    status: SummaryRuntimeState
    source: SummarySource
    updated_at: float
    summary_text: str | None = None
    error: str | None = None

    def as_dict(self) -> dict:
        return dataclasses.asdict(self)


class SummaryScheduler:
    def __init__(
        self,
        config: Config,
        provider: SummaryProvider | None,
        store,
        counter: TokenCounter,
        bus,
    ) -> None:
        self.config = config
        self.summary_config: SummaryConfig = config.blocks.summarizer
        self.provider = provider
        self.store = store
        self.counter = counter
        self.bus = bus
        self.budget = DailySummaryBudget(self.summary_config.daily_budget_usd)
        self._starts: dict[str, RequestStart] = {}
        self._tasks: dict[tuple[str, str], asyncio.Task] = {}
        self._statuses: dict[tuple[str, str], SummaryStatus] = {}

    def handle_event(self, event) -> None:
        if isinstance(event, RequestStart):
            if event.raw_body is not None:
                self._starts[event.request_id] = event
            return
        if not isinstance(event, RequestEnd):
            return
        start = self._starts.pop(event.request_id, None)
        if start is None or event.error is not None or event.status_code >= 400:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        loop.create_task(self.queue_eager_from_start(start))

    async def queue_eager_from_start(self, start: RequestStart) -> None:
        if not self._can_attempt_provider() or start.raw_body is None or start.format == "unknown":
            return
        context_window = context_window_for_model(start.model, self.config.context_window)
        if context_window <= 0:
            return
        usage_ratio = start.payload_analysis.total_tokens / context_window
        if usage_ratio < self.summary_config.eager_threshold:
            return

        from ctxpress.blocks.grouper import group_atoms

        atoms = group_atoms(
            start.raw_body,
            start.format,
            start.request_id,
            start.session_id,
            self.counter,
        )
        eligible = self._eligible_eager_atoms(atoms)
        self.enqueue_many(start.raw_body, eligible, start.request_id, start.session_id, "eager")

    def enqueue_on_demand(
        self,
        raw_body: dict | None,
        atoms: list[Atom],
        request_id: str,
        session_id: str,
    ) -> None:
        if raw_body is None:
            return
        self.enqueue_many(raw_body, atoms, request_id, session_id, "on_demand")

    async def enqueue_eager_and_wait(
        self,
        raw_body: dict | None,
        atoms: list[Atom],
        request_id: str,
        session_id: str,
        *,
        timeout_s: float,
    ) -> None:
        """Queue eager summary work and wait briefly for already-running jobs.

        Used by auto mode at the hard threshold. It preserves eager budget
        semantics, so auto L2 cannot bypass the daily eager budget.
        """
        if raw_body is None or not atoms:
            return
        self.enqueue_many(raw_body, atoms, request_id, session_id, "eager")
        tasks = [
            task
            for atom in atoms
            if self._cached(atom) is None
            if (task := self._tasks.get(self._key(atom))) is not None and not task.done()
        ]
        if not tasks:
            return
        await asyncio.wait(tasks, timeout=timeout_s)

    def enqueue_many(
        self,
        raw_body: dict,
        atoms: list[Atom],
        request_id: str,
        session_id: str,
        source: Literal["eager", "on_demand"],
    ) -> None:
        if not atoms:
            return
        if not self.summary_config.enabled:
            if source == "on_demand":
                for atom in atoms:
                    self._set_status(atom, "unavailable", "config", error="summarizer disabled")
            return
        if self.provider is None:
            if source == "on_demand":
                for atom in atoms:
                    self._set_status(
                        atom, "unavailable", "config", error="summary provider unavailable"
                    )
            return

        for atom in atoms:
            key = self._key(atom)
            if self._cached(atom) is not None:
                continue
            task = self._tasks.get(key)
            if task is not None and not task.done():
                continue
            if source == "eager":
                estimated_usd = _estimate_summary_cost_usd(atom.tokens)
                if not self.budget.reserve(estimated_usd, "eager"):
                    continue

            self._set_status(atom, "queued", source)
            task = asyncio.create_task(
                self._run_summary(raw_body, atom, request_id, session_id, source)
            )
            self._tasks[key] = task
            task.add_done_callback(lambda _done, task_key=key: self._tasks.pop(task_key, None))

    def status_for_atoms(self, atoms: list[Atom]) -> dict[str, dict]:
        return {str(atom.atom_id): self.status_for_atom(atom).as_dict() for atom in atoms}

    def status_for_atom(self, atom: Atom) -> SummaryStatus:
        cached = self._cached(atom)
        if cached is not None:
            return SummaryStatus(
                atom_id=str(atom.atom_id),
                content_hash=atom.content_hash,
                model_key=self._model_key(),
                status="ready",
                source="cache",
                updated_at=cached.generated_at,
                summary_text=cached.summary_text,
            )

        runtime = self._statuses.get(self._key(atom))
        if runtime is not None:
            return dataclasses.replace(runtime, atom_id=str(atom.atom_id))

        if not self.summary_config.enabled:
            return SummaryStatus(
                atom_id=str(atom.atom_id),
                content_hash=atom.content_hash,
                model_key=self._model_key(),
                status="unavailable",
                source="config",
                updated_at=time.time(),
                error="summarizer disabled",
            )
        if self.provider is None:
            return SummaryStatus(
                atom_id=str(atom.atom_id),
                content_hash=atom.content_hash,
                model_key=self._model_key(),
                status="unavailable",
                source="config",
                updated_at=time.time(),
                error="summary provider unavailable",
            )
        return SummaryStatus(
            atom_id=str(atom.atom_id),
            content_hash=atom.content_hash,
            model_key=self._model_key(),
            status="missing",
            source="config",
            updated_at=time.time(),
        )

    async def aclose(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()

    async def _run_summary(
        self,
        raw_body: dict,
        atom: Atom,
        request_id: str,
        session_id: str,
        source: Literal["eager", "on_demand"],
    ) -> None:
        if self.provider is None:
            return
        self._set_status(atom, "running", source)
        request = SummaryRequest.from_atom(
            atom,
            text=atom_text_from_payload(raw_body, atom),
            context_hint=f"{source} summary",
        )
        try:
            summary_text = await self.provider.summarize(request)
            record = build_summary_record(
                request,
                summary_text=summary_text,
                tokens=self.counter.count_text(summary_text),
                provider=self.provider.provider,
                model=self.provider.model,
            )
            self.store.write_summary(record, session_id=session_id, block_id=str(atom.atom_id))
            self._set_status(atom, "ready", source, summary_text=summary_text)
        except SummaryProviderError as exc:
            self._set_status(atom, "error", source, error=str(exc))
        except Exception as exc:
            _log.warning("summary job failed for atom %s", atom.atom_id, exc_info=True)
            self._set_status(atom, "error", source, error=f"{type(exc).__name__}: {exc}")

    def _eligible_eager_atoms(self, atoms: list[Atom]) -> list[Atom]:
        recent = self.summary_config.protected_recent_atoms
        recent_ids: set[AtomId] = set()
        if recent > 0:
            for atom in sorted(atoms, key=lambda a: a.position)[-recent:]:
                recent_ids.add(atom.atom_id)
        return [atom for atom in atoms if not atom.protected and atom.atom_id not in recent_ids]

    def _can_attempt_provider(self) -> bool:
        return self.summary_config.enabled and self.provider is not None

    def _cached(self, atom: Atom) -> SummaryRecord | None:
        if not hasattr(self.store, "get_summary"):
            return None
        return self.store.get_summary(atom.content_hash, self._model_key())

    def _key(self, atom: Atom) -> tuple[str, str]:
        return (atom.content_hash, self._model_key())

    def _model_key(self) -> str:
        if self.provider is not None:
            return self.provider.model_key
        return f"{self.summary_config.provider}:{self.summary_config.model}"

    def _set_status(
        self,
        atom: Atom,
        status: SummaryRuntimeState,
        source: SummarySource,
        summary_text: str | None = None,
        error: str | None = None,
    ) -> None:
        item = SummaryStatus(
            atom_id=str(atom.atom_id),
            content_hash=atom.content_hash,
            model_key=self._model_key(),
            status=status,
            source=source,
            updated_at=time.time(),
            summary_text=summary_text,
            error=error,
        )
        self._statuses[self._key(atom)] = item
        self.bus.emit(
            SummaryStatusUpdated(
                request_id=atom.request_id,
                session_id=atom.session_id,
                atom_id=str(atom.atom_id),
                content_hash=atom.content_hash,
                model_key=item.model_key,
                status=status,
                source=source,
                timestamp=item.updated_at,
                summary_text=summary_text,
                error=error,
            )
        )


def atom_text_from_payload(raw_body: dict, atom: Atom) -> str:
    parts: list[str] = []
    for path in atom.json_paths:
        target = _resolve_json_path(raw_body, path)
        if target is None:
            continue
        parts.append(_target_text(target))
    return "\n\n".join(p for p in parts if p.strip())


def _resolve_json_path(payload: dict, path: str):
    if not path.startswith("/"):
        return None
    cur = payload
    for part in path.strip("/").split("/"):
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, list):
            if not part.isdigit():
                return None
            idx = int(part)
            if idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return cur


def _target_text(target) -> str:
    if isinstance(target, str):
        return target
    return json.dumps(target, ensure_ascii=False, sort_keys=True)


def _estimate_summary_cost_usd(tokens: int) -> float:
    return max(tokens, 1) / 1_000_000
