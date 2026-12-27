"""One question, one answer, never acted on twice -- also over a power cut."""
import os
import subprocess
import sys
import threading

import pytest

from langrobo_core import confirm

pytest.importorskip("langgraph.checkpoint.sqlite", reason="langgraph-checkpoint-sqlite not installed")


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setitem(confirm.HANDLERS, "t", lambda r, a: (r["done"].append(1) if "done" in r else None) or f"did {r['x']}")
    return str(tmp_path / "c.sqlite")


def test_first_answer_wins(path):
    d = confirm.Desk(path)
    q = d.open("t", {"x": 1})
    got = []
    ts = [threading.Thread(target=lambda: got.append(d.answer(q, True, "x"))) for _ in range(6)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert sorted(got, key=str) == [None] * 5 + ["did 1"]


def test_a_no_does_nothing(path):
    d = confirm.Desk(path)
    assert d.answer(d.open("t", {"x": 1}), False, "voice") == ""


def test_a_newer_question_closes_the_old(path):
    d = confirm.Desk(path)
    old, new = d.open("t", {"x": 1}), d.open("t", {"x": 2})
    assert d.answer(old, True, "x") is None and d.answer(new, True, "x") == "did 2"


def test_a_waiting_question_survives_a_restart_and_is_private(path):
    q = confirm.Desk(path).open("t", {"x": 7})
    d = confirm.Desk(path)
    assert d.pending("t") == (q, {"x": 7}) and d.answer(q, True, "x") == "did 7"
    assert confirm.Desk(path).pending("t") is None
    assert oct(os.stat(path).st_mode)[-3:] == "600"


def test_power_cut_while_acting_is_never_repeated(path, tmp_path):
    log = tmp_path / "log"
    code = f"""
import os
from langrobo_core import confirm
def act(r, a):
    open({str(log)!r}, "a").write("x"); os._exit(9)
confirm.HANDLERS["t"] = act
d = confirm.Desk({path!r}); d.answer(d.open("t", {{"x": 1}}), True, "x")"""
    assert subprocess.run([sys.executable, "-c", code], env=dict(os.environ)).returncode == 9
    d = confirm.Desk(path)
    assert d.pending("t") is None and log.read_text() == "x"


def test_a_listener_that_fails_does_not_matter(path, monkeypatch):
    monkeypatch.setattr(confirm, "LISTENERS", [lambda *a: 1 / 0])
    assert confirm.Desk(path).open("t", {"x": 1})
