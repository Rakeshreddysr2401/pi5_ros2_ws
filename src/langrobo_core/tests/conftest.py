"""Shared test setup.

Object memory (services/object_memory) is a FILE shared by agent_node and
Studio, ~/.langrobo/object_memory.json on the robot. Any test that runs a
tool which finds something would otherwise write into the live robot's
memory -- and read whatever the robot really saw into the test. Every test
gets its own empty file instead.
"""

import os

import pytest

# Fixtures many test files share, registered once here instead of imported
# into each file: fake_twist (geometry_msgs without ROS) and legs from
# test_movement; robot (a scripted bridge) and scripted (camera + VLM replies)
# from test_object_memory.
from test_movement import fake_twist, legs  # noqa: E402,F401
from test_object_memory import robot, scripted  # noqa: E402,F401

# Tests never trace. A LangSmith key exported in the developer's shell would
# otherwise send every test's fake LLM run to the robot's real project.
for _k in ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGSMITH_TRACING_V2"):
    os.environ.pop(_k, None)
os.environ.pop("LANGROBO_TRACING", None)


@pytest.fixture(autouse=True)
def _isolated_object_memory(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_OBJECT_MEMORY", str(tmp_path / "object_memory.json"))


@pytest.fixture(autouse=True)
def _no_background_photo_survey(request, monkeypatch):
    """Tools submit every photo to the background survey (tools/survey.py),
    whose worker calls the real vision model. Tests queue nothing -- except
    test_survey.py, which tests the survey itself with its own fakes."""
    if request.module.__name__.endswith("test_survey"):
        return
    from langrobo_core.tools import survey
    monkeypatch.setattr(survey, "submit", lambda *a, **k: False)


@pytest.fixture(autouse=True)
def _teleop_reads_auto(request, monkeypatch):
    """The MANUAL guard asks the LIVE teleop page (127.0.0.1:8091) before any
    move. On the robot that page is up, so the whole motion suite passed or
    failed with the real switch: 22 tests failed on 2026-10-02 only because
    someone had left it in MANUAL. Every test sees AUTO -- except
    test_manual_guard.py, which sets the switch itself (and reads the real
    function on purpose)."""
    if request.module.__name__.endswith("test_manual_guard"):
        return
    from langrobo_core.tools import movement
    monkeypatch.setattr(movement, "teleop_is_manual", lambda: False)


@pytest.fixture(autouse=True)
def _no_live_frame_memory(request, monkeypatch):
    """approach.py asks the LIVE frame memory on the Mac first (tools/frame_memory.py). On the robot it is
    up, so 26 tests took other paths -- they found the real helmet (2026-11-21). Every test sees it off --
    except test_frame_memory.py, which tests it with its own fakes."""
    if request.module.__name__.endswith("test_frame_memory"):
        return
    from langrobo_core.tools import frame_memory
    monkeypatch.setattr(frame_memory, "ENABLED", False)
    # The tests of the frame-memory way switch it on by ENABLED; the "photos" way (the demo
    # default) has its own: test_go_near_photos_way.py.
    from langrobo_core.tools import approach
    monkeypatch.setattr(approach, "_GO_NEAR_FRAMES", True)
