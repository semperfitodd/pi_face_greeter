"""Fan-out of UI events (state, mouth, transcript, faces) from any thread to WebSocket clients."""

import asyncio
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

Event = dict[str, Any]

QUEUE_SIZE = 256
STICKY = frozenset({"state", "faces", "transcript"})
"""Event types a newly connected client receives immediately (the latest of each)."""


class EventBus:
    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._queues: set[asyncio.Queue[Event]] = set()
        self._sticky: dict[str, Event] = {}
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def watched(self) -> bool:
        """Whether any page is connected."""
        return bool(self._queues)

    def publish(self, type: str, **data: Any) -> None:
        """Safe to call from any thread; dropped if no loop is bound yet."""
        event = {"type": type, **data}
        if type in STICKY:
            with self._lock:
                self._sticky[type] = event
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._fan_out, event)

    def _fan_out(self, event: Event) -> None:
        for queue in self._queues:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(event)

    @asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[Event]]:
        queue: asyncio.Queue[Event] = asyncio.Queue(QUEUE_SIZE)
        with self._lock:
            for event in self._sticky.values():
                queue.put_nowait(event)
        self._queues.add(queue)
        try:
            yield queue
        finally:
            self._queues.discard(queue)
