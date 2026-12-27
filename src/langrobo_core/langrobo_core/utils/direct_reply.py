"""Speak an action tool's result directly, without a second LLM call. Pure zone.

Why (docs/plans/AGENTS_PLAN.md A2): for "play some music" the brain called the
LLM once to pick the tool (2.3 s), ran it, then called the LLM AGAIN (2.4 s)
only to say "I am playing some music for you now". The tool's own result
already says what happened. Measured on 213 real turns: music 8.1 s median.

Only for results that say plainly what happened (music play/stop/pause/next,
an alarm/timer/reminder set). Anything else -- an error, a refusal, "nothing
is playing", an unknown shape -- returns None and the LLM answers as before,
so the robot never reads out a raw error. The sentence becomes the turn's
AIMessage, i.e. exactly what is heard is what the history keeps.
"""

from __future__ import annotations

import re

_BRACKETS = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")
_NOT_WORDY = re.compile(r"[^\w\s'&,.-]", re.UNICODE)
_SEPARATORS = re.compile(r"\s+(?:\||-|–|—|:|//)\s+")
MAX_TITLE_WORDS = 7


_JUNK = re.compile(r"^(official( music| lyric(al)?)?( video| audio)?|lyrics?|lyrical|full (video|song|audio)"
                   r"|hd|4k|audio|video|visuali[sz]er|slowed( & reverb)?|reverb)$", re.IGNORECASE)


def short_title(title: str) -> str:
    """A song/stream title as a person would say it: no emoji, no (Official
    Video) / [4K], at most 7 words. "Artist - Song" keeps both halves (live
    2026-12-13 "Post Malone, Swae Lee - Sunflower" was read as just the artists);
    a junk half ("| Official Video") is dropped."""
    t = _BRACKETS.sub(" ", title or "")
    halves = [h.strip() for h in _SEPARATORS.split(t) if h.strip()]
    halves = [h for h in halves if not _JUNK.match(_NOT_WORDY.sub(" ", h).strip())] or halves[:1]
    if len(halves) >= 2:
        a, b = (" ".join(_NOT_WORDY.sub(" ", h).split()) for h in halves[:2])
        if a and b:
            words = f"{a}, {b}".split()
            return " ".join(words[:MAX_TITLE_WORDS + 2]).strip(" ,.-")
    t = halves[0] if halves else ""
    # Emoji and symbols separate a title's parts ("Top Hits 2026 🔥Summer Mix 🎧
    # Shakira, ..."): the name is the first part with at least two words.
    parts = [p.strip() for p in _NOT_WORDY.split(t) if p.strip(" ,.-")]
    t = next((p for p in parts if len(p.split()) >= 2), parts[0] if parts else "")
    head = t.split(",", 1)[0]
    if len(head.split()) >= 3:      # "Top Hits Mix, Shakira, Avicii, ..." -> the name, not the list
        t = head
    words = [w for w in t.replace("_", " ").split() if w.strip(",.-")]
    return " ".join(words[:MAX_TITLE_WORDS]).strip(" ,.-")


def _music(result: str) -> str | None:
    r = (result or "").strip()
    low = r.lower()
    if low.startswith("playing ") and low.endswith(" again"):
        return "Resuming the music."
    if low.startswith("playing "):
        title = short_title(r[len("playing "):])
        return f"Playing {title}." if title else "Playing it now."
    if low.startswith("paused"):
        return "Paused the music."
    if low.startswith("stopped"):
        return "Stopped the music."
    return None            # "nothing is playing", "Could not do it: ...", refusals


def _reminder(result: str) -> str | None:
    r = (result or "").strip()
    if not r.startswith("Set: "):
        return None        # "Could not set it: ... Ask the user when."
    desc = r[len("Set: "):].rstrip(".").strip()       # alarms.describe(): "alarm, at 6:00 AM tomorrow"
    what, _, when = desc.partition(", ")
    if not what or not when:
        return None
    return f"Okay, {what} set {when}."


def _volume(result: str) -> str | None:
    # audio_device_node: "volume 70%", "volume 100% -- that is the maximum",
    # "muted", "unmuted, volume 40%". "volume is N%" is a question's answer: LLM.
    r = (result or "").strip()
    m = re.fullmatch(r"(?:unmuted, )?volume (\d+)%( -- that is the (maximum|minimum))?", r)
    if m:
        edge = f", the {m.group(3)}" if m.group(3) else ""
        return f"Volume {m.group(1)} percent{edge}."
    if r == "muted":
        return "Muted."
    return None


