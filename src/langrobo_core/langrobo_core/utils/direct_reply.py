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


_DIRECT = {"music": _music, "set_reminder": _reminder}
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
