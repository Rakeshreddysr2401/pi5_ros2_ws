"""Showing things: checked components, the LangGraph way inside a run, straight to the screen outside one."""
import io
import time

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import HumanMessage
from langgraph.graph import END, START, StateGraph
from PIL import Image

from langrobo_core.graph.state import AgentState
from langrobo_core.screen import images, steps, ui
from langrobo_core.screen.server import make_app
from langrobo_core.screen.state import SCREEN, Screen


def jpeg(w=200, h=100):
    out = io.BytesIO(); Image.new("RGB", (w, h), "grey").save(out, "JPEG"); return out.getvalue()


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    SCREEN.show(None); SCREEN._talk(lambda t: t.clear())
    yield
    SCREEN.show(None); SCREEN._talk(lambda t: t.clear())


def test_outside_a_run_it_goes_straight_to_the_screen_and_the_conversation():
    item = ui.show("list", title="Shopping list", items=["milk"])
    assert item["type"] == "ui" and SCREEN.now()["card"] == {"kind": "list", "title": "Shopping list", "items": ["milk"]}
    assert SCREEN.now()["talk"][-1]["items"] == [{"name": "list", "props": {"title": "Shopping list", "items": ["milk"]}}]


def test_what_the_page_cannot_draw_is_not_sent():
    assert ui.show("hologram", title="x") is None
    assert ui.show("photo", title="no picture") is None
    assert ui.show("photo", title="x", picture={"src": "/img/a.jpg", "box": [0, 0, 1]}) is None
    assert SCREEN.now()["card"] is None and SCREEN.now()["talk"] == []


def test_inside_a_run_it_is_a_langgraph_ui_message_on_the_stream_and_in_the_state():
    def tool(s):
        ui.show("notice", title="Done", text="All set")
        return {}
    g = StateGraph(AgentState); g.add_node("tool", tool); g.add_edge(START, "tool"); g.add_edge("tool", END)
    shown, last = [], None
    for last in steps.follow(g.compile().stream({"messages": [HumanMessage("x")]}, stream_mode=["values", "custom"]),
                             lambda s: None, shown.append):
        pass
    assert [i["name"] for i in shown] == ["notice"] and shown[0]["props"] == {"title": "Done", "text": "All set"}
    assert last["ui"][0]["name"] == "notice" and last["ui"][0]["id"] == shown[0]["id"]
    assert SCREEN.now()["card"] is None                         # the follower decides, here: not the screen


def test_the_conversation():
    s = Screen()
    s.you("[Time now: 7 PM] [Called by name] Kino, where are my keys?")
    s.said("On the table."); s.said("Two metres left.")
    s.ui({"name": "notice", "props": {"title": "x", "text": ""}})
    s.you("Thanks")
    t = s.now()["talk"]
    assert [(e["who"], e["text"]) for e in t] == [("you", "where are my keys?"), ("kino", "On the table. Two metres left."), ("you", "Thanks")]
    assert t[1]["items"][0]["name"] == "notice"
    for i in range(20):
        s.you(f"q{i}")
    assert len(s.now()["talk"]) == Screen.TALK


def test_pictures_are_kept_and_served_with_the_key(monkeypatch, tmp_path):
    monkeypatch.setenv("LANGROBO_SCREEN_LAN", "1")
    src = images.put(jpeg())
    assert images.box_fractions(jpeg(), (20, 10, 100, 50)) == [0.1, 0.1, 0.5, 0.5]
    assert images.box_fractions(jpeg(), (100, 10, 20, 50)) is None and images.box_fractions(jpeg(), None) is None
    from langrobo_core.screen import access
    phone = TestClient(make_app(lambda a, v: None), base_url="http://192.168.1.5:8098", client=("192.168.1.40", 5))
    assert phone.get(src).status_code == 403
    r = phone.get(src, params={"key": access.key()})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert phone.get("/img/nothing.jpg", params={"key": access.key()}).status_code == 404


def test_a_photo_from_the_photo_log_points_at_the_thing(monkeypatch):
    monkeypatch.setenv("LANGROBO_SCREEN", "1")
    from langrobo_core.tools import photo_recall, photos
    rec = photos.record(jpeg(), (1, 2), (0, 0, 0), time.time(), None, "look")
    photo_recall._show_found({"ok": True, "photo": rec["n"], "age_s": 30, "box": (20, 10, 100, 50)})
    card = SCREEN.now()["card"]
    assert card["kind"] == "photo" and card["picture"]["box"] == [0.1, 0.1, 0.5, 0.5] and card["picture"]["src"].startswith("/img/")


def test_where_it_saw_something_comes_with_the_frame(monkeypatch):
    monkeypatch.setenv("LANGROBO_SCREEN", "1")
    from langrobo_core.tools import frame_memory
    asked = []

    class Reply:
        def read(self): return jpeg(400, 200)
    monkeypatch.setattr(frame_memory.urllib.request, "urlopen", lambda url, timeout: asked.append(url) or Reply())
    frame_memory.show_sighting("my keys", {"frame_id": 42, "box": [40, 20, 200, 100], "age_s": 300})
    for _ in range(50):
        if SCREEN.now()["card"]:
            break
        time.sleep(.05)
    card = SCREEN.now()["card"]
    assert asked[0].endswith("/frame/42.jpg") and card["title"] == "Where I saw my keys" and card["picture"]["box"] == [0.1, 0.1, 0.5, 0.5]


def test_web_search_shows_pictures_and_sources_only_with_a_screen(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "x")
    from langchain_community.utilities import tavily_search
    asked = []

    def raw(self, **k):
        asked.append(k)
        return {"answer": "A monument.", "images": ["https://a/1.jpg", "http://plain/2.jpg", {"url": "https://a/3.jpg"}],
                "results": [{"title": "Charminar", "url": "https://w/c", "content": "Built 1591."}]}
    monkeypatch.setattr(tavily_search.TavilySearchAPIWrapper, "raw_results", raw)
    from langrobo_core.tools import web
    search = web._build_web_tools()[0]
    monkeypatch.delenv("LANGROBO_SCREEN", raising=False)
    out = search.func(query="charminar")
    assert asked[-1]["include_images"] is False and "screen" not in out and SCREEN.now()["card"] is None
    monkeypatch.setenv("LANGROBO_SCREEN", "1")
    out = search.func(query="charminar")
    card = SCREEN.now()["card"]
    assert asked[-1]["include_images"] is True and "on the screen" in out
    assert [p["src"] for p in card["pictures"]] == ["https://a/1.jpg", "https://a/3.jpg"] and card["links"][0]["url"] == "https://w/c"
