"""One agent node implementation, built from an AgentSpec.

Every agent is the same twenty lines with three words changed — bind the
tools, project the history, invoke, tag the state. They are this factory plus a
row in registry.py, with no exceptions: the one hand-written node was the
router, and it is gone.

Two things happen once at import and never again, both to protect the
llama.cpp KV cache: `{tools}` is substituted into the prompt, and the dynamic
context tail is the ONLY part recomputed per call — appended at the end, so
the cached static prefix in front of it survives.
"""

import logging
import re

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

from ..prompts import render_tools, render_web_rules
from ..registry import AgentSpec
from ..services.llm import get_llm, slot_for
from ..services.thinking_guard import guarded_invoke
from ..utils.stop_words import says_stop
from ..utils.message_utils import (
    prepare_messages_for_agent, safe_invoke,
    _FALLBACK_MESSAGE, _OFFLINE_MESSAGE, _ALL_DOWN_MESSAGE,
)
from ..utils.speech_stream import is_silent, strip_thought_residue
from ..utils.history import is_camera_frame

logger = logging.getLogger(__name__)

_MOTION_CLARIFICATION = (
    "Please tell me the direction and distance, or what you want me to go near."
)


def is_motion_clarification(text) -> bool:
    """Is this reply one of motion_clarification's questions? Pure."""
    text = str(text or "")
    return text == _MOTION_CLARIFICATION or text.startswith("Do you want me to try going to ")


def motion_clarification(msgs) -> str:
    """What to ask when navigate answered without acting. Fresh from a trip, the likely
    wish is that trip again, so name it: 2026-12-24 the wheels failed on the way to the
    helmet, "Helmet" and "Go here to help me" (misheard) each got the general question.
    A "yes" to this one has everything the model needs. Never moves by itself. Pure."""
    humans = 0
    for m in reversed(msgs):
        for call in getattr(m, "tool_calls", None) or []:
            if call.get("name") == "approach_described_object":
                thing = str((call.get("args") or {}).get("description") or "").strip()
                if thing:
                    if thing.split()[0].lower() not in ("the", "a", "an", "my", "your", "our"):
                        thing = "the " + thing
                    return f"Do you want me to try going to {thing} again?"
        if getattr(m, "type", "") == "human":
            humans += 1
            if humans > 3:              # an older trip: not what this is about
                break
    return _MOTION_CLARIFICATION



# "I am looking for it", "I'll go there": a claim of acting, false without a tool call.
_CLAIMS_ACTION = re.compile(
    r"\b(i am|i'm|i will|i'll|i have|i've|let me)\b(?! (sorry|not sure|afraid))[^.?!]*"
    r"\b(go|going|mov\w+|turn\w*|look\w*|search\w*|driv\w+|head\w*|find\w*|found|follow\w*|"
    r"approach\w*|start\w*|stop\w*|on my way|arrived|there)\b", re.IGNORECASE)


def honest_question(text) -> bool:
    """The model asked back in its own words and claimed nothing: "Do you mean go to the
    door?". Better than the stock question (2026-12-24: "10 bottle" got "tell me the
    direction and distance" instead of "could you say that again?"). Pure."""
    text = str(text or "").strip()
    return text.endswith("?") and len(text) <= 200 and not _CLAIMS_ACTION.search(text)


_SAYS_STOPPED = re.compile(r"\bstop(ped|ping)?\b", re.IGNORECASE)
_STOPPED = "Okay, I've stopped."


def really_stopped(query: str, reply) -> bool:
    """A spoken stop halts the wheels before the model runs (agent_node), so "I have
    stopped following you" is true without a tool call. 2026-12-24, twice: it was replaced
    with "Please tell me the direction and distance". True only when the user said stop,
    meant the robot's movement (not the music), and nothing is driving any more."""
    from ..graph import build
    from ..tools import _bridge
    from ..tools.approach import search_active
    query = build._PREFIX_TAG.sub("", query or "")
    if "[SYSTEM]" in query or not says_stop(query) or not _SAYS_STOPPED.search(str(reply or "")):
        return False
    if build._intent_nearest(query) != "navigate":
        return False
    try:
        return not _bridge.get().navigation_active() and not search_active()
    except Exception:
        return False                    # cannot tell: do not claim it


def wants_movement(query: str) -> bool:
    """Do the user's words, or their meaning, ask the robot to move? The words miss "find a
    bottle" (2026-12-24); the intent model, trained on examples, does not."""
    from ..graph import build
    query = query or ""
    if "[SYSTEM]" in query:
        return False
    return bool(build._MOTION_REQUEST.search(query)
                or build._intent_nearest(build._PREFIX_TAG.sub("", query)) == "navigate")


