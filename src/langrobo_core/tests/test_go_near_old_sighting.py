"""Go near X with an OLD sighting (2026-12-24, "go near the laptop": 5.5 min).

A 33 h old sighting 3.9 m away was driven to blind, 203 s against a blocked way, while the
laptop stood 0.9 m from the start. Now: look around here first, then the old spot, and a
drive that only checks a spot is cut short. Also the finder's cheap first test (kino_find).
"""
import importlib.util
import pathlib
import sys

import pytest

from langrobo_core.tools import approach as ap

from test_approach_photos import _go, _seen_at, photo_answer  # noqa: F401  (fixture)
from test_object_memory import _grounded


def _old(x, y, hours=33.0):
    a = _seen_at(x, y)
    a["age_s"] = hours * 3600
    return a


def test_old_sighting_nearby_looks_around_here_first(robot, scripted, photo_answer):
    turns, vlm = scripted
    photo_answer["answer"] = _old(3.9, 0.0)
    vlm.extend([None, None, (448.0, 250.0, None)])            # in the third view from here
    robot.replies = [_grounded(0.0, 0.9)]
    _go()
    assert turns == [45, 45] and not getattr(robot, "leg_goals", []), "found here: no drive to the old spot"
    assert robot.navs


def test_old_sighting_not_here_then_goes_to_the_old_spot(robot, scripted, photo_answer):
    turns, vlm = scripted
    photo_answer["answer"] = _old(3.9, 0.0)
    vlm.extend([None] * 8 + [(448.0, 250.0, None)])
    robot.legs = [{"ok": True, "result": "reached"}]
    robot.replies = [_grounded(3.9, 0.0)]
    out = _go()
    assert len(robot.leg_goals) == 1 and robot.navs, out


def test_old_spot_blocked_does_not_circle_here_twice(robot, scripted, photo_answer, monkeypatch):
    turns, vlm = scripted
    photo_answer["answer"] = _old(3.9, 0.0)
    monkeypatch.setattr(ap._viewpoints, "next_viewpoint", lambda *a: None)
    robot.legs = [{"ok": False, "result": "failed", "why": "no path"}]
    _go()
    assert turns.count(45) == 7


@pytest.mark.parametrize("x, hours", [(3.9, 0.1), (7.0, 33.0)])
def test_fresh_or_far_sighting_is_driven_to_first(robot, scripted, photo_answer, x, hours):
    turns, vlm = scripted
    photo_answer["answer"] = _old(x, 0.0, hours)
    vlm.append((448.0, 250.0, None))
    robot.legs = [{"ok": True, "result": "reached"}]
    robot.replies = [_grounded(x, 0.0)]
    _go()
    assert 45 not in turns and len(robot.leg_goals) == 1


def test_check_drive_time_limit():
    assert ap.check_leg_timeout(3.0) == 90.0
    assert ap.check_leg_timeout(100.0) == 240.0
    assert ap.check_leg_timeout(None) == 45.0


@pytest.fixture
def finder():
    p = pathlib.Path(__file__).resolve().parents[3] / "scripts/mac_mini/kino_find.py"
    spec = importlib.util.spec_from_file_location("kino_find_t", p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def test_finder_does_not_check_a_view_without_the_thing(finder, monkeypatch):
    monkeypatch.setattr(finder, "owl_boxes", lambda *a: [([0, 0, 9, 9], 0.02), ([9, 9, 20, 20], 0.01)])
    r = finder.judge_image(None, "a laptop", lambda b: pytest.fail("checked a hopeless box"), [2])
    assert r[0] is None and r[3] == "no_boxes"


def test_finder_takes_its_best_box_without_checking_the_rest(finder, monkeypatch):
    seen = []
    monkeypatch.setattr(finder, "owl_boxes", lambda *a: [([0, 0, 90, 90], 0.6), ([0, 0, 40, 40], 0.3)])
    pick = finder.judge_image(None, "a chair", lambda b: seen.append(b) or 0.2, [2])[0]
    assert pick[1] == [0, 0, 90, 90] and len(seen) == 1
