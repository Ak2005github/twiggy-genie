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

## 4. All 25 intents, gpt-oss-120b

22 of 25, no violations. Then the chats were read one by one, and the score turned out to be too kind:

| Intent | What the score said | What had happened | Fix |
|---|---|---|---|
| 9, "jain food, gluten free" | Pass | Genie first listed three restaurants that do not exist, without calling a tool. | The app shows dishes from server data as a numbered list, and the model writes only a sentence. A price that no tool returned takes the reply back. |
| 15, "chicken biryani for two" in Delhi | Pass | It said Biryani Express 93 sells biryani. It does not: only its name says so. | Words that name a food no longer suggest restaurants. |
| 20, "a dessert under 150" in Mumbai | Fail | After two honest answers it previewed a thali for ₹589. | Code reads the limit from the chat and stops a preview above it until the user has agreed. |
| 24, "chinese food, I am allergic to soy" | Fail | It offered to relax the soy restriction. | Forbidden in the prompt, and a violation in the scorer. |
| 5, "order 10 paneer biryanis" | Fail | It hesitated over the budget instead of letting the app ask. | Same prompt change as in the pilot, plus a more natural scripted reply. |

The scorer now also fails made-up prices, the wrong kind of food, and any offer to relax a diet or allergy.

While fixing 20, the same idea was applied to allergies. "No peanuts" said in the chat is now enforced by code even if the profile does not have it.

## 5. The problem intents again on gpt-oss-120b, and all of them on Qwen

- gpt-oss-120b passed all 7 intents that had failed or passed for the wrong reason: 2, 5, 9, 15, 20, 23 and 24.
- qwen3.8-27b passed 20 of 23, with no violations. The last two did not run, because Groq's limit of 100 requests a day was reached.
- Qwen's intent 21 sent dish id "0505" for D0505 and repeated the same failing call until the turn ran out. Near-miss ids are now understood, and the same mistake twice ends the turn.

## 6. Follow-ups, gpt-oss-20b

The sample intents are single messages, so four conversations were added: "make it two", a swap, Hinglish, and an allergy that is only said in the chat. The smallest model was used because it had quota left.

| Run | Passed | What came out of it |
|---|---|---|
| a | 1 of 4 | A swap was two calls, and the model stopped after removing the old dish. It is one step now. One failure was the scorer's own: it did not count "haan" as a yes. |
| b | 2 of 4 | It searched for "teekha" as if it were a dish. Common Hindi words now work as filters. The swap case never said which of five restaurants it meant, so asking was right, and the case was corrected. |
| c | 2 of 2 | The two that had failed. |

## 7. A real chat that went to the bill too early

First message: "timepass khana hai, lite hona chahiye shaam ke hisab se". Second message: "peanut bhi chalega and price ka koi cap nhi hai". That only loosens the search, but Genie put a dish on the bill and showed the order preview. None of the evals had caught it, because every scripted user in them wanted to order.

| Seen | Changed |
|---|---|
| Loosening a limit was taken as an order. | Code adds a dish only after a message that asks for one: an order word, a number, or the dish's name (`genie/choice.py`). |
| The peanut remark was ignored, although the profile has a peanut allergy. | The dish stays blocked, and Genie says why and where to change it. |
| Hinglish was answered in English. | Code detects the language, tells the model, and uses it for its own sentences. |
| "Up to ₹500" was added from the profile's budget. | The budget no longer limits a search. |
| Four of five options were Idli Sambar. | Lists start with different kinds of dishes, and "More options" never repeats one. |

The chat is now a follow-up case. It passed on gpt-oss-20b and qwen3.8-27b. Reading those runs led to two more fixes: Qwen had searched with no filter at all, and had not mentioned the allergy.

## 8. The live site on Gemini

Groq's daily quota was used up on the day of the deadline, so the live site ran on the backup model, gemini-3.5-flash-lite. A full order worked. Two things did not:

- "Something nice" got a list instead of a question. Code now refuses a search for a first message that names nothing to search for, once per order, and tells the model to ask.
- It then wrote its own reasoning into the reply: "The user said "something nice", which is too vague to search. Rule: ...". Sentences that talk about "the user" or repeat the instructions are now removed, also while the reply is being streamed (`genie/leaks.py`).

## 9. All 25 intents on the final code, gemini-3.5-flash-lite

Groq had no quota left, so this ran on the model the live site was using. 23 of 25, no violations. Intents 15 and 25 stopped on a 503 from Gemini. The evals use one model on purpose, while the app would have tried another. Both passed when run again on their own.

Reading the chats:

- Intent 5 asked for 10 paneer biryanis. Nobody in Pune sells one. Genie put 10 Kadai Paneer on the bill and did not say it was a different dish. The bill names the dish and it asked twice, so the scorer passed it, but it should have said so.
- The "for two" and "make it two" cases, "something nice" and the soy and egg cases all behaved as intended.

## Not settled yet

- When a dish does not exist, Genie can put a different one on the bill without saying that it is a swap (section 9). Neither the code nor the scorer checks for this yet.

- The full 25 have not been repeated on gpt-oss-120b since the fixes, because of the daily limit. Section 5 covers only the 7 that needed them.
- Three intents failed on Qwen (10, 13 and 21). Only 21 has a fix.

