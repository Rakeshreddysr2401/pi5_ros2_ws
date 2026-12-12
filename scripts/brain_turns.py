"""Turn table from the brain journal: input, entry, agents, tools, latency, reply."""
import re, subprocess, json, statistics as st, sys
since = sys.argv[1] if len(sys.argv) > 1 else "2026-11-29"
out = subprocess.run(["journalctl", "-u", "langrobo-brain", "--since", since, "--no-pager", "-o", "short-unix"],
                     capture_output=True, text=True).stdout.splitlines()
turns, cur = [], None
for l in out:
    try: t = float(l.split(" ", 1)[0])
    except ValueError: continue
    if "Invoking graph with input:" in l:
        m = re.search(r"input: (.*) \(entry=(\w+), channel=(\w+), trace=(\w+)\)", l)
        if not m: continue
        cur = dict(t0=t, text=m.group(1), entry=m.group(2), ch=m.group(3), agents=[], tools=[], llm=0, events=[], reply=None, t1=None)
        turns.append(cur); continue
    if cur is None: continue
    if '"LLM call answered"' in l:
        cur["llm"] += 1
        a = re.search(r'"agent": "(\w+)"', l)
        if a: cur["agents"].append(a.group(1))
    for k in ("Movement backstop", "Vision backstop", "retrying", "replaced with clarification", "handle_handover", "Handover:", "loop guard", "timed out", "Traceback", "ERROR", "slow"):
        if k in l: cur["events"].append(k)
    for tc in re.findall(r"'name': '(\w+)'", l) if "tool_calls: [{" in l else []:
        cur["tools"].append(tc)
    if "→ TTS:" in l and cur["reply"] is None:
        cur["reply"] = l.split("→ TTS:", 1)[1].strip(); cur["t1"] = t
lat = [x["t1"] - x["t0"] for x in turns if x["t1"]]
print(f"turns {len(turns)}  replied {len(lat)}  voice {sum(x['ch']=='voice' for x in turns)}  telegram {sum(x['ch']=='telegram' for x in turns)}")
if lat:
    q = sorted(lat); print(f"latency to first spoken sentence: median {st.median(q):.1f}s  p90 {q[int(.9*len(q))-1]:.1f}s  max {q[-1]:.1f}s")
from collections import Counter
print("llm calls/turn:", Counter(x["llm"] for x in turns))
print("events:", Counter(e for x in turns for e in x["events"]))
print("tools:", Counter(tc for x in turns for tc in x["tools"]).most_common(20))
print("entry:", Counter(x["entry"] for x in turns))
print()
for x in turns:
    d = f"{x['t1']-x['t0']:4.1f}s" if x["t1"] else "  -- "
    print(f"{d} {x['llm']} {x['entry'][:5]:5} {','.join(x['tools'])[:30]:30} | {x['text'][:60]!r:62} -> {str(x['reply'])[:90]!r} {('['+','.join(sorted(set(x['events'])))+']') if x['events'] else ''}")
