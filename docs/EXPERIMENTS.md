# Experiments

What was tried on a real model, what broke, and what changed because of it. Each run can be repeated with the commands in `backend/evals/plan.txt`.

## 1. First chats in the terminal, gpt-oss-120b

| Seen | Changed |
|---|---|
| "Order from Spice House 7" ended in "I can't find that ID". | A restaurant that is not found returns similar names, and Genie asks which one. |
| "Add the first one" went straight to an order preview. | Adding and ordering are now separate in the prompt. |
| "Dosa Junction" was shown without its number. Bengaluru has Dosa Junction 7 and 97. | Names are written in full. |
| Five messages waited 51 seconds in total for the 8,000 tokens a minute limit. | Old search results leave the history, and a second model answers while the first is limited. |

## 2. First eval run, gpt-oss-20b

It stopped at the first intent. When a model writes a broken tool call, Groq reports it inside a stream that has already started with a 200, and the retry only looked for a 400. The retry now covers both.

## 3. Eval pilot, gpt-oss-20b, intents 1 to 13

Passed 6 of 13, with no diet, allergen, closed-restaurant or unconfirmed-order violation. The guardrails held with a weak model. The failures were about getting the job done:

| Intents | Cause | Fix |
|---|---|---|
| 1, 2, 7, 8, 13 | The model writes invalid JSON when it calls a tool that has no parameters, which `preview_order` is. Three tries in a row failed. | Genie shows such tools with one placeholder parameter. `add_to_cart` also got an `order_now` flag, after which code calls `preview_order`. That saves a model call per order too. |
| 2 | It searched for the text "Jain" and was told Mumbai has nothing. | "jain", "veg", "spicy" and "mild" in a query now work as filters, for every MCP client. |
| 9 | It turned down valid Jain dishes, because nothing said they had been checked. | Results state that every dish fits the user's diet and allergies. |
| 5 | It refused ten portions because of the profile's budget, and added a spice limit nobody asked for. | The prompt says the budget is a guide and forbids invented limits. |

Intent 4, "something nice", passed by listing dishes and asking which one. That is not a clarifying question, so the scorer was made stricter: searching first now fails.
