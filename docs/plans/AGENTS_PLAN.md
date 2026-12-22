# Brain / agents improvement plan (branch `kino_0.6.0_agents`, 2026-12-13)

Voice in/out is now good (kino_0.6.0). This branch works on the part that
**decides and answers**: intent routing, the three agents (chat, local_agent,
navigate), tools, the LLM (Gemma 4 12B on the Mac, llama.cpp, 5 slots) and
memory. Method = the improvement loop: measure, ONE change, keep only if the
number gets better, commit with the evidence.

## 1. Baseline: 213 real voice turns, 2026-11-29 .. 12-13

Measured from the brain journal with `~/voice_lab/tools/brain_turns.py`
(input, entry agent, LLM calls, tools, time to first spoken word, reply).

| group | turns | median time to first word | finding |
|---|---|---|---|
| all | 213 | 3.0 s | p90 10.6 s, max 72 s (cold KV cache after restarts) |
| plain one-call answers (time, facts, chat) | 147 | **2.2 s** | fine |
| music (play/stop) | 19 | **8.1 s** | LLM 2.3 s + tool 3.4 s + a 2nd LLM call 2.4 s only to say "I am playing some music" |
| web search (tavily) | 7 | **12.7 s** | 2 LLM calls + search; weather answered "I don't know your location" (3/3) |
| "brain server is offline" | 12 | 6.7 s | Mac LLM unreachable, and **no fallback model configured** |
| no reply at all (`None`) | 15 | - | turn ended silent (filler like "Yeah", "Pooja", or a failed retry) |
| "not sure what you mean / repeat" | 17 | 3.2 s | mostly after short replies |
| short "Yes / No / Yeah / Okay" | 18 | 3.0 s | often answered "I'm not sure what you're referring to" although the robot had just asked a question |
| movement backstop wrong | 3 | 10 s | outings forced to navigate: fixed 2026-12-13 (8e95e66, c212aa4) |

Other measured facts:
- Background **photo survey** timed out 62 times on the Mac LLM (not
  correlated with slow turns: 1 of 23 slow turns had a survey nearby).
- Entry: chat 203, local_agent 8, navigate 2. Handover chains: 3.
- `scripts/gemma_flow_eval.py` (first-step check per agent) baseline
  2026-10-21: turns 30/30, hops 8/8, arrival 3/3. Not run since.

### Test set baseline (A1, `scripts/agents_eval.py`, 2026-12-13 02:40)

40 cases from the real turns above, each with what the robot SHOULD do;
the real prompts and tool schemas go to the Mac LLM (slot 4), entry agent
picked by the live intent router, NO tool executed (canned tool results for
the second call). Thinking loops are cut and retried as the live guard does.
Results saved in `~/voice_lab/agents_eval/<time>.json`.

| group | pass | median time to final answer (LLM only) |
|---|---|---|
| answer | 10/10 | 1.4 s |
| music | 5/5 | 3.9 s (+ ~3.4 s live tool time = the 8.1 s above) |
| alarm | 3/3 | 4.1 s |
| web | 2/3 | 5.6 s |
| weather | 0/1 | searched "current weather in my location" (no home city) |
| facts | 0/1 | "where am I staying" -> memory has nothing |
| vision / move / telegram | 3/3, 2/2, 1/1 | 3.7 s / 2.3 s / 5.5 s |
| noise (not addressed) | 3/4 | "Everyone" -> "I am KINO, built by Rakesh..." |
| context (short replies) | 7/8 | "Yes" to "Would you like me to play something?" -> asked again |
| **total** | **36/40** | **3.6 s** (first step 2.3 s) |

Thinking loops: 4 of ~50 calls (cut + retried, ~3 s lost each). An earlier
run of the same set scored 37/40 ("Everyone" went silent): expect +-1 case
of noise between runs at temperature 0.

## 2. What to improve, in order (each = one measured change)

