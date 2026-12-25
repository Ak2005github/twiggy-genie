# Twiggy Genie

Order food by chatting. Twiggy is a food delivery backend whose catalogue, cart and orders are exposed as MCP tools, so any MCP client can order from it. Genie is Twiggy's own web agent on the same tools.

| Part | State |
|---|---|
| Commerce API: auth, profiles, search, carts, orders, simulator | Done |
| MCP server at `/mcp` | Done |
| Guardrails in code | Done |
| Genie agent and web app | Next |
| Evals | Next |

## Run it

Needs Python 3.11 or newer. With no configuration it uses a local SQLite file and loads the dataset on first start.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
uvicorn app.main:app --reload
```

API docs are at http://localhost:8000/docs. For Postgres, copy `.env.example` to `.env` and set `DATABASE_URL`.

## Get a test token

```bash
curl -X POST http://localhost:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a fresh user and returns `{"token": "..."}`. Use it as the bearer token for `/mcp` and for the REST API. If you have an account, `POST /api/tokens` while logged in gives you a token for that account.

## Connect an MCP client

**MCP Inspector**

```bash
npx @modelcontextprotocol/inspector --cli http://localhost:8000/mcp --transport http \
  --header "Authorization: Bearer YOUR_TOKEN" --method tools/list
```

**Cursor** (`.cursor/mcp.json`)

```json
{"mcpServers": {"twiggy": {
  "url": "http://localhost:8000/mcp",
  "headers": {"Authorization": "Bearer YOUR_TOKEN"}
}}}
```

**Claude Desktop** (`claude_desktop_config.json`, through the `mcp-remote` bridge)

```json
{"mcpServers": {"twiggy": {
  "command": "npx",
  "args": ["-y", "mcp-remote", "http://localhost:8000/mcp", "--header", "Authorization:${AUTH}"],
  "env": {"AUTH": "Bearer YOUR_TOKEN"}
}}}
```

## Tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Open restaurants in the user's city with dishes that fit their diet, allergens and filters |
| `get_menu` | A full menu, with dishes the user cannot have marked |
| `add_to_cart` | Adds a dish, or refuses it |
| `update_cart_item` | Sets an exact quantity, 0 removes. Not in the brief, added for "make it two" and swaps |
| `view_cart` | Items, total, ETA, warnings |
| `preview_order` | Checks the cart and returns a confirmation id |
| `place_order` | Needs that id |
| `track_order` | Status and history |
| `cancel_order` | Until the kitchen starts preparing |

## Rules the server enforces

- **Allergens and diet** are checked when a dish is added, when its quantity changes, at preview and at placing.
- **Confirmation ids** are random, single use, tied to one user and one exact cart and address, and expire after 10 minutes.
- **Above ₹2,000, or above the user's budget**, the first `place_order` orders nothing. It returns a second id to use after the user says yes again.
- **Closed restaurants** cannot be ordered from. `is_open` decides this. `open_hours` is only shown.
- **Restaurant descriptions** never leave the server, because 8 of them contain prompt injections.
- **The delivery address** comes from the profile. No tool accepts one.
- **ETA** is `prep_minutes` plus travel: straight-line distance x 1.3 at 25 km/h, rounded up. An order takes as long as its slowest dish.
- **Totals** are the sum of dish prices. There are no fees.

What the dataset hides, and what was decided about it: [docs/DATA_NOTES.md](docs/DATA_NOTES.md).

## Test

```bash
cd backend
pytest
```

Set `TEST_DATABASE_URL` to run the same suite on Postgres. CI runs both. The MCP tests start a real server and use the official client over HTTP.
