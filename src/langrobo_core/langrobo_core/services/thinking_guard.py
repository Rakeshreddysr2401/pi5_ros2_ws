"""Cut a streamed reply that is stuck in Gemma's hidden "thinking" channel. Pure zone.

Why: about 1 turn in 10 (4/41 on 2026-11-29) Gemma 4 opens its thinking channel on a
normal call. llama.cpp files those tokens as reasoning_content, langchain drops them,
so nothing reaches the speaker while the model writes until max_tokens: 600 tokens =
50 s for "Kino, hello, how are you?" (heard as "Alla, are you"), then a blank reply,
then factory.py's retry with the thinking token banned answered in ~2 s. The retry was
always right; the 50 s wait was the problem.

How: the streamed call goes through an abortable HTTP client (abortable_http.py) and
this handler watches two things -- whether ANY answer has arrived (a text token or a
tool-call piece, both streamed from the first ~2 chunks: measured 2026-11-29) and how
many tokens the server has decoded for the agent's slot (llama.cpp GET /slots,
next_token[0].n_decoded). Decoded >= limit with nothing arrived = thinking: hang up
(llama.cpp cancels on disconnect) and report `tripped`; factory.py then treats the
reply as blank and its existing banned-token retry answers.

Only for the llama.cpp provider with a pinned slot (the slot is how /slots is read).
"""

from __future__ import annotations

import logging
import threading
from typing import Callable

import requests
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.runnables.config import ensure_config

from . import llm as llm_service
from .abortable_http import AbortableClient

logger = logging.getLogger(__name__)

LIMIT_TOKENS = 40      # ~3.3 s at 12 tok/s; a real answer shows its first piece by token ~2
PERIOD_S = 0.5


def slots_probe(root: str, slot: int) -> int | None:
    """Tokens decoded so far for `slot`'s running task; None if idle or unreadable."""
    try:
        for s in requests.get(f"{root}/slots", timeout=1.0).json():
            if s.get("id") == slot and s.get("is_processing"):
                nt = s.get("next_token") or [{}]
                return int(nt[0].get("n_decoded", 0))
    except (requests.RequestException, ValueError, TypeError, KeyError):
        pass
    return None


class ThinkingGuard(BaseCallbackHandler):
    """Callback handler + watcher thread for ONE streamed call."""

    def __init__(self, root: str, slot: int, abort: Callable[[], None],
                 limit: int = LIMIT_TOKENS, period_s: float = PERIOD_S,
                 probe: Callable[[str, int], int | None] = slots_probe) -> None:
        super().__init__()
        self._root, self._slot, self._abort = root, slot, abort
        self._limit, self._period, self._probe = limit, period_s, probe
        self._answered = threading.Event()
        self._done = threading.Event()
        self.tripped = False
        self.decoded_at_trip = 0
        self._thread: threading.Thread | None = None

    # ── callbacks ──────────────────────────────────────────────────────────
    def on_llm_new_token(self, token, *, chunk=None, **kwargs):
        msg = getattr(chunk, "message", None)
        if (isinstance(token, str) and token) or getattr(msg, "tool_call_chunks", None):
            self._answered.set()

    # ── watcher ────────────────────────────────────────────────────────────
    def start(self) -> "ThinkingGuard":
        self._thread = threading.Thread(target=self._watch, name="thinking_guard", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._done.set()

    def _watch(self) -> None:
        while not self._done.wait(self._period):
            if self._answered.is_set():
                return                      # a real answer is streaming: nothing to guard
            n = self._probe(self._root, self._slot)
            if n is not None and n >= self._limit and not self._answered.is_set():
                self.tripped, self.decoded_at_trip = True, n
                self._abort()
                return


def with_handler(handler) -> dict:
    """The CURRENT run config (the turn's speech-stream + timing callbacks, inherited
    from the graph) with `handler` ADDED. Passing callbacks=[handler] on its own
    replaces the inherited ones -- the robot would stream nothing to the speaker
    (caught by tests/test_thinking_guard.py, 2026-11-29)."""
    cfg = dict(ensure_config())
    cbs = cfg.get("callbacks")
    if cbs is None:
        cbs = [handler]
    elif isinstance(cbs, list):
        cbs = cbs + [handler]
    else:                                   # a CallbackManager (inside a graph node)
        cbs = cbs.copy()
        cbs.add_handler(handler, inherit=True)
    cfg["callbacks"] = cbs
    return cfg


def guarded_invoke(agent: str, tools: list, messages: list):
    """Invoke `agent`'s streamed llama.cpp model with the guard.

    Returns (response, tripped). response is None when the call failed for any other
    reason -- the caller then goes the normal safe_invoke way (outage policy, retry,
    cloud fallback). Returns (None, False) at once when the guard does not apply.
    """
    cfg = llm_service._merged_cfg(agent, {})
    slot = llm_service.slot_for(agent)
    base = (cfg.get("base_url") or "").rstrip("/")
    if (cfg.get("provider", "llamacpp") != "llamacpp" or not cfg.get("streaming")
            or slot is None or slot < 0 or not base or not llm_service.primary_available()):
        return None, False
    root = base[:-3] if base.endswith("/v1") else base
    ac = AbortableClient(timeout=llm_service._http_timeout())
    guard = ThinkingGuard(root, slot, ac.abort)
    try:
        # bind_tools exactly like factory.build_llm_call: the same request bytes, so
        # the slot's prompt cache is hit (tests/test_thinking_guard.py pins it).
        llm = llm_service.build_llm_with_client(agent, ac.client).bind_tools(tools)
        guard.start()
        response = llm.invoke(messages, config=with_handler(guard))
        llm_service.report_primary_success()
        return response, False
    except Exception as e:                  # noqa: BLE001 -- the caller retries properly
        if guard.tripped:
            logger.warning("'%s' was stuck in hidden thinking (%d tokens, no answer) -- "
                           "cut it; retrying with thinking banned", agent, guard.decoded_at_trip)
            return None, True
        logger.info("guarded call for '%s' failed (%s) -- normal path", agent, e)
        return None, False
    finally:
        guard.stop()
        ac.close()
