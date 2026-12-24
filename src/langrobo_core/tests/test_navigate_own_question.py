"""navigate keeps the model's own honest question (2026-12-24: "10 bottle" -> "direction and distance")."""
import pytest

from langrobo_core.agents import factory as f
from langrobo_core.graph import build


@pytest.mark.parametrize("text", [
    "Do you mean go to the door?",
    "I'm sorry, could you please say that again?",
    "I'm sorry, I didn't catch that. Could you please say that again?",
    "How far?",
])
def test_an_honest_question_is_kept(text):
    assert f.honest_question(text)


@pytest.mark.parametrize("text", [
    "I am looking for the bottle now. Anything else?",
    "I'll go there, okay?",
    "I'm on my way, shall I hurry?",
    "I have found it. Is that right?",
    "You are very welcome.",
    "",
])
def test_a_claim_or_a_statement_is_not(text):
    assert not f.honest_question(text)


def test_meaning_counts_as_a_movement_request(monkeypatch):
    monkeypatch.setattr(build, "_intent_nearest", lambda t: "navigate" if "bottle" in t else "chat")
    assert f.wants_movement("[Time now: 7:23 PM] Can you find a bottle?")
    assert f.wants_movement("go near the door")
    assert not f.wants_movement("thanks")
    assert not f.wants_movement("[SYSTEM] the drive to the bottle failed")
