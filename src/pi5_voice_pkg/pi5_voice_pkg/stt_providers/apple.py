"""Apple's on-device speech recogniser (the Siri/Dictation engine), run on the
Mac Mini by scripts/mac_mini/stt_server (kino-stt.app) and called over the LAN
-- the same one-utterance-in, text-out shape as Sarvam's REST call.

    POST http://singireddys-mac-mini.local:8091/stt?lang=en-IN&context=Kino
    body = WAV  ->  {"transcript": "...", "secs": 0.07, "on_device": true}

English only: Apple has no Telugu recogniser (no te-IN locale at all, probed
2026-10-10 on macOS 15.5), so this transcribes, it never translates. Audio
stays on the Mac (on-device only unless MAC_STT_SERVER=1).

Measured on the Mac (M4, 2026-10-10): 0.02-0.25 s a sentence; robot commands
synthesised and squeezed to 8 kHz (the Bluetooth HFP mic) came back word-for-
word, "Kino" included thanks to the context hint. Not yet scored on the
owner's own recordings -- scripts/voice_lab/score_set.py runs it as 'apple'.

Settings (environment, like the cloud keys; all optional):
  MAC_STT_URL     default http://singireddys-mac-mini.local:8091/stt
  MAC_STT_LANG    default en-IN (en-US also has an on-device model)
  MAC_STT_SERVER  1 = let Apple's servers help when there is no on-device model
  MAC_STT_LM      0 = without kino-stt's custom language model (A/B tests only)

Custom language model (?lm=1, default on since 2026-11-29): kino-stt builds one at
start from scripts/mac_mini/stt_server/kino_lm.txt (general "Kino ..." phrases + the
name's pronunciation). Owner's 18 sentences on the AIRHUG 21 mic: the name caught
7/17 -> 16/17, word errors 20.2 % -> 9.1 %; no invented "Kino" in 40 sentences
without it or 18 song pieces (0 -> 0). The contextualStrings hint alone did not
teach the name. An older kino-stt ignores the parameter.
docs/voice/MAC_STT.md is the integration guide.

Mac off or kino-stt stopped: after one failed CONNECTION the Mac is skipped (every call
raises ProviderUnavailable at once, so stt_node goes straight to the local fallback)
while a background thread checks /health every RECHECK_S; the first good answer ends
the skip, so the Mac's recogniser is used again within seconds of coming back. Before
(2026-11-29) every utterance waited on the dead Mac first -- up to TIMEOUT_S, plus an
mDNS lookup of a powered-off .local host. A reply from the server (HTTP 503, bad JSON)
is not an outage: it degrades that one utterance only.
"""

import threading
import time
from collections.abc import Mapping

import numpy as np
import requests

from .base import ProviderUnavailable, STTProvider
from .._wav import pcm_to_wav_bytes

DEFAULT_URL = 'http://singireddys-mac-mini.local:8091/stt'
TIMEOUT_S = 5.0
RECHECK_S = 3.0        # background /health check while the Mac is skipped
MAX_SKIP_S = 60.0      # try a real call again after this even if /health never answered


class AppleProvider(STTProvider):
    name = "apple"

    @classmethod
    def from_config(cls, params: dict, env: Mapping[str, str]) -> "AppleProvider":
        # stt_hotwords ("Kino") doubles as Apple's contextualStrings: without it
        # the name comes back as "Metro"/"Mira" more often.
        words = [w.strip() for w in (params.get('hotwords') or '').split(',') if w.strip()]
        context = words + [f'Hey {w}' for w in words]
        return cls(url=env.get('MAC_STT_URL') or DEFAULT_URL,
                   locale=env.get('MAC_STT_LANG') or 'en-IN',
                   context=context, allow_server=env.get('MAC_STT_SERVER') == '1',
                   custom_lm=env.get('MAC_STT_LM', '1') != '0')

    def __init__(self, url: str = DEFAULT_URL, locale: str = 'en-IN',
                 context: list[str] | None = None, allow_server: bool = False,
                 custom_lm: bool = True):
        self._url = url
        self._params = {'lang': locale, 'context': ','.join(context or [])}
        if allow_server:
            self._params['server'] = '1'
        if custom_lm:
            self._params['lm'] = '1'
        self._http = requests.Session()
        self._health_url = url.rsplit('/', 1)[0] + '/health'
        self._lock = threading.Lock()
        self._skip_until = 0.0          # monotonic; > now = the Mac is down, do not wait on it
        self._checker: threading.Thread | None = None
        # Not fatal at startup: the Mac may be asleep now and up later. Each
        # call that fails falls back to the local recogniser on its own.
        try:
            health = self._http.get(self._health_url, timeout=2).json()
            if health.get('auth') != 'authorized':
                raise ProviderUnavailable(
                    f"kino-stt has no Speech Recognition permission ({health.get('auth')}); "
                    'open kino-stt.app on the Mac and click Allow')
        except (requests.RequestException, ValueError):
            pass

    @property
    def skipping(self) -> bool:
        return time.monotonic() < self._skip_until

    def _mark_down(self) -> None:
        with self._lock:
            self._skip_until = time.monotonic() + MAX_SKIP_S
            if self._checker is None or not self._checker.is_alive():
                self._checker = threading.Thread(target=self._recheck, name='apple_stt_recheck',
                                                 daemon=True)
                self._checker.start()

    def _recheck(self) -> None:
        # Own short-lived requests (not self._http): the worker thread owns that Session.
        while self.skipping:
            time.sleep(RECHECK_S)
            try:
                if requests.get(self._health_url, timeout=2).json().get('auth') == 'authorized':
                    with self._lock:
                        self._skip_until = 0.0
                    return
            except (requests.RequestException, ValueError):
                pass

    def transcribe(self, pcm: np.ndarray, sample_rate: int) -> str:
        if self.skipping:
            raise ProviderUnavailable('mac stt down -- skipped (re-checking in the background)')
        wav = pcm_to_wav_bytes(pcm, sample_rate)
        try:
            resp = self._http.post(self._url, params=self._params, data=wav,
                                   headers={'Content-Type': 'audio/wav'}, timeout=TIMEOUT_S)
        except requests.RequestException as e:
            self._mark_down()
            raise ProviderUnavailable(f'mac stt request failed: {e}') from e
        if resp.status_code != 200:
            raise ProviderUnavailable(f'mac stt HTTP {resp.status_code}: {resp.text[:200]}')
        try:
            return resp.json().get('transcript', '').strip()
        except ValueError as e:
            raise ProviderUnavailable(f'mac stt bad response: {e}') from e