def _list(result: str) -> str | None:
    # tools/lists.py: add/remove/clear already speak a full sentence; "show"
    # ("The shopping list has 3: ...") is an answer the LLM may want to shorten.
    r = (result or "").strip()
    if re.match(r"(Added|Removed|Cleared) ", r) and "not on the" not in r and "already" not in r:
        return r.replace(" list (", " list, ").replace(" items).", " items.")
    return None


def _telegram(result: str) -> str | None:
    m = re.fullmatch(r"(Message delivered|Photo sent) to (.+?) on Telegram\.", (result or "").strip())
    if not m:
        return None        # failures carry "did not go through" + instructions: LLM
    return f"{'Sent' if m.group(1).startswith('Message') else 'Photo sent'} to {m.group(2)}."


def _reminders(result: str) -> str | None:
    r = (result or "").strip()
    return f"Okay, c{r[1:]}" if r.startswith("Cancelled: ") else None   # "list" answers: LLM


_LOWER_FIRST = frozenset("the a an my our your his her their this that these those we they it "
                         "there i".split()) - {"i"}


def _memory(result: str) -> str | None:
    # tools/memory.py remember/forget. Spoken directly ALSO for speed: a core
    # fact changes chat's HOUSEHOLD block, and a second call in the same turn
    # re-read ~4k prompt tokens -- 40 s live 2026-12-13 ("Hyderabad"); the idle
    # warm after the turn pays that instead.
    r = (result or "").strip()
    for head, say in (("Remembered: ", "Got it. I'll remember that"),
                      ("Already knew that: ", "I already know that"),
                      ("Forgot: ", "Okay, I've forgotten that")):
        if r.startswith(head):
            fact = r[len(head):].strip().rstrip(".")
            first = fact.split(" ", 1)[0]
            if first.lower() in _LOWER_FIRST:      # "The household ..." -> "the household ..."; names stay
                fact = first.lower() + fact[len(first):]
            return f"{say} {fact}."
    return None        # recall answers and refusals: LLM


def _search(result: str) -> str | None:
    # tools/approach.py, the search that goes on in the background. Any other
    # answer (arrived at once, not found, blocked) is the LLM's to tell.
    m = re.match(r"Looking for the (.+?) now -- searching in the background\.", (result or "").strip())
    return f"I'm looking for the {m.group(1)}." if m else None


def _go_to_place(result: str) -> str | None:
    m = re.match(r"Navigation started: heading to '([^']+)' \(", (result or "").strip())
    return f"I'm heading to the {m.group(1)}." if m else None


def _follow(result: str) -> str | None:
    # tools/follow.py, voice only: over Telegram the result carries more to say.
    r = (result or "").strip()
    if r.startswith("Following you now, about a metre behind."):
        return "Following you now. Say stop when you want me to stop."
    if r.startswith("Coming to you now: I'll stop about a metre away."):
        return "Coming to you now."
    if r.startswith("I can't see anyone yet, so I'm turning around to look for you."):
        return "I can't see you yet, so I'm turning around to look for you."
    return None


_DIRECT = {"memory": _memory, "music": _music, "set_reminder": _reminder, "speaker_volume": _volume,
           "household_list": _list, "send_telegram_message": _telegram,
           "send_telegram_photo": _telegram, "reminders": _reminders,
           "approach_described_object": _search, "navigate_to_pose": _go_to_place,
           "follow_person": _follow}
DIRECT_TOOLS = frozenset(_DIRECT)

# One request per sentence: "play some music and tell me the time" must reach
# the LLM, which can do the second half. Structural, not a phrase list.
_MORE_THAN_ONE = re.compile(r"\b(and|then|also|after that|plus)\b", re.IGNORECASE)
_PREFIX_TAGS = re.compile(r"^(\s*\[[^\]]*\]\s*)+")


def single_request(user_text: str) -> bool:
    return not _MORE_THAN_ONE.search(_PREFIX_TAGS.sub("", user_text or ""))


def direct_reply(tool_name: str, result: str) -> str | None:
    """The sentence to speak for this tool result, or None (let the LLM answer)."""
    fn = _DIRECT.get(tool_name)
    return fn(result) if fn else None