| # | change | technique | expected gain (to be measured) |
|---|---|---|---|
| A1 | **Replay eval set** from the 213 real turns: expected action/tool/answer type per turn, run offline against the Mac LLM; plus the existing gemma_flow_eval | golden-set regression (the "measure first" step) | a number for every later change |
| A2 | **Tool result spoken directly** for action tools whose result already says what happened (music play/stop, alarms/reminders, list add) | `return_direct` / tool-as-final-answer: skip the 2nd LLM call | music 8.1 s -> ~5.7 s; alarms ~5 s -> ~3 s |
| A3 | **Fallback LLM** when the Mac is down (laptop Qwen profile exists in llm_profiles; or a small local model) | model fallback / circuit breaker | 12 "offline" turns -> answered |
| A4 | **Dialogue state**: the robot's last question + pending slot ("who should I send it to?") passed with a bare "Yes/No/Okay" | slot filling / dialogue state tracking | short-reply confusion 18 -> few |
| A5 | **Household facts in context**: home city, names, routines from memory.db (weather asked 3x without a location) | user profile / long-term memory injection (small, cached prefix) | weather answered with the right city |
| A6 | **Never silent**: a turn that ends with no text gets a short spoken fallback or a deliberate "[silent]" decision that is logged | output guard | 15 silent turns -> 0 unexplained |
| A7 | **Prompt + KV cache audit**: prompt sizes per agent, static prefix first, dynamic (time, memory) last; warm-up after restart | prefix caching | cold first turn 30-72 s -> <5 s |
| A8 | **Web answers**: one search call with the location and date filled in, answer from the snippets in the same call | query rewriting + grounded answer | 12.7 s -> ~8 s, fewer "I can't find" |
| A9 | **Background jobs off the voice slots**: photo survey on its own slot with a lower priority/timeout | resource isolation | no 62 timeouts, no slot contention |

Later (bigger): planner/executor for multi-step errands ("go to the kitchen
and tell me if the light is on"), reflection/self-check before risky actions,
streaming the first sentence while tools run.

### A2 result (2026-12-13): tool result spoken directly -- KEPT

`utils/direct_reply.py` + `graph/build.py` (`direct_reply` node): music
play/stop/pause/resume/next and a set alarm/timer/reminder end the turn with
a sentence made from the tool result ("Playing Top Hits 2026." / "Okay, alarm
set at 6:00 AM tomorrow."), no second LLM call. Back to the LLM when: a
failure or refusal, two calls in one step, a second tool step, a [SYSTEM]
turn, or two requests in one sentence ("... and ..."). The sentence is the
turn's AIMessage, so history = what was heard.

| test set | before | after |
|---|---|---|
| total pass | 36/40 | 36/40 (same 4 failures) |
| music, median time to final answer | 3.9 s | **2.1 s** |
| alarm | 4.1 s | **2.1 s** |
| all cases | 3.6 s | **2.5 s** |

Live expectation: music 8.1 s -> ~5.7 s (the tool's ~3.4 s stays). To be
confirmed on the robot.

### Results 2026-12-13 (overnight + morning) -- all KEPT, live

| Commit | Change | Measured |
|---|---|---|
| 6636bb9, 6095f53 | A2: music / alarm result spoken directly | live music 8.1 -> 5.2 s, alarm 2.3 s |
| 4fd77b3 | A5: core household facts in every chat prompt; `get_current_time(minutes_from_now)` | facts 3/3, answer 12/12 |
| 4c51bb8 | A4: short "yes" to the robot's own offer acts; "play some music" plays at once | context 7/8 -> 8/8 |
| 6e39a85 | A6: `[Called by name]` tag, never silent after "Hey Kino" | called 5/5 (one noisy miss on the 09:49 run) |
| ae16bb7 | 13 everyday-assistant cases (volume, lists, alarms, news, messages) | 13/13 |
| 76b1903 | "heard you" chime on every command; direct replies for volume, lists, Telegram, reminder cancel, memory | memory turn 40 s -> instant |
| aa40cc2 | the wake word unmutes a muted speaker (misheard "Silent" had muted it) | live mute -> wake -> unmuted |
| b6ff478 | `music(avoid=)` + media title filter ("not birthday") | new case 0/2 -> 2/2, music 8/8 |
| 1a9be2a | a song starting closes the follow-up window (speech over a fresh song was lost) | live |

Full run 2026-12-13 09:49: **62/63, median final 2.7 s**. On the 39 cases
shared with the 02:31 baseline: **37/39, 4.2 s -> 39/39, 2.7 s** (fixed:
weather with the home city, "where am I staying").

Rejected: a docstring line telling the model to leave avoided words out of the
music query -- Gemma copied the example verbatim (0/2).

Lessons:
- never run the eval while the owner talks: one shared Mac made live turns 48-94 s;
- Pi undervoltage: two reboots 08:30 / 08:40, then WiFi would not associate
  until `modprobe -r brcmfmac; modprobe brcmfmac`.

2026-12-22: named places reworked (../PLACES_AND_THINGS.md), eval tags `places*`.
The full 63-case run has NOT been repeated since. Mac speculative decoding tested and
dropped (MAC_MINI_TASKS.md Task 5).

Next: A3 fallback LLM when the Mac is down; music start ~10 s (5 s LLM + 4 s YouTube);
the "Hey Kino, <command>" said during the wake cue.

## 3. How a change is kept

1. Run A1 (+ gemma_flow_eval) before: record the numbers.
2. Make ONE change with a unit test from the real case.
3. Re-run: keep only if the score is the same or better and latency is not
   worse; otherwise revert and write down why.
4. Live check with the owner, then commit with the numbers in the message.
