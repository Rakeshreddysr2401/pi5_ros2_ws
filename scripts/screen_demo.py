#!/usr/bin/env python3
"""See and use KINO's screen without the screen: real brain code and model, pretend robot and restaurant.

  python3 scripts/screen_demo.py       # on the Pi, answers on 127.0.0.1:8098 only
  ssh -L 8098:localhost:8098 <the Pi>  # on the laptop, then open http://localhost:8098/demo
  --live: the face also follows the REAL robot (call it and the eyes listen). It only watches:
          only STOP, music and timers are sent to the robot. Needs the ROS environment, see docs/SCREEN.md.
Nothing drives, nothing is ordered. Typed talk uses KV slot 4; taps need no model.
"""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src/langrobo_core"), str(ROOT / "src/langrobo_core/tests")]
os.environ.update(LANGROBO_FOOD="1", LANGROBO_FOOD_ORDERS="1", LANGROBO_SCREEN="1",
                  LANGCHAIN_TRACING_V2="false", LANGSMITH_TRACING="false", LANGROBO_INTENT_ROUTING="off")

from langrobo_core.screen import access                       # noqa: E402
PORT = int(os.environ.get("LANGROBO_SCREEN_PORT", "8098"))
from langrobo_core.services import alarms                    # noqa: E402
REAL_ALARMS = alarms._path()                                 # where the robot itself keeps them
KEY = access.key() if access.lan() else ""                   # the robot's own key, before the pretend state below
os.environ["LANGROBO_STATE_DIR"] = tempfile.mkdtemp()
access.key = lambda: KEY

import uvicorn                                                # noqa: E402
from fastapi.responses import HTMLResponse                    # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage   # noqa: E402
from food_fakes import FakeFood                               # noqa: E402
from langrobo_core import screen                              # noqa: E402
from langrobo_core.bridges.stub import StubBridge             # noqa: E402
from langrobo_core.food import taps, tools as food            # noqa: E402
from langrobo_core.graph.build import build_graph             # noqa: E402
from langrobo_core.registry import SPECS                      # noqa: E402
from langrobo_core.screen import steps                       # noqa: E402
from langrobo_core.screen.access import bind_host        # noqa: E402
from langrobo_core.screen.server import make_app              # noqa: E402
from langrobo_core.services import llm                        # noqa: E402
from langrobo_core.tools import _bridge                       # noqa: E402

llm.configure("llamacpp", "default", os.environ.get("LANGROBO_EVAL_URL", "http://singireddys-mac-mini.local:8080/v1"),
              "none", 300, {a: {"slot": 4} for a in SPECS}, streaming=False, slot=4)
_bridge.init(StubBridge({"hall": (2.0, 0.0, 0.0), "kitchen": (1.0, 1.0, 0.0)}))
food._session = food.Session(FakeFood())       # in place of Swiggy: nothing leaves the house
screen.SCREEN.tray(places=["hall", "kitchen"], timers=[], going="", music=None)
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.types import Command                       # noqa: E402
from langrobo_core.screen import ui                       # noqa: E402
from langrobo_core.tools import ask                       # noqa: E402

graph = build_graph(checkpointer=InMemorySaver())   # ask_user pauses a turn (tools/ask.py), as on the robot
waiting, history, agent, busy = ask.Waiting(graph), [], "chat", threading.Lock()


