from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .errors import DomainError
from .routers import auth, cart, catalog
from .seed import init_db


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield


app = FastAPI(title="Twiggy", version="0.1.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(catalog.router)
app.include_router(cart.router)


@app.exception_handler(DomainError)
async def domain_error(_: Request, exc: DomainError):
    headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
    return JSONResponse(exc.payload(), exc.status, headers)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    # Leave out the submitted values, which may include a password.
    fields = [
        {"field": ".".join(map(str, e["loc"][1:])), "problem": e["msg"]} for e in exc.errors()
    ]
    err = DomainError("INVALID_INPUT", "Some fields are not valid.", 422, fields=fields)
    return JSONResponse(err.payload(), 422)


@app.get("/api/health")
async def health():
    return {"ok": True}
