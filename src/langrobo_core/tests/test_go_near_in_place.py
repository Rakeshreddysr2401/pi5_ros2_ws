"""Find X in the hall: go to the saved place first (2026-12-24, the toy tree searched in the bedroom)."""
import pytest

from langrobo_core.tools import approach as ap
from langrobo_core.tools.approach import approach_described_object

from test_object_memory import STATE, _grounded

PLACES = {"ajay_hall": (6.0, 1.0, 90.0), "child_bedroom": (0.5, 0.0, 0.0)}


@pytest.fixture
def places(robot, monkeypatch):
    monkeypatch.setattr(robot, "get_known_locations", lambda: dict(PLACES), raising=False)
    monkeypatch.setattr(ap._viewpoints, "next_viewpoint", lambda *a: None)
    monkeypatch.setattr(ap._recall, "ask", lambda *a, **k: {"ok": True, "photo": None})
    monkeypatch.setattr(ap, "_from_memory", lambda b, d: (None, None))
    return robot


def _go(words):
    return approach_described_object.invoke({"description": words, "state": dict(STATE)})


def test_words_split_only_on_a_saved_place():
    assert ap.split_place("a small toy tree in the hall", PLACES) == ("a small toy tree", "ajay_hall")
    assert ap.split_place("the red box in the corner", PLACES) == ("the red box in the corner", None)
    assert ap.split_place("the helmet", PLACES) == ("the helmet", None)
    assert ap.split_place("a toy tree in the hall", {}) == ("a toy tree in the hall", None)


def test_drives_to_the_hall_then_looks_for_the_thing_alone(places, scripted):
    turns, vlm = scripted
    vlm.append((448.0, 250.0, None))
    places.legs = [{"ok": True, "result": "reached"}]
    places.replies = [_grounded(6.0, 2.2, depth=1.2)]
    out = _go("a small toy tree in the hall")
    assert places.leg_goals[0] == (6.0, 1.0, 90.0) and places.navs[-1][3] == "near the small toy tree", out


def test_hall_not_reached_says_so_and_does_not_search_here(places, scripted):
    turns, vlm = scripted
    places.legs = [{"ok": False, "result": "failed", "why": "no path"}]
    out = _go("a small toy tree in the hall")
    assert "couldn't get to the ajay hall" in out and "no path" in out and turns == [] and not places.navs


def test_already_in_that_place_does_not_drive_to_its_spot(places, scripted):
    turns, vlm = scripted
    vlm.append((448.0, 250.0, None))
    places.replies = [_grounded(1.2, 0.0, depth=1.2)]
    _go("the toy tree in the child bedroom")
    assert not getattr(places, "leg_goals", []) and places.navs
