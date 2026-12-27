#!/usr/bin/env python3
"""Real model, pretend restaurants: does a spoken food order go right, and does nothing else go to food?

  python3 scripts/food_eval.py talk     # a whole order, turn by turn
  python3 scripts/food_eval.py route    # chat hands over food orders, and only those
Uses KV slot 4 (the food agent's). Run it while nobody talks to the robot. Orders nothing.
"""
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src/langrobo_core"), str(ROOT / "src/langrobo_core/tests")]
os.environ.update(LANGROBO_FOOD="1", LANGROBO_FOOD_ORDERS="1", LANGROBO_FOLLOW="1", LANGROBO_STATE_DIR=tempfile.mkdtemp(),
                  LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false", LANGROBO_INTENT_ROUTING="off")

from langchain_core.messages import HumanMessage             # noqa: E402
from food_fakes import FakeFood                              # noqa: E402
from langrobo_core.bridges.stub import StubBridge            # noqa: E402
from langrobo_core.food import tools as food                 # noqa: E402
from langrobo_core.graph.build import build_graph            # noqa: E402
from langrobo_core.registry import SPECS                     # noqa: E402
from langrobo_core.services import llm                       # noqa: E402
from langrobo_core.tools import _bridge                      # noqa: E402

URL = os.environ.get("LANGROBO_EVAL_URL", "http://singireddys-mac-mini.local:8080/v1")
llm.configure("llamacpp", "default", URL, "none", 300, {a: {"slot": 4} for a in SPECS}, streaming=False, slot=4)
_bridge.init(StubBridge({"hall": (2.0, 0.0, 0.0)}))
shop = FakeFood()
food._session = food.Session(shop)            # in place of Swiggy: nothing leaves the house
T = "[Time now: 7:30 PM, say: half past seven in the evening] "


def talk():
    graph, history, agent = build_graph(), [], "food"
    for text in ("I want to order a chicken biryani", "The first one", "Full", "That's all", "Yeah", "confirm order",
                 "Where is my order?"):
        t0, n = time.time(), len(history) + 1
        out = graph.invoke({"messages": history + [HumanMessage(T + text)], "active_agent": agent, "channel": "voice"})
        history, agent = out["messages"], out["active_agent"]
        calls = [(c["name"], {k: v for k, v in c["args"].items()}) for m in history[n:] for c in getattr(m, "tool_calls", None) or []]
        print(f"{time.time() - t0:5.1f}s [{agent}] {text!r}\n        {calls}\n        -> {history[-1].content!r}  (orders placed: {len(shop.placed)})", flush=True)


def route():
    from langrobo_core.agents.factory import build_agent
    node, _ = build_agent(SPECS["chat"])
    node({"messages": [HumanMessage(T + "hello")]})
    right = 0
    cases = [(t, True) for t in ("Order a pizza", "I'm hungry, get me some biryani from a restaurant", "Where is my food order?",
                                 "Can you order dinner for us?")] + \
            [(t, False) for t in ("How do I make biryani?", "Add rice to the shopping list", "What should I cook for dinner?",
                                  "Remind me to eat at nine", "Play some music", "Tell Amma dinner is ready",
                                  "What is the capital of Telangana?", "Go to the kitchen", "Is there food on the table?")]
    for text, want in cases:
        t0 = time.time()
        m = node({"messages": [HumanMessage(T + text)]})["messages"][-1]
        got = [(c["name"], c["args"].get("next_agent", "")) for c in m.tool_calls]
        ok = (("handover", "food") in got) == want
        right += ok
        print(f"{'PASS' if ok else 'FAIL'} {time.time() - t0:4.1f}s {text!r} -> {got or m.content[:70]!r}", flush=True)
    print(f"ROUTE {right}/{len(cases)}")


if __name__ == "__main__":
    {"talk": talk, "route": route}[sys.argv[1] if len(sys.argv) > 1 else "talk"]()
