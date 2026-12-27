"""What a tool or an agent shows the person: through LangGraph, checked here, drawn by the page.

    ui.show("photo", title="Where I saw your keys", picture={"src": images.put(jpeg), "box": [...]})

COMPONENTS names every kind of thing the screen can draw and checks its fields, so a tool cannot send the page
something it cannot draw (it is logged and skipped instead). Inside a graph run the item goes out the LangGraph
way, `langgraph.graph.ui.push_ui_message`: on the custom stream (screen/steps.py hands it to the screen) and into
the turn's state under "ui" (graph/state.py). Outside a run (a tap, a thread, a test) it goes to the screen
directly. Either way the screen shows it beside the face and keeps it in the conversation (state.py `talk`).

Showing costs no model call: a tool shows what it found from its own data and tells the model in words
("the photo is on the screen"); the model never draws.
Add a kind: a model in COMPONENTS here + a function in KINDS in web/cards.js (+ a line in web/talk.js).
"""
from __future__ import annotations

import logging
import uuid

from pydantic import BaseModel, Field, ValidationError

from .state import SCREEN, enabled

logger = logging.getLogger(__name__)


class Picture(BaseModel):
    src: str                                   # https://... or /img/<id>.jpg (screen/images.py)
    caption: str = ""
    box: list[float] | None = Field(default=None, min_length=4, max_length=4)   # what to point at, fractions 0..1


class Link(BaseModel):
    title: str
    url: str


class Photo(BaseModel):
    title: str
    picture: Picture
    text: str = ""


class Web(BaseModel):                          # a web search: pictures and where the answer came from
    title: str
    pictures: list[Picture] = Field(default_factory=list, max_length=6)
    links: list[Link] = Field(default_factory=list, max_length=4)


class ItemList(BaseModel):
    title: str
    items: list[str]


class Places(BaseModel):
    title: str
    places: list[str]


class Notice(BaseModel):
    title: str
    text: str = ""


class Ask(BaseModel):                          # ask_user (tools/ask.py): a question waiting, a button per choice
    title: str
    options: list[str] = Field(default_factory=list, max_length=6)
    qid: str


COMPONENTS: dict[str, type[BaseModel]] = {"photo": Photo, "web": Web, "list": ItemList, "places": Places,
                                          "notice": Notice, "ask": Ask}


def show(name: str, *, seconds: float = 60.0, **props) -> dict | None:
    """Show one thing. Returns the UI message, or None when it cannot be drawn."""
    model = COMPONENTS.get(name)
    if model is None:
        logger.warning("screen: no component %r", name)
        return None
    try:
        data = model(**props).model_dump()
    except ValidationError as e:
        logger.warning("screen: %s not shown: %s", name, e.errors()[0].get("msg"))
        return None
    pid, meta = uuid.uuid4().hex, {"seconds": seconds}
    if _in_graph_run():
        from langgraph.graph.ui import push_ui_message
        return push_ui_message(name, data, id=pid, metadata=meta)       # stream + state["ui"]; steps.follow shows it
    item = {"type": "ui", "id": pid, "name": name, "props": data, "metadata": meta}
    SCREEN.ui(item)
    return item


def _in_graph_run() -> bool:
    """Inside a LangGraph run, with its stream and its state to write to? (A tool called on its own, or by
    LangChain outside a graph, has a config but neither.)"""
    try:
        from langgraph._internal._constants import CONFIG_KEY_RUNTIME, CONFIG_KEY_SEND
        from langgraph.config import get_config
        conf = get_config().get("configurable") or {}
        return CONFIG_KEY_SEND in conf and CONFIG_KEY_RUNTIME in conf
    except Exception:
        return False


def on_screen() -> bool:
    """Is anybody looking? (Worth fetching a picture for.)"""
    return enabled()
