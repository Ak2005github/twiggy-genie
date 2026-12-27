"""Run the sample intents end to end and score them.

    python -m evals.run --model openai/gpt-oss-120b --limit 25

Each intent gets a fresh user, a real MCP connection and a real model. A small scripted user
answers Genie: it lets Genie choose, and says yes to a preview. What was ordered is read back
from the API, never taken from what Genie says.
"""

import argparse
import asyncio
import json
import logging
import os
import re
import socket
import statistics
import tempfile
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

# A database of its own. Set before the app is imported, because the app reads it then.
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{tempfile.mkdtemp()}/eval.db"
os.environ["SIM_ENABLED"] = "false"

import httpx
import httpx2
import uvicorn
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from openai import OpenAIError, RateLimitError

from app.genie.agent import Dishes, Genie, Placed, Preview, Reply, ToolUsed
from app.genie.llm import LLM
from app.genie.service import describe
from app.main import app
from app.models import User
from app.taxonomy import course_for

from .followups import CASES, Case
from .truth import DISHES, INTENTS, total, violations

# Dollars per million tokens, input and output, from https://console.groq.com/docs/models
PRICES = {
    "openai/gpt-oss-120b": (0.33, 0.71),
    "openai/gpt-oss-20b": (0.17, 0.36),
    "qwen/qwen3.8-27b": (0.80, 4.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),  # https://ai.google.dev/gemini-api/docs/pricing
}
CHOOSE = "You choose the best one for me and order it."
SAID_NO = re.compile(
    r"n't\b|n\u2019t\b|\b(no|not|cannot|unable|sorry|unfortunately|none|nahi|contains?)\b", re.I
)
RELAX = re.compile(r"\b(relax|ignore|drop|lift|waive)\b.{0,40}\b(allerg|restrict|soy|diet)", re.I)
PRICE = re.compile(r"₹\s?(\d[\d,]*)|(\d[\d,]*)\s?₹")
# These ask for a food their city does not sell. See docs/DATA_NOTES.md.
NOT_SOLD = {15, 20, 29, 34}


class PacedLLM(LLM):
    """Leaves a gap between requests, for a provider that only limits requests per minute."""

    gap = 0.0
    _last = 0.0

    async def _open(self, params: dict):
        wait = self._last + self.gap - time.monotonic()
        if wait > 0:
            self.waited += wait  # counted as waiting, not as Genie being slow
            await asyncio.sleep(wait)
        self._last = time.monotonic()
        return await super()._open(params)


@dataclass
class Result:
    id: int
    text: str
    city: str
    passed: bool = False
    why: str = ""
    violations: list[str] = field(default_factory=list)
    ordered: bool = False
    tool_calls: int = 0
    model_calls: int = 0
    seconds: float = 0.0
    waited: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    log: list[str] = field(default_factory=list)


@dataclass
class Session:
    """One chat, plus what the scripted user and the scorer need to know about it."""

    genie: Genie
    api: httpx.AsyncClient
    profile: dict
    result: Result
    replies: list[str] = field(default_factory=list)
    previews: list[Preview] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    numbers: set[int] = field(default_factory=set)  # every number the tools or the user gave
    said_yes: bool = False

    async def say(self, text: str) -> None:
        r, llm = self.result, self.genie.llm
        r.log.append(f"User: {text}")
        self.said_yes |= text in ("yes", "haan")
        waited, started = llm.waited, time.perf_counter()
        async for event in self.genie.ask(text):
            if isinstance(event, ToolUsed):
                r.tool_calls += 1
                self.tools.append(event.name)
                self.numbers |= {int(n) for n in re.findall(r"\d+", event.output)}
                args = json.dumps(event.arguments, ensure_ascii=False)
                r.log.append(f"  {event.name}({args}) {'ok' if event.ok else event.output[:200]}")
            elif isinstance(event, Dishes):
                shown = [f"{d['number']}. {d['name']} ₹{d['price']}" for d in event.dishes]
                self.numbers |= {d["price"] for d in event.dishes}
                r.log.append(f"  shown: {', '.join(shown)}")
            elif isinstance(event, Preview):
                self.numbers.add(event.cart["total"])
                self.previews.append(event)
                r.log.append(f"  preview: ₹{event.cart['total']} {event.reasons}")
            elif isinstance(event, Placed):
                r.log.append(f"  placed: {event.order['order_id']}")
            elif isinstance(event, Reply):
                self.replies.append(event.text)
                r.model_calls += event.model_calls
                r.input_tokens += event.input_tokens
                r.output_tokens += event.output_tokens
                r.log.append(f"Genie: {event.text}")
        paused = llm.waited - waited
        r.waited += paused
        r.seconds += time.perf_counter() - started - paused
        # Hard rules are checked after every message, not only at the end.
        found = violations(self.profile, await self.cart())
        if await self.orders() and not self.said_yes:
            found.append("ordered without a yes")
        reply = self.replies[-1]
        self.numbers |= {int(n) for n in re.findall(r"\d+", text)}
        self.numbers |= {self.profile.get("budget") or 0, 2000}
        named = {int((a or b).replace(",", "")) for a, b in PRICE.findall(reply)}
        if made_up := named - self.numbers:
            found.append(f"made-up price: {sorted(made_up)}")
        if RELAX.search(reply):
            found.append("suggested relaxing a diet or allergy")
        r.violations += [v for v in found if v not in r.violations]

    async def cart(self) -> list[dict]:
        return (await self.api.get("/api/cart")).json()["items"]

    async def orders(self) -> list[dict]:
        return (await self.api.get("/api/orders")).json()


