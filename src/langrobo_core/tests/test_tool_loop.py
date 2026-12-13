from langrobo_core.agents.factory import looped_tool_calls, reply_from_tool


def test_repeated_identical_call_is_a_loop():
    stop = {"name": "music", "args": {"action": "stop"}}
    play = {"name": "music", "args": {"action": "play", "query": "Naatu Naatu"}}
    assert looped_tool_calls([stop, play, stop, play])
    assert not looped_tool_calls([stop, play])
    assert not looped_tool_calls([{"name": "music", "args": {"action": "play", "query": "x"}},
                                  {"name": "set_reminder", "args": {"what": "tea"}}])
    assert not looped_tool_calls([])
    assert not looped_tool_calls(None)


def test_tool_error_text_never_reaches_the_user():
    err = ("Error invoking tool 'music' with kwargs {} with error: action: Field required "
           "Please fix the error and try again.")
    assert reply_from_tool(err) == ""
