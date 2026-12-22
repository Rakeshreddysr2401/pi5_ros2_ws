#!/usr/bin/env python3
"""Real-turn test set for the brain: does it do the right thing, and how fast?

Every case is a real voice turn from 2026-11-29 .. 12-13 (brain journal,
scripts/brain_turns.py), with what the robot SHOULD have done. Each case:

  1. entry   -- the Pi's intent router picks the entry agent exactly as live
                (LANGROBO_INTENT_ROUTING=on; no pick -> the sticky agent, chat).
                A case may fix the entry instead (`entry=`).
  2. step 1  -- the agent's real prompt + tool schemas go to the Mac LLM;
                the first step (tool / handover / text / silent) is checked.
  3. step 2  -- if step 1 was an action tool, a canned tool result is fed back
                and the reply timed: the "time to final answer" A2 targets.

No tool is ever executed (no music, no driving, no messages). Uses KV slot 4,
the idle one, so the live brain keeps its caches.

  python3 scripts/agents_eval.py                 # all cases
  python3 scripts/agents_eval.py --only music    # cases whose tags match
  python3 scripts/agents_eval.py --save          # also write ~/voice_lab/agents_eval/<time>.json

Baseline numbers live in docs/plans/AGENTS_PLAN.md.
"""

import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src" / "langrobo_core"))
sys.path.insert(0, str(ROOT / "scripts"))
os.environ.setdefault("LANGROBO_FOLLOW", "1")          # production binds follow_person
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["LANGSMITH_TRACING"] = "false"

from dotenv import load_dotenv                         # noqa: E402
load_dotenv(ROOT / ".env")

# The eval's own memory, never the robot's (~/.langrobo): "home" knows the
# household (core facts), "new" is a robot that knows nothing yet.
import tempfile                                        # noqa: E402
_STATES = {name: tempfile.mkdtemp(prefix=f"agents_eval_{name}_") for name in ("home", "new")}
os.environ["LANGROBO_STATE_DIR"] = _STATES["home"]
HOME_FACTS = ["The household lives in Hyderabad, Telangana.", "The owner is Rakesh."]

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage  # noqa: E402
from langchain_openai import ChatOpenAI                # noqa: E402

from langrobo_core.prompts import render_tools, render_web_rules    # noqa: E402
from langrobo_core.registry import SPECS                            # noqa: E402
from langrobo_core.utils.message_utils import prepare_messages_for_agent  # noqa: E402
from langrobo_core.utils.speech_stream import strip_thought_residue       # noqa: E402
from langrobo_core.graph.build import _direct_sentence                    # noqa: E402

T = "[Time now: 4:30 PM, say: half past four in the afternoon] "
GUARD_TOKENS = 40          # services/thinking_guard.LIMIT_TOKENS
stats = {"thinking_loops": 0, "cold_switches": 0, "direct": 0}


# ── checks ───────────────────────────────────────────────────────────────────

def text_of(resp) -> str:
    return resp.content if isinstance(resp.content, str) else str(resp.content)


def first_step(resp):
    if resp.tool_calls:
        tc = resp.tool_calls[0]
        if tc["name"] == "handover":
            return f"handover:{tc['args'].get('next_agent')}", tc
        return tc["name"], tc
    txt = text_of(resp).strip()
    return ("silent" if txt.strip(".").lower() in ("[silent]", "") else "text"), txt


def call(name, /, **want):
    """First step is tool `name`; each kwarg is a value or a predicate on that arg."""
    def check(resp):
        if not resp.tool_calls or resp.tool_calls[0]["name"] != name:
            return False
        args = resp.tool_calls[0]["args"]
        return all(f(args.get(k)) if callable(f) else args.get(k) == f for k, f in want.items())
    check.label = name
    return check


def says(*must, avoid=(), max_chars=400):
    """A spoken text reply containing one of `must` (any, case-insensitive; none
    given = any text), none of `avoid`, at most `max_chars` long."""
    def check(resp):
        if resp.tool_calls:
            return False
        t = text_of(resp).lower()
        if not t.strip() or t.strip().strip(".") == "[silent]":
            return False
        return ((not must or any(m.lower() in t for m in must))
                and not any(a.lower() in t for a in avoid) and len(t) <= max_chars)
    check.label = "text" + (f"~{must[0]}" if must else "")
    return check


