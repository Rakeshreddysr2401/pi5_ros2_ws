"""tts_node.trim_silence: cues are rendered once and play with the mic muted after every wake."""
import numpy as np

from pi5_voice_pkg.tts_node import trim_silence

SR = 22050


def tone(s):
    t = np.arange(int(s * SR)) / SR
    return (0.5 * np.sin(2 * np.pi * 300 * t)).astype(np.float32)


def test_trailing_silence_is_cut_like_the_9_s_sarvam_cue():
    x = np.concatenate([np.zeros(int(0.3 * SR), np.float32), tone(0.9), np.zeros(int(7.8 * SR), np.float32)])
    y = trim_silence(x, SR)
    assert 0.9 <= len(y) / SR <= 1.05          # speech + 2 x 50 ms margin


def test_quiet_gap_inside_speech_is_kept():
    x = np.concatenate([tone(0.4), np.zeros(int(0.25 * SR), np.float32), tone(0.4)])
    assert len(trim_silence(x, SR)) == len(x)


def test_all_silence_and_empty_are_returned_unchanged():
    z = np.zeros(SR, np.float32)
    assert len(trim_silence(z, SR)) == SR
    assert len(trim_silence(np.zeros(0, np.float32), SR)) == 0


def test_the_wake_chime_is_short_and_not_clipped():
    from pi5_voice_pkg.tts_node import wake_chime
    c = wake_chime(24000)
    assert len(c) / 24000 <= 0.2          # the mic is muted while it plays
    assert 0.1 < abs(c).max() < 1.0
