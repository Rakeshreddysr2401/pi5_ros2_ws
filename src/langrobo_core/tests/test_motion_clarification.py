"""After a failed trip the clarification names it (2026-12-24, "Helmet" -> "direction and distance")."""
from langchain_core.messages import AIMessage, HumanMessage

from langrobo_core.agents.factory import _MOTION_CLARIFICATION, motion_clarification


def _trip(thing):
    return AIMessage(content="", tool_calls=[{"name": "approach_described_object", "id": "1",
                                              "args": {"description": thing}}])


def test_right_after_a_trip_it_offers_that_trip_again():
    msgs = [HumanMessage(content="go to the helmet"), _trip("the helmet"), HumanMessage(content="Helmet"),
            AIMessage(content="?"), HumanMessage(content="Go here to help me")]
    assert motion_clarification(msgs) == "Do you want me to try going to the helmet again?"
    assert motion_clarification([_trip("water bottle")]).endswith("to the water bottle again?")


def test_no_trip_or_an_old_one_gets_the_general_question():
    assert motion_clarification([HumanMessage(content="go")]) == _MOTION_CLARIFICATION
    assert motion_clarification([_trip("the helmet")] + [HumanMessage(content="x")] * 4) == _MOTION_CLARIFICATION
