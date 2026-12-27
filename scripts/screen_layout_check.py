#!/usr/bin/env python3
"""Does anything on KINO's screen overlap, leave the screen or hide words? Every state, several sizes.

  LANGROBO_SCREEN_PORT=8096 python3 scripts/screen_demo.py      (on the Pi: a copy, the real one is untouched)
  ssh -N -L 8096:localhost:8096 <the Pi>                         (on a computer with Firefox and geckodriver)
  python3 scripts/screen_layout_check.py --url http://localhost:8096 [--size 800x360] [--shots DIR]

Only the standard library: it speaks WebDriver to geckodriver itself. Exit code 1 when anything is wrong.
What is checked, in every state: the face's parts (top line, clock, eyes, mouth, words, the strip) never touch
each other and stay on the screen; the newest spoken words are visible; a card's parts never touch and its
buttons are fully on screen; no title or row is cut without an ellipsis.
"""
import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request

LONG_SAY = ("Sure! The weather in Hyderabad today is mostly sunny with a high of thirty one degrees and a gentle "
            "breeze in the evening, so it is a good day to dry the clothes outside and go for a walk.")
LONG_STEP = "Looking for the red water bottle near the dining table"
LONG_ASK = "What is on the dining table near the window right now?"
LONG_GOING = "Going to the dining table next to the big window"
LONG_SONG = "Samajavaragamana (From Ala Vaikunthapurramuloo) Full Video Song"
BUSY = [("drive", LONG_GOING), ("timer", "5"), ("timer", "10"), ("songname", LONG_SONG)]
CALM = [("timer", "5"), ("songname", LONG_SONG)]            # busy, but not driving: the menu button stays
STATES = [
    ("idle", []), ("resting", [("face:sleeping", "")]),
    ("listening", [("listen", "")]), ("heard you", [("listen", "Got it")]),
    ("thinking, long step", [("think", f"{LONG_STEP}|{LONG_ASK}")]), ("thinking, nothing yet", [("think", "|")]),
    ("speaking, short", [("speak", "It is half past ten.")]), ("speaking, long", [("speak", LONG_SAY)]),
] + [(f"feeling {f}", [(f"feel:{f}", "")]) for f in ("happy", "love", "sad", "worried", "confused", "surprised")] + [
    ("driving + timers + music", BUSY), ("driving, resting", BUSY + [("face:sleeping", "")]),
    ("driving, listening", BUSY + [("listen", "")]), ("driving, thinking", BUSY + [("think", f"{LONG_STEP}|{LONG_ASK}")]),
    ("driving, speaking long", BUSY + [("speak", LONG_SAY)]),
    ("timer + music, idle", CALM), ("timer + music, speaking", CALM + [("speak", LONG_SAY)]),
    ("menu", [("click", ".menu")]), ("menu, timer + music", CALM + [("click", ".menu")]),
    ("dishes", [("find", "biryani")]), ("dishes while speaking long", [("find", "biryani"), ("speak", LONG_SAY)]),
    ("size", [("find", "biryani"), ("add", "1")]),
    ("order", [("find", "biryani"), ("add", "2"), ("review", "")]),
    ("photo", [("photo", "")]), ("timer card", [("timer", "5"), ("click", ".timer")]),
    ("dishes while driving", BUSY + [("find", "biryani")]),
    ("memory photo", [("photocard", "")]), ("web pictures", [("webcard", "")]),
    ("question", [("askcard", "")]), ("question, 6 choices", [("askcard", "6")]),
    ("question while speaking", [("askcard", ""), ("speak", "Which pizza would you like?")]),
    ("conversation", [("talkdemo", ""), ("click", ".talk-toggle")]),
    ("conversation, listening", [("talkdemo", ""), ("click", ".talk-toggle"), ("listen", "")]),
    ("conversation, speaking", [("talkdemo", ""), ("click", ".talk-toggle"), ("speak", LONG_SAY)]),
    ("conversation + photo", [("talkdemo", ""), ("click", ".talk-toggle"), ("click", "last:.bubble .fig")]),
]
FACE_STATES = ("idle", "listening", "thinking, long step", "speaking, long", "feeling happy", "resting",
               "driving, speaking long")