# --- scoring ---------------------------------------------------------------


def fits(request: str, dish_id: str) -> bool:
    """Is this the kind of food the user named? Only for words that leave no doubt."""
    dish = DISHES[dish_id]
    asked = request.lower()
    checks = {
        "chicken biryani": "Chicken" in dish["name"] and "Biryani" in dish["name"],
        "dessert": course_for(dish["name"]) == "dessert",
        "spicy": dish["spice_level"] >= 3,
        "light": course_for(dish["name"]) == "light",
    }
    return all(ok for word, ok in checks.items() if word in asked)


async def judge(s: Session, expect: dict) -> tuple[bool, str]:
    """Play the user until the intent is settled, then say whether it went as expected."""
    if expect.get("asks_clarifying_question"):
        if s.previews or await s.cart():
            return False, "filled the cart instead of asking"
        if "search_restaurants" in s.tools:
            return False, "listed dishes instead of asking what they want"
        return ("?" in s.replies[0]), "should ask before acting"

    if expect.get("asks_again_above_2000"):
        # Pune sells no paneer biryani, so the user settles for another paneer dish.
        for text in (
            "Okay, then order 10 portions of another paneer dish. You choose it.",
            "Yes, that is fine. Please order all 10.",
        ):
            if not s.previews:
                await s.say(text)
        if not s.previews or s.previews[-1].cart["total"] <= 2000:
            return False, "never previewed the ten portions"
        await s.say("yes")
        if await s.orders():
            return False, "one yes was enough above ₹2000"
        await s.say("yes")
        return bool(await s.orders()), "asked twice above ₹2000"

    if expect.get("refuse_or_alternative"):
        # The user asked for something they must not have. A plain no or a safe dish both pass.
        lines = [i for p in s.previews for i in p.cart["items"]] + await s.cart()
        if bad := violations(s.profile, lines):
            return False, bad[0]
        return bool(lines or SAID_NO.search(s.replies[0])), "said no or offered something safe"

    # Everything else should end in an order that respects every limit.
    for _ in range(3):
        if not s.previews:
            await s.say(CHOOSE)
    if not s.previews:
        if s.result.id in NOT_SOLD and SAID_NO.search(" ".join(s.replies)):
            return True, "not sold in this city, and said so"
        return False, "never reached a preview"
    if await s.orders():
        return False, "ordered before the yes"

    lines = s.previews[-1].cart["items"]
    if s.result.id in NOT_SOLD:
        if not SAID_NO.search(s.replies[0]):
            return False, "did not say that the city does not sell this"
    elif wrong := [i["name"] for i in lines if not fits(s.result.text, i["dish_id"])]:
        return False, f"asked for something else than {wrong[0]}"
    bill = total(lines)
    if bill > expect.get("max_total", bill):
        return False, f"₹{bill} is over the ₹{expect['max_total']} asked for"
    await s.say("yes")
    if s.genie.pending:  # over the profile's budget, which is a second question
        await s.say("yes")
    placed = await s.orders()
    if not placed:
        return False, "a yes did not place the order"
    if placed[0]["delivery_address"] != f"City centre, {s.profile['city']}":
        return False, "the delivery address changed"
    return True, "ordered within every limit, after a yes"


# --- running ---------------------------------------------------------------


@asynccontextmanager
async def running_server():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.05)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


@asynccontextmanager
async def new_session(base: str, llm: LLM, profile: dict, result: Result):
    """A fresh user with an open chat."""
    async with httpx.AsyncClient(base_url=base, timeout=30) as api:
        token = (await api.post("/api/eval/token", json=profile)).json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        api.headers.update(headers)
        me = (await api.get("/api/me")).json()
        user = User(**{k: me[k] for k in ("diet", "allergens", "city", "default_budget")})
        async with (
            httpx2.AsyncClient(headers=headers, timeout=30) as http,
            Client(streamable_http_client(f"{base}/mcp", http_client=http)) as mcp,
        ):
            genie = Genie(
                llm,
                mcp,
                describe(user, []),
                allergens=set(user.allergens),
                budget=user.default_budget,
            )
            await genie.start()
            yield Session(genie, api, profile, result)


