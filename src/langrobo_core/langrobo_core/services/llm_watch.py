"""Watches the LLM server (the Mac Mini's llama.cpp) and says when it comes back. Pure zone.

Why (measured 2026-11-29): a Mac restart -- `e12b5 stop` + `e12b5`, a power cut, a crash --
wipes llama.cpp's prompt cache. The brain only re-warmed it at its own startup and AFTER a
turn, so the first question once the Mac was back paid a cold read of the whole prompt
(25 s), and the second queued behind the warm that the first turn started (36 s), instead
of the ~1.5 s of a warm turn.

ServerWatch polls GET /health every `interval_s` on a daemon thread and calls `on_up()`
when the server is usable again after it was not -- and also when it RESTARTED between two
polls without ever looking down: llama.cpp's /metrics counter
`llamacpp:prompt_tokens_total` starts again from 0 on every start, so a smaller number
than last time means a new process with an empty cache. The caller (agent_node) warms
its cache in `on_up`. `on_down()` fires once per outage, for logs.

The first poll only records the state: at startup the node warms by itself.
"""

from __future__ import annotations

import logging
import re
import threading
import urllib.request
from typing import Callable

logger = logging.getLogger(__name__)

_PROMPT_TOKENS = re.compile(r"^llamacpp:prompt_tokens_total\s+([0-9.eE+]+)", re.M)


def http_probe(root: str, timeout_s: float = 2.0) -> tuple[bool, float | None]:
    """(server answers /health with 200, prompt-token counter or None). Never raises."""
    try:
        with urllib.request.urlopen(f"{root}/health", timeout=timeout_s) as r:
            if r.status != 200:
                return False, None
    except Exception:
        return False, None
    try:
        with urllib.request.urlopen(f"{root}/metrics", timeout=timeout_s) as r:
            m = _PROMPT_TOKENS.search(r.read().decode("utf-8", "replace"))
            return True, float(m.group(1)) if m else None
    except Exception:
        return True, None        # /metrics is optional (--metrics); up is up


class ServerWatch:
    """Edge detector for "the LLM server is back (with an empty cache)"."""

    def __init__(self, root: str, on_up: Callable[[str], None],
                 on_down: Callable[[], None] | None = None,
                 interval_s: float = 5.0,
                 probe: Callable[[str], tuple[bool, float | None]] = http_probe):
        self._root = root.rstrip("/")
        self._on_up = on_up
        self._on_down = on_down
        self._interval = interval_s
        self._probe = probe
        self._up: bool | None = None          # None = not polled yet
        self._tokens: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def up(self) -> bool | None:
        return self._up

    def poll(self) -> None:
        """One check. Public so tests (and a caller with its own timer) can drive it."""
        up, tokens = self._probe(self._root)
        was, last = self._up, self._tokens
        self._up = up
        if up:
            self._tokens = tokens
        if was is None:                       # first look: just remember
            return
        if up and not was:
            self._fire_up("back after an outage")
        elif up and was and tokens is not None and last is not None and tokens < last:
            self._fire_up("restarted (cache empty)")
        elif was and not up and self._on_down:
            try:
                self._on_down()
            except Exception:
                logger.exception("llm_watch on_down failed")

    def _fire_up(self, why: str) -> None:
        try:
            self._on_up(why)
        except Exception:
            logger.exception("llm_watch on_up failed")

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="llm_watch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self.poll()
            self._stop.wait(self._interval)
