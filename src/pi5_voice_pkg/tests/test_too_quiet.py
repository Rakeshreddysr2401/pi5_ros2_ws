"""Woken but not one word understood: say so once, listen once more, then sleep (2026-12-24)."""
import collections
import time
from unittest.mock import MagicMock

import numpy as np

from pi5_voice_pkg.stt_node import STTNode


def _node(heard):
    n = MagicMock()
    n._acoustic, n._awake, n._wake_heard = True, True, heard
    n._tts_speaking, n._mute_until, n._diag_every, n._dbg_frames = False, 0.0, 0, 0
    n._in_speech, n._follow_up_s, n._sleep_cue = False, 9.0, True
    n._ring, n._wake_hist = collections.deque(maxlen=10), collections.deque(maxlen=10)
    n._wake.process.return_value = False
    n._vad.is_speech.return_value = False
    n._cue.armed = False
    n._awake_until = time.monotonic() - 1
    return n


def _tick(n):
    STTNode._on_audio(n, np.zeros((480, 1), np.int16), 480, None, None)
    return [c.args[0].data for c in n._cue_pub.publish.call_args_list]


def test_says_it_once_and_keeps_listening_then_sleeps():
    n = _node(heard=False)
    assert _tick(n) == ['too_quiet']
    assert n._awake and n._awake_until > time.monotonic() + 8
    assert _tick(n) == ['too_quiet']                  # the window is open: nothing more
    n._awake_until = time.monotonic() - 1
    assert _tick(n) == ['too_quiet', 'sleep'] and n._awake is False


def test_a_command_that_was_heard_ends_with_the_sleep_chime_only():
    n = _node(heard=True)
    assert _tick(n) == ['sleep'] and n._awake is False