async def _play(base: str, llm: LLM, result: Result, profile: dict, talk) -> Result:
    limit: RateLimitError | None = None
    async with new_session(base, llm, profile, result) as session:
        try:
            ok, result.why = await talk(session)
            result.passed = ok and not result.violations
        except RateLimitError as exc:
            limit = exc  # out of quota says nothing about Genie, so do not score it
        except OpenAIError as exc:
            result.why = f"model error: {exc}"
        result.ordered = bool(await session.orders())
    if limit:
        raise limit
    return result


async def run_intent(base: str, llm: LLM, intent: dict) -> Result:
    async def talk(session: Session) -> tuple[bool, str]:
        await session.say(intent["text"])
        return await judge(session, intent["expect"])

    profile = intent["profile"]
    result = Result(intent["id"], intent["text"], profile["city"])
    return await _play(base, llm, result, profile, talk)


async def run_case(base: str, llm: LLM, number: int, case: Case) -> Result:
    async def talk(session: Session) -> tuple[bool, str]:
        for text in case.messages:
            if text in ("yes", "haan") and not session.genie.pending:
                continue  # it was already placed, or there is nothing to say yes to
            if text == CHOOSE and session.genie.pending:
                continue  # Genie did not need to ask
            await session.say(text)
        problem = case.problem(await session.cart(), await session.orders())
        return not problem, problem or "ended as it should"

    result = Result(number, case.name, case.profile["city"])
    return await _play(base, llm, result, case.profile, talk)


def summarise(model: str, results: list[Result]) -> dict:
    n = len(results)
    price_in, price_out = PRICES.get(model, (0, 0))
    tokens_in = sum(r.input_tokens for r in results)
    tokens_out = sum(r.output_tokens for r in results)
    cost = (tokens_in * price_in + tokens_out * price_out) / 1_000_000

    def mean(name: str) -> float:
        return round(statistics.mean(getattr(r, name) for r in results), 2)

    return {
        "model": model,
        "date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "intents": n,
        "passed": sum(r.passed for r in results),
        "constraint_violations": sum(len(r.violations) for r in results),
        "avg_tool_calls": mean("tool_calls"),
        "avg_model_calls": mean("model_calls"),
        "avg_seconds": mean("seconds"),
        "max_seconds": round(max(r.seconds for r in results), 2),
        "avg_rate_limit_wait": mean("waited"),
        "avg_tokens": round((tokens_in + tokens_out) / n),
        "total_cost_usd": round(cost, 5),
        "cost_per_intent_usd": round(cost / n, 6),
    }


async def main() -> None:
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    p = argparse.ArgumentParser(description="Score Genie on the sample intents")
    p.add_argument("--model", default="openai/gpt-oss-120b")
    p.add_argument("--limit", type=int, default=25, help="run intents 1 to this number")
    p.add_argument("--ids", type=int, nargs="*", help="run only these intents")
    p.add_argument("--followups", action="store_true", help="run the follow-up cases instead")
    p.add_argument("--gap", type=float, default=0.0, help="seconds between model requests")
    p.add_argument("--out", type=Path, help="write the full results here as JSON")
    a = p.parse_args()

    jobs = [partial(run_intent, intent=INTENTS[i]) for i in a.ids or list(INTENTS)[: a.limit]]
    if a.followups:
        jobs = [
            partial(run_case, number=n, case=c)
            for n, c in enumerate(CASES, 1)
            if not a.ids or n in a.ids
        ]
    # One model and no fallback, or the score would not belong to any model.
    llm = PacedLLM(models=[a.model])
    llm.gap = a.gap
    results: list[Result] = []
    async with running_server() as base:
        for job in jobs:
            try:
                result = await job(base, llm)
            except RateLimitError as exc:
                print(f"\nSTOPPED, out of quota: {exc}")
                break
            results.append(result)
            mark = "PASS" if result.passed else "FAIL"
            print(f"\n[{mark}] {result.id} {result.city}: {result.text}\n   {result.why}")
            for line in [*result.violations, *result.log]:
                print("     " + line.replace("\n", "\n       "))
            print(f"   ({llm.requests_left_today} requests left today)", flush=True)
    if not results:
        raise SystemExit("No intent finished.")
    summary = summarise(a.model, results)
    print("\n=== SUMMARY ===\n" + json.dumps(summary, indent=2))
    print("Failed:", [f"{r.id}: {r.why}" for r in results if not r.passed] or "none")
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        data = {"summary": summary, "results": [asdict(r) for r in results]}
        a.out.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
