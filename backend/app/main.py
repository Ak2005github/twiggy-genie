import asyncio
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route
from starlette.staticfiles import StaticFiles

from . import simulator
from .config import ROOT, get_settings
from .errors import DomainError
from .mcp_server import mcp_app, mcp_gate
from .routers import auth, cart, catalog, genie, groups, orders
from .seed import init_db

for name in ("httpx", "httpx2"):  # one line per tool call and model call is only noise
    logging.getLogger(name).setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    task = asyncio.create_task(simulator.run()) if get_settings().sim_enabled else None
    async with mcp_app.router.lifespan_context(mcp_app):
        yield
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title="Twiggy", version="0.1.0", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(catalog.router)
app.include_router(cart.router)
app.include_router(orders.router)
app.include_router(genie.router)
app.include_router(groups.router)
# Plain routes, not a mount: a mount would answer /mcp with a redirect some clients drop.
app.router.routes += [Route("/mcp", mcp_gate), Route("/mcp/", mcp_gate)]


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


# The built website, if there is one. Without it the API and /mcp still work.
SITE = ROOT / "frontend" / "dist"
if SITE.is_dir():
    app.mount("/assets", StaticFiles(directory=SITE / "assets"), name="assets")

    @app.get("/", include_in_schema=False)
    @app.get("/g/{code}", include_in_schema=False)
    async def site(code: str = ""):
        return FileResponse(
            SITE / "index.html",
            # A group link is a secret, so do not pass it on to other sites.
            headers={"Cache-Control": "no-cache", "Referrer-Policy": "same-origin"},
        )
else:

    @app.get("/", include_in_schema=False)
    async def not_built():
        return PlainTextResponse(
            "The server is running, but the website is not built yet.\n\n"
            "In the frontend folder run: npm ci, then npm run build. Then restart the server.\n"
            "The API docs are at /docs.\n"
        )
