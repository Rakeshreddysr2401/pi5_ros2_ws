"""The screen's small web server. Who may use it: access.py."""
from __future__ import annotations

import asyncio
import logging
import json
import time
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import access, images
from .state import SCREEN, Screen

logger = logging.getLogger(__name__)
WEB = Path(__file__).parent / "web"
# Dish pictures come from the food company; scripts only ever from here.
POLICY = "default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'"


class Fresh(StaticFiles):
    """The page's files, always asked for anew: a phone must not keep an old face after an update."""

    def file_response(self, *args, **kwargs):
        r = super().file_response(*args, **kwargs)
        r.headers["Cache-Control"] = "no-cache"
        return r


class Tap(BaseModel):
    action: str = Field(max_length=40)
    value: str = Field(default="", max_length=400)


def make_app(on_tap: Callable[[str, str], None], screen: Screen = SCREEN) -> FastAPI:
    """on_tap(action, value) must return at once (start its own thread for slow work)."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(access.Guard, secret=access.key() if access.lan() else "")

    app.mount("/web", Fresh(directory=WEB), name="web")

    @app.get("/img/{pid}.jpg")
    def picture(pid: str):
        jpeg = images.get(pid)
        if jpeg is None:
            raise HTTPException(404)
        return Response(jpeg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.get("/")
    def page():
        return FileResponse(WEB / "index.html", headers={"Content-Security-Policy": POLICY, "Cache-Control": "no-cache", "Referrer-Policy": "no-referrer"})

    @app.get("/events")
    async def events(w: int = 0, h: int = 0, dpr: float = 0):
        if w:                                  # which screen opened it (each connection once): for the layout
            logger.info("screen opened at %dx%d, %.2f px per pixel", w, h, dpr)
        async def stream():
            seen = -1
            while True:
                now = screen.now()
                if now["v"] != seen:
                    seen = now["v"]
                    yield f"data: {json.dumps({**now, 't': time.time()})}\n\n"
                await asyncio.sleep(0.08)
        return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.post("/tap")
    def tap(t: Tap, x_kino: str = Header(default="")):
        if x_kino != "screen":
            raise HTTPException(403)
        on_tap(t.action, t.value)
        return {"ok": True}

    return app
