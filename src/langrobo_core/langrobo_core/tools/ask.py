"""ask_user: ask the person and wait for the answer inside the same turn (a LangGraph interrupt).

The tool calls `interrupt`; the turn's graph (compiled with a checkpointer) pauses there. The turn's
runner -- agent_node on the robot, scripts/screen_demo.py in the preview -- then says the question,
shows it on the screen with a button per option and, for a Telegram turn, sends the buttons there,
and keeps it in a `Waiting`. The first answer resumes the turn with Command(resume=answer(...)):
the tool returns it and the model goes on with everything it had, its earlier tool results included.

Who may answer: a question asked aloud -- the next words said to the robot or a tap on its screen;
one asked on Telegram -- that chat (a reply or a button). Anything said is taken as the answer, so
"what time is it?" reaches the model, which deals with it (the tool's words tell it to).
No answer within WAIT_S: the question is dropped and the conversation keeps it as words.

Called alone: on resume LangGraph runs the tool step again, so a tool called beside it would run twice.
Not kept over a restart (InMemorySaver): a question is short-lived; food's order confirmation, which
must survive a restart and wants the exact words "confirm order", stays on confirm.py.
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Annotated, Any

from langchain_core.messages import AIMessage
from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState
from langgraph.types import interrupt

WAIT_S = 180.0
MAX_OPTIONS = 6


def _tidy(text: Any, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


@tool
def ask_user(question: str, state: Annotated[dict, InjectedState], options: list[str] | None = None) -> str:
    """Ask the person something you cannot go on without (which one, how many, where to) and wait for the answer.
    question: one short sentence; it is said aloud as written.
    options: 2 to 6 short choices when there are clear ones; they become buttons on the screen and in
    Telegram. Leave it out for an open question. Call it alone, never beside another tool.
    Not for a question at the end of an ordinary reply ("anything else?"): just say that."""
    calls = getattr(((state or {}).get("messages") or [None])[-1], "tool_calls", None) or []
    if len(calls) > 1:
        return "NOT asked: call ask_user on its own, after the other tools have finished."
    q = _tidy(question, 200)
    if not q:
        return "NOT asked: the question was empty."
    opts = [o for o in dict.fromkeys(_tidy(o, 40) for o in options or []) if o][:MAX_OPTIONS]
    got = interrupt({"type": "ask", "question": q, "options": opts if len(opts) > 1 else []}) or {}
    text = _tidy(got.get("text"), 300)
    if not text:
        return "No answer came. Do not ask again now; say you will wait until they tell you."
    by = {"screen": "tapped on the screen", "telegram": "on Telegram"}.get(got.get("by"), "said")
    return (f'The person answered ({by}): "{text}". Go on with it. If that does not answer the question, '
            f"deal with what they said instead.")


def answer(text: str, by: str) -> dict:
    """What a resume carries: Command(resume=answer("the second one", "voice"))."""
    return {"text": text, "by": by}


@dataclass
class Question:
    qid: str              # short: it rides in a Telegram button (64 bytes) and on the screen
    thread: str           # the paused turn's LangGraph thread
    question: str
    options: list[str]
    channel: str          # "voice" (the room: spoken or tapped) | "telegram"
    chat_id: int | None
    seen: int             # messages already in the paused turn (the runner logs only newer ones)
    base: int             # where the turn's own messages start (before them: the conversation so far)
    at: float = field(default_factory=time.monotonic)

    def button_data(self, i: int) -> str:
        return f"ask:{self.qid}:{i}"


_NAME = re.compile(r"^\W*(hey\s+|ok\s+)?(kino|keeno|keno|kinno)\b[\s,.!?]*", re.I)


def heard(text: str) -> str:
    """The answer as said: without the robot's name in front ("Kino, the second one")."""
    return _NAME.sub("", text or "").strip() or (text or "").strip()


class Waiting:
    """The one question waiting for an answer, for a graph compiled with a checkpointer."""

    def __init__(self, graph):
        self.graph = graph
        self._q: Question | None = None
        self._lock = threading.Lock()

    @staticmethod
    def new_thread() -> str:
        return uuid.uuid4().hex

    @staticmethod
    def config(thread: str) -> dict:
        return {"configurable": {"thread_id": thread}}

    def paused(self, thread: str, channel: str, chat_id: int | None = None, base: int = 0) -> Question | None:
        """After a run: did ask_user stop it? Then it waits here (an older question is dropped).
        base: how many messages of the run's input were the conversation before this turn."""
        state = self.graph.get_state(self.config(thread))
        asked = next((i.value for i in state.interrupts
                      if isinstance(i.value, dict) and i.value.get("type") == "ask"), None)
        if asked is None:
            return None
        q = Question(uuid.uuid4().hex[:12], thread, asked["question"], list(asked.get("options") or []),
                     channel, chat_id, len(state.values.get("messages") or []), base)
        with self._lock:
            old, self._q = self._q, q
        if old is not None and old.thread != thread:
            self.finish(old.thread)
        return q

    def now(self) -> Question | None:
        with self._lock:
            return self._q

    def matches(self, qid: str, channel: str = "voice") -> Question | None:
        """A tap or a button: is it for the question waiting now, and fresh?"""
        q = self.now()
        return q if q and q.qid == qid and q.channel == channel and not self._old(q) else None

    def take(self, channel: str, chat_id: int | None = None) -> Question | None:
        """New words on `channel`: the answer, if a question there is waiting. It stops waiting."""
        with self._lock:
            q = self._q
            if q is None or self._old(q) or q.channel != channel or (channel == "telegram" and q.chat_id != chat_id):
                return None
            self._q = None
            return q

    def expired(self) -> list | None:
        """A question nobody answered in time: dropped; the messages that keep it in the conversation."""
        with self._lock:
            q = self._q if self._q is not None and self._old(self._q) else None
            if q is not None:
                self._q = None
        return self.give_up(q) if q else None

    def give_up(self, q: Question) -> list:
        """The paused turn's own messages as plain conversation (the question said, never answered), to
        add to the history; its thread is freed."""
        try:
            messages = list(self.graph.get_state(self.config(q.thread)).values.get("messages") or [])[q.base:]
        finally:
            self.finish(q.thread)
        if messages and getattr(messages[-1], "tool_calls", None):        # a call with no result is not valid
            said = _tidy(f"{messages[-1].content if isinstance(messages[-1].content, str) else ''} {q.question}", 600)
            messages[-1] = AIMessage(content=said)
        return messages

    def finish(self, thread: str) -> None:
        """Forget a run's checkpoint (every turn makes one; only a paused one is kept)."""
        try:
            self.graph.checkpointer.delete_thread(thread)
        except Exception:
            pass

    @staticmethod
    def _old(q: Question) -> bool:
        return time.monotonic() - q.at > WAIT_S
