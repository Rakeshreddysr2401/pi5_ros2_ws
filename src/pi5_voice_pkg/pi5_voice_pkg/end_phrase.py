"""Phrases that end a conversation: "thanks Kino", "that's all", "bye", "go to sleep".

Owner 2026-12-02: after the answer the robot kept listening to the room for the
rest of the follow-up window. Saying one of these puts it to sleep at once (with
the sleep chime) and nothing goes to the brain.

Only a sentence that IS an ending counts: "thank you, what about tomorrow?" is a
question, "don't go to sleep" is not an ending. The sentence must be made only of
end phrases, the robot's name and filler words ("ok", "alright", "please").
"""
import re

DEFAULT_END_PHRASES = (
    "that's all", "that is all", "thats all", "that's it", "thats it",
    "thank you", "thanks", "thank you so much", "thanks a lot", "no thanks", "no thank you",
    "bye", "bye bye", "goodbye", "good bye", "see you", "see you later",
    "go to sleep", "sleep", "you can sleep", "you can go to sleep",
    "nothing else", "i'm done", "im done", "we are done", "we're done",
)

FILLER = ("ok", "okay", "hey", "so", "please", "now", "then", "alright", "fine", "good", "great",
          "nice", "cool", "very", "much")


def _words(text: str) -> list:
    return re.findall(r"[a-z']+", (text or "").lower().replace("’", "'"))


def is_end_phrase(text: str, aliases=("kino", "hey kino"), phrases=DEFAULT_END_PHRASES,
                  filler=FILLER) -> bool:
    words = _words(text)
    if not words or len(words) > 10:
        return False
    names = {w for a in aliases for w in _words(a)}
    words = [w for w in words if w not in names]
    want = {tuple(_words(p)) for p in phrases if _words(p)}
    fill = set(filler)
    # ok[i]: words[:i] is made of end phrases and filler; at least one real phrase needed.
    n = len(words)
    ok = [None] * (n + 1)                 # None = impossible, else "has a phrase" flag
    ok[0] = False
    for i in range(n):
        if ok[i] is None:
            continue
        if words[i] in fill:
            ok[i + 1] = ok[i + 1] or ok[i]
        for p in want:
            if tuple(words[i:i + len(p)]) == p:
                ok[i + len(p)] = True
    return bool(ok[n])
