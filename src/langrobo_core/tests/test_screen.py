"""The screen: taps go through the same gate as speech, and nobody else can press the buttons."""
import json

import pytest
from fastapi.testclient import TestClient

from food_fakes import FakeFood
from langrobo_core import screen
from langrobo_core.food import taps, tools
from langrobo_core.screen.server import make_app


@pytest.fixture
def shop(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))      # never the robot's own files
    monkeypatch.setenv("LANGROBO_FOOD_ORDERS", "1")
    fake = FakeFood()
    monkeypatch.setattr(tools, "_session", tools.Session(fake))
    screen.show(None)
    return fake


def card():
    return screen.SCREEN.now()["card"]


def test_a_whole_order_by_tapping(shop):
    taps.tap("find", "chicken biryani")
    assert card()["kind"] == "dishes" and card()["items"][0]["name"] == "Chicken Biryani"
    assert taps.tap("add", "1")[1] == "Which size?" and card()["kind"] == "choice"
    taps.tap("choose", json.dumps([1, "Full"]))
    assert card()["kind"] == "added"
    taps.tap("review")
    assert card()["total"] == 329 and "Full" in card()["items"][0]["name"] and not shop.placed
    assert "placed successfully" in taps.tap("confirm", card()["token"])[1]
    assert len(shop.placed) == 1 and card()["title"] == "Order placed"


def test_an_old_or_invented_confirm_does_nothing(shop):
    assert "out of date" in taps.tap("confirm", "x")[1]
    taps.tap("find", "veg"); taps.tap("add", "1"); taps.tap("review")
    old = card()["token"]
    taps.tap("review")
    taps.tap("confirm", old)
    assert not shop.placed


def test_a_double_tap_is_one_order(shop):
    taps.tap("find", "veg"); taps.tap("add", "1"); taps.tap("review")
    token = card()["token"]
    taps.tap("confirm", token); taps.tap("confirm", token)
    assert len(shop.placed) == 1


def test_cancel_empties_the_cart(shop):
    taps.tap("find", "veg"); taps.tap("add", "1"); taps.tap("review"); taps.tap("cancel")
    assert not shop.lines and card() is None


def test_notes_to_the_model_are_never_spoken(shop):
    for action, value in (("find", "sushi"), ("add", "9"), ("review", ""), ("find", "biryani"), ("add", "1"), ("status", "")):
        said = taps.tap(action, value)[1]
        assert said and not any(w in said for w in ("Ask ", "Call ", "call ", "Tell the user", "_"))


def test_only_our_own_page_can_tap():
    got = []
    app = make_app(lambda a, v: got.append(a))
    body = {"action": "confirm"}
    assert TestClient(app, base_url="http://evil.example").post("/tap", json=body, headers={"X-Kino": "screen"}).status_code == 403
    here = TestClient(app, base_url="http://localhost", client=("127.0.0.1", 1))
    assert here.post("/tap", json=body).status_code == 403 and not got
    assert here.post("/tap", json=body, headers={"X-Kino": "screen"}).status_code == 200 and got == ["confirm"]
    assert "KINO" in here.get("/").text


def test_faces_follow_the_robot():
    from langrobo_core.screen.state import Mood, Screen
    s = Screen(); m = Mood(s)
    face = lambda: (s.now()["face"], s.now()["caption"])
    m.signal("listening", True); assert face() == ("listening", "")
    m.heard("order a pizza"); m.signal("thinking", True); assert face() == ("thinking", "order a pizza")
    m.saying("Which one?"); m.signal("speaking", True); assert face() == ("speaking", "Which one?")
    m.signal("thinking", False); m.signal("speaking", False); assert face() == ("listening", "")
    m.signal("listening", False); assert face() == ("idle", "")


def test_a_forgotten_card_goes_away():
    from langrobo_core.screen.state import Screen
    s = Screen(); s.show({"kind": "notice", "title": "x"}, seconds=-1)
    assert s.now()["card"] is None


def test_a_photo_is_shown_only_with_a_screen(monkeypatch):
    screen.show(None)
    monkeypatch.delenv("LANGROBO_SCREEN", raising=False)
    screen.photo(b"\xff\xd8jpeg"); assert card() is None
    monkeypatch.setenv("LANGROBO_SCREEN", "1")
    screen.photo(b"\xff\xd8jpeg"); assert card()["kind"] == "photo" and card()["picture"]["src"].startswith("/img/")


def test_an_order_can_be_confirmed_after_a_restart(shop, monkeypatch):
    from langrobo_core import confirm
    pytest.importorskip("langgraph.checkpoint.sqlite")
    taps.tap("find", "veg"); taps.tap("add", "1"); taps.tap("review")
    token = card()["token"]
    monkeypatch.setattr(tools, "_session", tools.Session(shop))     # the brain started again
    monkeypatch.setattr(confirm, "_desk", None)
    assert "placed successfully" in taps.tap("confirm", token)[1] and len(shop.placed) == 1


