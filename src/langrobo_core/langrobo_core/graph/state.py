from typing import Annotated, Optional

from langgraph.graph import MessagesState
from langgraph.graph.ui import ui_message_reducer


class AgentState(MessagesState):
    # What the turn showed on the screen: LangGraph UI messages (screen/ui.py, push_ui_message).
    ui: Annotated[list, ui_message_reducer]
    active_agent: str
    agent_turn_visits: dict
    # How many times each agent NODE has executed this turn. Guards against an
    # agent looping on its own (non-handover) tools forever — that path never
    # reaches handle_handover, so agent_turn_visits alone can't catch it.
    agent_run_counts: dict
    always_speak: Optional[bool]
    # Turn identity — set per-turn by agent_node. Voice turns leave these unset
    # (no speaker recognition until P2) and act as the owner; Telegram turns
    # (Phase B) carry the allowlisted sender's name + role, which the
    # capability-gated tools enforce (services/permissions.py).
    channel: Optional[str]
    sender_name: Optional[str]
    sender_role: Optional[str]
    # services/jev.py (LANGROBO_JEV=on only): P(the user's words ask about
    # what the camera sees), read once at turn start. None = not asked.
    jev_vision: Optional[float]
    # utils/addressing.py: False = a voice turn NOT said to the robot (no name,
    # robot not just spoken). Side-effect tools refuse then. None = addressed.
    addressed: Optional[bool]

