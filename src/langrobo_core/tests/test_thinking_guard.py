"""services/thinking_guard.py: cut a streamed reply stuck in hidden thinking, never a real one."""

import threading
import time
from types import SimpleNamespace

import pytest
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from langrobo_core.services.thinking_guard import ThinkingGuard, with_handler


class _Counter:
    """A fake /slots: decoded tokens grow by `step` per probe."""

    def __init__(self, step=20):
        self.n, self.step = 0, step

    def __call__(self, root, slot):
        self.n += self.step
        return self.n


def _guard(probe, limit=40):
    aborted = threading.Event()
    g = ThinkingGuard("http://x", 0, aborted.set, limit=limit, period_s=0.02, probe=probe)
    return g, aborted


def test_trips_when_tokens_are_decoded_but_nothing_arrives():
    g, aborted = _guard(_Counter())
    g.start()
    assert aborted.wait(1.0)
    assert g.tripped and g.decoded_at_trip >= 40
    g.stop()


def test_a_streamed_word_disarms_it():
    g, aborted = _guard(_Counter())
    g.on_llm_new_token("Hello")
    g.start()
    time.sleep(0.3)
    g.stop()
    assert not aborted.is_set() and not g.tripped


def test_a_tool_call_piece_disarms_it():
    g, aborted = _guard(_Counter())
    chunk = SimpleNamespace(message=SimpleNamespace(tool_call_chunks=[{"name": "set_timer"}]))
    g.on_llm_new_token("", chunk=chunk)          # tool deltas carry no text
    g.start()
    time.sleep(0.3)
    g.stop()
    assert not aborted.is_set()


def test_empty_reasoning_chunks_do_not_count_as_an_answer():
    g, aborted = _guard(_Counter())
    g.on_llm_new_token("", chunk=SimpleNamespace(message=SimpleNamespace(tool_call_chunks=[])))
    g.start()
    assert aborted.wait(1.0)
    g.stop()


def test_an_idle_or_unreadable_slot_never_trips():
    g, aborted = _guard(lambda root, slot: None)
    g.start()
    time.sleep(0.2)
    g.stop()
    assert not aborted.is_set()


def test_the_turns_own_callbacks_still_get_every_token():
    """with_config(callbacks=[guard]) must ADD to the turn's handlers (the speech
    stream), not replace them -- or the robot would go silent on every reply."""
    class Rec(BaseCallbackHandler):
        def __init__(self):
            self.tokens = []

        def on_llm_new_token(self, token, **kw):
            self.tokens.append(token)

    rec = Rec()
    g, _ = _guard(lambda r, s: None)
    model = GenericFakeChatModel(messages=iter([AIMessage(content="I am KINO")]))

    def node(msgs):                              # like a graph node: callbacks inherited
        return "".join(c.content for c in model.stream(msgs, config=with_handler(g)))

    out = RunnableLambda(node).invoke("hi", config={"callbacks": [rec]})
    assert out == "I am KINO"
    assert "".join(rec.tokens) == "I am KINO"    # the turn's handler (speech) still hears it
    assert g._answered.is_set()                  # and so does the guard


def test_with_handler_outside_any_run():
    g, _ = _guard(lambda r, s: None)
    assert with_handler(g)["callbacks"] == [g]


@pytest.mark.parametrize("agent", ["chat", "local_agent", "navigate"])
def test_guarded_request_is_byte_identical_to_the_cached_one(agent):
    """Same payload as factory.build_llm_call's get_llm(agent).bind_tools(tools):
    otherwise every guarded turn would miss the slot's prompt cache."""
    import httpx
    from langchain_core.messages import HumanMessage, SystemMessage
    from langrobo_core import registry
    from langrobo_core.services import llm as llm_module

    if agent not in registry.SPECS:
        pytest.skip(f"no {agent} agent")
    llm_module.configure("llamacpp", "default", "http://127.0.0.1:9/v1", "none", 6000,
                         {n: {"slot": i} for n, i in registry.SLOTS.items()}, streaming=True)
    tools = registry.SPECS[agent].tools
    msgs = [SystemMessage(content="sys"), HumanMessage(content="hello")]
    with httpx.Client() as c:
        a = llm_module.build_llm_with_client(agent, c).bind_tools(tools)
        b = llm_module.get_llm(agent).bind_tools(tools)
        pa = a.bound._get_request_payload(msgs, **a.kwargs)
        pb = b.bound._get_request_payload(msgs, **b.kwargs)
    assert pa == pb
