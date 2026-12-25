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

from .agent import Genie, Reply, ToolUsed
from .llm import LLM


def describe(me: dict) -> str:
    return (
        f"diet {me['diet']}, allergens {', '.join(me['allergens']) or 'none'}, "
        f"city {me['city']}, budget {me['default_budget'] or 'not set'}"
    )


def show(event: ToolUsed | Reply) -> None:
    if isinstance(event, ToolUsed):
        args = ", ".join(f"{k}={v!r}" for k, v in event.arguments.items())
        mark = "ok" if event.ok else "refused"
        print(f"   [{mark}, {event.seconds:.1f}s] {event.name}({args})")
        if not event.ok:
            print(f"      {event.output[:200]}")
    else:
        print(f"\nGenie: {event.text}")
        print(
            f"   ({event.model_calls} model calls, "
            f"{event.input_tokens} tokens in, {event.output_tokens} out)\n"
        )


async def chat(server: str, profile: dict, model: str | None) -> None:
    llm = LLM(model=model)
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
        genie = Genie(llm, mcp, describe(me))
        await genie.start()
        print(f"Model: {llm.model}. You: {genie.profile}. Type 'quit' to stop.\n")
        while True:
            text = (await asyncio.to_thread(input, "You: ")).strip()
            if text.lower() in ("quit", "exit"):
                return
            if not text:
                continue
            try:
                async for event in genie.ask(text):
                    show(event)
            except RateLimitError as exc:
                wait = exc.response.headers.get("retry-after", "a few")
                print(f"\nThe model's rate limit is reached. Try again in {wait} seconds.\n")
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
