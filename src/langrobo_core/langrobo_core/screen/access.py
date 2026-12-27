"""Who may open the screen: this machine always; a phone on the Wi-Fi only with the private key.

LANGROBO_SCREEN_LAN=1 opens the screen to the home network (off: this machine only).
The key is made once, kept in ~/.langrobo/screen.key, and reaches the phone as a link
or QR code (scripts/screen_phone.py). web/main.js keeps it on the phone.
"""
from __future__ import annotations

import logging
import os
import secrets
from urllib.parse import parse_qs

from starlette.responses import PlainTextResponse

from ..services.config import state_path

HERE = ("localhost", "127.0.0.1")
logger = logging.getLogger(__name__)


def lan() -> bool:
    return os.environ.get("LANGROBO_SCREEN_LAN", "0").strip() == "1"


def bind_host() -> str:
    return "0.0.0.0" if lan() else "127.0.0.1"


def key() -> str:
    path = state_path("screen.key")
    try:
        with open(path) as f:
            return f.read().strip()
    except FileNotFoundError:
        os.makedirs(state_path(), exist_ok=True)
        new = secrets.token_urlsafe(16)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(new)
        return new


class Guard:
    """In front of every page, event and tap. The bare page and its scripts hold nothing
    private, so a phone may load them; what KINO says and every tap need the key."""

    def __init__(self, app, secret: str = ""):
        self.app, self.secret = app, secret          # "" = this machine only

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or self._allowed(scope):
            return await self.app(scope, receive, send)
        await PlainTextResponse("This is KINO's private screen.", 403)(scope, receive, send)

    def _allowed(self, scope) -> bool:
        head = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        who, path = (scope.get("client") or ("",))[0], scope["path"]
        # The name is checked too: another website must not reach us through the browser here.
        if who in HERE and head.get("host", "").rsplit(":", 1)[0] in HERE:
            return True
        if self.secret and scope["method"] == "GET" and (path == "/" or path.startswith("/web/")):
            return True
        given = head.get("x-kino-key") or parse_qs(scope["query_string"].decode("latin-1")).get("key", [""])[0]
        ok = bool(self.secret) and secrets.compare_digest(given.encode(), self.secret.encode())
        if not ok:
            logger.warning("screen refused %s %s: %s key, %s", who, path, "wrong" if given else "no",
                           head.get("user-agent", "")[:160])
        return ok
