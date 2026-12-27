"""ask_user: the turn pauses on a LangGraph interrupt and the answer resumes it."""

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command

from langrobo_core.screen import ui
from langrobo_core.tools import ask


def graph(calls):
    """A pretend agent: first the given tool calls, then it repeats the last tool result."""
    def agent(s):
        if isinstance(s["messages"][-1], HumanMessage):
            return {"messages": [AIMessage("Let me ask.", tool_calls=calls)]}
        return {"messages": [AIMessage("ok: " + s["messages"][-1].content)]}
    g = StateGraph(MessagesState)
    g.add_node("agent", agent)
    g.add_node("tools", ToolNode([ask.ask_user, double]))
    g.add_edge(START, "agent")
    g.add_conditional_edges("agent", lambda s: "tools" if s["messages"][-1].tool_calls else END)
    g.add_edge("tools", "agent")
    return g.compile(checkpointer=InMemorySaver())


RAN = []


from langchain_core.tools import tool  # noqa: E402


@tool
def double(n: int) -> int:
    """n twice"""
    RAN.append(n)
    return 2 * n


def call(name, i="c1", **args):
    return {"name": name, "args": args, "id": i}


def run(g, w, what, thread):
    out = None
    for out in g.stream(what, w.config(thread), stream_mode="values", durability="exit"):
        pass
    return out


def test_the_turn_pauses_and_the_answer_resumes_it():
    g = graph([call("ask_user", question="  Which   pizza? ", options=["Margherita", "Pepperoni", "Pepperoni", ""])])
    w = ask.Waiting(g)
    t = w.new_thread()
    out = run(g, w, {"messages": [HumanMessage("order a pizza")]}, t)
    assert "__interrupt__" in out
    q = w.paused(t, "voice")
    assert (q.question, q.options, q.seen) == ("Which pizza?", ["Margherita", "Pepperoni"], 2)
    assert w.take("telegram", 5) is None and w.now() is q            # not for another channel
    assert w.take("voice") is q and w.now() is None
    out = run(g, w, Command(resume=ask.answer("the second one", "screen")), t)
    assert out["messages"][-1].content.startswith('ok: The person answered (tapped on the screen): "the second one"')
    assert [type(m) for m in out["messages"]] == [HumanMessage, AIMessage, ToolMessage, AIMessage]
    assert w.paused(t, "voice") is None
    w.finish(t)
    assert not g.checkpointer.storage


def test_not_beside_another_tool_so_nothing_runs_twice():
    RAN.clear()
    g = graph([call("double", "c1", n=4), call("ask_user", "c2", question="Sure?")])
    w = ask.Waiting(g)
    t = w.new_thread()
    out = run(g, w, {"messages": [HumanMessage("x")]}, t)
    assert "__interrupt__" not in out and RAN == [4]
    assert "NOT asked" in out["messages"][-1].content


def test_telegram_questions_belong_to_their_chat_and_taps_need_the_current_id():
    g = graph([call("ask_user", question="Which one?", options=["A", "B"])])
    w = ask.Waiting(g)
    t = w.new_thread()
    run(g, w, {"messages": [HumanMessage("x")]}, t)
    q = w.paused(t, "telegram", 42)
    assert w.take("voice") is None and w.take("telegram", 7) is None
    assert w.matches("nope", "telegram") is None and w.matches(q.qid, "telegram") is q and w.matches(q.qid) is None
    assert q.button_data(1) == f"ask:{q.qid}:1" and len(q.button_data(5)) <= 64
    assert w.take("telegram", 42) is q


def test_a_newer_question_replaces_the_older_one():
    g = graph([call("ask_user", question="Which one?")])
    w = ask.Waiting(g)
    t1, t2 = w.new_thread(), w.new_thread()
    run(g, w, {"messages": [HumanMessage("x")]}, t1)
    w.paused(t1, "voice")
    run(g, w, {"messages": [HumanMessage("y")]}, t2)
    q2 = w.paused(t2, "voice")
    assert w.now() is q2 and g.get_state(w.config(t1)).values == {}


def test_no_answer_in_time_keeps_the_question_as_words(monkeypatch):
    g = graph([call("ask_user", question="Which room?", options=["Hall", "Kitchen"])])
    w = ask.Waiting(g)
    t = w.new_thread()
    run(g, w, {"messages": [HumanMessage("go there")]}, t)
    w.paused(t, "voice")
    assert w.expired() is None
    monkeypatch.setattr(ask, "WAIT_S", -1)
    assert w.take("voice") is None                       # too late to be the answer
    kept = w.expired()
    assert [m.content for m in kept] == ["go there", "Let me ask. Which room?"]
    assert not getattr(kept[-1], "tool_calls", None) and w.now() is None and not g.checkpointer.storage


def test_only_the_turn_itself_is_handed_back():
    g = graph([call("ask_user", question="Which room?")])
    w = ask.Waiting(g)
    t = w.new_thread()
    run(g, w, {"messages": [HumanMessage("hello"), AIMessage("hi"), HumanMessage("go there")]}, t)
    q = w.paused(t, "voice", base=2)
    assert q.base == 2 and [m.content for m in w.give_up(q)] == ["go there", "Let me ask. Which room?"]


def test_no_answer_at_all_is_said_plainly():
    g = graph([call("ask_user", question="Which?")])
    w = ask.Waiting(g)
    t = w.new_thread()
    run(g, w, {"messages": [HumanMessage("x")]}, t)
    out = run(g, w, Command(resume=ask.answer("", "voice")), t)
    assert "No answer came" in out["messages"][-1].content


@pytest.mark.parametrize("said, kept", [("Kino, the second one", "the second one"), ("hey keeno pepperoni", "pepperoni"),
                                        ("Kino", "Kino"), ("the kino one", "the kino one")])
def test_the_name_is_not_part_of_the_answer(said, kept):
    assert ask.heard(said) == kept


def test_the_screen_card():
    item = ui.show("ask", seconds=1, title="Which pizza?", options=["Margherita", "Pepperoni"], qid="abc")
    assert item["props"] == {"title": "Which pizza?", "options": ["Margherita", "Pepperoni"], "qid": "abc"}
    assert ui.show("ask", title="x", options=[str(i) for i in range(9)], qid="a") is None