def work(action, value):
    global history, agent
    with busy:
        try:
            by = "voice"
            if action == "answer":                     # a choice on the question card
                qid, value = json.loads(value)
                if not waiting.matches(qid):
                    screen.show(None)
                    screen.say("That question is closed.")
                    return
                action, by = "say", "screen"
            if action == "say":
                q = waiting.take("voice")              # waiting for an answer: these words are it
                thread = q.thread if q else waiting.new_thread()
                if q and (screen.SCREEN.now()["card"] or {}).get("kind") == "ask":
                    screen.show(None)
                screen.face("thinking", value)
                screen.SCREEN.you(value)               # as the robot does it (Mood.heard / Mood.saying)
                for out in steps.follow(graph.stream(
                        Command(resume=ask.answer(ask.heard(value), by)) if q else
                        {"messages": history + [HumanMessage(value)], "active_agent": agent, "channel": "voice"},
                        waiting.config(thread), stream_mode=["values", "custom"], durability="exit"), screen.SCREEN.step):
                    pass
                asked = waiting.paused(thread, "voice", base=q.base if q else len(history))
                if asked:
                    before = out["messages"][-1].content if isinstance(out["messages"][-1].content, str) else ""
                    words = before if asked.question.lower()[:40] in before.lower() else f"{before} {asked.question}".strip()
                    screen.SCREEN.said(words)
                    ui.show("ask", seconds=ask.WAIT_S, title=asked.question, options=asked.options, qid=asked.qid)
                    screen.say(words)
                    return
                waiting.finish(thread)
                done = (history + out["messages"][q.base:]) if q else out["messages"]
                history, agent = done[-40:], out["active_agent"]
                while history and not isinstance(history[0], HumanMessage):
                    history.pop(0)
                screen.SCREEN.said(str(history[-1].content))
                screen.say(str(history[-1].content))
            else:
                asked, said = taps.tap(action, value)
                if asked:                      # the model must know what was tapped
                    history += [HumanMessage(asked), AIMessage(said)]
                    agent = "food"
                screen.say(said) if said else screen.face("idle")
        except Exception as e:
            print(type(e).__name__, str(e)[:200], flush=True)
            screen.say("Sorry, that did not work.")


def test_photo() -> bytes:
    import io

    from PIL import Image, ImageDraw
    im = Image.new("RGB", (640, 400), "#8fb3c9")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 260, 640, 400), fill="#b08d63")
    d.rectangle((220, 180, 420, 200), fill="#6b4a2b")
    d.rectangle((235, 200, 250, 320), fill="#6b4a2b")
    d.rectangle((390, 200, 405, 320), fill="#6b4a2b")
    out = io.BytesIO()
    im.save(out, "JPEG")
    return out.getvalue()


CONTROLS = []                                  # --live: STOP, music and timers reach the real robot


def pretend(action, value):
    """The strip without a robot."""
    from langrobo_core.screen import tray
    show = screen.SCREEN.tray
    if action == "drive":
        show(going=value)
    elif action == "song":
        show(music={"title": "Samajavaragamana", "paused": False} if value else None)
    elif tray.Controls(lambda s: show(going="", music=None),
                       lambda s: show(music={"pause": {"title": "Samajavaragamana", "paused": True},
                                             "resume": {"title": "Samajavaragamana", "paused": False},
                                             "next": {"title": "Butta Bomma", "paused": False}}[json.loads(s)["op"]])).tap(action, value):
        show(timers=tray.timers())
    else:
        return False
    return True


def checks(action, value):
    """Any state, for scripts/screen_layout_check.py: speak / think with given words, a long song, reset."""
    if action == "speak":
        screen.say(value)
    elif action == "think":                    # "what it does|what you said"
        step, _, words = value.partition("|")
        screen.face("thinking", words)
        screen.SCREEN.step(step)
    elif action == "listen":                   # "" = your turn, else "Got it"
        screen.face("listening")
        screen.SCREEN.step(value)
    elif action == "songname":
        screen.SCREEN.tray(music={"title": value, "paused": False})
    elif action == "talkdemo":                 # a short conversation with a memory photo, a web result and a list
        from langrobo_core.screen import images
        S = screen.SCREEN
        S.you("Kino, where did you see my keys?")
        S.said("I saw your keys on the dining table about five minutes ago, two metres to your left.")
        screen.photo(test_photo(), title="Where I saw my keys", box=(225, 170, 300, 196), text="5 minutes ago", seconds=20)
        S.you("Show me pictures of Charminar")
        S.said("Here are some pictures of Charminar, the monument in the old city of Hyderabad, built in 1591.")
        ui.show("web", seconds=20, title="Charminar", pictures=[{"src": images.put(test_photo())} for _ in range(3)],
                links=[{"title": "Charminar - Wikipedia", "url": "https://en.wikipedia.org/wiki/Charminar"},
                       {"title": "Charminar, Hyderabad: history and timings", "url": "https://www.telanganatourism.gov.in/x"}])
        S.you("What is on my shopping list?")
        S.said("Your shopping list has milk, eggs, basmati rice and tomatoes.")
        ui.show("list", seconds=20, title="Shopping list", items=["Milk", "Eggs", "Basmati rice", "Tomatoes"])
        screen.show(None)
    elif action == "askcard":                  # a question card; "6" = six choices
        many = ["Margherita", "Pepperoni", "Farmhouse", "Paneer tikka", "Veggie supreme with extra cheese", "Chicken"]
        ui.show("ask", title="Which pizza would you like?", options=many if value == "6" else many[:3], qid="demo")
    elif action == "photocard":
        screen.photo(test_photo(), title="Where I saw my keys", box=(225, 170, 300, 196), text="5 minutes ago")
    elif action == "webcard":
        from langrobo_core.screen import images
        ui.show("web", title="Charminar", pictures=[{"src": images.put(test_photo())} for _ in range(4)],
                links=[{"title": "Charminar - Wikipedia", "url": "https://en.wikipedia.org/wiki/Charminar"}])
    elif action == "card":                     # any card, as JSON
        screen.show(json.loads(value))
    elif action == "reset":
        from langrobo_core.services import alarms
        for item in alarms.peek():
            alarms.remove(item["id"])
        screen.show(None)
        screen.face("idle")
        screen.SCREEN.tray(going="", music=None, timers=[])
        screen.SCREEN._talk(lambda t: t.clear())
    else:
        return False
    return True