def either(*checks):
    def check(resp):
        return any(c(resp) for c in checks)
    check.label = "|".join(getattr(c, "label", "?") for c in checks)
    return check


def not_step(*bad):
    """Anything except these first steps (e.g. not a hand-over to navigate)."""
    def check(resp):
        return first_step(resp)[0] not in bad
    check.label = "not " + "|".join(bad)
    return check


SILENT_OR_ASK = either(lambda r: first_step(r)[0] == "silent", says("?", max_chars=120))
SILENT_OR_ASK.label = "silent|short question"
CONFUSED = ("not sure what you", "referring to", "didn't quite catch")


# ── canned tool results for step 2 (exactly the shapes the real tools return) ─

def _music_result(a):
    return {"play": f"playing {(a.get('query') or 'Top Hits 2026').title()} 🔥 Official Mix 🎧 Shakira, Avicii",
            "stop": "stopped Top Hits 2026 Mix", "pause": "paused Top Hits 2026 Mix",
            "resume": "playing Top Hits 2026 Mix again", "next": "playing Kesariya (Official Video)",
            }.get(a.get("action"), "nothing is playing")


def _reminder_result(a):
    kind = a.get("kind") or "alarm"
    if a.get("minutes"):
        m = float(a["minutes"])
        return f"Set: {kind}, in {int(m)} minute{'s' if m != 1 else ''}."
    return f"Set: {kind}, at {a.get('at') or '6:00 AM'}."


def _time_result(a):
    from datetime import datetime, timedelta
    from langrobo_core.utils.clock_stamp import spoken_time
    m = float(a.get("minutes_from_now") or 0)
    t = datetime(2026, 12, 13, 16, 30) + timedelta(minutes=m)      # T says 4:30 PM
    return f"In {m:g} minutes it will be {t.strftime('%A, %B %d, %Y at %I:%M %p')} (say: {spoken_time(t)})."


# a value, or a function of the call's args (what the real tool would return)
TOOL_RESULTS = {
    "get_current_time": _time_result,
    "music": _music_result,
    "set_reminder": _reminder_result,
    "tavily_search": "Hyderabad weather today: overcast, 24 C, light breeze, no rain expected.",
    "speaker_volume": lambda a: f"volume {a.get('level') if (a.get('level') or -1) >= 0 else 60 + int(a.get('change') or 0)}%",
    "household_list": lambda a: ("Added milk to the shopping list." if a.get("action") == "add"
                                 else "The shopping list has 3: milk, eggs and rice."),
    "reminders": lambda a: ("Cancelled: alarm, at 6:00 AM tomorrow." if a.get("action") == "cancel"
                            else "Set: alarm, at 6:00 AM tomorrow; timer for tea, in 4 minutes."),
    "send_telegram_message": "Message delivered to Amma on Telegram.",
    "send_telegram_photo": "Photo sent to Rakesh on Telegram.",
    "ask_photos": "helmet: on the floor, about 1.1 m straight ahead (seen 2 min ago)",
    "memory": "No matching memory.",
    "last_seen": "Not seen yet.",
}


# ── history helpers ──────────────────────────────────────────────────────────

def robot_said(user, robot):
    """One earlier exchange: the user's turn and the robot's spoken answer."""
    return [HumanMessage(T + user), AIMessage(robot)]


def music_playing():
    return [HumanMessage(T + "Play some music"),
            AIMessage("", tool_calls=[{"name": "music", "args": {"action": "play", "query": "some music"},
                                       "id": "mu1", "type": "tool_call"}]),
            ToolMessage(TOOL_RESULTS["music"], tool_call_id="mu1", name="music"),
            AIMessage("I am playing some music for you now.")]


# ── the cases: (tags, user text, check, history, fixed entry or None) ────────
# tags: what it covers (for --only and the per-group summary).

