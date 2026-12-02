"""services/abortable_http.py: abort() cuts an in-flight request from another thread."""

import socket
import threading
import time

import httpx
import pytest

from langrobo_core.services.abortable_http import AbortableClient


def _slow_server(delay_s: float):
    """Accepts, reads the request, answers only after delay_s (a cold llama.cpp prefill)."""
    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    seen = {"closed_early": False}

    def serve():
        conn, _ = srv.accept()
        conn.recv(65536)
        conn.settimeout(delay_s)
        try:
            if conn.recv(1) == b"":                 # client hung up = what llama.cpp sees
                seen["closed_early"] = True
                return
        except socket.timeout:
            pass
        body = b'{"ok": true}'
        conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        conn.close()

    threading.Thread(target=serve, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.getsockname()[1]}/", seen


def test_abort_unblocks_the_request_and_the_server_sees_the_hangup():
    srv, url, seen = _slow_server(10.0)
    ac = AbortableClient(timeout=30)
    out = {}

    def run():
        t = time.monotonic()
        try:
            ac.client.get(url)          # no body: one recv() reads the whole request
            out["r"] = "finished"
        except httpx.HTTPError as e:
            out["r"] = type(e).__name__
        out["t"] = time.monotonic() - t

    th = threading.Thread(target=run)
    th.start()
    time.sleep(0.3)
    ac.abort()
    th.join(5)
    assert not th.is_alive()
    assert out["r"] != "finished" and out["t"] < 2.0
    time.sleep(0.2)
    assert seen["closed_early"]
    assert ac.aborted
    ac.close()
    srv.close()


def test_without_abort_it_is_a_normal_client():
    srv, url, _ = _slow_server(0.1)
    ac = AbortableClient(timeout=5)
    assert ac.client.get(url).json() == {"ok": True}
    ac.close()
    srv.close()


def test_abort_before_connect_cuts_the_new_connection():
    srv, url, _ = _slow_server(10.0)
    ac = AbortableClient(timeout=5)
    ac.abort()
    with pytest.raises(httpx.HTTPError):
        ac.client.get(url)
    ac.close()
    srv.close()
