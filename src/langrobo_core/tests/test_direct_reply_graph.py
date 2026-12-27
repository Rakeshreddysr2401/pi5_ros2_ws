"""graph/build.py: when a tool result is spoken directly instead of a 2nd LLM call."""
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from langrobo_core.graph.build import _direct_reply_node, _direct_sentence, _route_after_tools

T = "[Time now: 10:53 PM, say: seven minutes to eleven at night] "


def _turn(user, calls, results, before=()):
    ai = AIMessage("", tool_calls=[{"name": n, "args": a, "id": f"c{i}", "type": "tool_call"}
                                   for i, (n, a) in enumerate(calls)])
    tms = [ToolMessage(r, tool_call_id=f"c{i}", name=calls[i][0]) for i, r in enumerate(results)]
    return {"messages": [*before, HumanMessage(T + user), ai, *tms], "active_agent": "chat"}


def test_real_music_turn_is_spoken_directly():
    st = _turn("Play some music", [("music", {"action": "play", "query": "some music"})],
               ["playing Top Hits 2026 🔥Sumer vibes Mix 🎧 Shakira, Avicii, Dua Lipa"])
    assert _route_after_tools(st, "chat") == "direct_reply"
    out = _direct_reply_node(st)["messages"][0]
    assert isinstance(out, AIMessage) and out.content.startswith("Playing Top Hits 2026")
    assert not out.tool_calls


def test_alarm_turn():
    st = _turn("I want you to wake me up at 6 o'clock in the morning",
               [("set_reminder", {"kind": "alarm", "at": "6:00 am"})], ["Set: alarm, at 6:00 AM tomorrow."])
    assert _direct_sentence(st) == "Okay, alarm set at 6:00 AM tomorrow."


def test_two_requests_go_back_to_the_llm():
    st = _turn("play some music and tell me the time", [("music", {"action": "play", "query": "x"})],
               ["playing Kesariya"])
    assert _route_after_tools(st, "chat") == "chat"


def test_failed_result_goes_back_to_the_llm():
    st = _turn("stop the music", [("music", {"action": "stop"})], ["nothing is playing"])
    assert _route_after_tools(st, "chat") == "chat"


def test_two_calls_in_one_step_go_back():
    st = _turn("play music", [("music", {"action": "play", "query": "x"}),
                              ("speaker_volume", {"level": 40})], ["playing X", "Volume 40."])
    assert _direct_sentence(st) is None


def test_second_tool_step_of_a_turn_goes_back():
    earlier = [HumanMessage(T + "play the song you found"),
               AIMessage("", tool_calls=[{"name": "tavily_search", "args": {"query": "q"}, "id": "s1", "type": "tool_call"}]),
               ToolMessage("Kesariya is ...", tool_call_id="s1", name="tavily_search")]
    st = {"messages": earlier + [AIMessage("", tool_calls=[{"name": "music", "args": {"action": "play", "query": "Kesariya"},
                                                         "id": "c0", "type": "tool_call"}]),
                                 ToolMessage("playing Kesariya", tool_call_id="c0", name="music")],
          "active_agent": "chat"}
    assert _direct_sentence(st) is None


def test_system_turn_goes_back():
    st = _turn("[SYSTEM] I've arrived. You were asked to play music on arrival.",
               [("music", {"action": "play", "query": "x"})], ["playing X"])
    assert _direct_sentence(st) is None


def test_other_tools_unchanged():
    st = _turn("what's the weather", [("tavily_search", {"query": "weather"})], ["sunny"])
    assert _route_after_tools(st, "chat") == "chat"


def test_handover_still_wins():
    st = _turn("go to the kitchen", [("handover", {"next_agent": "navigate"})], ["ok"])
    assert _route_after_tools(st, "chat") == "handle_handover"


def test_history_from_an_earlier_turn_does_not_block():
    before = [HumanMessage(T + "what time is it"), AIMessage("It is eleven.")]
    st = _turn("Play some music", [("music", {"action": "play", "query": "x"})], ["playing Kesariya"], before)
    assert _direct_sentence(st) == "Playing Kesariya."


def _drive(user, tool, result):
    st = _turn(user, [(tool, {})], [result])
    return _direct_sentence({**st, "active_agent": "navigate"})


def test_drives_that_started_are_spoken_directly():
    # results copied from the journal, 2026-12-24
    look = ("Looking for the helmet now -- searching in the background. The result (found and on my "
            "way, or not found) is reported to the user automatically. Tell them you are looking; do NOT say")
    assert _drive("Can you go to the helmet?", "approach_described_object", look) == "I'm looking for the helmet."
    assert _drive("Bedroom", "navigate_to_pose", "Navigation started: heading to 'child bedroom' (1.0, 0.2). "
                  "I will report when I arrive.") == "I'm heading to the child bedroom."
    assert _drive("follow me", "follow_person", "Following you now, about a metre behind. Say stop when you "
                  "want me to stop.") == "Following you now. Say stop when you want me to stop."


def test_drives_that_did_not_start_go_back_to_the_llm():
    for tool, result in (
            ("approach_described_object", "I'm already looking for the helmet"),
            ("approach_described_object", "I couldn't find the helmet."),
            ("navigate_to_pose", "Navigation to 'hall' failed"),
            ("follow_person", "I can't see anyone in front of me to follow. Tell the user to stand"),
            ("follow_person", "I can't see anyone from here, so I'm turning around to find someone -- I can't tell")):
        assert _drive("go there", tool, result) is None


def test_a_drive_with_an_errand_keeps_the_llm():
    assert _drive("go near the bag and send me a photo", "approach_described_object",
                  "Looking for the bag now -- searching in the background. The result") is None


def test_an_errand_the_words_do_not_show_keeps_the_llm():
    st = _turn("send me a photo from the hall", [("navigate_to_pose", {"location": "hall", "then": "send a photo"})],
               ["Navigation started: heading to 'hall' (2.0, 0.0). I will report when I arrive."])
    assert _direct_sentence(st) is None
