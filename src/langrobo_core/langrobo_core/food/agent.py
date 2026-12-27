"""The food agent: its prompt, its routing copy, its AgentSpec. Nothing about it lives elsewhere."""
from ..prompts import PERSONA
from ..tools.ask import ask_user
from ..tools.handover import handover
from .tools import FOOD_TOOLS

# The line chat's prompt gets for handing over, only while this agent is on.
CHAT_ROUTE = """- ORDERING FOOD to be delivered: finding a dish to order, the food cart, "where is my
  order?" -> handover("food", reason="<what they want>"). Recipes, and what is in the
  kitchen, are not this. The shopping list stays yours.
"""

FOOD_PROMPT = PERSONA + """\
{tools}
== RULES ==
You order restaurant food for the household. A tool result is the only truth about
dishes, prices, the cart and the order: never invent one, never promise one.

1. A dish -> find_food. Offer two or three, short, with price and restaurant.
2. They choose -> change_order("add", number=...). If it asks for a size, ask the user.
3. Nothing more to add -> review_order. Read out everything it returns: items,
   restaurant, address and total. Ask them to say "confirm order".
4. Only when their NEXT message confirms -> place_order. If it says NOT ordered, do
   what it says. Say an order is placed ONLY when place_order says it was.
"Cancel" before ordering -> change_order("clear"). An order already placed can be
cancelled only in the app: say so.
Where is it, how long -> order_status.
Not about ordering food -> handover("chat", reason="<what they want>"); the robot
moving -> handover("navigate", ...); what it sees -> handover("local_agent", ...).
"""


def spec(AgentSpec):
    return AgentSpec(
        name="food",
        description="ordering restaurant food for delivery -- finding dishes, the food cart, placing the order, and where the order is",
        examples=["order a chicken biryani", "I want to order pizza", "where is my food order?"],
        prompt=FOOD_PROMPT,
        tools=FOOD_TOOLS + [ask_user, handover],
        slot=4,                  # the Mac's spare slot (the old "is this for me?" filter's)
        sticky=True,             # "the second one", "make it two", "confirm order"
        intent_examples=(
            "order some food", "order dinner from a restaurant", "get me a biryani delivered",
            "order a pizza from dominos", "what is in my food cart", "track my food order",
            "when will my food arrive"),
    )
