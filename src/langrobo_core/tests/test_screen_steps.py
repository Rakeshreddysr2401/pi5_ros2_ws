"""The screen says what KINO is doing -- from a real LangGraph stream, without touching the turn."""
from typing import Annotated, TypedDict

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from langrobo_core.screen import steps
from langrobo_core.screen.state import Screen


class S(TypedDict):
    messages: Annotated[list, add_messages]


def call(name, **args):
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": "1"}])


def graph():
    def model(s):
        return {"messages": [call("scan_surroundings")]}

    def tool(s):
        for n in (1, 2):
            steps.progress(f"Looking around, {n} of 2")
        return {"messages": [ToolMessage("a sofa", tool_call_id="1")]}
    g = StateGraph(S)
    g.add_node("model", model); g.add_node("tool", tool)
    g.add_edge(START, "model"); g.add_edge("model", "tool"); g.add_edge("tool", END)
    return g.compile()


def test_steps_come_live_and_the_turn_sees_the_same_events():
    ask = {"messages": [HumanMessage("look around", id="h")]}
    seen = []
    events = list(steps.follow(graph().stream(ask, stream_mode=["values", "custom"]), seen.append))
    assert seen == ["Looking around", "Looking around, 1 of 2", "Looking around, 2 of 2"]
    plain = list(graph().stream(ask, stream_mode="values"))
    assert [[type(m).__name__ for m in e["messages"]] for e in events] == [[type(m).__name__ for m in e["messages"]] for e in plain]


def test_words():
    assert steps.doing(call("find_food", query="chicken biryani", veg_only=False)) == "Finding chicken biryani"
    assert steps.doing(call("locate_object", description="x" * 80)) == "Looking for it"
    assert steps.doing(call("handover", next_agent="food")) == "Opening the food menu"
    assert steps.doing(HumanMessage("hi")) == "" == steps.doing(None)


def test_progress_outside_a_graph_is_harmless():
    steps.progress("x")


def test_the_words_go_with_the_thinking_face():
    s = Screen(); s.face("thinking"); s.step("Searching the web"); s.face("thinking", "hello")
    assert s.now()["step"] == "Searching the web"
    s.face("speaking"); assert s.now()["step"] == ""


def test_a_hand_over_says_who_takes_it():
    assert steps.doing(call("handover", next_agent="navigate")) == "Planning the way"
    assert steps.doing(call("handover", next_agent="local_agent")) == "Looking with my camera"
    assert steps.doing(call("handover", next_agent="chat")) == ""
