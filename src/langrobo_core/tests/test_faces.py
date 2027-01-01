"""Faces (tools/faces.py): "remember me, I'm Rakesh", "who am I?", "forget my face" -- asked of the
Jetson's face_id through ROS2Bridge.face_command. A fake bridge plays the Jetson here."""
import pytest

from langrobo_core.tools import _bridge
from langrobo_core.tools import faces


class FakeJetson:
    def __init__(self, in_view=(), faces_n=None, known=("Rakesh",), enroll=None, running=True):
        self.in_view, self.known, self.running = list(in_view), list(known), running
        self.faces_n = len(self.in_view) if faces_n is None else faces_n
        self.enroll = enroll or {"ok": True, "msg": "saved", "samples": 30}
        self.cmds, self.said = [], []

    def face_command(self, cmd, timeout_s):
        self.cmds.append(cmd["cmd"])
        if not self.running:
            return {"ok": False, "unavailable": True, "msg": "face recognition is not running"}
        if cmd["cmd"] == "who":
            return {"ok": True, "names": sorted(set(self.in_view)), "faces": self.faces_n}
        if cmd["cmd"] == "list":
            return {"ok": True, "names": self.known}
        if cmd["cmd"] == "enroll":
            assert cmd["name"] and timeout_s > cmd["seconds"]
            return self.enroll
        if cmd["cmd"] == "forget":
            ok = cmd["name"] in self.known
            if ok:
                self.known.remove(cmd["name"])
            return {"ok": ok, "msg": "forgot" if ok else f"no one called {cmd['name']}"}

    def publish_speech(self, text):
        self.said.append(text)


VOICE = {"channel": "voice"}
TELEGRAM = {"channel": "telegram", "sender_name": "Amma", "sender_role": "family"}


@pytest.fixture
def jetson(monkeypatch):
    j = FakeJetson()
    _bridge.init(j)
    monkeypatch.setattr(faces, "_show", lambda *a, **k: None)
    yield j
    _bridge.init(None)


def call(tool, state, **args):
    return tool.invoke({**args, "state": dict(state)})


def test_remember_in_person_tells_them_what_to_do_and_saves(jetson):
    out = call(faces.remember_face, VOICE, name="Rakesh")
    assert jetson.cmds == ["enroll"] and "Saved Rakesh" in out
    assert jetson.said and "look at my camera" in jetson.said[0].lower()


def test_remember_needs_a_name(jetson):
    for name in ("", "me", "guest"):
        assert "name" in call(faces.remember_face, VOICE, name=name).lower()
    assert jetson.cmds == []


def test_remember_is_refused_from_telegram(jetson):
    out = call(faces.remember_face, TELEGRAM, name="Amma")
    assert jetson.cmds == [] and "in person" in out


def test_remember_failure_is_said_not_hidden(jetson):
    jetson.enroll = {"ok": False, "msg": "I saw you only 3 times -- come closer"}
    out = call(faces.remember_face, VOICE, name="Rakesh")
    assert "couldn't save" in out and "come closer" in out


def test_who_names_known_people_and_counts_strangers(jetson):
    jetson.in_view, jetson.faces_n = ["Rakesh", "guest"], 2
    out = call(faces.who_is_here, VOICE)
    assert "Rakesh" in out and "1 face I don't know" in out


def test_who_with_only_a_stranger_suggests_enrolling(jetson):
    jetson.in_view, jetson.faces_n = ["guest"], 1
    out = call(faces.who_is_here, VOICE)
    assert "don't know" in out and "remember me" in out and "Rakesh" in out   # who it does know


def test_who_with_nobody(jetson):
    assert "don't see anyone" in call(faces.who_is_here, VOICE)


def test_face_node_off_is_said(jetson):
    jetson.running = False
    for tool, args in ((faces.who_is_here, {}), (faces.remember_face, {"name": "Rakesh"}),
                       (faces.forget_face, {})):
        assert "not running" in call(tool, VOICE, **args)


def test_forget_my_face_is_the_person_in_view(jetson):
    jetson.in_view = ["Rakesh"]
    out = call(faces.forget_face, VOICE)
    assert "deleted Rakesh" in out and jetson.known == []


def test_a_guest_cannot_erase_the_family(jetson, monkeypatch):
    monkeypatch.delenv("LANGROBO_FACE_ADMINS", raising=False)
    jetson.in_view, jetson.faces_n = ["guest"], 1
    out = call(faces.forget_face, VOICE, name="Rakesh")
    assert "Only Rakesh" in out and jetson.known == ["Rakesh"]


def test_the_admin_may_forget_someone_else(jetson, monkeypatch):
    monkeypatch.setenv("LANGROBO_FACE_ADMINS", "Rakesh")
    jetson.known = ["Rakesh", "Ravi"]
    jetson.in_view = ["Rakesh"]
    out = call(faces.forget_face, VOICE, name="Ravi")
    assert "deleted Ravi" in out and jetson.known == ["Rakesh"]


def test_forget_is_refused_from_telegram(jetson):
    jetson.in_view = ["Rakesh"]
    assert "in person" in call(faces.forget_face, TELEGRAM, name="Rakesh")
    assert jetson.known == ["Rakesh"]


def test_who_says_what_to_call_them(jetson, tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    from langrobo_core.services import greeter
    greeter.set_person("Rakesh", nickname="Rakhi")
    jetson.in_view = ["Rakesh"]
    assert "Rakesh (call them Rakhi)" in call(faces.who_is_here, VOICE)


def test_remember_with_a_nickname_keeps_it_and_forget_removes_it(jetson, tmp_path, monkeypatch):
    monkeypatch.setenv("LANGROBO_STATE_DIR", str(tmp_path))
    from langrobo_core.services import greeter
    call(faces.remember_face, VOICE, name="Priya", nickname="Pinky")
    assert greeter.nickname("Priya") == "Pinky"
    jetson.known.append("Priya")
    jetson.in_view = ["Priya"]
    call(faces.forget_face, VOICE)
    assert greeter.person("Priya") == {}
