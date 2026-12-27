"""One question waiting for a person's yes or no, answered by voice, screen or Telegram.

LangGraph does the waiting: `interrupt` pauses a two-step graph (ask, act) and a
checkpoint in ~/.langrobo/confirm.sqlite keeps it over a restart. The first answer
wins; every later one is told the question is closed.

`act` never runs twice. If the power goes while it runs, the question is thrown away
at the next start, not repeated: the feature must then say "please check" (food does).

Use:  confirm.HANDLERS["my_thing"] = do_it          # do_it(request, answer) -> str
      confirm.desk().open("my_thing", {...plain data...})
      confirm.desk().answer(id, True, by="voice")   # -> do_it's words, None = closed
This does not decide whether an answer is clear enough: that stays with the feature
(food/gate.py). It runs beside the conversation, so one can still ask the time.
"""
from __future__ import annotations

import logging
import os
import threading
import uuid
from typing import Any, Callable, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt

from .services.config import state_path

logger = logging.getLogger(__name__)

HANDLERS: dict[str, Callable[[dict, dict], str]] = {}
LISTENERS: list[Callable[[str, str, dict], None]] = []     # told (kind, id, request) when one opens


class _State(TypedDict, total=False):
    kind: str
    request: dict
    answer: dict
    result: str


def _ask(s: _State) -> dict:
    return {"answer": interrupt(s["request"])}


def _act(s: _State) -> dict:
    return {"result": HANDLERS[s["kind"]](s["request"], s["answer"]) if s["answer"].get("yes") else ""}


def _saver(path: str) -> Any:
    try:
        import sqlite3

        from langgraph.checkpoint.sqlite import SqliteSaver
        os.makedirs(os.path.dirname(path), exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        saver = SqliteSaver(sqlite3.connect(path, check_same_thread=False))
        saver.setup()
        return saver
    except Exception as e:
        logger.warning("questions are not kept over a restart: %s: %s", type(e).__name__, e)
        return InMemorySaver()


class Desk:
    def __init__(self, path: str):
        self.path, self._lock = path, threading.Lock()
        self._saver = _saver(path)
        g = StateGraph(_State)
        g.add_node("ask", _ask)
        g.add_node("act", _act)
        g.add_edge(START, "ask")
        g.add_edge("ask", "act")
        g.add_edge("act", END)
        self._graph = g.compile(checkpointer=self._saver)
        self._open: dict[str, tuple[str, dict]] = {}       # id -> (kind, request)
        self._restore()

    @staticmethod
    def _config(qid: str) -> dict:
        return {"configurable": {"thread_id": qid}, "callbacks": []}

    def _restore(self) -> None:
        for qid in {c.config["configurable"]["thread_id"] for c in self._saver.list(None)}:
            s = self._graph.get_state(self._config(qid))
            if s.next == ("ask",) and s.interrupts:
                self._open[qid] = (s.values["kind"], s.values["request"])
            else:                                          # was being acted on: never again
                logger.warning("a confirmed %s was cut off by a restart", s.values.get("kind"))
                self._saver.delete_thread(qid)

    def open(self, kind: str, request: dict) -> str:
        """Ask. A newer question of the same kind replaces the old one."""
        self.cancel(kind)
        qid = uuid.uuid4().hex
        self._graph.invoke({"kind": kind, "request": request}, self._config(qid), durability="sync")
        with self._lock:
            self._open[qid] = (kind, request)
        for tell in list(LISTENERS):
            try:
                tell(kind, qid, request)
            except Exception as e:
                logger.warning("could not pass a question on: %s", type(e).__name__)
        return qid

    def pending(self, kind: str) -> tuple[str, dict] | None:
        with self._lock:
            return next(((q, r) for q, (k, r) in self._open.items() if k == kind), None)

    def answer(self, qid: str, yes: bool, by: str, **more) -> str | None:
        with self._lock:
            if self._open.pop(qid, None) is None:
                return None
        try:
            out = self._graph.invoke(Command(resume={"yes": yes, "by": by, **more}), self._config(qid),
                                     durability="sync")
            return out.get("result", "")
        finally:
            self._saver.delete_thread(qid)

    def cancel(self, kind: str) -> None:
        with self._lock:
            old = [q for q, (k, _) in self._open.items() if k == kind]
            for q in old:
                del self._open[q]
        for q in old:
            self._saver.delete_thread(q)


_desk: Desk | None = None
_desk_lock = threading.Lock()


def desk() -> Desk:
    global _desk
    with _desk_lock:
        path = state_path("confirm.sqlite")
        if _desk is None or _desk.path != path:
            _desk = Desk(path)
        return _desk
