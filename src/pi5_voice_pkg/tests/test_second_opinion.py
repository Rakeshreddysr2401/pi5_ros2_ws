import numpy as np

from pi5_voice_pkg.stt_node import SECOND_OPINION_MIN_S, speech_seconds


def test_silence_is_no_speech():
    assert speech_seconds(np.zeros(16000, np.float32)) == 0.0


def test_one_second_of_loud_audio():
    x = (0.1 * np.sin(np.arange(16000) / 5)).astype(np.float32)
    assert abs(speech_seconds(x) - 0.99) < 0.05
    assert speech_seconds(x) >= SECOND_OPINION_MIN_S


def test_quiet_room_noise_is_below_the_bar():
    rng = np.random.default_rng(0)
    x = (rng.standard_normal(32000) * 0.003).astype(np.float32)
    assert speech_seconds(x) < SECOND_OPINION_MIN_S


def test_int16_scale_accepted():
    x = (3000 * np.sin(np.arange(16000) / 5)).astype(np.float32)
    assert speech_seconds(x) > 0.9
