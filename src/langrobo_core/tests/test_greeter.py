"""Greeter (services/greeter.py): KINO says hi when family walks up -- once in a while, by
nickname, in the day, never to a guest."""
import random
from datetime import datetime

import pytest

from langrobo_core.services import greeter as g

NOON = datetime(2027, 1, 1, 12, 0)


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    monkeypatch.delenv("LANGROBO_GREET_HOURS", raising=False)


def arrived(name):
    return {"event": "arrived", "name": name}


def test_greets_a_known_person_by_nickname():
    g.set_person("Rakesh", nickname="Rakhi", note="owner and boss of KINO")
    text = g.Greeter().decide(arrived("Rakesh"), now=0.0, clock=NOON)
    assert text and "Rakhi" in text and "Rakesh" not in text


def test_no_nickname_uses_the_name():
    assert "Amma" in g.Greeter().decide(arrived("Amma"), now=0.0, clock=NOON)


def test_not_again_within_the_cooldown_then_again():
    gr = g.Greeter(cooldown_s=3 * 3600)
    assert gr.decide(arrived("Amma"), now=0.0, clock=NOON)
    assert gr.decide(arrived("amma"), now=3600.0, clock=NOON) is None       # any case, same person
    assert gr.decide(arrived("Ravi"), now=3600.0, clock=NOON)                # someone else: yes
    assert gr.decide(arrived("Amma"), now=3 * 3600 + 1.0, clock=NOON)


def test_never_a_guest_or_a_non_arrival():
    gr = g.Greeter()
    assert gr.decide(arrived("guest"), now=0.0, clock=NOON) is None
    assert gr.decide({"event": "left", "name": "Amma"}, now=0.0, clock=NOON) is None
    assert gr.decide({}, now=0.0, clock=NOON) is None


def test_quiet_at_night(monkeypatch):
    gr = g.Greeter()
    assert gr.decide(arrived("Amma"), now=0.0, clock=datetime(2027, 1, 1, 2, 0)) is None
    assert gr.decide(arrived("Amma"), now=0.0, clock=datetime(2027, 1, 1, 22, 30)) is None
    monkeypatch.setenv("LANGROBO_GREET_HOURS", "6-23")
    assert gr.decide(arrived("Amma"), now=0.0, clock=datetime(2027, 1, 1, 22, 30))


def test_time_of_day_words():
    rng = random.Random(0)
    lines = {g.line("Amma", datetime(2027, 1, 1, 8), random.Random(i)) for i in range(40)}
    assert any(x.startswith("Good morning") for x in lines)
    assert not any("evening" in g.line("Amma", datetime(2027, 1, 1, 8), rng) for _ in range(40))


def test_people_store_describe_and_forget():
    g.set_person("Rakesh", nickname="Rakhi", note="owner and boss of KINO")
    assert g.describe("rakesh") == "Rakesh (call them Rakhi; owner and boss of KINO)"
    assert g.describe("Ravi") == "Ravi"
    g.forget_person("RAKESH")
    assert g.person("Rakesh") == {} and g.call_name("Rakesh") == "Rakesh"