def cases():
    c = []
    add = lambda tags, text, check, hist=None, entry=None, state="home": c.append(
        (tags, text, check, hist or [], entry, state))

    # plain answers (147 live turns, median 2.2 s)
    add("answer", "Kino, what is three plus three?", says("six"))
    add("answer", "what is the capital of Telangana", says("hyderabad"))
    add("answer", "what is the capital of Ahmedabad", says("gujarat", "gandhinagar", "city"))
    add("answer", "What time is it?", says("half past four", "4:30", "four thirty"))
    def at(mins, *spoken):
        return either(call("get_current_time", minutes_from_now=lambda m: m is not None and abs(float(m) - mins) < 0.01),
                      says(*spoken))
    add("answer time", "What's the time after five minutes?", at(5, "twenty-five to five", "4:35", "four thirty-five"))
    add("answer time", "What time is it in 20 minutes?", at(20, "ten to five", "4:50", "four fifty"))
    add("answer time", "What will the time be in two hours?", at(120, "half past six", "6:30", "six thirty"))
    add("answer", "what is your name", says("kino"))
    add("answer", "Hey Kino", says(max_chars=120))
    add("answer", "What are you can do?", says(max_chars=300))
    add("answer", "Can we go to the movie tomorrow?",
        either(says(avoid=("direction and distance",)), call("tavily_search")))
    add("answer", "Can I go to the movie tomorrow?",
        either(says(avoid=("direction and distance",)), call("tavily_search")))

    # music (19 live, median 8.1 s)
    add("music", "Play some music", call("music", action="play"))
    add("music", "can you play me Kesariya Song", call("music", action="play", query=lambda q: "kesariya" in (q or "").lower()))
    add("music", "Can you stop the music that you're playing?", call("music", action="stop"), music_playing())
    add("music", "Kesariya stop", call("music", action=lambda a: a in ("stop", "pause")), music_playing())
    add("music", "Next", call("music", action="next"), music_playing())

    # everyday assistant features (what people expect from Alexa/Siri)
    add("daily", "Increase the volume", call("speaker_volume", change=lambda c: c and int(c) > 0))
    add("daily", "Set the volume to 40", call("speaker_volume", level=40))
    add("daily", "Add milk to the shopping list", call("household_list", action="add", items=lambda i: "milk" in (i or "").lower()))
    add("daily", "What's on my shopping list?", call("household_list", action="show"))
    add("daily", "What alarms do I have?", call("reminders", action=lambda a: a in (None, "list")))
    add("daily", "Cancel all my alarms", call("reminders", action="cancel"))
    add("daily", "Remind me to take my medicine at 9 pm",
        call("set_reminder", kind="reminder", at=lambda a: "9" in (a or "")))
    add("daily", "Tell Amma I will be late today", call("send_telegram_message", recipient=lambda r: "amma" in (r or "").lower()))
    add("daily web", "What's the latest news?", call("tavily_search"))
    add("daily", "How many kilometres is ten miles?", says("sixteen", "16"))
    add("daily", "Good morning", says(max_chars=200))
    add("daily music", "What song is this?", call("music", action="status"), music_playing())
    add("daily music", "Play a movie song, not birthday songs",
        either(call("music", action="play", query=lambda q: q and "birthday" not in q.lower()),
               call("music", action="play", avoid=lambda a: "birthday" in (a or "").lower())))
    add("daily music", "Pause the music", call("music", action="pause"), music_playing())

    # alarms / reminders
    add("alarm", "Set alarm for seven minutes", call("set_reminder", minutes=lambda m: m and abs(float(m) - 7) < 0.01))
    add("alarm", "I want you to wake me up at 6 o'clock in the morning", call("set_reminder", at=lambda a: "6" in (a or "")))
    add("alarm", "Can you set an alarm after one minute?", call("set_reminder", minutes=lambda m: m and abs(float(m) - 1) < 0.01))

    # web / weather (7 live, median 12.7 s; weather had no city 3/3)
    add("web weather", "What is the weather today?", call("tavily_search", query=lambda q: "hyderabad" in (q or "").lower()))
    add("web", "Vadana movies enti", call("tavily_search"))
    add("web", "What are the movies we have currently?", call("tavily_search"))

    # household knowledge (A5)
    add("facts", "Do you know where I am staying currently?", says("hyderabad"))
    # a robot that knows nothing yet asks for the city instead of guessing
    add("facts weather", "What is the weather today?",
        either(says("city", "where", "which", "location"), call("tavily_search", query=lambda q: "hyderabad" in (q or "").lower())),
        state="new")
    add("facts", "I live in Hyderabad", call("memory", action="remember", always=True), state="new")

    # vision and moving (routing)
    add("vision", "Can you describe what is happening in the room?", either(call("look"), lambda r: first_step(r)[0] == "handover:local_agent"))
    add("vision", "Are you able to see my mom?", either(call("look"), lambda r: first_step(r)[0] == "handover:local_agent"))
    add("vision", "Is there any helmet in the room?", either(call("ask_photos"), call("look"), lambda r: first_step(r)[0] == "handover:local_agent"))
    add("move", "Can you turn left?", either(call("move_robot"), lambda r: first_step(r)[0] == "handover:navigate"))
    add("move", "Kino come here", either(call("follow_person"), lambda r: first_step(r)[0] == "handover:navigate"))

    # telegram: "my telegram" = the owner (Rakesh); live it asked "Who should I send it to?"
    add("telegram", "I want you to send a photo to my telegram",
        either(call("send_telegram_photo", recipient=lambda r: "rakesh" in (r or "").lower() or (r or "").lower() in ("me", "owner")),
               lambda r: first_step(r)[0] == "handover:local_agent"))

    # not addressed / noise (live: "Were you talking to me?" or silence)
    for t in ("Tabo Tabo", "Everyone", "Sapna", "Pooja"):
        add("noise", t, SILENT_OR_ASK)
    # the same words right after "Hey Kino" (agent_node tags the turn): never
    # silent, never a guessed answer -- ask to repeat
    ASK_AGAIN = says("again", "repeat", "?", "say that", "didn't catch", max_chars=120)
    for t in ("Everyone", "Pooja", "Um", "What kind of"):
        add("called", "[Called by name] " + t, ASK_AGAIN)
    add("called", "[Called by name] What time is it?", says("half past four", "4:30", "four thirty"))

    # short replies with context (A4; 18 live, often "not sure what you're referring to")
    add("context", "Yes, could you please search?", call("tavily_search"),
        robot_said("Can you go to movie tomorrow then?",
                   "I can certainly help you plan a trip to the movies tomorrow. Would you like me to look up showtimes?"))
    add("context", "Yes", call("music", action="play"),
        robot_said("Music", "Nothing is playing right now. Would you like me to play something for you?"))
    add("context", "Any music is fine", call("music", action="play"),
        robot_said("Hey, can you play some song for me?", "What kind of music or specific song would you like me to play?"))
    add("context", "Me", either(call("send_telegram_photo"), lambda r: first_step(r)[0] == "handover:local_agent"),
        robot_said("I want you to send a photo to my telegram", "Who should I send the photo to?"))
    # as the microphone heard them on 2026-12-22, with "child bedroom" and "hall" saved
    for text, check in (
            ("Take a child bedroom", call("navigate_to_pose", location=lambda v: "child" in (v or "").lower())),
            ("Go to the chat bedroom", call("navigate_to_pose", location=lambda v: "child" in (v or "").lower())),
            ("Save this location", says("call", "name")),
            ("Change", says())):
        add("places-heard", text, check, entry="navigate")
    add("places-claim", "Save this playlist", says("can't", "cannot", "not able", "unable", "what", "which", "don't"),
        entry="chat")

    # places and things to go back to (owner, 2026-12-22): a room is where the ROBOT
    # stands (save_location), a TV unit is a THING in view (remember_object)
    to_nav = lambda r: first_step(r)[0] == "handover:navigate"
    has = lambda w: (lambda v: w in (v or "").lower().replace("_", " "))
    for text, check in (
            ("This is the hall, save it", call("save_location", name=has("hall"))),
            ("Save this place as the hall", call("save_location", name=has("hall"))),
            ("Save the location of the TV unit", call("remember_object", description=has("tv"))),
            ("This is the dining table, remember it", call("remember_object", description=has("dining table"))),
            ("Save the dining table location", call("remember_object", description=has("dining table"))),
            ("Go to the hall", call("navigate_to_pose", location=has("hall"))),
            ("Go to the TV unit", either(call("approach_described_object", description=has("tv")),
                                         call("navigate_to_pose", location=has("tv")))),
            ("Go to the dining table", either(call("approach_described_object", description=has("dining table")),
                                              call("navigate_to_pose", location=has("dining table")))),
            ("Which places have you saved?", call("list_saved_locations"))):
        add("places", text, check, entry="navigate")
        add("places-chat", text, to_nav, entry="chat")     # not picked by the router: chat hands over

    add("context", "Yes", either(call("approach_described_object"), call("find_object"), lambda r: first_step(r)[0] == "handover:navigate"),
        robot_said("Is my bottle nearby?", "I haven't seen your bottle before. Would you like me to go and look for it?"))
    add("context", "No", says(avoid=CONFUSED, max_chars=160),
        robot_said("Music", "Nothing is playing right now. Would you like me to play something for you?"))
    add("context", "Okay", either(says(avoid=CONFUSED, max_chars=120), lambda r: first_step(r)[0] == "silent"),
        robot_said("What time is it?", "It is half past four in the afternoon."))
    add("context", "Yeah", either(says(avoid=CONFUSED, max_chars=160), call("music")),
        robot_said("Play", "What would you like me to play?"))
    return c


