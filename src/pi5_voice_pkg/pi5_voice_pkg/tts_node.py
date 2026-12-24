"""Pi5 TTS — queueing, playback and the /voice/* wire protocol, same as
before. Synthesis itself is delegated to a swappable provider
(tts_providers/) — local Kokoro, or a cloud TTS (Sarvam, Soniox). See
docs/voice/PI5_VOICE.md.

Switching: set `tts_provider` in voice_params.yaml (local | sarvam | soniox)
and restart the node. Same degrade rule as stt_node: any provider failure
(missing key, network, timeout, bad response) falls back to local_kokoro for
that sentence and logs a warning — never goes silent (CLAUDE.md #4).

Why add cloud TTS at all: local Kokoro fp32 measured RTF ~1.8 on this Pi5
(slower than real time). Both Sarvam and Soniox publish sub-second/
streaming latency for TTS specifically — this is a latency motivation, not
the Telugu-translation motivation that justified the STT providers.
"""

import json
import os
import queue
import threading
import time
import traceback

import numpy as np
import rclpy
import sounddevice as sd
from dotenv import load_dotenv
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import Bool, String

from .tts_providers import REGISTRY, ProviderUnavailable
from .tts_providers.local_kokoro import LocalKokoroProvider

# How many synthesised sentences may wait ahead of the speaker.
PREFETCH_SENTENCES = 2

SPEECH_EOU = "<|eou|>"  # must match langrobo_core/utils/speech_stream.py
CHUNK_FRAMES_S = 0.1    # playback granularity for fast stop, in seconds of audio
# How long to wait for audio_device_node before playing to the system default
# anyway (running this node alone, e.g. run_tts.sh, must still work).
AUDIO_READY_TIMEOUT_S = 15.0


def heard_chime(sr: int = 24000) -> np.ndarray:
    """Two soft rising notes (E6 -> A6), ~0.2 s, gentle fades, -12 dBFS."""
    out = []
    for f, dur in ((1318.5, 0.08), (1760.0, 0.11)):
        t = np.arange(int(sr * dur)) / sr
        env = np.minimum(1.0, np.minimum(t / 0.008, (dur - t) / 0.03))
        out.append(0.25 * np.sin(2 * np.pi * f * t) * env)
    return np.concatenate(out).astype(np.float32)


def wake_chime(sr: int = 24000) -> np.ndarray:
    """One bright "ding" (G6 + a soft octave), ~0.15 s: "I'm listening".

    Replaces the spoken "Yes boss" when wake_cue_style is chime (owner, 2026-12-12):
    the mic is muted while a cue plays, and the spoken cue (~0.8 s + Bluetooth
    delay) swallowed a request said straight after "Hey Kino".
    """
    dur = 0.15
    t = np.arange(int(sr * dur)) / sr
    env = np.minimum(t / 0.004, 1.0) * np.exp(-t / 0.05)
    tone = np.sin(2 * np.pi * 1568.0 * t) + 0.3 * np.sin(2 * np.pi * 3136.0 * t)
    return (0.22 * tone * env).astype(np.float32)


def sleep_chime(sr: int = 24000) -> np.ndarray:
    """Two soft FALLING notes (A6 -> E6), ~0.25 s, quieter than heard_chime.

    Played when the robot stops listening (follow-up window over, limit reached, or
    "thanks Kino"), so the owner knows "Hey Kino" is needed again (2026-12-02).
    """
    out = []
    for f, dur in ((1760.0, 0.09), (1318.5, 0.16)):
        t = np.arange(int(sr * dur)) / sr
        env = np.minimum(1.0, np.minimum(t / 0.008, (dur - t) / 0.06))
        out.append(0.18 * np.sin(2 * np.pi * f * t) * env)
    return np.concatenate(out).astype(np.float32)


