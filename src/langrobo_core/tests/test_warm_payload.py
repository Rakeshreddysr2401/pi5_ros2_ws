"""The background cache warm (agent_node._warm_cache) sends through its own abortable client
(llm.build_llm_with_client). It only warms anything if its request is byte-identical to the
real turn's: same prompt, tools, slot pin (2026-11-29)."""

import json

import httpx
import pytest
from langchain_core.messages import HumanMessage

from langrobo_core import registry
from langrobo_core.services import llm


def _payload(bound, msgs):
    return json.dumps(bound.bound._get_request_payload(msgs, **bound.kwargs),
                      sort_keys=True, default=str)


@pytest.mark.parametrize("agent", list(registry.SPECS))
def test_warm_request_equals_the_real_one(agent):
    llm.configure("llamacpp", "default", "http://127.0.0.1:9/v1", "none", 6000,
                  {n: {"slot": i} for n, i in registry.SLOTS.items()}, streaming=True)
    from langrobo_core.agents import BUILD_LLM_CALLS
    if agent not in BUILD_LLM_CALLS:
        pytest.skip(f"{agent} has no build_llm_call")
    real, msgs = BUILD_LLM_CALLS[agent]([HumanMessage(content="(warmup)")])
    with httpx.Client() as c:
        ours = llm.build_llm_with_client(agent, c).bind_tools(registry.SPECS[agent].tools)
        assert _payload(ours, msgs) == _payload(real, msgs)
        assert ours.bound.extra_body == real.bound.extra_body      # id_slot pin
