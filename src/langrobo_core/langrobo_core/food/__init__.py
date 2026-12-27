"""Food ordering -- an OPTIONAL agent. Off (default) = the brain is exactly as without it.

  base.py     the plain types and the FoodProvider contract (any delivery company)
  swiggy.py   the one file that knows Swiggy
  gate.py     who may order, and what counts as "yes" -- code, not prompt
  tools.py    the few small tools the model sees
  agent.py    the agent's AgentSpec, prompt and routing copy

LANGROBO_FOOD=1          adds the agent (agent_ids.OPTIONAL).
LANGROBO_FOOD_ORDERS=1   real orders. Without it everything works up to the last
                         step, which says it was only practice.
Another company = a new FoodProvider in PROVIDERS (tools.py). Another errand
agent (groceries, tickets) = a package like this one + one line in OPTIONAL.
"""
