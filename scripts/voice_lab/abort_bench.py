"""Cold read on slot 3, hang up after 3 s, then a small slot-0 question: how long does it wait?"""
import random, socket, threading, time, sys
import httpcore, httpx
U = "http://singireddys-mac-mini.local:8080"
class T(httpcore.SyncBackend):
    def __init__(s): super().__init__(); s.k = []
    def connect_tcp(s, *a, **kw):
        st = super().connect_tcp(*a, **kw); s.k.append(st._sock); return st
    def abort(s):
        for x in s.k:
            try: x.shutdown(socket.SHUT_RDWR)
            except OSError: pass
def small():
    t = time.time(); httpx.post(U + "/v1/chat/completions", json={"messages": [{"role": "user", "content": "Say hi"}], "max_tokens": 5, "id_slot": 0}, timeout=120); return time.time() - t
small()
words = "apple river stone cloud green lamp tiger paper window seven music orange chair".split()
res = []
for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 3):
    be = T(); tr = httpx.HTTPTransport(); tr._pool = httpcore.ConnectionPool(network_backend=be)
    c = httpx.Client(transport=tr, timeout=300)
    big = " ".join(random.choice(words) for _ in range(3500))
    def run():
        try: c.post(U + "/v1/chat/completions", json={"messages": [{"role": "user", "content": big}], "max_tokens": 1, "id_slot": 3})
        except Exception: pass
    th = threading.Thread(target=run); th.start(); time.sleep(3); be.abort(); th.join()
    res.append(round(small(), 1))
print("small question after an abort, s:", res)