def test_a_feeling_is_sent_once_and_must_exist():
    from pathlib import Path

    from langrobo_core.screen import state
    s = state.Screen()
    s.feel("happy"); one = s.now()["feeling"]; s.feel("happy")
    assert s.now()["feeling"]["n"] == one["n"] + 1
    with pytest.raises(ValueError):
        s.feel("grumpy")
    js = (Path(state.__file__).parent / "web" / "face.js").read_text()
    table = js[js.index("const FEELINGS"):js.index("const LABELS")]
    assert all(f"  {f}: {{" in table for f in state.FEELINGS)


def test_the_page_and_its_files_are_served():
    here = TestClient(make_app(lambda a, v: None), base_url="http://localhost", client=("127.0.0.1", 1))
    assert "script-src" not in here.get("/").headers["content-security-policy"]      # default-src 'self'
    for f in ("style.css", "face.js", "cards.js", "main.js"):
        r = here.get(f"/web/{f}")
        assert r.status_code == 200 and r.headers["cache-control"] == "no-cache"


def test_every_food_card_names_the_company(shop):
    for action, value in (("find", "chicken biryani"), ("add", "1"), ("choose", json.dumps([1, "Full"])), ("review", "")):
        taps.tap(action, value)
        assert card()["credit"] == "Powered by Swiggy", action
    taps.tap("confirm", card()["token"])
    assert card()["title"] == "Order placed" and card()["credit"]


def test_a_phone_needs_the_key(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    phone = {"base_url": "http://192.168.1.5:8098", "client": ("192.168.1.40", 5)}
    monkeypatch.delenv("LANGROBO_SCREEN_LAN", raising=False)
    from langrobo_core.screen import access
    assert access.bind_host() == "127.0.0.1"
    k = access.key()
    assert TestClient(make_app(lambda a, v: None), **phone).get("/", params={"key": k}).status_code == 403     # switched off
    monkeypatch.setenv("LANGROBO_SCREEN_LAN", "1")
    got = []
    c = TestClient(make_app(lambda a, v: got.append(a)), **phone)
    tap = lambda k: c.post("/tap", json={"action": "x"}, headers={"X-Kino": "screen", "X-Kino-Key": k}).status_code
    for path in ("/events", "/events?key=wrong", "/events?key=", "/demo", "/openapi.json"):
        assert c.get(path).status_code == 403
    assert tap("") == tap("wrong") == 403 and not got
    assert "KINO" in c.get("/").text and c.get("/web/main.js").status_code == 200        # nothing private in them
    assert tap(k) == 200 and got == ["x"]
    assert oct((tmp_path / "screen.key").stat().st_mode)[-3:] == "600"
    # somebody on the Wi-Fi who says he is "localhost"
    liar = TestClient(make_app(lambda a, v: got.append(a)), base_url="http://localhost", client=("192.168.1.66", 5))
    assert liar.get("/events").status_code == 403


def test_a_cart_from_another_restaurant_is_asked_about(shop):
    taps.tap("find", "pizza"); taps.tap("add", "1")
    taps.tap("find", "chicken biryani"); taps.tap("add", "1")
    said = taps.tap("choose", json.dumps([1, "Full"]))[1]
    assert said == "Your cart has Margherita Pizza from Dominos. Shall I replace it?"
    assert card()["kind"] == "replace" and shop.lines[0].dish.id == "d3"
    taps.tap("replace", json.dumps([card()["number"], card()["picked"]]))
    assert [l.title for l in shop.lines] == ["Chicken Biryani (Full)"] and card()["kind"] == "added"


def test_the_eyes_look_where_the_robot_turns():
    from langrobo_core.screen.state import Screen
    s = Screen(); v = lambda: s.now()["v"]
    s.turn(0.05); assert s.now()["turn"] == 0 and v() == 0          # a small correction is not a turn
    s.turn(0.6); assert s.now()["turn"] == 1.0
    before = v(); s.turn(0.61); s.turn(0.9); assert v() == before   # 20 commands a second, one update
    s.turn(-0.3); assert s.now()["turn"] == -0.5
    s.turn(0.0); assert s.now()["turn"] == 0


def test_it_says_when_it_has_your_sentence():
    from langrobo_core.screen.state import Mood, Screen
    s = Screen(); m = Mood(s); step = lambda: (s.now()["face"], s.now()["step"])
    m.caught(); assert step() == ("idle", "")                         # asleep: noise in the room
    m.signal("listening", True); m.caught(); assert step() == ("listening", "Got it")
    m.missed(); assert step() == ("listening", "")                    # it was only noise: still your turn
    m.caught(); m.signal("thinking", True); assert step() == ("thinking", "")
    m.caught(); assert step() == ("thinking", "")
