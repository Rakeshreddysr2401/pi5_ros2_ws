"""Plain talk that lands in navigate is answered by chat (2026-12-24, "Hello Kino" -> "direction and distance")."""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from langrobo_core.agents.factory import _MOTION_CLARIFICATION
from langrobo_core.graph import build

OFFER = "Do you want me to try going to the helmet again?"


def _run(monkeypatch, said, nearest, reply=_MOTION_CLARIFICATION, counts=None, agent="navigate", calls=()):
    monkeypatch.setattr(build, "_intent_nearest", lambda t: nearest)
    state = {"messages": [HumanMessage(content="[Time now: 1:56 PM] [Telegram from X] " + said)],
             "agent_run_counts": counts or {"navigate": 1}}
    out = {"messages": [AIMessage(content=reply, tool_calls=list(calls))]}
    return build._talk_backstop(agent, state, out)


@pytest.mark.parametrize("said, nearest", [("Hello Kino", "abstain"), ("thank you", "chat")])
def test_talk_goes_to_chat(monkeypatch, said, nearest):
    assert _run(monkeypatch, said, nearest).goto == "chat"


@pytest.mark.parametrize("said, nearest, reply", [
    ("go near the helmet", "chat", _MOTION_CLARIFICATION),       # movement in words
    ("Go here to help me", "navigate", OFFER),                    # movement by meaning
    ("Helmet", "chat", OFFER),                                    # names the trip just offered
    ("Hello Kino", None, _MOTION_CLARIFICATION),                  # no intent model: as before
    ("Hello Kino", "chat", "Turning now."),                       # not the stock question
])
def test_everything_else_stays_with_navigate(monkeypatch, said, nearest, reply):
    assert _run(monkeypatch, said, nearest, reply) is None


def test_never_bounces_and_never_replaces_a_tool_call(monkeypatch):
    assert _run(monkeypatch, "Hello Kino", "chat", counts={"chat": 1, "navigate": 1}) is None
    call = {"name": "move_robot", "args": {}, "id": "1"}
    assert _run(monkeypatch, "Hello Kino", "chat", calls=[call]) is None
