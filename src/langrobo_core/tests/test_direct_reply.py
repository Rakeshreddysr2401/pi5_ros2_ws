from langrobo_core.utils.direct_reply import direct_reply, short_title, single_request


def test_music_play_titles_are_speakable():
    r = direct_reply("music", "playing Top Hits 2026 🔥Sumer vibes Mix 🎧 Shakira, Avicii, Dua Lipa, Ed Sheeran")
    assert r == "Playing Top Hits 2026."
    assert direct_reply("music", "playing Kesariya Song 🔥 Official Mix") == "Playing Kesariya Song."
    assert direct_reply("music", "playing 🎵 Lo-fi beats to relax") == "Playing Lo-fi beats to relax."
    assert direct_reply("music", "playing Hey, Soul Sister") == "Playing Hey, Soul Sister."
    assert direct_reply("music", "playing Mood Lifter Playlist (Visualizer)") == "Playing Mood Lifter Playlist."
    assert direct_reply("music", "playing Kesariya - Brahmastra | Official Video") == "Playing Kesariya, Brahmastra."
    # live 2026-12-13
    assert direct_reply("music", "playing Post Malone, Swae Lee - Sunflower (Spider-Man: Into the Spider-Verse)") == \
        "Playing Post Malone, Swae Lee, Sunflower."
    assert direct_reply("music", "playing Montagem Supersonic - KHAOS, Jmilton (Slowed & Reverb)") == \
        "Playing Montagem Supersonic, KHAOS, Jmilton."
    assert direct_reply("music", "playing OFFICIAL: Best Soothing Songs of Bollywood") == \
        "Playing Best Soothing Songs of Bollywood."
    assert direct_reply("music", "playing Kesariya | Official Video") == "Playing Kesariya."


def test_music_other_ops():
    assert direct_reply("music", "stopped Mood Lifter Playlist (Visualizer)") == "Stopped the music."
    assert direct_reply("music", "paused Kesariya") == "Paused the music."
    assert direct_reply("music", "playing Kesariya again") == "Resuming the music."


def test_music_failures_go_to_the_llm():
    for r in ("nothing is playing", "nothing was playing", "Could not do it: no match",
              "Permission denied: Ravi (guest) may not change the music. Politely refuse",
              "The audio system did not answer -- it may be restarting.", "Ask what to play."):
        assert direct_reply("music", r) is None, r


def test_reminders():
    assert direct_reply("set_reminder", "Set: alarm, at 6:00 AM tomorrow.") == "Okay, alarm set at 6:00 AM tomorrow."
    assert direct_reply("set_reminder", "Set: timer for tea, in 7 minutes.") == "Okay, timer for tea set in 7 minutes."
    assert direct_reply("set_reminder", "Set: reminder to call amma, at 6:00 PM, every day.") == \
        "Okay, reminder to call amma set at 6:00 PM, every day."
    assert direct_reply("set_reminder", "Could not set it: bad time. Ask the user when.") is None


def test_other_tools_are_never_direct():
    assert direct_reply("tavily_search", "Hyderabad weather ...") is None
    assert direct_reply("move_robot", "Movement done: F:50.") is None


def test_single_request():
    assert single_request("[Time now: 1:42 AM, say: x] Play some music")
    assert single_request("Can you stop the music that you're playing?")
    assert not single_request("play some music and tell me the time")
    assert not single_request("set an alarm for 6 then play a song")


def test_short_title_limits_words():
    assert len(short_title("one two three four five six seven eight nine").split()) == 7
