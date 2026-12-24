"""Pi5 STT — mic capture + VAD + wake gate, publishing on the /voice/* wire
protocol (CLAUDE.md rule 4). Transcription itself is delegated to a swappable
provider (stt_providers/) — local Parakeet (sherpa) or Whisper, or a cloud STT
with built-in Telugu->English translation (Sarvam, Soniox). See docs/voice/PI5_VOICE.md.

Switching: set `stt_provider` in voice_params.yaml (local | sherpa | sarvam | soniox | apple)
and restart the node. If the selected provider fails for any reason —
missing API key, network down, bad response — this transparently falls back
to `stt_fallback` (then Whisper) for that utterance and logs a warning; it
never goes silent (same "missing keys degrade, never crash" rule agent_node
follows, CLAUDE.md #5).

Wake word: an acoustic detector (wake/, e.g. openWakeWord) gates the mic. While
ASLEEP the node runs only the cheap detector and transcribes NOTHING — no
ambient speech ever reaches a cloud STT provider (cost + privacy). On the wake
word it goes LISTENING: transcribe the command, publish it, hold a short
follow-up window (so you can keep talking without re-saying the wake word),
then sleep. If no acoustic model is configured/available it degrades to the
legacy "transcribe everything, gate on a name in the transcript" mode
(wake_detector: transcript_alias) — never crashes (CLAUDE.md #4).

Debug topics (added for live self-testing without SSH, 2026-09-04):
  /voice/debug_vad         — published the instant VAD hands off an
                              utterance, before transcription. If you speak
                              and see nothing here, the problem is VAD/mic,
                              not the STT provider.
  /voice/debug_transcript  — the raw transcribed text, before the wake-alias
                              gate, published for every utterance whether or
                              not it ends up addressed to the robot. Watch
                              this with `ros2 topic echo /voice/debug_transcript`.

Transcription runs on a background worker thread, not inside the
sounddevice audio callback. Found live 2026-09-04: a cloud provider's
request timeout (8s) blocked the callback thread for the full 8s, and the
mic never produced a usable utterance again afterward — PortAudio callbacks
that don't return promptly stall or corrupt the stream. The callback now
only does VAD + framing (fast, no I/O) and hands the finished utterance to
a queue; the worker thread does the (possibly slow) transcribe() call.
"""

import collections
import json
import os
import queue
import re
import threading
import time
import traceback

import numpy as np
import rclpy
import sounddevice as sd
import webrtcvad
from dotenv import load_dotenv
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String

from .addressing import strip_alias, strip_leading_alias
from . import relevance
from .vad_gate import GateConfig, evaluate as gate_utterance
from .vad_silero import SileroVad, VadUnavailable
from .wake_cue import DEFAULT_DELAY_S, CueGate
from .stop_command import DEFAULT_FILLERS as STOP_FILLERS, is_stop_command
from .end_phrase import DEFAULT_END_PHRASES, is_end_phrase
from .stt_providers import REGISTRY, ProviderUnavailable
from .stt_providers.local_whisper import LocalWhisperProvider
from .wake import REGISTRY as WAKE_REGISTRY, WakeUnavailable
from .wake_log import WakeLog

SAMPLE_RATE = 16000
TRANSCRIBE_GRACE_S = 3.0   # acoustic mode: window held while an utterance is transcribed
FRAME_MS = 30
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 480
PRE_PAD_FRAMES = 10       # default lead-in (~300 ms); the lead_in_s param sets it
ROBOT_QUESTION_S = 30.0   # an answer to the robot's question counts this long after it
# An empty transcript with at least this much loud audio, right after a wake,
# gets a second recogniser and, failing that, "Sorry, say that again?".
SECOND_OPINION_MIN_S = 0.6


def speech_seconds(pcm: np.ndarray, frame: int = 480, level: float = 0.01) -> float:
    """Seconds of 30 ms frames louder than `level` (float PCM, 16 kHz)."""
    n = len(pcm) // frame
    if n == 0:
        return 0.0
    x = np.asarray(pcm[:n * frame], dtype=np.float32).reshape(n, frame)
    if np.abs(x).max() > 1.5:                      # int16 scale
        x = x / 32768.0
    return float((np.sqrt((x ** 2).mean(axis=1)) > level).sum()) * frame / 16000


WAKE_TAIL_MS = 400        # less speech than this right after a wake fire = the name's own tail
END_SILENCE_FRAMES = 20   # ~600ms of silence ends the utterance
MIN_UTTERANCE_FRAMES = 10  # ~300ms — drop blips shorter than this
# Utterances waiting to be transcribed, and how old one may get before
# answering it would be worse than silence.
STT_QUEUE_DEPTH = 3
STALE_UTTERANCE_S = 15.0
TTS_TAIL_MUTE_S = 0.5      # keep muting briefly after TTS stops (speaker echo tail)
# The mic is muted while the robot speaks, and it is /voice/tts_speaking going
# false that unmutes it. If that edge is ever lost — tts_node killed
# mid-utterance, a dropped message, the speaker vanishing at the wrong moment —
# the robot goes deaf FOREVER, silently. Longer than any plausible reply
# (Kokoro RTF ~1.8 on a long answer), short enough that a stuck mic is a
# nuisance rather than the end of the conversation.
STUCK_SPEAKING_S = 60.0
# How long to wait for audio_device_node before opening the mic anyway
# (running this node alone, e.g. run_stt.sh, must still work).
AUDIO_READY_TIMEOUT_S = 15.0