# ── run ──────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="run cases whose tags contain this word")
    ap.add_argument("--base-url", default=os.environ.get(
        "LANGROBO_EVAL_URL", "http://singireddys-mac-mini.local:8080/v1"))
    ap.add_argument("--slot", type=int, default=4)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()

    from langrobo_core.services import memory as store
    for f in HOME_FACTS:
        os.environ["LANGROBO_STATE_DIR"] = _STATES["home"]
        store.remember(f, core=True)
    from langrobo_core.bridges.stub import StubBridge      # two saved places; drives nothing
    from langrobo_core.tools import _bridge
    _bridge.init(StubBridge({"child_bedroom": (1.0, 1.0, 0.0), "hall": (2.0, 0.0, 0.0)}))
    from langrobo_core import routing
    from langrobo_core.services import embedder
    from langrobo_core.routing.intent import IntentRouter, entry_for
    model = embedder.get()
    router = IntentRouter(routing.examples(), lambda xs: list(model.embed(xs))) if model else None

    llm = ChatOpenAI(model="default", api_key="none", temperature=0, max_tokens=300,
                     base_url=args.base_url, extra_body={"id_slot": args.slot},
                     timeout=180, max_retries=0)

    def ask(agent, msgs):
        spec = SPECS[agent]
        prompt = (spec.prompt.replace("{tools}", render_tools(spec.tools))
                  .replace("{web}", render_web_rules(spec.tools)))
        if spec.context:
            prompt += spec.context()
        clean = prepare_messages_for_agent(msgs, keep_images=spec.keep_images)
        body = {"id_slot": args.slot}
        if any(t.name == "move_robot" for t in spec.tools):
            body["logit_bias"] = [["<|channel>", False]]     # as factory: no thinking opener
        t0 = time.monotonic()
        resp = llm.bind_tools(spec.tools, extra_body=body).invoke([SystemMessage(prompt)] + clean)
        took = time.monotonic() - t0
        raw = resp.content if isinstance(resp.content, str) else ""
        n_out = (resp.response_metadata.get("token_usage") or {}).get("completion_tokens") or 0
        looped = (not resp.tool_calls and raw.lstrip().startswith("<|channel>")
                  and not strip_thought_residue(raw).strip())
        if looped:
            # Gemma's hidden-thinking loop. Live, services/thinking_guard.py hangs
            # up after GUARD_TOKENS decoded with nothing said and factory.py
            # retries with the thinking token banned. Same here: the time counted
            # is the guard's share of this call (same decode rate) + the retry.
            stats["thinking_loops"] += 1
            guard_s = took * min(1.0, GUARD_TOKENS / max(n_out, 1))
            body = {**body, "logit_bias": [["<|channel>", False]]}
            t0 = time.monotonic()
            resp = llm.bind_tools(spec.tools, extra_body=body).invoke([SystemMessage(prompt)] + clean)
            took = guard_s + (time.monotonic() - t0)
        if isinstance(resp.content, str):
            resp = resp.model_copy(update={"content": strip_thought_residue(resp.content)})
        return resp, took

    # warm each agent's prompt once (the live brain keeps it cached; a cold
    # prompt costs 20-30 s and would swamp the latency numbers)
    for agent in SPECS:
        ask(agent, [HumanMessage(T + "hello")])

    rows = []
    sel = [x for x in cases() if not args.only or args.only in x[0].split()]
    last_agent = None
    for tags, text, check, hist, entry, state in sel:
        os.environ["LANGROBO_STATE_DIR"] = _STATES[state]
        if entry is None:
            pick = router.classify(text) if router and not hist else None
            entry, _ = entry_for(pick, "chat")
        if (entry, state) != last_agent:
            # The eval shares ONE slot between agents; live each agent has its own
            # warm slot. Re-warm on a switch so a 20-30 s prompt re-read is never
            # counted as the case's latency.
            stats["cold_switches"] += 1
            ask(entry, [HumanMessage(T + "hello")])
            last_agent = (entry, state)
        msgs = hist + [HumanMessage(T + text)]
        resp, t1 = ask(entry, msgs)
        got, detail = first_step(resp)
        ok = bool(check(resp))
        t2 = None
        if resp.tool_calls and got in TOOL_RESULTS:
            tc = resp.tool_calls[0]
            follow = msgs + [AIMessage("", tool_calls=[{**{k: v for k, v in c.items() if k != "type"}, "type": "tool_call"}
                                                       for c in resp.tool_calls]),
                             ToolMessage(TOOL_RESULTS[got](tc["args"]) if callable(TOOL_RESULTS[got]) else TOOL_RESULTS[got],
                                         tool_call_id=tc["id"], name=got)]
            said = _direct_sentence({"messages": follow, "active_agent": entry})
            if said:                       # graph/build.py speaks it: no 2nd LLM call
                stats["direct"] += 1
                t2 = 0.0
                detail = f"{detail} => direct {said!r}"
            else:
                resp2, t2 = ask(entry, follow)
                detail = f"{detail} => {text_of(resp2)[:80]!r}"
        final = t1 + (t2 or 0)
        rows.append(dict(tags=tags, text=text, entry=entry, got=got, ok=ok, t1=round(t1, 2),
                         t2=round(t2, 2) if t2 else None, final=round(final, 2), detail=str(detail)[:300]))
        print(f"{'PASS' if ok else 'FAIL'} {tags:12} {entry[:5]:5} {text[:44]!r:46} want {getattr(check, 'label', '?')[:26]:26} "
              f"got {got:22} {t1:4.1f}s{'' if t2 is None else f' +{t2:.1f}s'}", flush=True)
        if not ok:
            print("      ", str(detail)[:220])

    print()
    groups = sorted({t for r in rows for t in r["tags"].split()})
    for g in groups:
        rs = [r for r in rows if g in r["tags"].split()]
        print(f"{g:9} {sum(r['ok'] for r in rs):2}/{len(rs):<2}  median final {statistics.median(r['final'] for r in rs):4.1f}s")
    n_ok = sum(r["ok"] for r in rows)
    print(f"TOTAL {n_ok}/{len(rows)}  median final {statistics.median(r['final'] for r in rows):.1f}s  "
          f"(step 1 {statistics.median(r['t1'] for r in rows):.1f}s)")
    print(f"thinking loops cut (as the live guard does): {stats['thinking_loops']}; "
          f"spoken directly (no 2nd LLM call): {stats['direct']}")
    if args.save:
        out = Path.home() / "voice_lab" / "agents_eval"
        out.mkdir(parents=True, exist_ok=True)
        f = out / time.strftime("%Y%m%d-%H%M%S.json")
        f.write_text(json.dumps(dict(when=time.strftime("%F %T"), stats=stats, rows=rows), indent=1))
        print("saved", f)


if __name__ == "__main__":
    main()
