"""Look ahead before remembering, and one misheard word (2026-12-24, "the blue COLLEGE
spray bottle": the Colin stood in the first photo; the robot went to the water bottle)."""
import pytest

from langrobo_core.tools import approach as ap
from langrobo_core.tools import frame_memory as fm
from langrobo_core.tools.approach import approach_described_object

from test_object_memory import STATE, _grounded

BOX, WATER = (206, 111, 228, 171), (378, 60, 420, 180)


@pytest.fixture
def mac(monkeypatch):
    """The Mac's finder, scripted: looks = one (found, near) per photo; yes = close-ups that say yes."""
    s = {"looks": [], "yes": set(), "asked": [], "recalls": 0}

    def check(jpeg, desc, near=None):
        found, miss = s["looks"].pop(0) if s["looks"] else (None, None)
        if miss and near is not None:
            near.append(miss)
        return found

    def recall(*a):
        s["recalls"] += 1
        return None, None
    monkeypatch.setattr(fm, "ENABLED", True)
    monkeypatch.setattr(fm, "check_photo", check)
    monkeypatch.setattr(fm, "sighting", recall)
    monkeypatch.setattr(fm, "close_up", lambda j, box, w: s["asked"].append((box, w)) or (box, w) in s["yes"])
    monkeypatch.setattr(ap._recall, "ask", lambda *a, **k: {"ok": True, "photo": None})
    monkeypatch.setattr(ap, "_from_memory", lambda b, d: (None, None))
    return s


def _go(words):
    return approach_described_object.invoke({"description": words, "state": dict(STATE)})


def test_in_view_goes_without_asking_memory_or_turning(robot, scripted, mac):
    mac["looks"] = [((217.0, 141.0, BOX), None)]
    robot.replies = [_grounded(1.2, 0.0, depth=1.2)]
    _go("the helmet")
    assert robot.navs and scripted[0] == [] and mac["recalls"] == 0


def test_view_ahead_is_not_looked_at_twice(robot, scripted, mac):
    mac["looks"] = [(None, None), ((217.0, 141.0, BOX), None)]
    robot.replies = [_grounded(0.0, 1.2, depth=1.2)]
    _go("the helmet")
    assert robot.navs and scripted[0] == [45]


def test_one_misheard_word_goes_to_the_right_bottle(robot, scripted, mac, monkeypatch):
    monkeypatch.setattr(ap._viewpoints, "next_viewpoint", lambda *a: None)
    mac["looks"] = [(None, (BOX, 0.109)), (None, (WATER, 0.124))]        # the wrong one matches better
    mac["yes"] = {(BOX, "blue spray bottle")}
    robot.replies = [_grounded(1.2, 0.0, depth=1.2)]
    out = _go("the blue college spray bottle")
    assert "found a blue spray bottle" in out and robot.navs[-1][3] == "near the blue spray bottle", out


def test_words_left_out_keep_colour_and_kind():
    assert ap.one_word_less("the blue college spray bottle") == ["blue spray bottle", "blue college bottle"]
    assert ap.one_word_less("the life chair") == ["chair"]
    assert ap.one_word_less("the red chair") == [] and ap.one_word_less("the helmet") == []


def test_check_photo_hands_back_the_near_miss(monkeypatch):
    import io
    import json
    r = {"ok": True, "found": None, "near": {"box": list(BOX), "margin": 0.109}}
    monkeypatch.setattr(fm, "ENABLED", True)
    monkeypatch.setattr(fm.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(json.dumps(r).encode()))
    near = []
    assert fm.check_photo(b"x", "a bottle", near=near) is None and near == [(BOX, 0.109)]


def test_a_near_miss_never_beats_the_real_thing_later_in_the_circle(robot, scripted, mac):
    """"The water bottle" in front of the Colin: "bottle" would fit, the water bottle is behind."""
    mac["looks"] = [(None, (BOX, 0.12)), (None, None), ((400.0, 120.0, WATER), None)]
    mac["yes"] = {(BOX, "bottle")}
    robot.replies = [_grounded(-0.5, 1.2, depth=1.3)]
    out = _go("the water bottle")
    assert robot.navs[-1][3] == "near the water bottle" and mac["asked"] == [], out


def test_the_slow_photo_question_is_not_asked_after_the_frame_memory(robot, scripted, mac, monkeypatch):
    monkeypatch.setattr(fm, "sighting", lambda *a: (None, {"found": []}))
    monkeypatch.setattr(ap._recall, "ask", lambda *a, **k: pytest.fail("27 s for a worse answer"))
    mac["looks"] = [(None, None), ((217.0, 141.0, BOX), None)]
    robot.replies = [_grounded(0.0, 1.2, depth=1.2)]
    _go("the helmet")
    assert robot.navs


def test_memory_checks_each_photo_once(monkeypatch):
    import importlib.util
    import io
    import pathlib

    from PIL import Image
    p = pathlib.Path(__file__).resolve().parents[3] / "scripts/mac_mini/kino_find.py"
    spec = importlib.util.spec_from_file_location("kino_find_u", p)
    kf = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(kf)
    hit = lambda i, t: {"id": i, "margin": 0.13, "stamp_ns": t, "age_s": 1.0, "score": 0.6}  # noqa: E731
    monkeypatch.setattr(kf, "_get", lambda path: {"hits": [hit(9, 9), hit(9, 9), hit(9, 9), hit(5, 5)]})
    b = io.BytesIO()
    Image.new("RGB", (40, 30)).save(b, "JPEG")
    monkeypatch.setattr(kf.urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b.getvalue()))
    judged = []

    def judge(im, words, verify, left):
        judged.append(1)
        return ((0.2, [1, 2, 3, 4], 0.5), "embedding", 0.2, None, None) if len(judged) == 2 \
            else (None, None, 0.05, "box_match_too_weak", None)
    monkeypatch.setattr(kf, "judge_image", judge)
    assert [f["id"] for f in kf.find("a water bottle", 6, 1)["found"]] == [5] and len(judged) == 2


@pytest.mark.parametrize("x, seen", [(1.05, True), (2.2, False)])
def test_arrival_trusts_a_near_miss_only_where_it_drove_to(robot, scripted, mac, monkeypatch, x, seen):
    monkeypatch.setattr(ap, "_job", {"description": "the water bottle", "target": "the water bottle",
                                     "found_at": (1.0, 0.0), "state": dict(STATE), "then": "", "retry": True})
    mac["looks"] = [(None, (WATER, 0.146))]
    robot.replies = [_grounded(x, 0.0), _grounded(x, 0.0)]
    assert ("I can see the water bottle" in ap.arrival_check("the water bottle")) is seen


@pytest.mark.parametrize("x, circles", [(1.1, False), (2.0, True)])
def test_memory_and_a_near_miss_at_the_same_spot_agree(robot, scripted, mac, monkeypatch, x, circles):
    """The memory's own check confirmed it there; one unsure look at that spot does not undo it."""
    monkeypatch.setattr(ap._viewpoints, "next_viewpoint", lambda *a: None)
    monkeypatch.setattr(fm, "sighting", lambda *a: (
        {"ok": True, "photo": None, "from_frames": True, "age_s": 15.0, "distance_m": 1.1, "bearing_deg": -28.0,
         "placed": {"x": 1.1, "y": 0.0}}, {"found": [1]}))
    mac["looks"] = [(None, None), (None, (BOX, 0.109))]
    robot.replies = [_grounded(x, 0.0)] * 3
    _go("the blue college spray bottle")
    assert (45 in scripted[0]) is circles
