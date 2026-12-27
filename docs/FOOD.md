# Food ordering (optional agent, 2026-12-26)

Off by default: without `LANGROBO_FOOD=1` the agents, prompts and handover list are the same as without it.

| Switch (`.env`) | Meaning |
|---|---|
| `LANGROBO_FOOD=1` | the `food` agent exists (KV slot 4) |
| `LANGROBO_FOOD_ORDERS=1` | REAL orders. Without it the last step says it was only practice |
| `LANGROBO_FOOD_MAX_RUPEES` | your own limit per order (never above Swiggy's 1000) |

Login: `scripts/swiggy_login.py` (phone + OTP in your browser). The brain renews it by itself.

| File in `src/langrobo_core/langrobo_core/food/` | Job |
|---|---|
| `base.py` | plain types + the `FoodProvider` contract |
| `swiggy.py` | the only file that knows Swiggy |
| `gate.py` | when an order may be placed: code, not prompt |
| `tools.py` | the six tools the model sees |
| `agent.py` | prompt, routing copy, AgentSpec |

An order is placed only when: the owner asks, the words were said to the robot, the real cart was read out in an
EARLIER turn (< 10 min), the user says "confirm order" ("yes" is not enough), nothing changed since, the total is
within the limit and cash on delivery is offered. It is sent once; with no clear answer it is never repeated.
It can also be confirmed or cancelled on the screen or with a Telegram button (owner only); the first answer wins.
See `docs/SCREEN.md`.

**Another food company:** a class with the `FoodProvider` methods + one line in `PROVIDERS` (`tools.py`).
**Another agent (groceries, tickets):** a package `<name>/agent.py` with `spec` and `CHAT_ROUTE` + one line in
`agent_ids.OPTIONAL` + a free KV slot (all 5 are taken with food on: the Mac needs `--parallel 6`).

Tests: `tests/test_food.py`. Real model, pretend shop: `scripts/food_eval.py talk|route`.
Not checked yet: the `cartItems` option names (`group_id`, `variation_id`), which their page does not spell out.

## Swiggy status (2026-12-26): login works, every call refused
The owner's phone + OTP login succeeds (`~/.langrobo/swiggy.json`, 0600, renewed by itself), but every call to
`/food`, `/im`, `/dineout` and `/scenes` returns **403 with an HTML "temporary glitch" page**; missing, malformed
or expired tokens get a proper 401. Same with Swiggy's own Python SDK example and its own OAuth login (resource
param), a renewed token, all three scopes, home broadband and mobile data. The same account works in Swiggy's
ChatGPT plugin. So it is on Swiggy's side for local clients: written to builders@swiggy.in (redirect
`http://localhost:8976/callback`). The brain says "Swiggy knows the login but does not let this robot in yet".
**When they allow it:** a read-only check first (addresses, a search, the cart), real orders still off.

The developer agreement (9 Jul 2026, one year) asks: no other food / quick-commerce provider for the same purpose
during it (so do not add one to `PROVIDERS` without asking Swiggy), and "Powered by Swiggy" wherever their content
is shown (the screen's food cards do; their logo is not added yet).

Measured with the real model and a pretend shop: a whole order by voice works, and chat hands food requests to the
agent 13/13 with none of 9 lookalikes ("how do I make biryani?", "add rice to the shopping list"). The full brain
eval with food on: 83/86 (85/86 without). The difference is the word "Everyone" alone, which the model gets wrong
with food off too (a coin toss): `addressing.may_stay_silent` now makes sure a turn said after "Hey Kino" is never
answered with silence.
