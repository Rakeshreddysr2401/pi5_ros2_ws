"""Pictures the screen shows, kept here a short while and served as /img/<id>.jpg (screen/server.py, key needed).

A photo from the robot's camera or its memory is not sent inside every live update: the page asks for it once.
"""
from __future__ import annotations

import io
import threading
import uuid
from collections import OrderedDict

KEEP = 40                         # pictures; ~60 kB each from the camera
_lock = threading.Lock()
_store: "OrderedDict[str, bytes]" = OrderedDict()


def put(jpeg: bytes) -> str:
    """Keep a JPEG; returns the address the page uses."""
    pid = uuid.uuid4().hex[:16]
    with _lock:
        _store[pid] = jpeg
        while len(_store) > KEEP:
            _store.popitem(last=False)
    return f"/img/{pid}.jpg"


def get(pid: str) -> bytes | None:
    with _lock:
        return _store.get(pid)


def box_fractions(jpeg: bytes, box) -> list[float] | None:
    """A box in pixels (x0, y0, x1, y1) -> fractions of the picture, for the page to draw over it."""
    if not box:
        return None
    try:
        from PIL import Image
        w, h = Image.open(io.BytesIO(jpeg)).size
        x0, y0, x1, y1 = (float(v) for v in box)
        f = [x0 / w, y0 / h, x1 / w, y1 / h]
        return [round(min(1.0, max(0.0, v)), 4) for v in f] if f[0] < f[2] and f[1] < f[3] else None
    except Exception:
        return None
