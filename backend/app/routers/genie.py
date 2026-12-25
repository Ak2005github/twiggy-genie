import asyncio

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import events
from ..db import get_session
from ..errors import DomainError
from ..genie.service import start_turn
from ..models import Conversation, User
from ..security import current_user, current_user_id
from ..services import orders, suggestions
from ..sse import frame, frames, sse

router = APIRouter(prefix="/api", tags=["genie"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


@router.post("/genie/chat")
async def chat(body: ChatIn, user_id: str = Depends(current_user_id)):
    """Answer one message as a stream of events."""
    queue: asyncio.Queue = asyncio.Queue()
    if not start_turn(user_id, body.message.strip(), queue):
        raise DomainError("BUSY", "Genie is still answering your last message.", 409)
    return sse(frames(queue))


@router.get("/genie/chat")
async def transcript(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    saved = await session.get(Conversation, user.id)
    return {"turns": saved.transcript if saved else []}


@router.delete("/genie/chat", status_code=204)
async def new_chat(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    if saved := await session.get(Conversation, user.id):
        await session.delete(saved)
        await session.commit()


@router.get("/suggestions")
async def suggest(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    return await suggestions.suggest(session, user) | {"usual": await orders.usual(session, user)}


@router.get("/events")
async def live(user_id: str = Depends(current_user_id)):
    """Cart changes and order status changes, as they happen."""

    async def body():
        async with events.subscribe(user_id) as queue:
            yield frame("ready", {})
            async for text in frames(queue):
                yield text

    return sse(body())
