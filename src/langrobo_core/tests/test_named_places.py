"""Named places: "save this place as the dining table" -> "go to the dining table"
(owner, 2026-12-22). The saved key and the spoken name must meet, and the robot must
say truthfully whether a place survives a restart."""
import pytest

from langrobo_core.bridges.stub import StubBridge
from langrobo_core.services import object_memory as om
from langrobo_core.tools import _bridge
from langrobo_core.tools import movement as mv
from langrobo_core.tools.approach import list_saved_locations

STATE = {"messages": []}


class Robot(StubBridge):
    def __init__(self):
        super().__init__()
        self.lasts, self.went = True, []

    def get_current_pose(self):
        return (1.234, -0.5, 90.0)

    def get_origin_epoch(self):
        return 7.0

    def add_known_location(self, name, x, y, yaw_deg):
        super().add_known_location(name, x, y, yaw_deg)
        return self.lasts

    def start_nav_to_pose(self, x, y, yaw_deg, label=""):
        self.went.append((x, y, yaw_deg, label))


@pytest.fixture
def robot(tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_OBJECT_MEMORY", str(tmp_path / "om.json"))
    om.set_home(None)
    monkeypatch.setattr(mv, "teleop_is_manual", lambda: False)
    monkeypatch.setattr(mv, "ensure_head_centred", lambda b: None)
    monkeypatch.setattr(mv, "view_stale_note", lambda: "")
    b = Robot()
    monkeypatch.setattr(_bridge, "get", lambda: b)
    return b


def save(name):
    return mv.save_location.invoke({"name": name, "state": dict(STATE)})


def go(name):
    return mv.navigate_to_pose.invoke({"location": name, "state": dict(STATE)})


@pytest.mark.parametrize("saved,asked", [
    ("dining table", "dining table"), ("the Dining Table", "dining_table"),
    ("dining_table", "the dining table."), ("Hall", "the hall"), ("TV-unit", "tv unit")])
def test_a_saved_place_is_found_however_it_is_said(robot, saved, asked):
    save(saved)
    assert "Navigation started" in go(asked)
    assert robot.went[0][:3] == (1.23, -0.5, 90.0)


def test_a_name_that_is_only_a_lead_word_is_kept():
    assert mv.place_key("the") == "the" and mv.place_key(" ?! ") == ""


def test_no_name_is_asked_for_and_nothing_is_saved(robot):
    assert "ask the user what" in save("  ") and robot.get_known_locations() == {}


def test_it_says_whether_the_place_survives_a_restart(robot):
    assert "after a restart" in save("hall")
    robot.lasts = False
    assert "only until my next restart" in save("hall")


def test_unknown_place_lists_the_others_and_does_not_drive(robot):
    save("dining table")
    out = go("garage")
    assert "Unknown" in out and "dining table" in out and robot.went == []
    assert "dining table" in list_saved_locations.invoke({})


def test_a_remembered_thing_is_driven_to_by_the_approach(robot, monkeypatch):
    from langrobo_core.tools import approach as ap
    asked = []
    monkeypatch.setattr(ap.approach_described_object, "func",
                        lambda **kw: asked.append(kw) or "On my way to the tv unit.")
    om.remember("tv unit", 2.0, 1.0, None, 7.0, pinned=True)
    out = mv.navigate_to_pose.invoke({"location": "tv unit", "then": "wave", "state": dict(STATE)})
    assert out == "On my way to the tv unit." and robot.went == []
    assert asked[0]["description"] == "tv unit" and asked[0]["then"] == "wave"


def test_a_saved_place_wins_over_a_thing_of_the_same_name(robot):
    om.remember("tv unit", 2.0, 1.0, None, 7.0, pinned=True)
    save("tv unit")
    assert "Navigation started" in go("tv unit")


@pytest.mark.parametrize("name", ["current location", "this place", "Here", "the location"])
def test_a_word_that_names_nothing_is_not_saved(robot, name):
    assert "Not saved" in save(name) and robot.get_known_locations() == {}


def test_part_of_a_name_finds_the_only_place_that_has_it(robot):
    save("Ajay Hall")
    assert "heading to 'ajay hall'" in go("HALL")


def test_part_of_a_name_that_fits_two_places_is_asked_about(robot):
    save("child bedroom"); save("guest bedroom")
    assert "Unknown" in go("bedroom") and robot.went == []


def test_navigate_is_told_the_saved_places(robot):
    from langrobo_core.registry import SPECS
    assert "None yet" in SPECS["navigate"].context()
    save("child bedroom")
    assert "child bedroom" in SPECS["navigate"].context()