MEASURE = r"""
const out = [], tol = 1.5, W = innerWidth, H = innerHeight;
const seen = e => { if (!e) return false; let o = 1;
  for (let x = e; x && x.nodeType === 1; x = x.parentElement) { const s = getComputedStyle(x);
    if (s.display === 'none' || s.visibility === 'hidden') return false; o *= +s.opacity; }
  const r = e.getBoundingClientRect(); return o > .15 && r.width > 1 && r.height > 1; };
const box = e => e.getBoundingClientRect();
const join = els => { els = els.filter(seen); if (!els.length) return null;
  const rs = els.map(box); return {left: Math.min(...rs.map(r => r.left)), top: Math.min(...rs.map(r => r.top)),
    right: Math.max(...rs.map(r => r.right)), bottom: Math.max(...rs.map(r => r.bottom))}; };
const hit = (a, b) => a.left < b.right - tol && b.left < a.right - tol && a.top < b.bottom - tol && b.top < a.bottom - tol;
const inside = (a, c) => a.left >= c.left - tol && a.right <= c.right + tol && a.top >= c.top - tol && a.bottom <= c.bottom + tol;
const view = {left: 0, top: 0, right: W, bottom: H}, $ = q => document.querySelector(q), $$ = q => [...document.querySelectorAll(q)];
const face = box($('#face')), parts = {};
const state = $('#state'); if (state && state.textContent.trim()) parts['top line'] = join([state]);
if (seen($('#clock'))) parts['clock'] = join([$('#clock')]);
parts['eyes'] = join($$('#eyes .ball, #eyes .heart, #eyes .line, #eyes .ear'));
parts['mouth'] = join($$('#mouth, #dots circle'));
const cap = $('#caption'), words = $$('#caption .word');
if (words.length && seen(cap)) { const c = box(cap);
  const shown = join(words.filter(w => { const r = box(w); return r.bottom > c.top + 2 && r.top < c.bottom - 2; }));
  if (shown) parts['words'] = {left: shown.left, right: shown.right, top: Math.max(shown.top, c.top), bottom: Math.min(shown.bottom, c.bottom)};
  const last = box(words[words.length - 1]);
  if (last.bottom > c.bottom + tol || last.top < c.top - tol) out.push('the newest spoken words are hidden'); }
if (seen($('#strip'))) $$('#strip > *').filter(seen).forEach((e, i) => parts['strip ' + (e.className || e.tagName).split(' ')[0] + i] = join([e]));
const names = Object.keys(parts).filter(k => parts[k]);
for (let i = 0; i < names.length; i++) { const a = parts[names[i]];
  if (!inside(a, view)) out.push(`${names[i]} leaves the screen`);
  else if (!inside(a, face)) out.push(`${names[i]} runs out of the face area`);
  for (let j = i + 1; j < names.length; j++) if (hit(a, parts[names[j]])) out.push(`${names[i]} overlaps ${names[j]}`); }
const talk = $('#talk');
if (seen(talk)) { const t = box(talk);
  if (!inside(t, face) || !inside(t, view)) out.push('the conversation runs out of its area');
  for (const n of names) if (n !== 'top line' && hit(t, parts[n])) out.push(`the conversation overlaps ${n}`);
  $$('#talk .bubble').forEach((b, i) => { const r = box(b); if (r.left < t.left - tol || r.right > t.right + tol) out.push(`bubble ${i} is wider than the conversation`); });
  if (talk.scrollHeight > talk.clientHeight + 2 && talk.scrollTop + talk.clientHeight < talk.scrollHeight - 4) out.push('the newest message is not in view'); }
const strip = $('#strip'); if (seen(strip) && strip.scrollWidth > strip.clientWidth + 2) out.push('the strip is too wide for the screen');
if (document.body.classList.contains('open') && box($('#panel')).width > 2 && box($('#panel')).height > 2) { const panel = box($('#panel')), card = {};
  [['header', '#card header'], ['about', '#card .about'], ['list', '#card .list'], ['credit', '#card .credit'],
   ['total', '#card .total'], ['buttons', '#card .actions']].forEach(([n, q]) => { const e = $(q); if (seen(e)) card[n] = join([e]); });
  const cn = Object.keys(card);
  for (let i = 0; i < cn.length; i++) { if (!inside(card[cn[i]], view) || !inside(card[cn[i]], panel)) out.push(`card ${cn[i]} is cut off`);
    for (let j = i + 1; j < cn.length; j++) if (hit(card[cn[i]], card[cn[j]])) out.push(`card ${cn[i]} overlaps card ${cn[j]}`); }
  $$('#card .actions button').filter(seen).forEach(b => { if (!inside(box(b), view)) out.push(`button "${b.textContent}" is cut off`); });
  $$('#card h2, #card button b, #card .row span').filter(seen).forEach(e => { const s = getComputedStyle(e);
    if (e.scrollWidth > e.clientWidth + 2 && s.textOverflow !== 'ellipsis' && !(+s.webkitLineClamp > 0))
      out.push(`"${e.textContent.slice(0, 24)}" is cut without an ellipsis`); }); }
const eyes = parts['eyes'];
if (eyes && !document.body.classList.contains('open') && !$('#face').classList.contains('sleeping')     // resting eyes are closed on purpose
    && (eyes.right - eyes.left) < face.width * .22 && (eyes.bottom - eyes.top) < face.height * .2)
  out.push('the eyes are small for the screen');
return out;
"""


