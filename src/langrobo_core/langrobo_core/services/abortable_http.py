"""An httpx client whose in-flight request can be cut off from another thread. Pure zone.

Why: the brain warms llama.cpp's prompt cache in the background (agent_node._warm_cache).
A COLD warm reads ~3-4.5k tokens at ~130 tok/s on the Mac (30-50 s), and a real question
asked meanwhile waited behind it: 29.5 s for a 0.8 s answer (measured 2026-11-29).
llama.cpp cancels a task when its client disconnects ("stop: cancel task"), so the warm
must be able to hang up the moment someone speaks.

`httpx.Client.close()` is NOT enough: it returned at once, but the thread inside the
request stayed blocked in recv() until the server answered (26 s, measured). Shutting the
socket down is what unblocks recv() AND sends the FIN llama.cpp sees, so this client keeps
its sockets (a tiny httpcore network backend) and `abort()` shuts them down.
llama.cpp checks for cancels between prompt chunks (-ub 512 = ~4 s on the Mac), so an
abort frees the server within ~4 s, not instantly.

Uses httpx internals (`HTTPTransport._pool`); tests/test_abortable_http.py pins the shape.
"""

from __future__ import annotations

import socket
import threading

import httpcore
import httpx


class _TrackingBackend(httpcore.SyncBackend):
    def __init__(self) -> None:
        super().__init__()
        self._lock = threading.Lock()
        self._socks: list[socket.socket] = []
        self.aborted = False

    def connect_tcp(self, *args, **kwargs):
        stream = super().connect_tcp(*args, **kwargs)
        sock = getattr(stream, "_sock", None)
        with self._lock:
            if sock is not None:
                self._socks.append(sock)
            aborted = self.aborted
        if aborted:                     # abort() raced a new connection: cut it too
            self._shutdown(sock)
        return stream

    @staticmethod
    def _shutdown(sock) -> None:
        if sock is None:
            return
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass                        # already closed

    def abort(self) -> None:
        with self._lock:
            self.aborted = True
            socks = list(self._socks)
        for s in socks:
            self._shutdown(s)


class AbortableClient:
    """`.client` is a normal httpx.Client (give it to ChatOpenAI as http_client);
    `.abort()` from any thread makes its in-flight request fail at once."""

    def __init__(self, timeout=None) -> None:
        self._backend = _TrackingBackend()
        transport = httpx.HTTPTransport()
        transport._pool = httpcore.ConnectionPool(network_backend=self._backend)
        self.client = httpx.Client(transport=transport, timeout=timeout)

    @property
    def aborted(self) -> bool:
        return self._backend.aborted

    def abort(self) -> None:
        self._backend.abort()

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:
            pass
