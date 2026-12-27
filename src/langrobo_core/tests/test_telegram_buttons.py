"""Buttons on Telegram: only the person who pressed counts, and only when a feature wants them."""

import httpx
import pytest

from langrobo_core.services.config import TelegramConfig, TelegramMember
from langrobo_core.services.telegram import TelegramService


@pytest.fixture
def svc(tmp_path):
    sent = []

    def handle(req):
        sent.append((req.url.path.rsplit("/", 1)[1], req.content.decode()))
        return httpx.Response(200, json={"ok": True, "result": {}})
    s = TelegramService(TelegramConfig(token="t", members=(TelegramMember(1, "Boss", "owner"),), configured=True),
                        transport=httpx.MockTransport(handle), offset_path=str(tmp_path / "o"))
    return s, sent


def test_buttons_are_sent(svc):
    s, sent = svc
    assert s.send_buttons(1, "Confirm?", [("Yes", "confirm:abc")]) is None
    assert sent[0][0] == "sendMessage" and "confirm%3Aabc" in sent[0][1]


def test_a_stranger_in_the_owners_chat_cannot_press(svc):
    s, _ = svc
    got = []
    press = {"id": "9", "data": "confirm:abc", "message": {"message_id": 5, "chat": {"id": 1}}}
    s._handle_button({**press, "from": {"id": 77}}, lambda m, d: got.append(d))
    assert not got
    s._handle_button({**press, "from": {"id": 1}}, lambda m, d: got.append((m.role, d)))
    assert got == [("owner", "confirm:abc")]


def test_button_updates_are_asked_for_only_when_wanted(svc):
    s, _ = svc
    asked = []

    class Client:
        def __init__(self, **k): pass

        def post(self, _path, json):
            asked.append(json["allowed_updates"]); s.stop_polling()
            return httpx.Response(200, json={"ok": True, "result": []})
    import unittest.mock as um
    for cb in (None, lambda *a: None):
        s._stop.clear()
        with um.patch("httpx.Client", Client):
            s._poll_loop(lambda m: None, cb)
    assert asked == [["message"], ["message", "callback_query"]]