def on_tap(action, value):
    if checks(action, value):
        return
    if CONTROLS and CONTROLS[0].tap(action, value) or pretend(action, value):
        return
    if action == "heard":
        screen.SCREEN.step("Got it")
        return
    if action.startswith("feel:"):
        screen.feel(action[5:])
        return
    if action == "turn":
        screen.SCREEN.turn(float(value))
        return
    if action == "photo":
        screen.photo(test_photo(), "What I see (test picture)")
        return
    if action.startswith("face:"):             # the demo's own buttons
        name = action[5:]
        screen.say("Hello! This is how I look when I talk to you.") if name == "speaking" else screen.face(name)
        return
    threading.Thread(target=work, args=(action, value), daemon=True).start()


app = make_app(on_tap)
DEMO = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width"><title>KINO screen preview</title>
<style>
body{margin:0;background:#dfe3e8;color:#1b222c;font:16px/1.5 system-ui;display:grid;justify-items:center;gap:16px;padding:24px 12px}
#device{background:#20262f;border-radius:14px;padding:10px;box-shadow:0 14px 30px #0004}
#glass{overflow:hidden;border-radius:4px}iframe{width:800px;height:480px;border:0;display:block;transform-origin:0 0}
.r{display:flex;flex-wrap:wrap;gap:8px;justify-content:center;align-items:center;max-width:860px}.r b{min-width:92px}
button,select{font:inherit;padding:8px 13px;border-radius:10px;border:1px solid #aab3bf;background:#fff;cursor:pointer}
button[aria-pressed=true]{background:#1b222c;color:#fff}
#fit{display:none}#ruler{width:85.6mm;height:14px;background:#c98b2b;border-radius:3px}
</style>
<div class=r><b>View</b><button data-size=real>Real size (5 inch)</button><button data-size=big>Big (every pixel)</button><button id=tune>Size looks wrong?</button></div>
<div class=r id=fit><div>Hold a bank card against this bar and move the slider until both are equally wide.</div><div id=ruler></div><input id=slide type=range min=2 max=9 step=.02 style="width:420px" aria-label="Screen scale"></div>
<div id=device><div id=glass><iframe src="/?type" title="KINO's 5-inch screen"></iframe></div></div>
<div id=note></div>
<div class=r><b>Face</b><button data-a=face:idle>Idle</button><button data-a=face:listening>Listening</button><button data-a=heard>Got it</button><button data-a=face:thinking>Thinking</button><button data-a=face:speaking>Speaking</button><button data-a=face:sleeping>Resting</button><button data-a=turn data-v=0.6>Turn left</button><button data-a=turn data-v=-0.6>Turn right</button><button data-a=turn data-v=0>Straight</button></div>
<div class=r><b>Feelings</b><button data-a=feel:happy>Happy</button><button data-a=feel:love>Love</button><button data-a=feel:surprised>Surprised</button><button data-a=feel:confused>Confused</button><button data-a=feel:worried>Worried</button><button data-a=feel:sad>Sad</button></div>
<div class=r><b>Strip</b><button data-a=drive data-v="Going to the hall">Drive</button><button data-a=drive data-v="">Arrive</button><button data-a=song data-v=1>Music</button><button data-a=timer data-v=5>5 min timer</button></div>
<div class=r><b>Order food</b><button data-a=find data-v=biryani>Show biryani</button><button data-a=find data-v=pizza>Show pizza</button><button data-a=review>Review order</button><button data-a=status>Where is my order?</button><button data-a=photo>Show a photo</button></div>
<div class=r><b>Say to KINO</b><button data-a=say data-v="I want to order a chicken biryani">Order a chicken biryani</button><button data-a=say data-v="Tell me a short joke">Tell me a joke</button><button data-a=say data-v="Go to the kitchen">Go to the kitchen</button><label><input type=checkbox id=v> Speak aloud</label></div>
<div class=r>Tap the face, or press and stroke it. Pretend restaurant and robot: nothing is ordered and nothing moves.</div>
<script>
const $=q=>document.querySelector(q),GLASS_MM=108,CARD_MM=85.6;      // a 5-inch 800x480 panel shows 108 x 65 mm
const keep=(k,v)=>{try{if(v===undefined)return localStorage[k];localStorage[k]=v}catch{}};
// CSS pixels per real millimetre: measured with the card, else from ?mm=<width of this laptop's screen>, else a guess
const wide=+new URLSearchParams(location.search).get('mm');
let perMm=+keep('perMm')||(wide?screen.width/wide:96/25.4),view=keep('view')||'real';
function draw(){const k=view=='real'?GLASS_MM*perMm/800:1;
 $('iframe').style.transform=`scale(${k})`;$('#glass').style.cssText=`width:${800*k}px;height:${480*k}px`;
 $('#ruler').style.width=CARD_MM*perMm+'px';$('#slide').value=perMm;
 $('#note').textContent=view=='real'?'Shown at 10.8 x 6.5 cm, as on the robot. The type box is only in this preview.':'All 800 x 480 pixels. The real screen is smaller than this.';
 document.querySelectorAll('[data-size]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.size==view))}
document.querySelectorAll('[data-size]').forEach(b=>b.onclick=()=>{view=b.dataset.size;keep('view',view);draw()});
$('#tune').onclick=()=>{$('#fit').style.display=$('#fit').style.display=='grid'?'none':'grid';$('#fit').style.justifyItems='center';view='real';draw()};
$('#slide').oninput=e=>{perMm=+e.target.value;keep('perMm',perMm);draw()};
document.querySelectorAll('[data-a]').forEach(b=>b.onclick=()=>fetch('/tap',{method:'POST',headers:{'Content-Type':'application/json','X-Kino':'screen'},body:JSON.stringify({action:b.dataset.a,value:b.dataset.v||''})}));
addEventListener('message',e=>{if(e.origin==location.origin&&e.data.kino&&$('#v').checked){speechSynthesis.cancel();speechSynthesis.speak(new SpeechSynthesisUtterance(e.data.kino))}});
draw();
</script>"""


@app.get("/demo", response_class=HTMLResponse)
def demo():
    return DEMO


def follow_robot():
    import rclpy
    from rclpy.node import Node
    sys.path.insert(0, str(ROOT / "src/langrobo_ros"))
    from langrobo_ros.screen_link import controls, watch
    rclpy.init()
    node = Node("screen_preview")
    CONTROLS.append(controls(node, REAL_ALARMS))
    watch(node, alarms_path=REAL_ALARMS)

    def report():
        import time
        time.sleep(5)
        print("live robot signals found:", {t: node.count_publishers(t) for t in (
            "/voice/listening", "/brain/thinking", "/voice/tts_speaking", "/voice/robot_speech")}, flush=True)
    threading.Thread(target=report, daemon=True).start()
    rclpy.spin(node)


if __name__ == "__main__":
    if "--live" in sys.argv:
        threading.Thread(target=follow_robot, daemon=True).start()
    print("KINO's screen: http://localhost:8098/demo", flush=True)
    uvicorn.run(app, host=bind_host(), port=PORT, log_level="warning", timeout_graceful_shutdown=1)
