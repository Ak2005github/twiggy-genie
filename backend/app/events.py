"""Pushes changes to the browser tabs of the user they belong to.

In memory on purpose: one process serves everyone, and a missed event is harmless because the
page also loads the current state when it connects.
"""

import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

_queues: dict[str, set[asyncio.Queue]] = defaultdict(set)


def publish(user_id: str, kind: str, data: Any) -> None:
    for queue in _queues.get(user_id, ()):
        if not queue.full():  # a stuck tab must not grow memory or slow anyone down
            queue.put_nowait((kind, data))


@asynccontextmanager
async def subscribe(user_id: str) -> AsyncIterator[asyncio.Queue]:
    queue: asyncio.Queue = asyncio.Queue(maxsize=100)
    _queues[user_id].add(queue)
    try:
        yield queue
    finally:
        _queues[user_id].discard(queue)
        if not _queues[user_id]:
            del _queues[user_id]
