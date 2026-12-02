import numpy as np
import pytest

from pi5_voice_pkg.end_phrase import is_end_phrase
from pi5_voice_pkg.tts_node import heard_chime, sleep_chime


@pytest.mark.parametrize("text", [
    "Thanks Kino", "Thank you.", "That's all", "that's all, thanks", "Okay, bye!",
    "Bye bye Kino", "Go to sleep", "Kino, go to sleep please", "No thanks", "Thank you so much",
    "Alright, that's it", "Goodbye", "We're done", "Thanks Kino, that's all",
    "Thank you very much",
])
def test_endings(text):
    assert is_end_phrase(text)


@pytest.mark.parametrize("text", [
    "", "Kino", "Hey Kino", "Don't go to sleep", "Thank you, what about tomorrow?",
    "What time is it?", "No", "Okay", "Can you sleep in the kitchen", "Is it done?",
    "Thanks for the weather, now tell me the time", "Bye the way, where is my phone",
    "sleep mode on the laptop please",
])
def test_not_endings(text):
    assert not is_end_phrase(text)


def test_sleep_chime_is_short_soft_and_falls():
    c = sleep_chime(24000)
    assert 0.1 < len(c) / 24000 < 0.4
    assert np.abs(c).max() <= np.abs(heard_chime(24000)).max()
    half = len(c) // 2
    # falling: more zero crossings (higher pitch) in the first half
    zc = lambda x: int((np.diff(np.sign(x)) != 0).sum())
    assert zc(c[:half]) > zc(c[half:])
