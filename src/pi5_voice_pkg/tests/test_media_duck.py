from pi5_voice_pkg.media_node import (DUCK_FRACTION, LISTEN_DUCK_FRACTION, duck_factor,
                                      hold_action, playable_entry)


def test_music_is_down_from_the_wake_word_on():
    """Live 2026-12-10: 'stop the music' over the song reached STT empty."""
    assert duck_factor(speaking=False, turn_running=False, listening=True) == LISTEN_DUCK_FRACTION
    assert LISTEN_DUCK_FRACTION < DUCK_FRACTION


def test_music_is_down_while_the_robot_talks_or_thinks():
    assert duck_factor(True, False, False) == DUCK_FRACTION
    assert duck_factor(False, True, False) == DUCK_FRACTION


def test_full_level_when_asleep_and_quiet():
    assert duck_factor(False, False, False) == 1.0


def test_live_streams_are_skipped():
    """The 24/7 'Top Hits 2026' live mix failed and was announced anyway."""
    assert not playable_entry({'url': 'u', 'live_status': 'is_live'})
    assert not playable_entry({'url': 'u', 'live_status': 'is_upcoming'})
    assert playable_entry({'url': 'u', 'live_status': 'was_live'})
    assert playable_entry({'url': 'u', 'live_status': None})
    assert not playable_entry({'live_status': None})
    assert not playable_entry(None)


def test_the_song_pauses_while_listening_and_plays_on_after():
    assert hold_action(listening=True, held=False, user_paused=False, playing=True) == 'pause'
    assert hold_action(listening=True, held=True, user_paused=False, playing=True) is None
    assert hold_action(listening=False, held=True, user_paused=False, playing=True) == 'resume'


def test_a_user_pause_or_stop_is_never_undone():
    assert hold_action(listening=True, held=False, user_paused=True, playing=True) is None
    assert hold_action(listening=False, held=True, user_paused=True, playing=True) == 'release'
    assert hold_action(listening=False, held=True, user_paused=False, playing=False) == 'release'
    assert hold_action(listening=True, held=False, user_paused=False, playing=False) is None
