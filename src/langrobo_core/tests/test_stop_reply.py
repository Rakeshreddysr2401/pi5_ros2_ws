"""A stop that already happened is confirmed, never answered with a direction question."""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

from langrobo_core.agents import factory
from langrobo_core.graph import build
from test_navigation_reply import run


class _Bridge:
    def __init__(self, driving): self.driving = driving
    def navigation_active(self): return self.driving


@pytest.fixture
def world(monkeypatch):
    def setup(driving=False, meaning="navigate"):
        from langrobo_core.tools import _bridge
        monkeypatch.setattr(_bridge, "get", lambda: _Bridge(driving))
        monkeypatch.setattr(build, "_intent_nearest", lambda text: meaning)
    return setup


def test_stop_following_me_is_confirmed_in_one_call(monkeypatch, world):
    world()
    msg, calls = run(monkeypatch, AIMessage("I have stopped following you."),
                     [HumanMessage("[Time now: 8:34 PM] Stop following me")])
    assert msg.content == factory._STOPPED and calls == [False]


def test_still_driving_is_never_called_stopped(monkeypatch, world):
    world(driving=True)
    msg, _ = run(monkeypatch, AIMessage("I have stopped."), [HumanMessage("Stop following me")])
    assert msg.content != factory._STOPPED


def test_stop_the_music_is_not_a_movement_stop(monkeypatch, world):
    world(meaning="chat")
    msg, _ = run(monkeypatch, AIMessage("I have stopped the music."), [HumanMessage("Stop the music")])
    assert msg.content != factory._STOPPED


def test_a_promise_to_move_is_still_not_believed(monkeypatch, world):
    world()
    msg, _ = run(monkeypatch, AIMessage("I am turning left now."), [HumanMessage("turn left")])
    assert msg.content == factory._MOTION_CLARIFICATION