class Browser:
    def __init__(self, width, height):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); self.port = s.getsockname()[1]; s.close()
        driver = os.environ.get("GECKODRIVER") or next(
            (p for p in ("/snap/bin/geckodriver", "/usr/bin/geckodriver", "/usr/local/bin/geckodriver") if os.path.exists(p)), "geckodriver")
        self.proc = subprocess.Popen([driver, "--port", str(self.port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(50):
            try:
                self.sid = self.rq("POST", "/session", {"capabilities": {"alwaysMatch": {
                    "moz:firefoxOptions": {"args": ["-headless"]}}}})["sessionId"]
                break
            except OSError:
                time.sleep(.2)
        for _ in range(3):                                  # the page must be exactly this size
            got = self.js("return [innerWidth, innerHeight, outerWidth, outerHeight]")
            if got[:2] == [width, height]:
                break
            self.rq("POST", f"/session/{self.sid}/window/rect", {"width": width + got[2] - got[0], "height": height + got[3] - got[1]})

    def rq(self, method, path, body=None):
        r = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                   data=None if body is None else json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(r, timeout=40))["value"]

    def js(self, code):
        return self.rq("POST", f"/session/{self.sid}/execute/sync", {"script": code, "args": []})

    def go(self, url):
        self.rq("POST", f"/session/{self.sid}/url", {"url": url})

    def click(self, css):
        """Tap like a finger: at the centre of what `css` names, which must be on screen and on top there.
        Returns why it could not, or "" (when it could not, it taps by script to carry on)."""
        last, css = css.startswith("last:"), css.removeprefix("last:")   # "last:<css>": the last match (the newest)
        pick = f"[...document.querySelectorAll({json.dumps(css)})].{'at(-1)' if last else 'at(0)'}"
        for _ in range(4):                                   # a part redrawn this instant is not a fault: try again
            where = self.js(f"""const e = {pick}; if (!e) return 'missing'; e.scrollIntoView({{block: 'nearest'}});
            const r = e.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
            if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) return 'off the screen';
            const top = document.elementFromPoint(x, y);
            return top && top.closest({json.dumps(css)}) ? [Math.round(x), Math.round(y)]
              : 'covered by ' + (top ? (top.id || String(top.className.baseVal ?? top.className) || top.tagName) : 'nothing');""")
            if isinstance(where, list) or where in ("missing", "off the screen"):
                break
            time.sleep(.3)
        if isinstance(where, list):
            self.rq("POST", f"/session/{self.sid}/actions", {"actions": [{"type": "pointer", "id": "finger",
                    "parameters": {"pointerType": "touch"}, "actions": [
                        {"type": "pointerMove", "duration": 0, "x": where[0], "y": where[1]},
                        {"type": "pointerDown", "button": 0}, {"type": "pointerUp", "button": 0}]}]})
            self.rq("DELETE", f"/session/{self.sid}/actions")
            return ""
        if where != "missing":
            self.js(f"{pick}.click(); return 1")
        return f"{css} cannot be tapped: {where}"

    def shot(self, path):
        with open(path, "wb") as f:
            f.write(base64.b64decode(self.rq("GET", f"/session/{self.sid}/screenshot")))

    def close(self):
        try:
            self.rq("DELETE", f"/session/{self.sid}")
        finally:
            self.proc.terminate()


def tap(b, action, value):
    b.js("return fetch('/tap', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-Kino': 'screen'}, "
         f"body: JSON.stringify({{action: {json.dumps(action)}, value: {json.dumps(value)}}})}}).then(r => r.status)")


def run(url, size, shots, looks):
    w, h = map(int, size.split("x"))
    b, problems = Browser(w, h), []
    try:
        for look in looks:
            b.go(url + "/")
            b.js(f"localStorage.setItem('kinoLook', {json.dumps(look)}); location.reload(); return 1")
            time.sleep(1.5)
            for name, steps in STATES:
                if look != looks[0] and name not in FACE_STATES:
                    continue
                tap(b, "reset", ""); time.sleep(.35)
                if b.js("return document.body.classList.contains('open') || document.body.classList.contains('talking')"):   # the page's own views
                    b.go(url + "/"); time.sleep(1.2)
                found = []
                for action, value in steps:
                    if action == "click":
                        why = b.click(value)
                        found += [why] if why else []
                    else:
                        tap(b, action, value)
                    time.sleep(.25)
                time.sleep(1.1)                       # springs and slides settle
                found += b.js(MEASURE)
                if any(a.endswith("card") for a, _ in steps) and not b.js("return document.body.classList.contains('open')"):
                    found.append("the card it asked for did not open")      # a state that is not drawn checks nothing
                if found:
                    label = f"{size} {look} / {name}"
                    problems += [f"{label}: {p}" for p in dict.fromkeys(found)]
                    if shots:
                        b.shot(os.path.join(shots, f"{size}_{look}_{name}.png".replace(" ", "_").replace(",", "").replace("/", "")))
        tap(b, "reset", "")
    finally:
        b.close()
    return problems


def main():
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--url", default="http://localhost:8096")
    a.add_argument("--size", action="append", help="WxH, repeatable (default: the Realme 6 full screen / before / upright, a 5-inch, a laptop)")
    a.add_argument("--looks", default="warm", help=argparse.SUPPRESS)
    a.add_argument("--shots", help="folder for a picture of every state with a problem")
    o = a.parse_args()
    if o.shots:
        os.makedirs(o.shots, exist_ok=True)
    sizes, looks, problems = o.size or ["800x360", "761x209", "360x649", "800x480", "1280x720"], o.looks.split(","), []
    for size in sizes:
        t0 = time.time()
        found = run(o.url.rstrip("/"), size, o.shots, looks)
        print(f"{size}: {len(found)} problem(s), {time.time() - t0:.0f} s", flush=True)
        problems += found
    for p in problems:
        print("  " + p)
    print("ALL CLEAR" if not problems else f"{len(problems)} problem(s)")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