class STTNode(Node):
    def __init__(self):
        super().__init__('pi5_stt_node')
        load_dotenv(os.path.expanduser(os.getenv('LANGROBO_ENV_FILE', '~/ros2_ws/.env')))

        # 'pipewire' = whatever audio_device_node made the default mic
        # (Bluetooth or wired). A wired name (e.g. 'Blackwire') bypasses it.
        self.declare_parameter('input_device', 'pipewire')
        # How long to keep the mic muted after TTS stops. Was a hardcoded 0.5s
        # tuned for a USB headset. A2DP buffers 100-250ms and _play returns when
        # the last sample is WRITTEN, not heard — so over Bluetooth the speaker
        # is still talking when this expires and the robot transcribes itself.
        # Raise it to ~1.2 for a Bluetooth speaker.
        self.declare_parameter('tts_tail_mute_s', TTS_TAIL_MUTE_S)
        self.declare_parameter('model_size', 'base')
        self.declare_parameter('model_dir', '')
        self.declare_parameter('threads', 4)
        self.declare_parameter('vad_aggressiveness', 2)
        # Audio kept from BEFORE the voice detector fires. A soft first word ("Come
        # here", "Follow me") scores under the start threshold until it is half
        # said, so a short lead-in cuts it: owner's 39 recorded sentences replayed
        # into this node (2026-10-10): 0.3 s 14.3 % word errors, 0.5 s 9.7 %, 0.8 s 10.1 %.
        self.declare_parameter('lead_in_s', PRE_PAD_FRAMES * FRAME_MS / 1000)
        # Audio kept from BEFORE a wake fire: the detector fires ~0.5 s after the
        # word ends when the command follows in one breath (live 2026-12-10,
        # "Hey Kino, what time is it" -> 0.3 s kept -> '...is it' -> 'Play music').
        self.declare_parameter('wake_lead_in_s', 0.8)
        # Which voice detector cuts the mic into utterances: 'silero' (neural,
        # tells voices from noise and music -- vad_silero.py) or 'webrtc' (calls
        # 30-63% of an empty room "speech" on the AM-C28, 2026-10-10). A missing
        # silero model falls back to webrtc.
        self.declare_parameter('vad_engine', 'webrtc')
        self.declare_parameter('vad_model_path', '')
        self.declare_parameter('vad_threshold', 0.5)       # silero: speech starts above this
        self.declare_parameter('vad_end_threshold', 0.35)  # ...and ends below this
        # Seconds between [diag] lines. These ran unconditionally at ~1s, which
        # is ~86k INFO lines a day into journald on a robot meant to run 24/7.
        # 0 turns them off.
        self.declare_parameter('diag_log_period_s', 10.0)
        # Noise gate between the VAD and the recogniser (see vad_gate.py). A
        # room mic hands the cloud plenty of non-speech, and it answers with
        # confident invented sentences rather than nothing.
        # 0.05, not the 0.012 this shipped with: the Bluetooth mic's measured
        # noise floor is ~0.029, so 0.012 passed every idle-room segment
        # straight through to the cloud recogniser, which answers noise with a
        # confident invented sentence. vad_gate.GateConfig's own default was
        # corrected on 2026-09-05; this parameter default was not, and it
        # OVERRIDES it — so anyone running the node without voice_params.yaml
        # (run_stt.sh with a different params file, `ros2 run` by hand) still
        # got the broken gate. Keep the two in step.
        self.declare_parameter('min_utterance_rms', 0.05)
        self.declare_parameter('min_voiced_ratio', 0.35)
        # Hard stop on a single utterance. Without it a television, a fan or a
        # conversation in the room keeps the VAD in-speech indefinitely: the
        # buffer grows without bound and whatever finally gets sent is a huge,
        # expensive, useless cloud call. Cutting means the speaker gets
        # transcribed in pieces, which is far better than not at all.
        self.declare_parameter('max_utterance_s', 20.0)
        # local whisper decoding (stt_providers/local_whisper.py): beam 5 is
        # faster-whisper's default; hotwords biases it toward the robot's name
        self.declare_parameter('stt_beam_size', 5)
        self.declare_parameter('stt_hotwords', '')
        # stt_provider / stt_fallback sherpa: a sherpa-onnx model directory
        # (Moonshine or Parakeet, models/README.md).
        self.declare_parameter('stt_sherpa_model_dir', '')
        # The local recogniser used when the cloud provider fails: 'local' (Whisper,
        # model_size above) or 'sherpa' (stt_sherpa_model_dir). Measured on the
        # owner's own voice, 2026-10-10 (docs/voice/VOICE_LAB_2026-10.md): Parakeet
        # 10-15 % word errors in 0.55 s, Whisper tiny.en 45-54 %. Whisper stays the
        # last resort: built only if the sherpa fallback cannot load or fails.
        self.declare_parameter('stt_fallback', 'local')
        self.declare_parameter('wake_aliases', ['kino', 'hey kino'])
        # Names as a TRANSLATING recogniser writes them (a name that is also a word):
        # they count only at the start of the sentence. [''] = none.
        self.declare_parameter('wake_leading_aliases', [''])
        self.declare_parameter('stop_words', ['stop'])
        self.declare_parameter('stop_fillers', list(STOP_FILLERS))
        # Acoustic mode: a sentence that is only an ending ("thanks Kino", "that's all",
        # "go to sleep") puts the robot to sleep at once; nothing goes to the brain.
        self.declare_parameter('end_phrases', list(DEFAULT_END_PHRASES))
        # Acoustic mode: a soft falling chime when the robot stops listening, so the
        # owner knows "Hey Kino" is needed again (owner 2026-12-02).
        self.declare_parameter('sleep_cue', True)
        self.declare_parameter('stt_provider', 'local')       # local | sherpa | sarvam | soniox | apple
        self.declare_parameter('stt_source_language', 'te')   # Telugu source for cloud translate
        self.declare_parameter('stt_target_language', 'en')
        # Wake word: 'transcript_alias' = legacy (transcribe all, match a name in text);
        # 'openwakeword' = acoustic gate (transcribe nothing until the word is heard).
        self.declare_parameter('wake_detector', 'transcript_alias')
        self.declare_parameter('wake_word', 'hey_jarvis')  # bundled stand-in until kino.onnx
        self.declare_parameter('wake_model_path', '')      # explicit .onnx (custom Kino) wins
        self.declare_parameter('wake_threshold', 0.5)
        self.declare_parameter('wake_vad_threshold', 0.0)   # >0: wake needs speech (Silero) too
        # Personal verifier trained on the owner's own clips (optional; see
        # docs/voice/WAKE_WORD_INTEGRATION.md). Runs only on frames the base model
        # already likes, and its score replaces the base score there.
        self.declare_parameter('wake_verifier_path', '')
        self.declare_parameter('wake_verifier_threshold', 0.3)
        self.declare_parameter('follow_up_window_s', 9.0)  # stay awake this long after each command
        # ...for at most this many turns in a row without the name. Each reply
        # re-opens the window, so without a cap background talk chained into an
        # endless conversation (2026-10-04). 0 = no follow-ups at all.
        self.declare_parameter('max_follow_ups', 2)
        # How a sentence counts as addressed: 'name' (the name in the text,
        # follow-up window) or 'llm' (no wake word: the name still counts at
        # once; anything else is put to the brain's LLM as a yes/no --
        # relevance.py, 17/18 right on real room audio, ~0.7 s).
        self.declare_parameter('addressing_mode', 'name')
        self.declare_parameter('relevance_url', 'http://singireddys-mac-mini.local:8080/v1/chat/completions')
        self.declare_parameter('relevance_timeout_s', 3.0)
        # The filter's own llama.cpp KV slot (relevance.ADDRESSING_SLOT): pinned
        # only when the server has it (--parallel 5); -1 never pins.
        self.declare_parameter('relevance_slot', relevance.ADDRESSING_SLOT)
        # Play the 'heard' chime the moment a sentence is accepted.
        self.declare_parameter('heard_cue', True)
        # transcript_alias mode only: if False, forward EVERY transcript to the brain
        # (no name required in the text — the agent prompt knows its own name and judges
        # relevance). Ignored in acoustic mode, where the wake word already gates.
        self.declare_parameter('require_wake', True)
        # "Yes boss" after the wake word — so you know it heard you. Spoken
        # only when you PAUSE after the name; saying "Kino, go to the
        # kitchen" in one breath skips it rather than talking over you.
        self.declare_parameter('wake_cue', True)
        self.declare_parameter('wake_cue_delay_s', DEFAULT_DELAY_S)
        # One JSON line per utterance (heard / decided / near-miss) for tuning the
        # wake word: scripts/wake_report.py. '' = off. Clips: wakes + near-misses only.
        self.declare_parameter('wake_log_dir', '~/ros2_ws/logs/wake')
        self.declare_parameter('wake_log_clips', True)

        device_hint = self.get_parameter('input_device').value
        model_size = self.get_parameter('model_size').value
        model_dir = self.get_parameter('model_dir').value
        threads = int(self.get_parameter('threads').value)
        self._vad = self._build_vad()
        self._max_utterance_frames = int(
            float(self.get_parameter('max_utterance_s').value) * 1000 / FRAME_MS)
        self._gate = GateConfig(
            min_frames=MIN_UTTERANCE_FRAMES,
            min_rms=float(self.get_parameter('min_utterance_rms').value),
            min_voiced_ratio=float(self.get_parameter('min_voiced_ratio').value))
        _diag_s = float(self.get_parameter('diag_log_period_s').value)
        self._diag_every = int(_diag_s * 1000 / FRAME_MS) if _diag_s > 0 else 0
        self._aliases = [a.lower() for a in self.get_parameter('wake_aliases').value]
        self._leading_aliases = [a.lower() for a in self.get_parameter('wake_leading_aliases').value if a]
        self._stop_words = [w.lower() for w in self.get_parameter('stop_words').value]
        self._stop_fillers = [w.lower() for w in self.get_parameter('stop_fillers').value]
        self._end_phrases = [p for p in self.get_parameter('end_phrases').value if p]
        self._sleep_cue = bool(self.get_parameter('sleep_cue').value)
        self._require_wake = bool(self.get_parameter('require_wake').value)
        provider_name = self.get_parameter('stt_provider').value
        src_lang = self.get_parameter('stt_source_language').value
        tgt_lang = self.get_parameter('stt_target_language').value

        self._tail_mute_s = float(self.get_parameter('tts_tail_mute_s').value)
        self._in_device = self._find_device(device_hint)
        self.get_logger().info(f'input device: {self._in_device}')
        # [diag 2026-09-04] full enumeration — arecord and sounddevice number devices
        # from different backends, so log the whole table to catch index drift.
        self.get_logger().info('audio devices:\n' + '\n'.join(
            f'  [{i}] in={d["max_input_channels"]:>2} {d["name"]!r}'
            for i, d in enumerate(sd.query_devices())))

        # One params dict handed to every provider's from_config(); each picks the keys it
        # needs. Adding a provider touches only stt_providers/ — never this node.
        base_params = {
            'model_size': model_size, 'model_dir': model_dir, 'threads': threads,
            'source_language': src_lang, 'target_language': tgt_lang,
            'beam_size': int(self.get_parameter('stt_beam_size').value),
            'hotwords': str(self.get_parameter('stt_hotwords').value or '').strip(),
            'sherpa_model_dir': str(self.get_parameter('stt_sherpa_model_dir').value or ''),
        }
        self._base_params, self._whisper_model = base_params, None
        self._whisper_spec = (provider_name, src_lang, tgt_lang, model_size, threads)
        fallback_name = str(self.get_parameter('stt_fallback').value or 'local').strip()
        self._fallback = None
        if fallback_name == 'sherpa':
            try:
                self._fallback = REGISTRY['sherpa'].from_config(base_params, os.environ)
                self.get_logger().info(
                    f"sherpa loaded (fallback path): {base_params['sherpa_model_dir']}")
            except ProviderUnavailable as e:
                self.get_logger().warning(f'sherpa fallback unavailable ({e}); using whisper')
        elif fallback_name != 'local':
            self.get_logger().error(f'unknown stt_fallback {fallback_name!r}; using whisper')
        if self._fallback is None:
            self._fallback = self._whisper()

        if provider_name == self._fallback.name:
            self._provider = self._fallback
        elif provider_name == 'local':
            self._provider = self._whisper()
        else:
            self._provider = self._build_provider(provider_name, base_params)
        self.get_logger().info(f'stt_provider = {self._provider.name}')

        self._input_pub = self.create_publisher(String, '/voice/user_input', 10)
        self._addressing = str(self.get_parameter('addressing_mode').value or 'name')
        self._relevance_url = str(self.get_parameter('relevance_url').value)
        self._relevance_timeout = float(self.get_parameter('relevance_timeout_s').value)
        self._relevance_want_slot = int(self.get_parameter('relevance_slot').value)
        self._relevance_slot = None          # pinned slot once /props says it exists
        self._relevance_slot_said = 'unset'  # last slot state logged (log on change only)
        # The filter is consulted only in transcript_alias mode WITH
        # require_wake (_transcribe): otherwise probing the Mac's slots every
        # 5 min is work for a check that never runs.
        uses_filter = (self._addressing == 'llm' and self._require_wake
                       and self.get_parameter('wake_detector').value in ('', 'none', 'transcript_alias'))
        if uses_filter and self._relevance_want_slot >= 0:
            threading.Thread(target=self._probe_relevance_slot, daemon=True).start()
            self.create_timer(300.0, lambda: threading.Thread(
                target=self._probe_relevance_slot, daemon=True).start())
        self._heard_cue = bool(self.get_parameter('heard_cue').value)
        # The robot's last words, for the relevance check ("Five minutes." after
        # "For how long?"). Assembled from /voice/robot_speech chunks.
        self._robot_words, self._robot_last, self._robot_last_at = '', '', 0.0
        self.create_subscription(String, '/voice/robot_speech', self._on_robot_speech, 20)
        # What is playing (media_node): context for the relevance check, and the
        # bare music controls ("Louder.") pass at once while it plays.
        self._music_title = ''
        self.create_subscription(String, '/audio/music_state', self._on_music_state, QoSProfile(
            depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL, reliability=ReliabilityPolicy.RELIABLE))
        # Additive topic: tts_node plays a clip it rendered once at startup.
        self._cue_pub = self.create_publisher(String, '/voice/cue', 10)
        self._tts_stop_pub = self.create_publisher(String, '/voice/tts_stop', 10)
        self._debug_vad_pub = self.create_publisher(String, '/voice/debug_vad', 10)
        # True from the wake word until the robot falls asleep (media_node ducks the music).
        self._listening_pub = self.create_publisher(Bool, '/voice/listening', 10)
        self._debug_transcript_pub = self.create_publisher(String, '/voice/debug_transcript', 10)
        # Which provider transcribed this utterance and what it cost. Published
        # JUST BEFORE /voice/user_input so agent_node can staple it onto the
        # turn's LangSmith trace — otherwise a trace starts at the brain and the
        # STT leg (local vs Sarvam vs a silent fallback to local) is invisible.
        self._stt_meta_pub = self.create_publisher(String, '/voice/stt_meta', 10)

        # Don't listen to ourselves: mute capture while the robot is speaking (+ a short
        # echo tail). Without this, forward-all mode transcribes the robot's own TTS and
        # feeds it back into the brain — an endless self-conversation (no AEC on the Pi5).
        self._tts_speaking = False
        self._mute_until = 0.0
        self._speaking_since = 0.0
        self.create_subscription(Bool, '/voice/tts_speaking', self._on_tts_speaking, 10)
        self.create_timer(5.0, self._check_stuck_mute)

        self._voiced_frames = 0
        self._lead_frames = max(1, round(float(self.get_parameter('lead_in_s').value) * 1000 / FRAME_MS))
        self._ring: collections.deque = collections.deque(maxlen=self._lead_frames)
        self._utterance: list[bytes] = []
        self._in_speech = False
        self._silence_run = 0
        self._dbg_frames = 0  # [diag 2026-09-04] audio-callback heartbeat counter

        # Wake gate. self._wake is None => legacy transcript_alias mode (transcribe
        # everything). Otherwise acoustic: asleep until the word is heard, then a
        # follow-up window keeps us listening for back-to-back commands.
        self._wake_label = ''
        self._wake = self._build_wake(
            self.get_parameter('wake_detector').value,
            {'wake_word': self.get_parameter('wake_word').value,
             'wake_model_path': self.get_parameter('wake_model_path').value,
             'wake_threshold': self.get_parameter('wake_threshold').value,
             'wake_verifier_path': self.get_parameter('wake_verifier_path').value,
             'wake_verifier_threshold': self.get_parameter('wake_verifier_threshold').value,
             'wake_vad_threshold': self.get_parameter('wake_vad_threshold').value},
        )
        self._acoustic = self._wake is not None
        self._awake = False
        self._awake_until = 0.0
        self._wake_peak = 0.0  # [diag] peak wake score since last heartbeat log
        self._cue = CueGate(float(self.get_parameter('wake_cue_delay_s').value),
                            bool(self.get_parameter('wake_cue').value))
        self._follow_up_s = float(self.get_parameter('follow_up_window_s').value)
        self._max_follow_ups = int(self.get_parameter('max_follow_ups').value)
        self._follow_ups = 0           # unnamed turns since the last named one
        self._answers = 0              # answers to robot questions past the limit
        self._wake_turn_pending = False  # acoustic: wake word fired, its command not heard yet
        self._wake_heard = True          # words understood (or the user told) since the wake
        self._after_fire = False         # first utterance after a fire, before any cue
        # The last 2.5 s before every wake-word fire is saved (logs/wake/clips/*-wake-fire.wav):
        # false wakes cannot be fixed without hearing what fired them, and they are the
        # best hard negatives for the next model (2026-12-01: unexplained room wakes).
        self._wake_hist = collections.deque(maxlen=int(2500 / FRAME_MS))
        self._wake_log = WakeLog(self.get_parameter('wake_log_dir').value,
                                 self._aliases + self._leading_aliases,
                                 keep_clips=bool(self.get_parameter('wake_log_clips').value),
                                 logger=self.get_logger())
        self._utt = {}                 # the utterance being gated, for the wake log
        # An overheard sentence (llm-judged, no name) waits while the brain is
        # busy with a turn -- it cancelled "Kino, follow me" (relevance.HoldWhileBusy).
        self._hold = relevance.HoldWhileBusy()
        self._hold_lock = threading.Lock()
        self.create_subscription(Bool, '/brain/thinking', self._on_brain_thinking, 10)
        if self._acoustic:
            self.get_logger().info(
                f'wake_detector = {self._wake.name} ({self._wake_label!r}); '
                f'asleep until wake word, {self._follow_up_s:.0f}s follow-up window')
        else:
            self.get_logger().info(
                'wake_detector = transcript_alias (no acoustic model — transcribes '
                'everything and matches a name in the text); '
                f'require_wake={self._require_wake} addressing_mode={self._addressing}')
        if self._wake_log.enabled:
            self.get_logger().info(f'wake log: {self.get_parameter("wake_log_dir").value} '
                                   '(read it: scripts/wake_report.py)')

        # Bounded, and stamped: if transcription falls behind (a slow cloud
        # call, several people talking), the backlog is answered minutes late,
        # which reads as the robot randomly bringing up old topics. Keep the
        # newest few and drop anything that waited too long.
        self._queue: queue.Queue = queue.Queue(maxsize=STT_QUEUE_DEPTH)
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._worker.start()

        # The mic is opened when audio_device_node says the audio path is up,
        # and closed when it drops — re-opening is what binds the stream to a
        # speaker that just reconnected. If no such node is running (this node
        # started alone), open the system default after a short wait instead.
        self._stream = None
        self._stream_lock = threading.Lock()
        self._audio_ready = False
        self.create_subscription(
            Bool, '/voice/audio_ready', self._on_audio_ready,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self._ready_fallback = self.create_timer(AUDIO_READY_TIMEOUT_S, self._open_without_owner)

    def _on_audio_ready(self, msg: Bool):
        self._ready_fallback.cancel()
        if bool(msg.data) == self._audio_ready:
            return
        self._audio_ready = bool(msg.data)
        if self._audio_ready:
            self.get_logger().info('audio ready — opening mic')
            self._open_input()
        else:
            self.get_logger().warning('audio not ready — mic closed until the device is back')
            self._close_input()

    def _open_without_owner(self):
        self._ready_fallback.cancel()
        if self._stream is None:
            self.get_logger().warning(
                f'no /voice/audio_ready after {AUDIO_READY_TIMEOUT_S:.0f}s — is '
                'audio_device_node running? Opening the system default mic anyway.')
            self._open_input()

    def _open_input(self):
        with self._stream_lock:
            self._close_input_locked()
            self._reset_capture()
            try:
                self._stream = sd.InputStream(
                    samplerate=SAMPLE_RATE, channels=1, dtype='int16',
                    blocksize=FRAME_SAMPLES, device=self._in_device,
                    callback=self._on_audio,
                )
                self._stream.start()
            except Exception:
                self._stream = None
                self.get_logger().error(f'could not open the mic\n{traceback.format_exc()}')

    def _close_input(self):
        with self._stream_lock:
            self._close_input_locked()

    def _close_input_locked(self):
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                self.get_logger().debug('closing the mic stream failed')

    def _whisper(self):
        """Local Whisper, built once on first use -- the recogniser that must never fail."""
        if self._whisper_model is None:
            provider_name, src_lang, tgt_lang, model_size, threads = self._whisper_spec
            self.get_logger().info(f'loading local whisper {model_size} (int8, {threads} threads)...')
            # Same task/language intent as the primary provider, so "degraded" still means
            # "still tries to answer the same question" -- unless the model is English-only
            # (tiny.en, base.en): it cannot translate, so a failed Telugu cloud call
            # degrades to English (owner, 2026-10-04: "if Sarvam fails, English is fine").
            english_only = str(model_size).endswith('.en')
            task = ('translate' if provider_name != 'local' and tgt_lang == 'en'
                    and src_lang != 'en' and not english_only else 'transcribe')
            self._whisper_model = LocalWhisperProvider.from_config(
                {**self._base_params, 'task': task,
                 'language': src_lang if task == 'translate' else 'en'}, os.environ)
            self.get_logger().info('local whisper loaded')
        return self._whisper_model

    def _build_provider(self, name: str, params: dict):
        cls = REGISTRY.get(name)
        if cls is None:
            self.get_logger().error(f'unknown stt_provider {name!r}; using local')
            return self._fallback
        try:
            return cls.from_config(params, os.environ)
        except ProviderUnavailable as e:
            self.get_logger().warning(f'{name} unavailable at startup ({e}); using local')
            return self._fallback

    def _build_vad(self):
        engine = str(self.get_parameter('vad_engine').value or 'webrtc').strip()
        if engine == 'silero':
            try:
                vad = SileroVad(str(self.get_parameter('vad_model_path').value),
                                float(self.get_parameter('vad_threshold').value),
                                float(self.get_parameter('vad_end_threshold').value))
                self.get_logger().info('vad_engine = silero')
                return vad
            except VadUnavailable as e:
                self.get_logger().warning(f'silero VAD unavailable ({e}); using webrtcvad')
        elif engine != 'webrtc':
            self.get_logger().error(f'unknown vad_engine {engine!r}; using webrtcvad')
        self.get_logger().info('vad_engine = webrtc')
        return webrtcvad.Vad(int(self.get_parameter('vad_aggressiveness').value))

    def _build_wake(self, name: str, params: dict):
        """Return a WakeDetector, or None to run legacy transcript_alias mode."""
        if name in (None, '', 'transcript_alias', 'none'):
            return None
        cls = WAKE_REGISTRY.get(name)
        if cls is None:
            self.get_logger().error(f'unknown wake_detector {name!r}; using transcript_alias')
            return None
        try:
            det = cls.from_config(params, os.environ)
            self._wake_label = params.get('wake_model_path') or params.get('wake_word')
            return det
        except WakeUnavailable as e:
            self.get_logger().warning(
                f'{name} wake detector unavailable ({e}); using transcript_alias')
            return None

    def _find_device(self, hint: str):
        # '' matches every name, so an unset hint used to take device 0 without
        # warning — wrong mic, no clue why.
        hint = (hint or '').strip()
        if not hint:
            self.get_logger().info('no input_device hint — using the system default')
            return None
        for i, d in enumerate(sd.query_devices()):
            if hint.lower() in d['name'].lower() and d['max_input_channels'] > 0:
                return i
        self.get_logger().warning(f'no input device matching {hint!r}; using system default')
        return None

    def _on_audio(self, indata, frames, time_info, status):
        if status:
            # [diag 2026-09-04] was .debug() — ALSA input-overflow was invisible at the
            # default level. If the callback is starved (e.g. whisper pegging all cores),
            # dropped frames show up here and VAD silently sees nothing.
            self.get_logger().warning(f'input status: {status}')
        frame = indata[:, 0].tobytes()
        self._dbg_frames += 1

        # Self-hearing guard: drop audio while TTS speaks (+ tail) so we don't transcribe
        # and re-send the robot's own reply. Discard any partially-captured utterance too.
        if self._tts_speaking or time.monotonic() < self._mute_until:
            if self._in_speech or self._utterance:
                self._reset_capture()
            # Keep the pre-roll warm. This return used to skip _ring.append, so
            # the ring was empty at unmute and the ~300ms pre-pad was gone — on
            # top of TTS_TAIL_MUTE_S that clipped up to 800ms off a prompt
            # reply, which is how 'Yes, do that' reaches the brain as 'do that'.
            # The ring costs nothing here: no VAD, no transcription.
            self._ring.append(frame)
            return

        # ── ASLEEP (acoustic mode): only the cheap wake detector runs, no transcription ──
        if self._acoustic and not self._awake:
            self._wake_hist.append(frame)
            try:
                fired = self._wake.process(frame)
                self._wake_peak = max(self._wake_peak, getattr(self._wake, 'last_score', 0.0))
                if fired:
                    self._on_wake_fired(rewake=False)
            except Exception:
                self.get_logger().error(f'wake detector failed\n{traceback.format_exc()}')
            # [diag] peak wake score over the last ~1s — say the wake word and watch this
            # climb toward the threshold; tune wake_threshold from what you see here.
            if self._diag_every and self._dbg_frames % self._diag_every == 0:
                self.get_logger().info(f'[diag] asleep peak_wake_score={self._wake_peak:.2f}')
                self._wake_peak = 0.0
            return

        # ── AWAKE (acoustic): the wake model keeps running. "Hey Kino" said again
        # while awake means "listen again" (as on Alexa/Siri), not a question: live
        # 2026-12-10 two repeats reached the brain as 'Eno' and 'Hey Kino' (6 s of
        # empty-reply retry, then a self-introduction). Acoustic, not a text rule.
        if self._acoustic:
            self._wake_hist.append(frame)
            try:
                if self._wake.process(frame):
                    self._on_wake_fired(rewake=True)
                    return
            except Exception:
                self.get_logger().error(f'wake detector failed\n{traceback.format_exc()}')

        # ── LISTENING (acoustic awake) or legacy transcript_alias: VAD-segment speech ──
        voiced = self._vad.is_speech(frame, SAMPLE_RATE)
        if self._cue.armed:
            if self._cue.update(voiced, time.monotonic()):
                self.get_logger().info('pause after the wake word -- asking for the wake cue')
                self._cue_pub.publish(String(data='wake'))
            elif not self._cue.armed:
                self.get_logger().info('kept talking after the wake word -- no wake cue')
        if self._diag_every and self._dbg_frames % self._diag_every == 0:
            self.get_logger().info(
                f'[diag] frames={self._dbg_frames} voiced={voiced} '
                f'in_speech={self._in_speech} awake={self._awake}')

        if not self._in_speech:
            self._ring.append(frame)
            if voiced:
                self._in_speech = True
                self._utterance = list(self._ring)
                self._silence_run = 0
                self._voiced_frames = 1
            elif self._acoustic and time.monotonic() > self._awake_until:
                # follow-up window elapsed with no new speech → back to sleep
                if not self._wake_heard:
                    # Woken, then not one word understood: too far away or too quiet.
                    # Live 2026-12-24: three wakes, commands 6-40x quieter than usual,
                    # and the robot went to sleep without a word. Said once per wake,
                    # then listen for one more window.
                    self._wake_heard = True
                    self._awake_until = time.monotonic() + self._follow_up_s
                    self.get_logger().info('woken but heard no command -- asking to come closer')
                    self._cue_pub.publish(String(data='too_quiet'))
                    return
                self._awake = False
                self._listening_pub.publish(Bool(data=False))
                self._cue.cancel()
                self._wake.reset()
                self.get_logger().info('follow-up window closed — asleep')
                self._debug_vad_pub.publish(String(data='asleep'))
                if self._sleep_cue:
                    self._cue_pub.publish(String(data='sleep'))
            return

        self._utterance.append(frame)
        if voiced:
            self._silence_run = 0
            self._voiced_frames += 1
        else:
            self._silence_run += 1
        if self._silence_run >= END_SILENCE_FRAMES:
            self._end_utterance()
        elif len(self._utterance) >= self._max_utterance_frames:
            self.get_logger().warning(
                f'utterance hit the {self._max_utterance_frames * FRAME_MS / 1000:.0f}s cap '
                '— cutting it here (continuous noise, or someone talking at length)')
            self._end_utterance()

    def _on_wake_fired(self, rewake: bool) -> None:
        """The wake model fired (audio thread): asleep -> awake, or awake -> listen again.

        Drops the half-captured segment: when awake it holds the wake word itself
        (it would reach the brain as 'Eno' / 'Hey Kino'). Re-seeds the pre-roll ring
        with the last ~300 ms before the fire (not _reset_capture(), which empties
        it: the command was clipped, "hey jarvis, go to the kitchen" -> "to the
        kitchen").
        """
        self._awake = True
        self._listening_pub.publish(Bool(data=True))
        self._awake_until = time.monotonic() + self._follow_up_s
        self._utterance = []
        self._in_speech = False
        self._silence_run = 0
        self._voiced_frames = 0
        self._follow_ups = 0
        self._wake_turn_pending = True     # the next sentence is THE command
        self._wake_heard = False           # no words understood since this wake
        self._after_fire = True            # next utterance may be only the name's tail
        self._cue.on_wake(time.monotonic())
        score = float(getattr(self._wake, 'last_score', 0.0))
        what = 'heard again while awake' if rewake else 'detected'
        self.get_logger().info(f'wake word {self._wake_label!r} {what} (score {score:.2f}) — listening')
        hist = list(self._wake_hist)
        self._save_wake_fire(hist, score, rewake=rewake)
        # The detector fires ~0.1-0.3 s AFTER the word ends, so a command said in
        # one breath has already begun: seed the pre-roll with the audio just
        # before the fire. Live 2026-12-10: "Hey Kino, what time is it" lost
        # "what" -> "...time is it" -> 'Music'. (The ring is not fed while asleep
        # or mid-utterance, so before this it held stale audio.)
        n = max(1, round(float(self.get_parameter('wake_lead_in_s').value) * 1000 / FRAME_MS))
        self._ring = collections.deque(hist[-n:], maxlen=max(n, self._lead_frames))
        self._wake_hist.clear()
        self._debug_vad_pub.publish(String(data=f'wake: {self._wake_label} — listening'))

    def _check_stuck_mute(self) -> None:
        """Unmute ourselves if the robot has been 'speaking' implausibly long.

        Belt and braces for a lost end-of-utterance: being deaf for a minute
        is bad, being deaf until someone notices and restarts the service is
        much worse."""
        if not self._tts_speaking or not self._speaking_since:
            return
        stuck_for = time.monotonic() - self._speaking_since
        if stuck_for < STUCK_SPEAKING_S:
            return
        self.get_logger().error(
            f'/voice/tts_speaking has been true for {stuck_for:.0f}s — that is longer '
            'than any reply, so the end-of-utterance was lost. Unmuting the mic; '
            'check tts_node (is it alive? did the speaker drop mid-sentence?).')
        self._tts_speaking = False
        self._speaking_since = 0.0
        self._mute_until = time.monotonic() + self._tail_mute_s

    def _on_tts_speaking(self, msg: Bool):
        self._tts_speaking = bool(msg.data)
        self._speaking_since = time.monotonic() if msg.data else 0.0
        if msg.data:
            self._after_fire = False       # the cue played: the name's tail is long gone
            # The long post-wake lead-in is for a command said in one breath; once
            # the robot speaks (the cue), the normal pre-roll is enough and a long
            # one would carry the robot's own voice into the next utterance.
            self._ring = collections.deque(maxlen=self._lead_frames)
        if not msg.data:
            self._mute_until = time.monotonic() + self._tail_mute_s
            # Restart the follow-up window when the robot STOPS talking. Timing
            # it from the command instead meant a long answer ate the whole
            # window, and the user's reply to a question the robot had just
            # asked arrived after the door had closed.
            if self._awake_until:
                self._awake_until = self._mute_until + self._follow_up_s

    def _reset_capture(self):
        if hasattr(self._vad, 'reset'):
            self._vad.reset()     # silero carries state; webrtcvad has none
        self._ring.clear()
        self._utterance = []
        self._in_speech = False
        self._silence_run = 0
        self._voiced_frames = 0

    def _end_utterance(self):
        frames, self._utterance = self._utterance, []
        voiced_frames, self._voiced_frames = self._voiced_frames, 0
        self._in_speech = False
        self._silence_run = 0
        self._ring = collections.deque(maxlen=self._lead_frames)
        if self._acoustic:
            # Hold the window only while this utterance is transcribed; a real command
            # then reopens the full follow-up window (_forward). It used to reopen the
            # full 9 s on EVERY captured sound: room noise transcribed as "" kept the
            # robot awake for over a minute (2026-12-01, 336 -> 412 s).
            self._awake_until = max(self._awake_until, time.monotonic() + TRANSCRIBE_GRACE_S)
        ms = len(frames) * FRAME_MS
        self._debug_vad_pub.publish(String(data=f'utterance detected: {len(frames)} frames (~{ms}ms)'))
        pcm = np.frombuffer(b''.join(frames), dtype=np.int16).astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(pcm ** 2))) if pcm.size else 0.0
        verdict = gate_utterance(len(frames), rms, voiced_frames, self._gate)
        after_fire, self._after_fire = self._after_fire, False
        if verdict.keep and after_fire and voiced_frames * FRAME_MS < WAKE_TAIL_MS:
            # Only the end of "Kino" after the fire (the VAD still calls it speech),
            # plus the lead-in that holds the name: live 2026-12-10 it reached the
            # brain as 'Yeh Kino'. A real command is longer. Acoustic, not text.
            self._debug_vad_pub.publish(String(
                data=f'dropped: wake word tail ({voiced_frames * FRAME_MS} ms of speech after the fire)'))
            self.get_logger().info(
                f'dropped the wake word tail ({voiced_frames * FRAME_MS} ms of speech after the fire)')
            return
        if not verdict.keep:
            # Nothing leaves the machine: no cloud call, no invented transcript,
            # no turn. The reason rides on debug_vad so the thresholds are
            # tunable from what you actually see.
            self._debug_vad_pub.publish(String(data=f'dropped: {verdict.reason}'))
            if self._acoustic and self._wake_turn_pending:
                # Right after "Hey Kino" a drop is a lost command, not room noise:
                # say so in the journal (live 2026-12-13 "stop the music" vanished
                # twice with no trace).
                self.get_logger().info(
                    f'dropped after the wake word: {verdict.reason} '
                    f'({ms} ms, {voiced_frames * FRAME_MS} ms voiced, rms {rms:.4f})')
            return
        item = (time.monotonic(), pcm)
        try:
            self._queue.put_nowait(item)   # never block the audio callback
        except queue.Full:
            try:
                self._queue.get_nowait()   # drop the oldest, keep the newest
                self._queue.put_nowait(item)
                self.get_logger().warning('transcription backlog — dropped the oldest utterance')
            except queue.Empty:
                pass

    def _is_stop_command(self, low: str) -> bool:
        """True only for an utterance that IS a stop command (stop_command.py)."""
        return is_stop_command(low, self._stop_words, self._aliases, self._stop_fillers)

    def _publish_stt_meta(self, provider: str, fell_back: bool, latency_ms: int,
                          samples: int, text: str) -> None:
        """One JSON line describing this transcription (never the transcript
        itself — that is already on /voice/debug_transcript).

        `fell_back` true means the configured cloud provider failed and local
        Whisper answered instead: the robot stays up (CLAUDE.md #4) but the
        Telugu->English translation is gone, which is exactly the kind of silent
        degradation that is hard to spot without this line.
        """
        audio_ms = int(samples / SAMPLE_RATE * 1000)
        meta = {
            'provider': provider,
            'configured_provider': self._provider.name,
            'fell_back': fell_back,
            'latency_ms': latency_ms,
            'audio_ms': audio_ms,
            # >1 means transcription was slower than the speech it transcribed.
            'rtf': round(latency_ms / audio_ms, 2) if audio_ms else None,
            'chars': len(text),
            'empty': not text,
            'fallback_reason': (getattr(self, '_fallback_reason', '') if fell_back else ''),
        }
        try:
            self._stt_meta_pub.publish(String(data=json.dumps(meta)))
        except Exception:
            self.get_logger().debug('stt_meta publish failed')

    def _worker_loop(self):
        while rclpy.ok():
            captured_at, pcm = self._queue.get()
            age = time.monotonic() - captured_at
            if age > STALE_UTTERANCE_S:
                self.get_logger().warning(
                    f'discarding an utterance that waited {age:.1f}s — too old to answer')
                continue
            try:
                self._transcribe(pcm)
            except Exception:
                # rclpy's logger has no .exception() (stdlib logging does) — this call itself
                # used to raise AttributeError and kill the worker thread silently. Found live
                # 2026-09-04 in the TTS-side twin of this bug (tts_node.py _play).
                self.get_logger().error(f'transcribe worker failed\n{traceback.format_exc()}')

    def _transcribe(self, pcm: np.ndarray):
        provider, fell_back = self._provider.name, False
        t0 = time.monotonic()
        try:
            text = self._provider.transcribe(pcm, SAMPLE_RATE)
        except ProviderUnavailable as e:
            self.get_logger().warning(f'{self._provider.name} failed ({e}); falling back to local')
            self._fallback_reason = str(e)[:200]     # on stt_meta: agent_node says why, once
            fell_back = True
            provider = self._fallback.name
            try:
                text = self._fallback.transcribe(pcm, SAMPLE_RATE)
            except ProviderUnavailable as e2:          # a sherpa fallback failed too
                self.get_logger().warning(f'{provider} fallback failed ({e2}); using whisper')
                text = self._whisper().transcribe(pcm, SAMPLE_RATE)
                provider = 'local'
        text = text.strip()
        if (not text and self._acoustic and self._wake_turn_pending
                and provider != self._fallback.name and speech_seconds(pcm) >= SECOND_OPINION_MIN_S):
            # The command right after "Hey Kino" came back empty although it is
            # clearly speech: ask the local recogniser too. Live 2026-12-13 Apple
            # returned '' for "Can we go to movie tomorrow then?" (however the clip
            # was trimmed or boosted) while Parakeet heard it word for word. Only
            # here, where the user surely spoke: on room noise Parakeet invents words.
            try:
                second = self._fallback.transcribe(pcm, SAMPLE_RATE).strip()
            except Exception as e:
                second = ''
                self.get_logger().warning(f'second opinion ({self._fallback.name}) failed: {e}')
            self.get_logger().info(f'{provider} heard nothing; {self._fallback.name} heard {second!r}')
            if second:
                text, provider = second, f'{self._fallback.name} (after {provider} empty)'
        latency_ms = int((time.monotonic() - t0) * 1000)
        self._debug_transcript_pub.publish(String(data=text if text else '(empty — filtered as noise/silence)'))
        self._publish_stt_meta(provider, fell_back, latency_ms, len(pcm), text)
        self._utt = {'text': text, 'pcm': pcm, 'provider': provider, 'latency_ms': latency_ms}
        if not text:
            # Right after a wake the user surely spoke: keep that clip, to hear
            # what was missed (live 2026-12-12: three wakes, then '' each time).
            self._log_wake('empty', keep_clip=self._wake_turn_pending)
            if (self._acoustic and self._wake_turn_pending
                    and speech_seconds(pcm) >= SECOND_OPINION_MIN_S):
                # Say so, as Alexa does, instead of going quiet; keep listening.
                self.get_logger().info('nothing understood after the wake word -- asking to repeat')
                self._wake_heard = True          # told: not again at the end of the window
                self._cue_pub.publish(String(data='sorry'))
                self._awake_until = time.monotonic() + self._follow_up_s
            return

        self._wake_heard = True
        low = text.lower()
        if self._is_stop_command(low):
            self.get_logger().info(f'stop word heard: {text!r}')
            self._tts_stop_pub.publish(String(data='[stop]'))
            self._log_wake('stop')
            return

        # Forward the whole transcript when either the wake word already gated us
        # (acoustic mode) or name-gating is disabled (require_wake: False) — the agent
        # prompt knows its own name and judges relevance.
        if self._acoustic:
            # Same follow-up rule as the name gate: after the wake word, the command
            # plus max_follow_ups more, then "Hey Kino" again. Without it, room talk
            # kept the window open forever (owner test 2026-12-01: "Rakesh", "Chhoto",
            # "Can you go to movie tomorrow?" all went to the brain). A sentence with
            # the name restarts the count (the wake model also runs while awake: _on_wake_fired).
            if is_end_phrase(text, self._aliases, self._end_phrases):
                self.get_logger().info(f'end phrase -- going to sleep: {text!r}')
                self._log_wake('end-phrase')
                self._awake_until = 0.0          # the audio thread puts us to sleep (+ chime)
                return
            named = strip_alias(text, self._aliases) is not None
            if self._wake_turn_pending or named:
                self._wake_turn_pending = False
                self._follow_ups = 0
                self._answers = 0
                self._log_wake('acoustic', alias=True, sent=text)
            elif (self._follow_ups >= self._max_follow_ups and self._robot_asked()
                  and self._answers < self._max_follow_ups):
                # The robot just ASKED something ("Who should I send it to?"): the
                # reply is an answer, not room talk. Live 2026-12-12 the owner's
                # answer hit the limit and was dropped. One pass per question,
                # capped, so a habitual "anything else?" cannot chain room talk.
                self._answers += 1
                self._robot_last_at = 0.0
                self._log_wake('acoustic-answer', sent=text)
            elif self._follow_ups >= self._max_follow_ups:
                self.get_logger().info(
                    f'follow-up limit ({self._max_follow_ups}) -- say "Hey Kino" again: {text!r}')
                self._log_wake('follow-up-limit')
                self._awake_until = 0.0          # the audio thread puts us to sleep
                return
            else:
                self._follow_ups += 1
                self._log_wake('acoustic-follow-up', sent=text,
                               follow_ups_left=self._max_follow_ups - self._follow_ups)
            self._forward(text)
            return
        if not self._require_wake:
            # Everything goes to the brain (owner, 2026-10-12) -- but a sentence
            # WITHOUT the name waits while a turn runs: forwarded, it is a
            # barge-in that abandons the turn, and room talk would cancel every
            # answer mid-thought. The name (and a stop word, above) cut in now.
            named = strip_alias(text, self._aliases) is not None or (
                self._leading_aliases and strip_leading_alias(text, self._leading_aliases) is not None)
            if not named:
                with self._hold_lock:
                    held = self._hold.offer(text, time.monotonic())
                if held:
                    self.get_logger().info(f'a turn is running -- held until it ends: {text!r}')
                    self._log_wake('held', alias=named)
                    return
            self._log_wake('open', alias=named, sent=text)
            self._forward(text)
            return

        # transcript_alias mode with require_wake: the alias opens the door, and
        # a follow-up window holds it open. Nobody says the robot's name in every
        # sentence of a conversation: "kino, set a timer" / "for how long?" /
        # "five minutes" — that third utterance has no alias and used to be
        # dropped, which made every exchange a one-shot command.
        stripped = strip_alias(text, self._aliases)
        if stripped is None and self._leading_aliases:
            stripped = strip_leading_alias(text, self._leading_aliases)

        if self._addressing == 'llm':
            if stripped is not None:
                self._log_wake('wake', alias=True, sent=stripped or text)
                self._accept(stripped or text, 'name')
                return
            if self._music_title and relevance.music_control(text):
                self._log_wake('music-control', sent=text)
                self._accept(text, 'music control')
                return
            t0 = time.monotonic()
            last = self._robot_last if time.monotonic() - self._robot_last_at < 30.0 else ''
            ctx = f'[music playing: {self._music_title}]' if self._music_title else ''
            verdict = relevance.is_for_robot(text, last, self._relevance_url,
                                             self._relevance_timeout, context=ctx,
                                             slot=self._relevance_slot)
            ms = int((time.monotonic() - t0) * 1000)
            if verdict:
                with self._hold_lock:
                    held = self._hold.offer(text, time.monotonic())
                if held:
                    self.get_logger().info(
                        f'for me (llm {ms} ms), but a turn is running -- held until it ends: {text!r}')
                    self._log_wake('llm-yes-held', llm_ms=ms)
                else:
                    self._log_wake('llm-yes', llm_ms=ms, sent=text)
                    self._accept(text, f'llm {ms} ms')
            else:
                self.get_logger().info(
                    f"not for me ({'llm' if verdict is False else 'llm unreachable'} {ms} ms): {text!r}")
                self._log_wake('llm-no' if verdict is False else 'llm-unreachable', llm_ms=ms)
            return
        if stripped is not None:
            self._follow_ups = 0
            self._log_wake('wake', alias=True, sent=stripped or text,
                           window_s=self._follow_up_s, follow_ups_left=self._max_follow_ups)
            # Bare "Kino?" is a real thing people say to get attention; forward
            # the name itself rather than dropping it as an empty remainder.
            self._forward(stripped or text)
            return

        if time.monotonic() < self._awake_until and self._follow_ups >= self._max_follow_ups:
            self.get_logger().info(f'follow-up limit ({self._max_follow_ups}) -- say the name again: {text!r}')
            self._awake_until = 0.0
            self._log_wake('follow-up-limit')
            return
        if time.monotonic() < self._awake_until:
            self._follow_ups += 1
            self.get_logger().info(f'follow-up: {text!r}')
            self._log_wake('follow-up', sent=text,
                           follow_ups_left=self._max_follow_ups - self._follow_ups)
            self._forward(text)
            return

        self.get_logger().info(f'not addressed to me — ignored: {text!r}')
        self._log_wake('ignored')

    def _save_wake_fire(self, frames, score: float, rewake: bool = False) -> None:
        """Wake-log line + clip of the audio that fired the wake word (off the audio thread)."""
        decision = 'wake-again' if rewake else 'wake-fire'
        if not frames:
            return
        pcm = np.frombuffer(b''.join(frames), dtype=np.int16).astype(np.float32) / 32768.0

        def write():
            try:
                self._wake_log.record('', decision, pcm=pcm, sample_rate=SAMPLE_RATE,
                                      alias=True, score=round(score, 3))
            except Exception:
                self.get_logger().warning(f'could not save the wake-fire clip\n{traceback.format_exc()}')
        threading.Thread(target=write, daemon=True).start()

    def _log_wake(self, decision: str, alias: bool = False, **extra) -> None:
        """One wake-log line for the utterance being gated (wake_log.py)."""
        u = self._utt
        self._wake_log.record(u.get('text', ''), decision, pcm=u.get('pcm'),
                              sample_rate=SAMPLE_RATE, alias=alias,
                              provider=u.get('provider', ''),
                              latency_ms=u.get('latency_ms', 0), **extra)

    def _probe_relevance_slot(self) -> None:
        """Pin the filter to its own slot when the server has it (relevance.py,
        THE FILTER'S OWN KV SLOT); every 5 min, so a Mac restarted with
        --parallel 5 is used without restarting this node."""
        n = relevance.server_slots(self._relevance_url)
        if n is None:
            return                            # server down: keep what we had
        slot = self._relevance_want_slot if n > self._relevance_want_slot else None
        self._relevance_slot = slot
        if slot != self._relevance_slot_said:
            self._relevance_slot_said = slot
            if slot is None:
                self.get_logger().warning(
                    f'relevance filter UNPINNED: the LLM server has {n} slots, it needs '
                    f'{self._relevance_want_slot + 1} -- each check can evict an agent\'s or '
                    f'the photos\' cache. Start llama-server with --parallel '
                    f'{self._relevance_want_slot + 1}.')
            else:
                self.get_logger().info(f'relevance filter pinned to KV slot {slot} ({n} slots)')

    def _on_brain_thinking(self, msg: Bool) -> None:
        with self._hold_lock:
            text = self._hold.set_busy(bool(msg.data), time.monotonic())
        if text:
            self._accept(text, 'held until the turn ended')

    def _accept(self, text: str, why: str) -> None:
        """Addressed: send it on (_forward chimes, so the owner hears it was heard)."""
        self.get_logger().info(f'for me ({why})')
        self._forward(text)

    def _on_music_state(self, msg: String) -> None:
        try:
            st = json.loads(msg.data)
        except ValueError:
            return
        title = st.get('title') or '' if st.get('playing') else ''
        started = bool(title) and title != self._music_title
        self._music_title = title
        # A song just started: close the follow-up window now (as Alexa does).
        # Left open, the song drowned anything said in it -- live 2026-12-13
        # 09:26 two follow-ups over a fresh song came back empty, the owner
        # unaware he had to say "Hey Kino" (which pauses the song) first.
        if started and self._acoustic and self._awake and not self._in_speech:
            self._awake_until = 0.0        # the frame loop sleeps + plays the sleep cue

    def _on_robot_speech(self, msg: String) -> None:
        if msg.data == '<|eou|>':                  # SPEECH_EOU, end of one reply
            if self._robot_words.strip():
                self._robot_last, self._robot_last_at = self._robot_words.strip()[-300:], time.monotonic()
            self._robot_words = ''
        else:
            self._robot_words += ' ' + msg.data

    def _robot_asked(self) -> bool:
        """The robot's last reply ended in a question, and recently."""
        return (self._robot_last.rstrip().endswith('?')
                and time.monotonic() - self._robot_last_at < ROBOT_QUESTION_S)

    def _forward(self, text: str) -> None:
        """Send a turn to the brain and hold the follow-up window open.

        Chimes first (cue 'heard', two soft rising notes): every forwarded turn,
        not only the llm-filter path. Owner 2026-12-13: "how do I know it picked
        it or not" -- a slow reply and a lost one sounded the same (silence)."""
        if self._heard_cue:
            self._cue_pub.publish(String(data='heard'))
        self.get_logger().info(f'command: {text!r}')
        self._input_pub.publish(String(data=text))
        self._awake_until = time.monotonic() + self._follow_up_s


def main():
    rclpy.init()
    node = STTNode()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
