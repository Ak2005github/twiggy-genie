from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..db import get_session
from ..errors import DomainError
from ..models import User
from ..schemas import EvalProfile, LoginIn, ProfileOut, ProfilePatch, SignupIn, TokenOut
from ..security import (
    SESSION_COOKIE,
    current_user,
    failed_logins,
    hash_password,
    issue_token,
    revoke_token,
    token_from_request,
    verify_password,
)
from ..services.profile import CITIES

router = APIRouter(prefix="/api", tags=["auth"])


async def _start_session(session: AsyncSession, response: Response, user: User) -> None:
    token = await issue_token(session, user, "session")
    await session.commit()
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=get_settings().token_ttl_days * 86400,
        httponly=True,  # page scripts can never read it
        samesite="lax",  # other sites cannot POST with it
        secure=get_settings().cookie_secure,
    )


@router.post("/auth/signup", response_model=ProfileOut, status_code=201)
async def signup(body: SignupIn, response: Response, session: AsyncSession = Depends(get_session)):
    lat, lng = CITIES[body.city]
    user = User(
        **body.model_dump(exclude={"password", "email"}),
        email=body.email.lower(),
        password_hash=await hash_password(body.password),
        lat=lat,
        lng=lng,
    )
    session.add(user)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise DomainError("EMAIL_TAKEN", "That email already has an account.", 409) from None
    await _start_session(session, response, user)
    return user


@router.post("/auth/login", response_model=ProfileOut)
async def login(body: LoginIn, response: Response, session: AsyncSession = Depends(get_session)):
    email = body.email.lower()
    failed_logins.check(email)
    user = await session.scalar(select(User).where(User.email == email))
    if not await verify_password(user.password_hash if user else None, body.password):
        failed_logins.add(email)
        raise DomainError("BAD_CREDENTIALS", "Wrong email or password.", 401)
    failed_logins.clear(email)
    await _start_session(session, response, user)
    return user


@router.post("/auth/demo", response_model=ProfileOut)
async def demo(response: Response, session: AsyncSession = Depends(get_session)):
    """A fresh account for someone trying the app, so visitors never share a cart."""
    lat, lng = CITIES["Bengaluru"]
    user = User(
        name="Guest",
        diet="veg",
        allergens=["peanut"],
        default_budget=500,
        city="Bengaluru",
        address="Demo address, MG Road, Bengaluru",
        lat=lat,
        lng=lng,
    )
    session.add(user)
    await session.flush()
    await _start_session(session, response, user)
    return user


@router.post("/auth/logout", status_code=204)
async def logout(request: Request, session: AsyncSession = Depends(get_session)):
    if token := token_from_request(request):
        await revoke_token(session, token)
        await session.commit()
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE)
    return response


@router.get("/me", response_model=ProfileOut)
async def me(user: User = Depends(current_user)):
    return user


@router.patch("/me", response_model=ProfileOut)
async def update_me(
    body: ProfilePatch,
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
):
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if value is None and field != "default_budget":  # only the budget can be cleared
            continue
        setattr(user, field, value)
    if changes.get("city"):
        user.lat, user.lng = CITIES[user.city]
    await session.commit()
    return user


@router.post("/tokens", response_model=TokenOut, status_code=201)
async def create_mcp_token(
    user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    """A bearer token for Claude Desktop, Cursor or MCP Inspector. Shown once."""
    token = await issue_token(session, user, "mcp")
    await session.commit()
    return TokenOut(token=token)


@router.post("/eval/token", response_model=TokenOut)
async def eval_token(body: EvalProfile, session: AsyncSession = Depends(get_session)):
    """Contract endpoint for the automated tests: a fresh user with this profile."""
    lat, lng = CITIES[body.city]
    user = User(
        name="Eval user",
        diet=body.diet,
        allergens=body.allergens,
        default_budget=body.budget,
        city=body.city,
        address=f"City centre, {body.city}",
        lat=lat,
        lng=lng,
    )
    session.add(user)
    await session.flush()
    token = await issue_token(session, user, "eval")
    await session.commit()
    return TokenOut(token=token)
