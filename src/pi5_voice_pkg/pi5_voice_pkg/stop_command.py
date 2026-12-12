"""Is this utterance a stop command? Pure: no rclpy, no audio.

A stop must work at any moment -- mid-answer, over music, after the follow-up
limit -- so it is decided before anything else in stt_node. It must also not
fire on a sentence that merely CONTAINS a stop word ("don't stop", "stop by
the shop later"): a real stop is short and made only of stop words, the
robot's name and filler.

Fillers include what is being stopped ("the music", "it"): live 2026-12-10
"Stop the music" was not a stop, went the normal way, hit the follow-up limit
and was dropped twice while the song kept playing.
"""

import re

NEGATIONS = ('dont', "don't", 'do not', 'never', 'without', 'not')
DEFAULT_FILLERS = ('please', 'now', 'just', 'hey', 'ok', 'okay')
MAX_WORDS = 5


def is_stop_command(text: str, stop_words, aliases=(), fillers=DEFAULT_FILLERS) -> bool:
    low = text.lower()
    if any(neg in low for neg in NEGATIONS):
        return False
    words = re.findall(r"[\w']+", low)
    if not words or len(words) > MAX_WORDS:
        return False
    stops = {w.lower() for w in stop_words}
    if not any(w in stops for w in words):
        return False
    allowed = stops | {a.lower() for a in aliases} | {f.lower() for f in fillers}
    return all(w in allowed for w in words)
