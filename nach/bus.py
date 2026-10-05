"""In-process async event bus. Subsystems publish facts; HUD, trace, proactivity subscribe."""
from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from typing import Any, AsyncIterator, Callable

from .types import Event

log = logging.getLogger("nach.bus")


class Bus:
    def __init__(self, sinks: list[Callable[[Event], None]] | None = None):
        self.sinks = list(sinks or [])            # sync, always run (trace persistence)
        self._handlers: list[tuple[str, Callable]] = []
        self._queues: list[tuple[str, asyncio.Queue]] = []

    def on(self, prefix: str, fn: Callable[[Event], Any]) -> Callable[[], None]:
        """Call fn for events whose type starts with prefix ("" = all). Returns unsubscribe."""
        item = (prefix, fn)
        self._handlers.append(item)
        return lambda: self._handlers.remove(item)

    @contextlib.asynccontextmanager
    async def subscribe(self, prefix: str = "", maxsize: int = 1000) -> AsyncIterator[asyncio.Queue]:
        """Queue-based subscription for slow consumers (websockets). Drops when full, never blocks."""
        item = (prefix, asyncio.Queue(maxsize))
        self._queues.append(item)
        try:
            yield item[1]
        finally:
            self._queues.remove(item)

    async def publish(self, e: Event) -> Event:
        for sink in self.sinks:
            try:
                sink(e)
            except Exception:
                log.exception("bus sink failed for %s", e.type)
        for prefix, fn in list(self._handlers):
            if e.type.startswith(prefix):
                try:
                    r = fn(e)
                    if inspect.isawaitable(r):
                        await r
                except Exception:
                    log.exception("bus handler failed for %s", e.type)
        for prefix, q in list(self._queues):
            if e.type.startswith(prefix):
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait(e)
        return e

    async def emit(self, type: str, request_id: str = "", source: str = "core", **payload) -> Event:
        return await self.publish(Event(type=type, payload=payload, request_id=request_id, source=source))
