"""Faces -- who is who: "remember me, I'm Rakesh", "who am I?", "forget my face".

The Jetson does the seeing (perception/nodes/face_id_node.py, `./rover face`): it finds faces in the
colour camera, turns each into a fingerprint and names it from the family it has met, or "guest". These
tools only ask it (ROS2Bridge.face_command) and say the answer. Fingerprints and one small picture per
person stay on the robot (Jetson ~/rover/maps/faces); nothing goes to any cloud.

Bound only with LANGROBO_FACES=1 (like LANGROBO_FOLLOW): off, no schema is shipped and every prompt
is byte-identical to before.

Who may:
  - remember_face: in person only (a voice or Studio turn) -- the face has to be in front of the camera.
    A Telegram sender is told to do it in front of the robot.
  - forget_face: the person themselves, in front of the camera, or someone in LANGROBO_FACE_ADMINS
    (names, comma separated: the family's "boss") -- so a guest cannot erase the family.
  - who_is_here: anyone; it only says names of people in front of the robot right now.
"""

import logging
import os
from typing import Annotated

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from . import _bridge
from ..services import greeter as _people

logger = logging.getLogger(__name__)

FACES_ENABLED = os.environ.get("LANGROBO_FACES", "0").strip().lower() not in (
    "", "0", "false", "no", "off")
ENROLL_S = 15            # how long the Jetson looks (face_id_node: 5..60)
GUEST = "guest"


def _admins() -> set[str]:
    return {n.strip().lower() for n in os.environ.get("LANGROBO_FACE_ADMINS", "").split(",") if n.strip()}


def _in_person(state: dict | None) -> bool:
    return (state or {}).get("channel", "voice") in ("voice", "studio")


def _say(state: dict | None, text: str) -> None:
    """A complete spoken line while the tool runs (approach._say's rule: voice turns only)."""
    if (state or {}).get("channel") != "voice":
        return
    try:
        _bridge.get().publish_speech(text)
    except Exception:                                   # noqa: BLE001
        pass


def _show(title: str, text: str = "") -> None:
    try:
        from ..screen import ui
        ui.show("notice", title=title, text=text, seconds=30)
    except Exception:                                   # noqa: BLE001
        pass


def _who() -> dict:
    """{"ok", "names": [known people in view], "faces": n, "known": [everyone met]} or unavailable."""
    bridge = _bridge.get()
    seen = bridge.face_command({"cmd": "who"}, timeout_s=6.0)
    if seen.get("unavailable"):
        return seen
    known = bridge.face_command({"cmd": "list"}, timeout_s=4.0)
    return {"ok": True, "names": seen.get("names") or [], "faces": int(seen.get("faces") or 0),
            "known": known.get("names") or []}


@tool
def remember_face(name: str, nickname: str = "",
                  state: Annotated[dict | None, InjectedState] = None) -> str:
    """Learn the face of the person in front of the robot, under their name, so the robot knows
    them from now on. Use for "remember me, I'm Rakesh", "remember my face", "this is my mom,
    remember her face", "learn my face". name: their name, as they said it; nickname: only if they
    said one ("call me Rakhi"). Said again by someone already known, it adds views. It takes about
    15 seconds of them looking at the camera; this tool tells them what to do. No name said: ask
    their name first, do not guess."""
    name = " ".join((name or "").split()).strip(" .,!?")
    if not name or name.lower() in (GUEST, "me", "my face", "face"):
        return "Ask what name to save them under first."
    if not _in_person(state):
        return (f"Learning a face needs {name} in front of the robot's camera. Tell them to ask me "
                f"in person: \"Kino, remember me, I'm {name}\".")
    bridge = _bridge.get()
    _say(state, f"Okay {name}, look at my camera for about fifteen seconds, and slowly turn your head "
                f"a little left and right.")
    _show(f"Learning {name}'s face", "Look at the camera. Turn your head slowly.")
    res = bridge.face_command({"cmd": "enroll", "name": name, "seconds": ENROLL_S},
                              timeout_s=ENROLL_S + 15)
    if res.get("unavailable"):
        return f"I can't learn faces right now: {res.get('msg')}."
    if not res.get("ok"):
        why = res.get("msg") or "I could not see a face clearly"
        _show("Couldn't save the face", why)
        return f"I couldn't save {name}'s face: {why}. Say \"remember me\" to try again."
    if nickname.strip():
        _people.set_person(name, nickname=nickname)
    _show(f"Hi {_people.call_name(name)}!", "I'll know you from now on.")
    logger.info("faces: learnt %s (%s looks kept)", name, res.get("samples"))
    return (f"Saved {name}'s face ({res.get('samples')} views). From now on I'll know {name} when they "
            f"are in front of me, about an arm's length to a metre away.")


@tool
def who_is_here(state: Annotated[dict | None, InjectedState] = None) -> str:
    """Who is in front of the robot right now, by their face -- and who the robot has met. Use for
    "who am I?", "do you know me?", "who is in front of you?", "who is this?", "can you see me?",
    "who do you know?". Greet a person it knows by name (or the nickname in HOUSEHOLD)."""
    w = _who()
    if w.get("unavailable"):
        return f"I can't tell who anyone is right now: {w.get('msg')}."
    known = ", ".join(w["known"]) if w["known"] else "nobody yet"
    names, faces = w["names"], w["faces"]
    people = [_people.describe(n) for n in names if n != GUEST]
    if people:
        strangers = faces - len(people)
        more = f", and {strangers} face I don't know" if strangers == 1 else (
            f", and {strangers} faces I don't know" if strangers > 1 else "")
        return f"In front of me: {', '.join(people)}{more}. (People I know: {known}.)"
    if faces:
        return (f"I can see {'a face' if faces == 1 else f'{faces} faces'}, but I don't know "
                f"{'them' if faces else ''} yet (or they're too far -- come within about a metre). "
                f"They can say \"remember me, I'm <name>\". (People I know: {known}.)")
    return (f"I don't see anyone's face right now -- come in front of my camera, about a metre away. "
            f"(People I know: {known}.)")


@tool
def forget_face(name: str = "", state: Annotated[dict | None, InjectedState] = None) -> str:
    """Delete a person's saved face, so the robot no longer knows them. Use for "forget my face",
    "forget Rakesh's face", "delete my face". name: whose face, as they said it; empty for "my
    face" (the person in front of the camera)."""
    bridge = _bridge.get()
    w = _who()
    if w.get("unavailable"):
        return f"I can't change saved faces right now: {w.get('msg')}."
    here = [n for n in w["names"] if n != GUEST]
    target = " ".join((name or "").split()).strip(" .,!?")
    if not target or target.lower() in ("me", "my face", "mine"):
        if len(here) != 1:
            return ("Whose face should I forget? I need to see exactly one person I know in front of "
                    "me, or hear the name.")
        target = here[0]
    allowed = target.lower() in {n.lower() for n in here} or bool(_admins() & {n.lower() for n in here})
    if not allowed and _in_person(state):
        return (f"Only {target} themselves (in front of my camera) or the family's admin can remove "
                f"{target}'s face.")
    if not _in_person(state):
        return "Forgetting a face has to be asked in person, in front of my camera."
    res = bridge.face_command({"cmd": "forget", "name": target}, timeout_s=5.0)
    if res.get("ok"):
        _people.forget_person(target)
        _show("Face forgotten", f"{target}'s face is deleted from this robot.")
        return f"Done -- I've deleted {target}'s face. I won't recognise {target} any more."
    return f"I couldn't forget that face: {res.get('msg') or 'no answer'}."


FACE_TOOLS = [remember_face, who_is_here, forget_face] if FACES_ENABLED else []