def trim_silence(samples: np.ndarray, sr: int, floor_db: float = -40.0, keep_s: float = 0.05) -> np.ndarray:
    """Cut leading/trailing silence (below floor_db of the peak, 10 ms frames), keep keep_s.

    The cues are rendered once and play after EVERY wake word with the mic muted.
    Sarvam returned 9.0 s for "cheppandi boss" (2026-12-01): ~8 s of it silence, so the
    mic stayed muted ~9 s after each wake and the owner's question was never heard.
    """
    x = np.asarray(samples, dtype=np.float32).reshape(-1)
    f = max(1, sr // 100)
    n = len(x) // f
    if n == 0:
        return samples
    rms = np.sqrt((x[:n * f].reshape(n, f) ** 2).mean(1))
    peak = float(rms.max())
    if peak <= 0:
        return samples
    loud = np.flatnonzero(rms > peak * 10 ** (floor_db / 20))
    keep = int(keep_s * sr)
    a = max(0, loud[0] * f - keep)
    b = min(len(x), (loud[-1] + 1) * f + keep)
    return samples[a:b]


class TTSNode(Node):
    def __init__(self):
        super().__init__('pi5_tts_node')
        load_dotenv(os.path.expanduser(os.getenv('LANGROBO_ENV_FILE', '~/ros2_ws/.env')))

        self.declare_parameter('model_path', '')
        self.declare_parameter('voices_path', '')
        self.declare_parameter('voice', 'af_heart')
        self.declare_parameter('speed', 1.0)
        # 'pipewire' = whatever audio_device_node made the default speaker
        # (Bluetooth or wired). A wired name (e.g. 'Blackwire') bypasses it.
        self.declare_parameter('output_device', 'pipewire')
        self.declare_parameter('threads', 4)
        self.declare_parameter('tts_provider', 'local')   # local | sarvam | sarvam_translate | soniox
        self.declare_parameter('tts_language', 'en')
        self.declare_parameter('tts_sarvam_voice', 'ritu')
        self.declare_parameter('tts_soniox_voice', 'Adrian')
        # Only used by tts_provider=sarvam_translate (English text -> Telugu speech).
        self.declare_parameter('tts_translate_from', 'en')
        self.declare_parameter('tts_translate_to', 'te')
        self.declare_parameter('tts_piper_model', '')   # piper voice .onnx (tts_provider: piper)
        # The local voice a failing cloud provider falls back to: 'local' (Kokoro) or
        # 'piper' (~8x faster on this Pi; English). Kokoro stays the last resort.
        self.declare_parameter('tts_fallback', 'local')
        # Acknowledgement spoken the moment the wake word is heard. Rendered
        # ONCE at startup through the configured provider (so it is instant,
        # costs no API call per wake, and sounds like the robot's own voice).
        self.declare_parameter('cue_text', 'Yes boss')
        # Spoken when a turn is taking unusually long, so a slow first turn
        # (cold KV cache, or a Mac Mini that moved address) does not look like
        # a dead robot. Same render-once rule as the wake cue.
        self.declare_parameter('cue_wait_text', 'One moment')
        # Said when nothing was understood right after "Hey Kino" (stt_node).
        self.declare_parameter('cue_sorry_text', 'Sorry, say that again?')
        # Said when it was woken but heard no words before the window closed (stt_node).
        self.declare_parameter('cue_too_quiet_text', "Sorry, I couldn't hear you. Please come closer.")
        self.declare_parameter('cue_enabled', True)
        # An inaudible noise floor kept playing so the speaker never sleeps
        # (dBFS; 0 = off). See _start_keepalive.
        self.declare_parameter('speaker_keepalive_dbfs', -50.0)
        # chime: a short ding after "Hey Kino" (mic muted ~0.15 s); voice: say cue_text.
        self.declare_parameter('wake_cue_style', 'voice')
        # The cue is usually spoken by the provider above, but that one may
        # TRANSLATE (sarvam_translate). To say a fixed Telugu phrase exactly
        # as written, render it with a plain TTS provider and its own
        # language instead: cue_provider: sarvam, cue_language: te.
        self.declare_parameter('cue_provider', '')
        self.declare_parameter('cue_language', '')

        model_path = self.get_parameter('model_path').value
        voices_path = self.get_parameter('voices_path').value
        voice = self.get_parameter('voice').value
        speed = float(self.get_parameter('speed').value)
        device_hint = self.get_parameter('output_device').value
        threads = int(self.get_parameter('threads').value)
        provider_name = self.get_parameter('tts_provider').value
        language = self.get_parameter('tts_language').value

        self._out_device = self._find_device(device_hint)
        self.get_logger().info(f'output device: {self._out_device}')

        # One params dict handed to every provider's from_config(); each picks the keys it
        # needs. Adding a provider touches only tts_providers/ — never this node.
        params = {
            'model_path': model_path, 'voices_path': voices_path, 'voice': voice,
            'speed': speed, 'threads': threads, 'language': language,
            'sarvam_voice': self.get_parameter('tts_sarvam_voice').value,
            'soniox_voice': self.get_parameter('tts_soniox_voice').value,
            'translate_from': self.get_parameter('tts_translate_from').value,
            'translate_to': self.get_parameter('tts_translate_to').value,
            'piper_model': self.get_parameter('tts_piper_model').value,
        }
        self._params = params          # reused when rendering the wake cue
        self._fallback = None
        fallback_name = (self.get_parameter('tts_fallback').value or 'local').strip()
        if fallback_name != 'local' and fallback_name in REGISTRY:
            try:
                self._fallback = REGISTRY[fallback_name].from_config(params, os.environ)
                self.get_logger().info(f'{fallback_name} loaded (fallback path)')
            except Exception as e:
                self.get_logger().warning(f'{fallback_name} fallback unavailable ({e}); using kokoro')
        if self._fallback is None:
            self._fallback = LocalKokoroProvider.from_config(params, os.environ)
            self.get_logger().info('kokoro model loaded (fallback path)')

        self._provider = (self._fallback if provider_name == self._fallback.name
                          else self._build_provider(provider_name, params))
        self.get_logger().info(f'tts_provider = {self._provider.name}')

        self._speaking_pub = self.create_publisher(Bool, '/voice/tts_speaking', 10)
        # Per-sentence synthesis cost + which provider paid it. agent_node turns
        # these into LangSmith runs joined to the turn by trace_id, so the output
        # leg of a turn (Kokoro RTF ~1.8 vs a sub-second cloud call, or a silent
        # fallback to local) is visible next to the LLM that produced the text.
        self._tts_meta_pub = self.create_publisher(String, '/voice/tts_meta', 10)
        self.create_subscription(String, '/voice/robot_speech', self._on_speech, 10)
        self.create_subscription(String, '/voice/tts_stop', self._on_stop, 10)
        self.create_subscription(String, '/voice/cue', self._on_cue, 10)

        self._q: queue.Queue[str] = queue.Queue()
        # Synthesised audio waiting to be played. Bounded so synthesis stays a
        # sentence or two ahead — enough to cover the gap, not so far that a
        # barge-in has a backlog to throw away.
        self._audio_q: queue.Queue = queue.Queue(maxsize=PREFETCH_SENTENCES)
        self._interrupt = threading.Event()
        self._gen = 0
        self._gen_lock = threading.Lock()
        # Measured from the live output stream (PortAudio reports the device's
        # own buffering), so a Bluetooth speaker widens it automatically instead
        # of needing a hand-tuned constant.
        self._output_latency_s = 0.0
        # One stream per UTTERANCE, not per sentence. Opening a device costs
        # real time on Bluetooth (the link renegotiates) and can click between
        # sentences — which is audible precisely at the boundaries the prefetch
        # pipeline just finished smoothing out.
        self._stream = None
        self._stream_sr = None
        self._keepalive = None               # see _start_keepalive
        self._keepalive_amp = 0.0
        self._keepalive_rng = np.random.default_rng()
        # _on_stop runs on the ROS spin thread and closes the output stream;
        # _play runs on the playback thread and writes to it. Closing a
        # PortAudio stream out from under an in-flight write is a native-level
        # race, not a Python one — it can hang or take the process down, and it
        # is reachable by any barge-in ("stop") landing mid-sentence. The lock
        # is held per 100ms CHUNK, never for a whole sentence, so a stop still
        # takes effect within one chunk — the granularity _play already chose.
        self._stream_lock = threading.RLock()
        # /voice/tts_speaking is edge-triggered from TWO threads (the worker and
        # the stop callback), so the flag is instance state behind a lock. It was
        # a local in _run(): a stop cleared the queue including the utterance's
        # <|eou|>, so the worker never published False and stt_node muted the mic
        # forever (stt_node.py drops every frame while tts_speaking is true).
        self._speaking = False
        self._speaking_lock = threading.Lock()
        # Once the cloud provider has failed inside an utterance, stay on the
        # local voice until the utterance ends. Retrying per sentence made the
        # robot change voice mid-reply and then change back, which sounds like
        # a fault even though both halves worked.
        self._forced_fallback = False
        # Out of credits is not a blip: retrying it opened every reply with a
        # failed round trip (Sarvam HTTP 402, 2026-10-11). Hold the fallback a while.
        self._provider_hold_until = 0.0
        # Speaker availability, owned by audio_device_node. While it is down a
        # sentence is dropped (with the EOU protocol kept intact, so the mic
        # is never left muted) rather than played into a missing sink. If no
        # such node is running (this node started alone), assume the system
        # default after a short wait.
        self._audio_ready = False
        self._dropped_this_utterance = False
        self.create_subscription(
            Bool, '/voice/audio_ready', self._on_audio_ready,
            QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                       durability=DurabilityPolicy.TRANSIENT_LOCAL))
        self._ready_fallback = self.create_timer(AUDIO_READY_TIMEOUT_S, self._assume_ready)
        # Pre-rendered acknowledgement. Built off the spin thread: a cloud
        # provider takes seconds, and the node must come up regardless.
        self._cues: dict = {}
        # "heard you": a short two-note chime the moment a sentence is accepted,
        # so the owner knows it is being worked on (owner, 2026-10-04: "I can't
        # tell whether it processed or not"). Made here, no provider needed.
        self._cues['heard'] = (heard_chime(24000), 24000)
        self._cues['sleep'] = (sleep_chime(24000), 24000)   # robot stopped listening
        self._wake_chime = str(self.get_parameter('wake_cue_style').value).strip() == 'chime'
        if self._wake_chime:
            self._cues['wake'] = (wake_chime(24000), 24000)
        self._cue_lock = threading.Lock()
        if bool(self.get_parameter('cue_enabled').value):
            threading.Thread(target=self._render_cues, daemon=True).start()
        self._synth_thread = threading.Thread(target=self._synth_loop, daemon=True)
        self._play_thread = threading.Thread(target=self._play_loop, daemon=True)
        self._synth_thread.start()
        self._play_thread.start()

    def _build_provider(self, name: str, params: dict):
        cls = REGISTRY.get(name)
        if cls is None:
            self.get_logger().error(f'unknown tts_provider {name!r}; using local')
            return self._fallback
        try:
            return cls.from_config(params, os.environ)
        except ProviderUnavailable as e:
            self.get_logger().warning(f'{name} unavailable at startup ({e}); using local')
            return self._fallback

    def _find_device(self, hint: str):
        # '' matches every name, so an unset hint used to take device 0 without
        # warning — wrong speaker, no clue why.
        hint = (hint or '').strip()
        if not hint:
            self.get_logger().info('no output_device hint — using the system default')
            return None
        for i, d in enumerate(sd.query_devices()):
            if hint.lower() in d['name'].lower() and d['max_output_channels'] > 0:
                return i
        self.get_logger().warning(f'no output device matching {hint!r}; using system default')
        return None

    def _on_speech(self, msg: String):
        self._q.put(msg.data)

    CUE_DEFAULTS = {'cue_text': 'Yes boss', 'cue_wait_text': 'One moment',
                    'cue_sorry_text': 'Sorry, say that again?',
                    'cue_too_quiet_text': "Sorry, I couldn't hear you. Please come closer."}

    def _english_cue_text(self, param: str) -> str:
        return self.CUE_DEFAULTS.get(param, '')

    def _render_cues(self) -> None:
        """Pre-render every cue once, in the robot's own voice."""
        provider = self._provider
        name = (self.get_parameter('cue_provider').value or '').strip()
        language = (self.get_parameter('cue_language').value or '').strip()
        if name or language:
            params = dict(self._params)
            if language:
                params['language'] = language
            provider = self._build_provider(name or self._provider.name, params)

        for key, param in (('wake', 'cue_text'), ('wait', 'cue_wait_text'),
                           ('sorry', 'cue_sorry_text'), ('too_quiet', 'cue_too_quiet_text')):
            text = (self.get_parameter(param).value or '').strip()
            if not text or (key == 'wake' and self._wake_chime):
                continue
            used = provider.name
            try:
                self._cues[key] = provider.synthesize(text)
            except Exception as e:
                # The fallback voice (Piper, English) cannot read another script: given
                # "cheppandi boss" in Telugu letters it produced 9 s of noise (2026-12-01,
                # Sarvam out of credits) that the mic then heard as "Tabo Tabo". If the cue
                # is in another language, the fallback says the English default instead.
                if language and not language.startswith('en'):
                    text = self._english_cue_text(param)
                used = f'{self._fallback.name} (fallback: {provider.name} failed: {str(e)[:80]})'
                try:
                    self._cues[key] = self._fallback.synthesize(text)
                except Exception:
                    self.get_logger().warning(f'could not render the {key!r} cue {text!r}')
                    continue
            samples, sr = self._cues[key]
            raw_s = len(samples) / sr
            self._cues[key] = (trim_silence(samples, sr), sr)
            self.get_logger().info(f'{key} cue ready: {text!r} ({used}, '
                                   f'{len(self._cues[key][0]) / sr:.2f} s, '
                                   f'{raw_s:.2f} s before trimming silence)')

    def _on_cue(self, msg: String) -> None:
        """Play the acknowledgement through the speech queue, so the mic is muted.

        It used to play directly WITHOUT /voice/tts_speaking, to avoid clipping
        a command the user starts at once. Measured 2026-12-01 (acoustic wake,
        boAt Stone over Bluetooth): the mic heard the cue itself -- the robot sent
        "Tabo Tabo" (its own "cheppandi boss") to the brain, or a 9 s empty
        utterance that swallowed the owner's real question. The cue only plays
        after the user has PAUSED (wake_cue.CueGate), so muting for it clips
        nothing; the play loop also waits out the Bluetooth delay before
        unmuting, and stt_node restarts the follow-up window when it ends.
        """
        key = (msg.data or 'wake').strip() or 'wake'
        audio = self._cues.get(key)
        # Logged, every outcome: a skipped cue was silent, and live 2026-12-13 the
        # owner said "Hey Kino" twice with no way to tell whether it had played.
        if audio is None or not self._audio_ready or self._speaking:
            why = ('not rendered' if audio is None else
                   'no speaker' if not self._audio_ready else 'already speaking')
            self.get_logger().info(f'cue {key!r} skipped: {why}')
            return
        if not self._cue_lock.acquire(blocking=False):
            self.get_logger().info(f'cue {key!r} skipped: another cue is playing')
            return                                  # one cue at a time
        self.get_logger().info(f'cue {key!r}: playing ({len(audio[0]) / audio[1]:.2f} s)')
        try:
            samples, sr = audio
            gen = self._generation
            self._audio_q.put((gen, samples, sr))
            self._audio_q.put((gen, None, None))     # end marker -> drain, then unmute
        except Exception:
            self.get_logger().debug('cue playback failed')
        finally:
            self._cue_lock.release()

    def _on_audio_ready(self, msg: Bool):
        self._ready_fallback.cancel()
        ready = bool(msg.data)
        if ready == self._audio_ready:
            return
        self._audio_ready = ready
        if ready:
            self.get_logger().info('audio ready — speaker available')
            self._start_keepalive()
        else:
            self.get_logger().warning('audio not ready — dropping speech until the speaker is back')
            # The sink is gone; the open stream points at nothing.
            self._close_stream()
            self._stop_keepalive()

    def _start_keepalive(self) -> None:
        """Keep the speaker awake with an inaudible noise floor (-50 dBFS).

        The boAt Stone sleeps after a few seconds of silence and fades back in over
        ~0.5 s, so the start of every sound after a pause was lost. Measured
        2026-12-13 (mic recordings of the 0.84 s "Yes boss"): after 3 s / 12 s of
        silence only 0.42 s / 0.20 s of it came out, quiet; back to back it was
        whole. With this floor playing, all four came out whole at the same level,
        and the mic (AIRHUG, noise cancel on) heard none of it. A separate stream:
        PipeWire mixes it under the speech, which keeps its own per-utterance stream.
        """
        dbfs = float(self.get_parameter('speaker_keepalive_dbfs').value or 0.0)
        if dbfs >= 0 or self._keepalive is not None:
            return
        self._keepalive_amp = 10 ** (dbfs / 20)

        def fill(outdata, frames, _time, _status):
            outdata[:, 0] = self._keepalive_rng.standard_normal(frames) * self._keepalive_amp

        try:
            self._keepalive = sd.OutputStream(samplerate=48000, channels=1, dtype='float32',
                                              device=self._out_device, callback=fill)
            self._keepalive.start()
            self.get_logger().info(f'speaker keep-alive on ({dbfs:.0f} dBFS, inaudible)')
        except Exception as e:
            self._keepalive = None
            self.get_logger().warning(f'speaker keep-alive could not start: {e}')

    def _stop_keepalive(self) -> None:
        ka, self._keepalive = self._keepalive, None
        if ka is not None:
            try:
                ka.stop()
                ka.close()
            except Exception:
                self.get_logger().debug('closing the keep-alive stream failed')

    def _assume_ready(self):
        self._ready_fallback.cancel()
        if not self._audio_ready:
            self.get_logger().warning(
                f'no /voice/audio_ready after {AUDIO_READY_TIMEOUT_S:.0f}s — is '
                'audio_device_node running? Playing to the system default anyway.')
            self._audio_ready = True
            self._start_keepalive()

    def _on_stop(self, msg: String):
        """Abandon everything queued and playing, right now."""
        self._bump_generation()
        self._interrupt.set()
        for q in (self._q, self._audio_q):
            with q.mutex:
                q.queue.clear()
                q.not_full.notify_all()      # the synth thread may be blocked here
        # The queues we just dropped may have held this utterance's <|eou|>, and
        # that marker is the only thing that unmutes the mic. Release it here.
        self._close_stream()
        self._forced_fallback = False
        self._set_speaking(False)

    def _bump_generation(self) -> int:
        """Invalidate audio belonging to the utterance being abandoned.

        With synthesis running ahead of playback, clearing the queues is not
        enough: a buffer synthesised before the stop may already be in the play
        thread's hand. Every buffer carries the generation it was made in, and
        anything stale is dropped rather than spoken.
        """
        with self._gen_lock:
            self._gen += 1
            return self._gen

    @property
    def _generation(self) -> int:
        with self._gen_lock:
            return self._gen

    def _set_speaking(self, on: bool) -> None:
        """Publish /voice/tts_speaking on edges only. Safe from any thread."""
        with self._speaking_lock:
            if self._speaking == on:
                return
            self._speaking = on
        self._speaking_pub.publish(Bool(data=on))

    # ── Synthesis thread: always one sentence ahead of the speaker ─────────

    def _synth_loop(self):
        """Turn text into audio and hand it to the player.

        Synthesis used to happen inline with playback, so every sentence
        boundary was dead air the length of the next synthesis — measured 1470ms
        on Sarvam and RTF ~1.8 on local Kokoro (a 3s sentence took 5.4s). Running
        it here, one buffer ahead, hides that behind the audio already playing.
        The queue is bounded: getting far ahead only costs memory and makes a
        barge-in slower to take effect.
        """
        while rclpy.ok():
            text = self._q.get()
            if text == SPEECH_EOU:
                self._audio_q.put((self._generation, None, None))
                continue
            # A sentence arriving now belongs to a NEW utterance.
            self._interrupt.clear()
            gen = self._generation
            if hasattr(self._provider, 'stream') and not self._on_fallback():
                try:
                    if self._stream_sentence(text, gen):
                        continue          # played chunk by chunk
                except Exception:
                    self.get_logger().error(
                        f'unhandled error streaming {text!r}\n{traceback.format_exc()}')
                    continue
            try:
                audio = self._synthesize(text)
            except Exception:
                # Belt and suspenders: an escaped exception must not kill this
                # thread, or every later sentence is silently dropped forever.
                self.get_logger().error(
                    f'unhandled error synthesising {text!r}\n{traceback.format_exc()}')
                continue
            if audio is None or gen != self._generation:
                continue                      # failed, or abandoned mid-synthesis
            self._audio_q.put((gen, audio[0], audio[1]))

    def _stream_sentence(self, text: str, gen: int) -> bool:
        """Stream one sentence into the player, chunk by chunk (sarvam_stream:
        first sound ~0.8 s after the sentence instead of ~1.8 s). False when
        the provider failed before any audio -- the caller then speaks it
        through the fallback, as it does for every other provider."""
        t0 = time.monotonic()
        first_ms, frames, sr = None, 0, 24000
        try:
            for samples, sr in self._provider.stream(text):
                if gen != self._generation:
                    # stopped mid-sentence: drop the socket so the rest of this
                    # sentence's audio cannot leak into the next one
                    if hasattr(self._provider, 'reset'):
                        self._provider.reset()
                    return True
                if first_ms is None:
                    first_ms = int((time.monotonic() - t0) * 1000)
                frames += len(samples)
                self._audio_q.put((gen, samples, sr))
        except ProviderUnavailable as e:
            if first_ms is not None:
                self.get_logger().warning(f'{self._provider.name} stopped mid-sentence ({e})')
                return True
            self.get_logger().warning(f'{self._provider.name} failed ({e}); falling back to local')
            self._fallback_reason = str(e)[:200]
            self._forced_fallback = True
            self._hold_if_out_of_credits(e)
            return False
        total_ms = int((time.monotonic() - t0) * 1000)
        audio_ms = int(frames / sr * 1000) if sr else 0
        try:
            self._tts_meta_pub.publish(String(data=json.dumps({
                'provider': self._provider.name, 'configured_provider': self._provider.name,
                'fell_back': False, 'ok': frames > 0, 'latency_ms': first_ms, 'total_ms': total_ms,
                'audio_ms': audio_ms, 'rtf': round(total_ms / audio_ms, 2) if audio_ms else None,
                'chars': len(text), 'streamed': True, 'fallback_reason': ''})))
        except Exception:
            pass
        return True

    # ── Playback thread ───────────────────────────────────────────────────

    def _play_loop(self):
        while rclpy.ok():
            gen, samples, sr = self._audio_q.get()
            if gen != self._generation:
                continue                      # stale: belongs to a stopped utterance
            if samples is None:               # end-of-utterance marker
                # Wait out the device buffer before declaring silence. write()
                # returns when the last sample is HANDED OVER, not when it is
                # heard; Bluetooth adds another 100-250ms on top. Releasing the
                # mic too early made the robot transcribe its own tail and
                # answer itself — a real feedback loop, observed 2026-09-05.
                drain = self._output_latency_s
                if drain > 0:
                    time.sleep(drain)
                self._close_stream()      # let the speaker idle between turns
                self._forced_fallback = False
                self._dropped_this_utterance = False
                self._set_speaking(False)
                continue
            if not self._audio_ready:
                if not self._dropped_this_utterance:
                    self._dropped_this_utterance = True
                    self.get_logger().warning('no speaker — this reply will not be heard')
                continue
            self._set_speaking(True)
            try:
                self._play(samples, sr, gen)
            except Exception:
                self.get_logger().error(f'unhandled playback error\n{traceback.format_exc()}')

    QUOTA_HOLD_S = 600.0

    def _on_fallback(self) -> bool:
        return self._forced_fallback or time.monotonic() < self._provider_hold_until

    def _hold_if_out_of_credits(self, e: Exception):
        msg = str(e)
        if 'HTTP 402' in msg or 'insufficient_quota' in msg or 'No credits' in msg:
            self._provider_hold_until = time.monotonic() + self.QUOTA_HOLD_S
            self.get_logger().warning(
                f'{self._provider.name} is out of credits: speaking with '
                f'{self._fallback.name} for {int(self.QUOTA_HOLD_S / 60)} min before trying it again')

    def _synthesize(self, text: str):
        """Text -> (samples, sr), or None if every provider failed."""
        provider, fell_back = self._provider.name, False
        t0 = time.monotonic()
        if self._on_fallback() and self._provider is not self._fallback:
            samples, sr = self._fallback.synthesize(text)
            self._publish_tts_meta(self._fallback.name, True, t0, text, samples, sr, ok=True)
            return samples, sr
        try:
            samples, sr = self._provider.synthesize(text)
        except ProviderUnavailable as e:
            self.get_logger().warning(f'{self._provider.name} failed ({e}); falling back to local')
            self._fallback_reason = str(e)[:200]     # on tts_meta: agent_node says why, once
            fell_back = True
            self._forced_fallback = True
            self._hold_if_out_of_credits(e)
            provider = self._fallback.name
            try:
                samples, sr = self._fallback.synthesize(text)
            except Exception:
                # rclpy's logger has no .exception() (stdlib logging does) — format manually or
                # this masks the real error behind an AttributeError. Found live 2026-09-04.
                self.get_logger().error(f'local fallback synthesis also failed for: {text!r}\n{traceback.format_exc()}')
                self._publish_tts_meta(provider, fell_back, t0, text, None, None, ok=False)
                return None
        except Exception:
            self.get_logger().error(f'synthesis failed for: {text!r}\n{traceback.format_exc()}')
            self._publish_tts_meta(provider, fell_back, t0, text, None, None, ok=False)
            return None
        self._publish_tts_meta(provider, fell_back, t0, text, samples, sr, ok=True)
        return samples, sr

    def _publish_tts_meta(self, provider: str, fell_back: bool, t0: float, text: str,
                          samples, sr, ok: bool) -> None:
        """One JSON line per synthesised sentence — cost, not content.

        Only the character count of the text goes out; what the robot said is
        already on /voice/robot_speech for anyone who wants it.
        """
        latency_ms = int((time.monotonic() - t0) * 1000)
        audio_ms = int(len(samples) / sr * 1000) if ok and sr else 0
        meta = {
            'provider': provider,
            'configured_provider': self._provider.name,
            'fell_back': fell_back,
            'ok': ok,
            'latency_ms': latency_ms,
            'audio_ms': audio_ms,
            # >1 means synthesis is slower than real time — the speaker waits.
            'rtf': round(latency_ms / audio_ms, 2) if audio_ms else None,
            'chars': len(text),
            'fallback_reason': (getattr(self, '_fallback_reason', '') if fell_back else ''),
        }
        try:
            self._tts_meta_pub.publish(String(data=json.dumps(meta)))
        except Exception:
            self.get_logger().debug('tts_meta publish failed')

    def _open_stream(self, sr: int):
        """Reuse the open stream when the sample rate matches, else reopen."""
        with self._stream_lock:
            if self._stream is not None and self._stream_sr == sr:
                return self._stream
            self._close_stream()
            self._stream = sd.OutputStream(samplerate=sr, channels=1, dtype='float32',
                                           device=self._out_device)
            self._stream.start()
            self._stream_sr = sr
            self._output_latency_s = float(getattr(self._stream, 'latency', 0.0) or 0.0)
            return self._stream

    def _close_stream(self):
        with self._stream_lock:
            stream, self._stream, self._stream_sr = self._stream, None, None
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    self.get_logger().debug('closing output stream failed')

    def _play(self, samples: np.ndarray, sr: int, gen: int = 0):
        chunk_frames = int(sr * CHUNK_FRAMES_S)
        try:
            for i in range(0, len(samples), chunk_frames):
                if self._interrupt.is_set() or gen != self._generation:
                    break
                # Re-open under the lock each chunk: a concurrent _on_stop may
                # have closed the stream between chunks, and writing into a
                # closed handle is exactly the race this guards.
                with self._stream_lock:
                    if self._interrupt.is_set() or gen != self._generation:
                        break
                    self._open_stream(sr).write(samples[i:i + chunk_frames])
        except Exception:
            # A Bluetooth speaker that sleeps or wanders out of range takes the
            # stream with it. Drop it so the next sentence opens a fresh one
            # rather than writing into a dead handle forever.
            self._close_stream()
            self.get_logger().error(f'playback failed\n{traceback.format_exc()}')


def main():
    rclpy.init()
    node = TTSNode()
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == '__main__':
    main()
