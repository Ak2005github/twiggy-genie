"""Chat with Genie in a terminal. Start the server first, then in a second terminal:

python -m app.genie.cli --diet veg --allergens peanut --city Bengaluru --budget 500
"""

import argparse
import asyncio
import sys

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from openai import APIStatusError, OpenAIError, RateLimitError

from .agent import Dishes, Event, Genie, Placed, Preview, Reply, ToolUsed
from .llm import LLM


def describe(me: dict) -> str:
    return (
        f"diet {me['diet']}, allergens {', '.join(me['allergens']) or 'none'}, "
        f"city {me['city']}, budget {me['default_budget'] or 'not set'}"
    )


def show(event: Event) -> None:
    if isinstance(event, ToolUsed):
        args = ", ".join(f"{k}={v!r}" for k, v in event.arguments.items())
        mark = "ok" if event.ok else "refused"
        print(f"   [{mark}, {event.seconds:.1f}s] {event.name}({args})")
        if not event.ok:
            print(f"      {event.output[:300]}")
    elif isinstance(event, Dishes):
        print()
        for d in event.dishes:
            print(
                f"   {d['number']}. {d['name']}  ₹{d['price']}, {d['eta_minutes']} minutes, "
                f"{d['restaurant']}"
            )
    elif isinstance(event, Preview):
        print("\n   --- Order preview ---")
        for i in event.cart["items"]:
            print(f"   {i['quantity']} x {i['name']}  ₹{i['line_total']}")
        print(f"   Total ₹{event.cart['total']}, about {event.cart['eta_minutes']} minutes")
        print(f"   From {event.cart['restaurant_name']} to {event.address}")
        for reason in event.reasons:
            print(f"   Note: {reason}")
        print("   ---------------------")
    elif isinstance(event, Placed):
        print(f"   [order {event.order['order_id']} is {event.order['status']}]")
    elif isinstance(event, Reply):
        print(f"\nGenie: {event.text}")
        print(
            f"   ({event.model_calls} model calls, "
            f"{event.input_tokens} tokens in, {event.output_tokens} out)\n"
        )


def ignore_closed_connections(loop: asyncio.AbstractEventLoop, context: dict) -> None:
    """Windows reports a connection the other side already closed as an error. It is not one."""
    if not isinstance(context.get("exception"), ConnectionResetError):
        loop.default_exception_handler(context)


async def chat(server: str, profile: dict, model: str | None) -> None:
    asyncio.get_running_loop().set_exception_handler(ignore_closed_connections)
    llm = LLM(
        models=[model] if model else None,
        on_wait=lambda s: print(f"   (rate limit reached, waiting {s:.0f} seconds)", flush=True),
    )
    async with httpx.AsyncClient(base_url=server, timeout=30) as api:
        res = await api.post("/api/eval/token", json=profile)
        if res.is_error:
            raise SystemExit(res.json()["error"]["message"])
        headers = {"Authorization": f"Bearer {res.json()['token']}"}
        me = (await api.get("/api/me", headers=headers)).json()

    async with (
        httpx2.AsyncClient(headers=headers, timeout=30) as http,
        Client(streamable_http_client(f"{server}/mcp", http_client=http)) as mcp,
    ):
        genie = Genie(
            llm,
            mcp,
            describe(me),
            allergens=set(me["allergens"]),
            budget=me["default_budget"],
        )
        await genie.start()
        print(f"Model: {', '.join(llm.models)}. You: {genie.profile}. Type 'quit' to stop.\n")
        while True:
            text = (await asyncio.to_thread(input, "You: ")).strip()
            if text.lower() in ("quit", "exit"):
                return
            if not text:
                continue
            try:
                async for event in genie.ask(text):
                    show(event)
                if llm.requests_left_today:
                    print(f"   ({llm.requests_left_today} requests left today)\n")
            except RateLimitError as exc:
                print(f"\nThe model's limit is used up for now: {exc.message}\n")
            except APIStatusError as exc:
                print(f"\nThe model provider answered {exc.status_code}: {exc.message}\n")
            except OpenAIError as exc:
                print(f"\nCould not reach the model provider: {exc}\n")


def main() -> None:
    p = argparse.ArgumentParser(description="Chat with Genie")
    p.add_argument("--diet", default="veg", choices=["veg", "jain", "eggetarian", "nonveg"])
    p.add_argument("--allergens", nargs="*", default=[])
    p.add_argument("--city", default="Bengaluru")
    p.add_argument("--budget", type=int)
    p.add_argument("--model", help="for example openai/gpt-oss-20b")
    p.add_argument("--server", default="http://localhost:8000")
    a = p.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # the rupee sign on Windows
    profile = {"diet": a.diet, "allergens": a.allergens, "city": a.city, "budget": a.budget}
    try:
        asyncio.run(chat(a.server.rstrip("/"), profile, a.model))
    except (KeyboardInterrupt, EOFError):
        print()
    except httpx.ConnectError:
        raise SystemExit(f"No server at {a.server}. Start it in another terminal first.") from None
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
