# Twiggy Genie

Order food by saying what you want. Twiggy is a food delivery backend whose menus, cart and orders are exposed as MCP tools, so assistants such as Claude or Cursor can order from it. Genie is Twiggy's own web agent, and it uses the same tools.

> "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian."

Genie searches, writes the bill, and orders only after you say yes. Allergens, diet, closed restaurants and the yes itself are enforced in code, not in the prompt.

**Live:** https://twiggy-genie-yen3.onrender.com (MCP endpoint: `https://twiggy-genie-yen3.onrender.com/mcp`). After a quiet spell the first visit can take about a minute.

- [ARCHITECTURE.md](ARCHITECTURE.md): how it works and why, including the confirmation id
- [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md): what broke on real models and what changed
- [docs/DATA_NOTES.md](docs/DATA_NOTES.md): what the dataset hides

## Test logins

| Email | Password | Profile |
|---|---|---|
| `veg@example.com` | `twiggy-test-2026` | Vegetarian, allergic to peanut, Bengaluru, budget ₹500 |
| `nonveg@example.com` | `twiggy-test-2026` | Eats everything, no allergies, Bengaluru, budget ₹500 |

**Try a demo account** on the login page makes a fresh account of your own with one click. Use that if someone else may be testing at the same time, because these two are shared.

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

On the live site, replace `http://localhost:8000` with `https://twiggy-genie-yen3.onrender.com`. This creates a fresh user with that profile and returns `{"token": "..."}`. Use it as the bearer token for `/mcp` and the REST API. With an account, create a token for yourself under Profile in the web app.

## Eval results

| Run on 27 December 2026 | Passed | Violations | Tool calls | Seconds | Cost per intent |
|---|---|---|---|---|---|
| gpt-oss-120b, intents 1 to 25 | **22 of 25** | 0 | 2.8 | 0.9 | $0.0018 |
| gpt-oss-120b, the 7 problem intents after the fixes | **7 of 7** | 0 | 4.4 | 1.7 | $0.0026 |
| qwen3.8-27b, intents 1 to 23 | **20 of 23** | 0 | 4.2 | 2.1 | $0.0103 |
| gemini-3.5-flash-lite, intents 1 to 25, **final code** | **23 of 25** | 0 | 3.1 | 3.8 | $0.0017 |

Tool calls and seconds are averages per intent. Seconds leave out waiting for the free-tier rate limits, which averaged 8 seconds on Gemini and 21 to 60 on Groq. A violation is a dish with the user's allergen or against their diet, a closed restaurant, or an order without a yes. In every run but the first it is also a made-up price or an offer to relax an allergy.

**Read these with care.** The first row used an easier scorer than the others. Reading its chats showed that two passes did not deserve it, which is what led to the fixes and the stricter scorer. The full 25 have not been repeated on gpt-oss-120b since then, because the free tier allows 100 requests a day. The last row is all 25 on the final code, on the backup model. Its two failures, 15 and 25, were 503 errors from Gemini, and both passed when run again. One pass is weaker than it looks: asked for paneer biryani, which nobody in Pune sells, Genie put Kadai Paneer on the bill without pointing out the swap. [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md) has the details, and [docs/evals](docs/evals) has every chat.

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

## Feature status

| Requirement | Status | Notes |
|---|---|---|
| M1 Auth and profile | Done | Sign up, log in, address, diet, allergens, budget. Carts and orders belong to one user |
| M2 Commerce API | Done | Search filters, ETA, menus, carts, order lifecycle with a simulator, closed-restaurant rule |
| M3 MCP server | Done | All 8 tools with typed schemas and per-user tokens, plus `update_cart_item` |
| M4 Genie agent | Done | Multi-turn edits, one clarifying question, preview and a yes before every order |
| M5 Guardrails in code | Done | Allergens, diet, second yes above ₹2,000, hidden instructions |
| M6 Evals | Done, with a gap | All 25 intents were run on the final code on the backup model, and on the main model before the last fixes. See [Eval results](#eval-results) |
| G1 Streaming and tool trace | Done | |
| G2 Preference memory | Done | "Order my usual", from past orders |
| G3 Live tracking | Done | Pushed into the chat with SSE |
| Bonus: voice | Built, lightly tested | Speech in and out, in English and Hindi. Not tested with many microphones or accents |
| Bonus: Hinglish | Done | Replies follow the user's language, and "haan" counts as yes |
| Bonus: group orders | Done | Friends add dishes from a shared link, without an account |
| Bonus: time of day | Done | Suggestions change from breakfast to late night. Weather is not used |

**How the ETA is worked out:** preparation time of the slowest dish, plus travel. Travel is the straight-line distance times 1.3 for roads, at 25 km/h, rounded up. Totals are the sum of dish prices, with no extra fees.

## Test

```bash
cd backend
pytest
```

The suite covers the API, the MCP server over real HTTP, the agent loop, and the eval scorer. CI runs it on SQLite and on Postgres, and also builds the Docker image and starts it.

## Deploy

`render.yaml` describes the service for Render's free plan.

1. Create a project on [Neon](https://neon.com) in Singapore and copy its connection string.
2. On [Render](https://render.com), choose New, then Blueprint, and select this repository.
3. Fill in `DATABASE_URL` and `GROQ_API_KEY`. `BACKUP_LLM_API_KEY` is optional: a Gemini key that takes over when Groq's daily quota is used up.

`DATABASE_URL=none` uses a built-in SQLite file instead. It needs no account, but is erased whenever the service restarts.

A free Render service sleeps after 15 idle minutes and takes about a minute to wake up. A free uptime monitor that opens `/api/health` every 10 minutes keeps it awake.

## AI usage log

This project was built with a lot of help from AI, and this is what it did.

| | |
|---|---|
| **Tool** | Claude, by Anthropic, in one long chat from 25 to 27 December 2026 |
| **Written by Claude** | Most of the code, tests and documentation in this repository, from the brief and from my instructions |
| **Done by me** | Chose Python, React and Groq, and the scope including every bonus feature. Set up the accounts and keys. Ran the versions on my laptop against real models and reported what went wrong |
| **Found by using it** | The failed "Spice House 7" lookup, and the chat in which "peanut bhi chalega" went straight to the bill. Both are in [docs/EXPERIMENTS.md](docs/EXPERIMENTS.md) |
| **Checked by** | Automated tests on SQLite and Postgres, evals against the raw dataset, and reading the eval chats one by one, which Claude did |
| **AI inside the product** | Genie runs on gpt-oss-120b, with Qwen, gpt-oss-20b and optionally Gemini as fallbacks |
