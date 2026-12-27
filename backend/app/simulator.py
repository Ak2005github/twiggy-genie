"""Moves orders along in the background.

It sleeps until the next step is due and does not touch the database in between, so a
serverless Postgres can go idle. Tracking also applies due steps on read, so a restart or a
sleeping host only delays when a change is noticed, never the recorded times.
"""

import asyncio
import contextlib
import logging

from sqlalchemy import func, select

from . import db
from .models import Order, utcnow
from .services.orders import advance_due, order_placed

log = logging.getLogger(__name__)
RETRY_SECONDS = 5.0


async def tick() -> float | None:
    """Apply what is due. Returns the seconds until the next step, or None if there is none."""
    order_placed.clear()  # before looking, so an order placed meanwhile is not missed
    async with db.SessionLocal() as session:
        await advance_due(session)
        due = await session.scalar(select(func.min(Order.next_transition_at)))
    return max(0.0, (due - utcnow()).total_seconds()) if due else None


async def run() -> None:
    while True:
        try:
            wait = await tick()
        except Exception:  # one bad tick must not stop every later one
            log.exception("order simulator tick failed")
            wait = RETRY_SECONDS
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(order_placed.wait(), wait)