_NO_TOOL_NUDGE = (
    "[Note] That reply called no tool, so nothing has happened. Treat the user's "
    "last message as a new request, even if it repeats an earlier one: call the "
    "tool that does it now. Only if it is truly unclear, ask one short question.")


def _has_turn_result(messages: list) -> bool:
    """A handover or an earlier turn is not evidence that anything was done."""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage) and not is_camera_frame(msg):
            break
        if isinstance(msg, ToolMessage) and msg.name != "handover":
            return True
    return False


# Sentences in a tool result that talk TO THE MODEL, not to the user.
_FOR_THE_MODEL = re.compile(
    r"tell (the user|them)|do not|don't|never|the robot has moved|camera view has "
    r"changed|any photo|call look|\(tool|nothing i do|error invoking tool|"
    r"field required|fix the error", re.IGNORECASE)

# The same call (name + args) twice in one step = a generation loop, not a plan.
# Live 2026-12-13 10:00 a Telegram "rotate 90 right" came back as ~30 alternating
# music stop / play "Naatu Naatu" calls (the last cut off, args {}); ToolNode ran
# them all: the song started and stopped for 30 s and Telegram got the raw error.
_CONFUSED = "Sorry, I got mixed up there. Could you say that again?"


def looped_tool_calls(calls) -> bool:
    """True when one step repeats an identical tool call (pure)."""
    seen = set()
    for c in calls or []:
        key = (c.get("name"), repr(sorted((c.get("args") or {}).items())))
        if key in seen:
            return True
        seen.add(key)
    return False


def reply_from_tool(text: str, max_sentences: int = 2) -> str:
    """The user-facing part of a tool result: its first sentences, minus the
    ones addressed to the model. "" when nothing is left."""
    sentences = re.split(r"(?<=[.!?])\s+", " ".join((text or "").split()))
    keep = [x for x in sentences if x and not _FOR_THE_MODEL.search(x)]
    return " ".join(keep[:max_sentences])


def _is_blank(msg) -> bool:
    """No tool call and no text worth keeping (markers and "thought" only)."""
    if getattr(msg, "tool_calls", None):
        return False
    content = msg.content
    if isinstance(content, list):
        return False          # multimodal content is never this failure
    return not strip_thought_residue(content or "").strip()


