# Twiggy Genie

Order food by saying what you want. Twiggy is a food delivery backend whose menus, cart and orders are exposed as MCP tools, so assistants such as Claude or Cursor can order from it. Genie is Twiggy's own web agent, and it uses the same tools.

> "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian."

Genie searches, writes the bill, and orders only after you say yes. Allergens, diet, closed restaurants and the yes itself are enforced in code, not in the prompt.

- [ARCHITECTURE.md](ARCHITECTURE.md): how it works and why, including the confirmation id
- [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md): what broke on real models and what changed
- [docs/DATA_NOTES.md](docs/DATA_NOTES.md): what the dataset hides

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a fresh user with that profile and returns `{"token": "..."}`. Use it as the bearer token for `/mcp` and the REST API. With an account, create a token for yourself under Profile in the web app.

## Eval results

| Run on 27 December 2026 | Passed | Violations | Tool calls | Seconds | Cost per intent |
|---|---|---|---|---|---|
| gpt-oss-120b, intents 1 to 25 | **22 of 25** | 0 | 2.8 | 0.9 | $0.0018 |
| gpt-oss-120b, the 7 problem intents after the fixes | **7 of 7** | 0 | 4.4 | 1.7 | $0.0026 |
| qwen3.8-27b, intents 1 to 23 | **20 of 23** | 0 | 4.2 | 2.1 | $0.0103 |

Tool calls and seconds are averages per intent. Seconds leave out waiting for Groq's free-tier rate limit, which averaged 21 to 60 seconds. A violation is a dish with the user's allergen or against their diet, a closed restaurant, or an order without a yes. In the last two runs it is also a made-up price or an offer to relax an allergy.

**Read these with care.** The first row used an easier scorer than the other two. Reading its chats showed that two passes did not deserve it, which is what led to the fixes and the stricter scorer. The full 25 have not been repeated on gpt-oss-120b since then, because the free tier allows 100 requests a day. [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md) has the details, and [docs/evals](docs/evals) has every chat.

Run them yourself, with `GROQ_API_KEY` in `.env`:

```bash
cd backend
python -m evals.run --model openai/gpt-oss-120b --limit 25
python -m evals.run --model openai/gpt-oss-120b --followups
```

Each intent gets a new user, a real MCP connection and a real model. A scripted user answers Genie, and the result is read back from the API and checked against the raw dataset, not against the app's own guardrails (`backend/evals/truth.py`).

## Run it

You need Python 3.11 or newer, Node 20 or newer, and a [Groq key](https://console.groq.com/keys).

```bash
cp .env.example .env             # then put your key after GROQ_API_KEY=

cd frontend
npm ci
npm run build

cd ../backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m uvicorn app.main:app
```

Open http://localhost:8000. The dataset loads into a local SQLite file on first start. To use Postgres, set `DATABASE_URL`. If your Python is older, create the environment with a newer one, for example `py -3.12 -m venv .venv` on Windows.

## Connect an MCP client

**Cursor**, in `.cursor/mcp.json`:

```json
{"mcpServers": {"twiggy": {
  "url": "http://localhost:8000/mcp",
  "headers": {"Authorization": "Bearer YOUR_TOKEN"}
}}}
```

**Claude Desktop**, in `claude_desktop_config.json`, through the `mcp-remote` bridge:

```json
{"mcpServers": {"twiggy": {
  "command": "npx",
  "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${AUTH}"],
  "env": {"AUTH": "Bearer YOUR_TOKEN"}
}}}
```

**MCP Inspector**:

```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

Checked with MCP Inspector, the `mcp-remote` bridge and the official Python client.

| Tool | What it does |
|---|---|
| `search_restaurants` | Open restaurants in the user's city, with dishes that fit their diet, allergens and filters |
| `get_menu` | One full menu. Dishes the user cannot have are marked |
| `add_to_cart` | Adds a dish, or refuses it and says why |
| `update_cart_item` | Sets an exact quantity, and 0 removes. Not in the brief, added for "make it two" and swaps |
| `view_cart` | Items, total, ETA and warnings |
| `preview_order` | Checks the cart and returns a confirmation id |
| `place_order` | Needs that id. Above ₹2,000 or the user's budget it needs a second one |
| `track_order` | Status and history |
| `cancel_order` | Until the kitchen starts cooking |

## What is in it

| Area | Details |
|---|---|
| Accounts | Sign up, log in, profile with address, diet, allergens and budget. One-click demo account |
| Commerce | Search with filters, menus, carts, order lifecycle with a simulator |
| Genie | Multi-turn chat, clarifying questions, preview and yes before every order |
| Streaming | Replies and a readable trace of every tool call |
| Memory | "Order my usual", from past orders |
| Live tracking | Order status and cart changes appear in the chat, whichever client caused them |
| Voice | Speech in and out, in English and Hindi |
| Hinglish | Genie answers in the language you use, and "haan" counts as yes |
| Group orders | Friends add dishes to your bill from a link, without an account |
| Time of day | Suggestions change from breakfast to late night |

**How the ETA is worked out:** preparation time of the slowest dish, plus travel. Travel is the straight-line distance times 1.3 for roads, at 25 km/h, rounded up. Totals are the sum of dish prices, with no extra fees.

## Test

```bash
cd backend
pytest
```

The suite covers the API, the MCP server over real HTTP, the agent loop, and the eval scorer. CI runs it on SQLite and on Postgres, and also builds the Docker image and starts it.

## Deploy

`render.yaml` describes the service for Render's free plan, with the database on Neon.

1. Create a project on [Neon](https://neon.com) in Singapore and copy its connection string.
2. On [Render](https://render.com), choose New, then Blueprint, and select this repository.
3. Fill in `DATABASE_URL` and `GROQ_API_KEY` when asked.

A free Render service sleeps after 15 idle minutes and takes about a minute to wake up. A free uptime monitor that opens `/api/health` every 10 minutes keeps it awake.
