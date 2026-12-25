"""Moves orders along in the background.

Tracking also applies due steps on read, so a restart or a sleeping free-tier host only
delays when a change is noticed, never the recorded times.
"""

import asyncio
import logging

from . import db
from .services.orders import advance_due

log = logging.getLogger(__name__)
TICK_SECONDS = 1.0


async def run() -> None:
    while True:
        try:
            async with db.SessionLocal() as session:
                await advance_due(session)
        except Exception:  # one bad tick must not stop every later one
            log.exception("order simulator tick failed")
        await asyncio.sleep(TICK_SECONDS)