def build_agent(spec: AgentSpec):
    """Return (node_fn, build_llm_call) for one agent.

    build_llm_call is exported because agent_node's cache warmer must send a
    prompt that is byte-identical to the next real request — same bound tools,
    same system text. Sharing this function is what makes that guaranteed
    rather than aspirational.
    """
    # Substituted, not .format()ed: prompts contain literal braces (JSON
    # examples, tool argument syntax) that str.format would choke on.
    base_prompt = (spec.prompt.replace("{tools}", render_tools(spec.tools))
                   .replace("{web}", render_web_rules(spec.tools)))

    # bind_tools converts every tool to its JSON schema: done once per client,
    # not on every call (get_llm returns the same client until reconfigured).
    bound: list = [None, None]          # [client, client.bind_tools(...)]
    moves = any(t.name == "move_robot" for t in spec.tools)

    def build_llm_call(messages: list):
        base = get_llm(spec.name)
        if bound[0] is not base:
            bound[0], bound[1] = base, base.bind_tools(spec.tools)
        llm = bound[1]
        prompt = base_prompt
        if spec.context is not None:
            prompt += spec.context()
        clean = prepare_messages_for_agent(messages, keep_images=spec.keep_images)
        return llm, [SystemMessage(content=prompt)] + clean

    def node(state) -> dict:
        llm, msgs = build_llm_call(state["messages"])
        needs_result = moves and not _has_turn_result(state["messages"])
        if needs_result:
            # A tool-free "I'll move back" used to reach the speaker before
            # anyone checked it. Validate this first navigation step before
            # speaking. Tool results and other agents still stream normally.
            # The opener can loop until max_tokens on fragments ("Started",
            # 2026-11-07). Banning it on STREAMED calls loses replies after
            # a closing marker; this validated, unstreamed call preserves
            # those replies and strip_thought_residue cleans them below.
            llm = get_llm(spec.name, streaming=False, ban_thinking=True).bind_tools(spec.tools)
        # Naming the agent is what puts the right llama.cpp slot in the log
        # line: slot_for(None) reports the GLOBAL slot and would misattribute
        # e.g. local_agent's calls (slot 1) to chat's slot 0.
        response = None
        if not needs_result:
            # Streamed: watched for Gemma's hidden-thinking loop, which used to run
            # to max_tokens (50 s) before the blank-reply retry below could answer
            # (services/thinking_guard.py). Cut early, it is that same retry.
            response, tripped = guarded_invoke(spec.name, spec.tools, msgs)
            if tripped:
                response = AIMessage(content="")
            elif response is not None:
                logger.info("LLM call answered", extra={
                    "llm_source": "primary", "agent": spec.name, "slot": slot_for(spec.name)})
        if response is None:
            response = safe_invoke(llm, msgs, logger, agent=spec.name,
                                   allow_streaming=not needs_result)
        if looped_tool_calls(response.tool_calls):
            logger.warning("%s repeated the same tool call in one step (%d calls) -- "
                           "a generation loop; asking again", spec.name, len(response.tool_calls))
            retry = get_llm(spec.name, streaming=False, ban_thinking=True)
            response = safe_invoke(retry.bind_tools(spec.tools), msgs, logger, agent=spec.name,
                                   allow_streaming=False)
            if looped_tool_calls(response.tool_calls):
                logger.warning("%s looped again -- running no tools", spec.name)
                response = AIMessage(content=_CONFUSED)
        if _is_blank(response):
            # Gemma 4 on this llama.cpp sometimes wraps its answer in channel
            # markers; STREAMED, the server then files the whole answer as
            # hidden reasoning and the reply arrives empty (a Telegram user got
            # "Sorry, I couldn't come up with a reply" 2026-09-27). Unstreamed,
            # the same answer comes back in the text with its markers, which
            # strip_thought_residue removes. Only this failure pays the retry,
            # and it bans the thinking token: if what just happened was the
            # thinking loop, the retry cannot repeat it (services/llm.py).
            logger.warning("empty reply from %s — retrying once unstreamed", spec.name)
            retry = get_llm(spec.name, ban_thinking=True)
            if getattr(retry, "streaming", False):
                retry = retry.model_copy(update={"streaming": False})
            response = safe_invoke(retry.bind_tools(spec.tools), msgs, logger, agent=spec.name,
                                   allow_streaming=not needs_result)
            if _is_blank(response) and msgs and isinstance(msgs[-1], ToolMessage):
                # Still nothing, straight after a tool: the tool's own words
                # are the answer ("I can see the white box -- about 1.1 m
                # away. On my way..."). Seen 3 times on 2026-09-27, each
                # leaving a Telegram user with no reply at all.
                said = reply_from_tool(str(msgs[-1].content))
                if said:
                    logger.warning("empty reply from %s after retry — answering "
                                   "with the tool's result", spec.name)
                    response = AIMessage(content=said)
        if isinstance(response.content, str):
            cleaned = strip_thought_residue(response.content)
            if cleaned != response.content:   # never spoken, sent or kept in history
                response = response.model_copy(update={"content": cleaned})
        if (needs_result and not response.tool_calls and response.content
                and not is_silent(response.content)
                and response.content not in (_FALLBACK_MESSAGE, _OFFLINE_MESSAGE, _ALL_DOWN_MESSAGE)):
            # navigate either uses a tool (including handover), or clarifies.
            # Never turn its unsupported prose into a drive or a promise.
            # One retry first (2026-11-18): the SAME "turn left 90 degrees" sent
            # twice in a row -- the model answered the second with prose (its
            # last reply, copied), and the user heard "Please tell me the
            # direction and distance" to a perfectly clear command. Told that
            # nothing happened, it calls the tool. The note goes only to this
            # call (append-only: the cache is extended, not rewritten).
            # Only for a MOVEMENT request in the user's own words (the graph's
            # motion backstop test): a nudge to "call the tool now" after
            # "thanks" could push the model into moving. A question is already
            # a clarification: only a statement is retried.
            from ..graph.handover_resolver import last_user_query
            if really_stopped(last_user_query(state), response.content):
                return {"messages": [response.model_copy(update={"content": _STOPPED})],
                        "active_agent": spec.name}
            retry = None
            if (not str(response.content).rstrip().endswith("?")
                    and wants_movement(last_user_query(state))):
                logger.warning("tool-free navigation reply -- retrying once with a nudge")
                retry = safe_invoke(llm, msgs + [response, SystemMessage(content=_NO_TOOL_NUDGE)],
                                    logger, agent=spec.name, allow_streaming=False)
            if retry is not None and retry.tool_calls:
                response = retry
            else:
                asked = motion_clarification(msgs)
                own = next((r for r in (retry, response) if r is not None
                            and honest_question(r.content)), None)
                if own is not None and asked == _MOTION_CLARIFICATION:
                    response = own          # its own question fits what was said
                else:
                    logger.warning("tool-free navigation reply replaced with clarification: %r",
                                   str(response.content)[:120])
                    response = response.model_copy(update={"content": asked})
        return {"messages": [response], "active_agent": spec.name}

    node.__name__ = f"{spec.name}_node"
    build_llm_call.__name__ = f"{spec.name}_build_llm_call"
    return node, build_llm_call
