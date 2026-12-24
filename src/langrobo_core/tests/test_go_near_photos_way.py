"""LANGROBO_GO_NEAR=photos: "go near X" never asks the frame memory (demo branch, 2026-12-24)."""
import pytest

from langrobo_core.tools import approach as ap
from langrobo_core.tools import frame_memory as fm
from langrobo_core.tools.approach import approach_described_object

from test_object_memory import STATE, _grounded


@pytest.fixture
def photos_way(robot, monkeypatch):
    def never(*a, **k):
        raise AssertionError("the frame memory was asked")
    monkeypatch.setattr(ap, "_GO_NEAR_FRAMES", False)
    monkeypatch.setattr(fm, "ENABLED", True)          # on for "where is X?", not for driving
    for name in ("check_photo", "sighting", "close_up"):
        monkeypatch.setattr(fm, name, never)
    monkeypatch.setattr(ap._recall, "ask", lambda *a, **k: {"ok": True, "photo": None})
    monkeypatch.setattr(ap, "_from_memory", lambda b, d: (None, None))
    return robot


def test_gemma_finds_it_and_the_frame_memory_is_not_asked(photos_way, scripted):
    turns, vlm = scripted
    vlm.append((448.0, 250.0, None))
    photos_way.replies = [_grounded(1.2, 0.0, depth=1.2)]
    out = approach_described_object.invoke({"description": "the helmet", "state": dict(STATE)})
    assert photos_way.navs and photos_way.navs[-1][3] == "near the helmet", out


def test_a_failed_look_is_not_looked_at_twice(photos_way, monkeypatch):
    calls = []
    def broken(frame, description):
        calls.append(1)
        raise RuntimeError("model down")
    monkeypatch.setattr(ap, "_vlm_locate", broken)
    with pytest.raises(RuntimeError):
        ap._locate(b"x", "the helmet", "ahead")
    assert len(calls) == 1
