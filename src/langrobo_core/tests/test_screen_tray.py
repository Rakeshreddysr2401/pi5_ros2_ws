"""The strip under the face: right words, and buttons that do exactly one thing."""
import json

import pytest

from langrobo_core.screen import tray
from langrobo_core.screen.state import Screen
from langrobo_core.services import alarms


@pytest.fixture(autouse=True)
def own_files(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))


def nav(label, active=True):
    return {"active": active, "goal": {"label": label}}


@pytest.mark.parametrize("state, moving, words", [
    (nav("hall"), False, "Going to the hall"), (nav("child_bedroom"), False, "Going to the child bedroom"),
    (nav("the white chair"), False, "Going to the white chair"), (nav("Amma"), False, "Going to Amma"),
    (nav("following you"), False, "Following you"), (nav(""), False, "On my way"),
    (nav("hall", active=False), False, ""), (None, True, "Moving"), (None, False, "")])
def test_where_it_goes(state, moving, words):
    assert tray.going(state, moving) == words


def test_timers_are_shown_and_cancelled_one_by_one():
    a, b = alarms.add("timer", 1000 + 300, "tea", now=1000), alarms.add("timer", 1000 + 60, now=1000)
    alarms.add("alarm", 1000 + 20 * 3600, now=1000)                       # tomorrow: not shown
    assert [(t["id"], t["total"]) for t in tray.timers(now=1010)] == [(b["id"], 60), (a["id"], 300)]
    done = []
    c = tray.Controls(done.append, done.append)
    assert c.tap("untimer", b["id"]) and [t["label"] for t in tray.timers(now=1010)] == ["tea"]
    assert c.tap("untimer", "nonsense") and len(alarms.peek()) == 2


def test_looking_never_writes(tmp_path):
    assert tray.timers() == [] and not (tmp_path / "alarms.json").exists()
    (tmp_path / "alarms.json").write_text("half a fi")
    assert tray.timers() == []


def test_buttons():
    stops, songs = [], []
    c = tray.Controls(stops.append, songs.append)
    assert c.tap("stop", "") and stops == ["[stop]"]
    assert c.tap("music", "next") and json.loads(songs[0])["op"] == "next"
    assert c.tap("music", "format disk") and len(songs) == 1
    assert c.tap("timer", "10") and len(tray.timers()) == 1
    assert c.tap("timer", "99999") and c.tap("timer", "-5") and len(tray.timers()) == 1
    assert not c.tap("confirm", "x") and not c.tap("say", "hello")


def test_music():
    assert tray.music('{"playing": true, "paused": false, "title": "Song"}') == {"title": "Song", "paused": False}
    assert tray.music('{"playing": false, "paused": false, "title": ""}') is None and tray.music("junk") is None


def test_only_a_change_is_sent():
    s = Screen(); s.tray(going="x"); v = s.now()["v"]
    s.tray(going="x"); assert s.now()["v"] == v
    s.tray(timers=[]); assert s.now()["tray"] == {"going": "x", "timers": []}


def test_a_list_shows_itself_on_the_screen(tmp_path):
    from langrobo_core import screen
    from langrobo_core.tools.lists import household_list
    household_list.func(action="add", items="milk, eggs")
    card = screen.SCREEN.now()["card"]
    assert card["kind"] == "list" and card["title"] == "Shopping list" and card["items"] == ["milk", "eggs"]
    household_list.func(action="clear")
    assert screen.SCREEN.now()["card"]["items"] == []
    screen.show(None)
