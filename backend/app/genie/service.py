"""Runs Genie for a signed-in web user: loads the chat, answers one message, saves it."""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict
from datetime import timedelta
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from openai import OpenAIError, RateLimitError

from .. import db
from ..mcp_server import mcp_gate
from ..models import Conversation, User, utcnow
from ..security import issue_token, revoke_token
from ..services import orders
from ..services.suggestions import IST, slot_for
from .agent import (
    Delta,
    Dishes,
    Event,
    Genie,
    Pending,
    Placed,
    Preview,
    Reply,
    Retract,
    ToolStarted,
    ToolUsed,
)
from .llm import LLM
from .spoken import avoided

log = logging.getLogger(__name__)
KEPT_MESSAGES = 40
Emit = Callable[[str, Any], None]


def describe(user: User, usual: list[dict]) -> str:
    """The user, as one line for the prompt."""
    now = utcnow().astimezone(IST)
    parts = [
        f"diet {user.diet}",
        f"allergens {', '.join(user.allergens) or 'none'}",
        f"city {user.city}",
        f"budget {user.default_budget or 'not set'}",
        f"local time {now:%A %H:%M} ({slot_for(now)[0]})",
    ]
    if usual:
        often = "; ".join(
            f"{u['dish']} ({u['dish_id']}) from {u['restaurant']}, {u['times']} times"
            for u in usual
        )
        parts.append(f"usual orders: {often}")
    return ", ".join(parts)


def to_wire(event: Event) -> tuple[str, dict]:
    match event:
        case ToolStarted():
            return "tool_start", {"name": event.name}
        case ToolUsed():
            data = asdict(event)
            data["output"] = event.output if not event.ok else ""  # the trace shows errors only
            return "tool", data
        case Delta():
            return "delta", {"text": event.text}
        case Retract():
            return "retract", {}
        case Dishes():
            return "dishes", asdict(event)
        case Preview():
            return "preview", asdict(event)
        case Placed():
            return "placed", event.order
        case Reply():
            return "reply", asdict(event)


def _trim(messages: list[dict]) -> list[dict]:
    """Keep the last few exchanges, always starting at a user message so tool calls stay whole.

    Anything older that names an allergy stays too, however long the chat gets.
    """
    start = max(0, len(messages) - KEPT_MESSAGES)
    while start < len(messages) and messages[start]["role"] != "user":
        start += 1
    allergies = [m for m in messages[:start] if m["role"] == "user" and avoided([m["content"]])]
    return allergies + messages[start:]


_busy: set[str] = set()
_tasks: set[asyncio.Task] = set()


def start_turn(user_id: str, text: str, queue: asyncio.Queue) -> bool:
    """Answer in the background and put events on the queue, ending with None.

    A background task, so a closed tab does not stop a turn halfway through a cart change.
    Returns False if this user's previous message is still being answered.
    """
    if user_id in _busy:
        return False
    _busy.add(user_id)

    async def run() -> None:
        try:
            await _turn(user_id, text, lambda kind, data: queue.put_nowait((kind, data)))
        except RateLimitError:
            message = "I have reached my limit with the AI provider. Please try again later."
            queue.put_nowait(("error", {"message": message}))
        except (OpenAIError, RuntimeError):
            log.exception("model provider failed")
            message = "I cannot reach the AI provider right now. Your cart is safe."
            queue.put_nowait(("error", {"message": message}))
        except Exception:
            log.exception("chat turn failed")
            queue.put_nowait(("error", {"message": "Something went wrong. Please try again."}))
        finally:
            _busy.discard(user_id)
            queue.put_nowait(None)

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def _turn(user_id: str, text: str, emit: Emit) -> None:
    llm = LLM(on_wait=lambda seconds: emit("wait", {"seconds": round(seconds)}))
    async with db.SessionLocal() as session:
        user = await session.get(User, user_id)
        chat = await session.get(Conversation, user_id) or Conversation(
            user_id=user_id, messages=[], transcript=[]
        )
        profile = describe(user, await orders.usual(session, user))
        token = await issue_token(session, user, "genie", timedelta(minutes=10))
        await session.commit()

    shown: list[dict] = []
    failure: Exception | None = None
    try:
        # The same /mcp endpoint, gate and token check that outside clients go through. Only
        # the network hop is skipped.
        async with (
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=mcp_gate),
                headers={"Authorization": f"Bearer {token}"},
                timeout=30,
            ) as http,
            Client(streamable_http_client("http://twiggy/mcp", http_client=http)) as mcp,
        ):
            genie = Genie(
                llm,
                mcp,
                profile,
                messages=list(chat.messages),
                allergens=set(user.allergens),
                budget=user.default_budget,
            )
            genie.pending = _load_pending(chat.pending)
            await genie.start()
            try:
                async for event in genie.ask(text):
                    kind, data = to_wire(event)
                    emit(kind, data)
                    if kind not in ("delta", "tool_start", "retract"):
                        shown.append({"kind": kind, "data": data})
            except Exception as exc:
                # Raised here, it would leave the MCP client wrapped in an ExceptionGroup and
                # start_turn could no longer tell a rate limit from a crash.
                failure = exc
    finally:
        async with db.SessionLocal() as session:
            await revoke_token(session, token)
            await session.commit()
    if failure:
        raise failure

    async with db.SessionLocal() as session:
        chat = await session.merge(chat)
        chat.messages = _trim([m for m in genie.messages if m["role"] != "system"])
        chat.transcript = [*chat.transcript, {"text": text, "events": shown}][-KEPT_MESSAGES:]
        chat.pending = asdict(genie.pending) if genie.pending else None
        await session.commit()


def _load_pending(saved: dict | None) -> Pending | None:
    return Pending(saved["confirmation_id"], Preview(**saved["preview"])) if saved else None
