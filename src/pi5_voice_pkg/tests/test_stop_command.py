from pi5_voice_pkg.stop_command import DEFAULT_FILLERS, is_stop_command

STOPS = ['stop', 'halt', 'freeze', 'quiet', 'silence']
FILLERS = list(DEFAULT_FILLERS) + ['the', 'music', 'song', 'it', 'that', 'playing']


def stop(text):
    return is_stop_command(text, STOPS, aliases=['kino'], fillers=FILLERS)


def test_plain_stop_words():
    assert stop('Stop')
    assert stop('Kino, stop.')
    assert stop('quiet please')


def test_naming_what_to_stop():
    """Live 2026-12-10: 'Stop the music' was dropped while the song played."""
    assert stop('Stop the music')
    assert stop('Kino stop the song')
    assert stop('stop it')
    assert stop('stop playing')


def test_sentences_that_only_contain_a_stop_word():
    assert not stop("Don't stop the music")
    assert not stop('stop by the shop later')
    assert not stop('what time does the music stop tonight')
    assert not stop('play some music')
    assert not stop('')


def test_without_media_fillers_the_old_rule_holds():
    assert not is_stop_command('Stop the music', STOPS, aliases=['kino'])
    assert is_stop_command('stop now', STOPS, aliases=['kino'])
