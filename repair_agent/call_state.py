"""The state of one phone call, and small helpers that the agents share."""

import operator
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, TypedDict

from langgraph.runtime import Runtime
from psycopg_pool import ConnectionPool
from pymongo.database import Database

from repair_agent import config
from repair_agent.channel import Channel
from repair_agent.faq import Faq
from repair_agent.llm import Model
from repair_agent.messages import text

# What a key press or silence means, in the same shape as the model's JSON.
NOTHING_SAID = {
    "danger": False, "do_not_call": False, "intent": "unclear", "question": None,
    "appliance_problem": None, "address_landmark": None, "preferred_slot": None, "slot_certainty": "none",
}


@dataclass
class CallServices:
    """What the nodes need to do their work. Passed at run time and never saved in the state."""

    pool: ConnectionPool
    records: Database
    model: Model
    faq: Faq
    channel: Channel


class CallState(TypedDict, total=False):
    """Plain JSON values only, because this is saved to PostgreSQL after every node."""

    call_id: str
    visit_id: int
    visit_date: str
    attempt: int
    customer: str
    language: str | None  # None until the customer has chosen one
    model: str
    first_slot: str | None  # the slot at the start of the call
    booked_slot: str | None  # the slot it has now

    turn: int  # how many replies we have had
    message: str  # what to say next
    asking: str  # what `message` asks for: language, menu, problem, landmark or slot
    tries: dict[str, int]  # how often each thing was asked
    reply: str | None
    reading: dict  # the last reply as JSON

    choice: str | None  # confirm or reschedule
    problem: str | None
    landmark: str | None
    agreed_slot: str | None
    suggested_slot: str | None
    offered_free_slots: bool
    away: bool  # said they will not be home in the booked slot

    handoff: dict | None  # reason, urgency, closing message, and if it is our failure
    outcome: str | None

    transcript: Annotated[list[dict], operator.add]
    extracted: Annotated[list[dict], operator.add]
    decisions: Annotated[list[dict], operator.add]


Run = Runtime[CallServices]


def first_state(call: dict, visit: dict, model: str) -> CallState:
    return {
        "call_id": call["id"], "visit_id": visit["id"], "visit_date": str(visit["visit_date"]),
        "attempt": call["attempt"], "customer": visit["customer"], "language": visit["language"],
        "model": model, "first_slot": visit["slot"], "booked_slot": visit["slot"],
        "turn": 0, "tries": {}, "choice": None, "problem": None, "landmark": None,
        "agreed_slot": None, "suggested_slot": None, "offered_free_slots": False, "away": False,
        "handoff": None, "outcome": None, "transcript": [], "extracted": [], "decisions": [],
    }


def decision(state: CallState, agent: str, action: str, reason: str, **extra) -> dict:
    """One line in the decision log. The ID is fixed, so repeating a node does not add a second line."""
    return {
        "_id": f"{state['call_id']}:{state['turn']}:{agent}:{action}",
        "call_id": state["call_id"], "visit_id": state["visit_id"], "visit_date": state["visit_date"],
        "agent": agent, "action": action, "reason": reason, "sent_to_human": False,
        "at": datetime.now(config.TIMEZONE).isoformat(timespec="seconds"), **extra,
    }


def handoff(
    reason: str, urgency: str = "normal", say: str | None = "human", our_failure: bool = False
) -> dict:
    return {"handoff": {"reason": reason, "urgency": urgency, "say": say, "our_failure": our_failure}}


def ask(state: CallState, item: str, key: str, **values) -> dict:
    """Prepare the next question and count it."""
    tries = {**state["tries"], item: state["tries"].get(item, 0) + 1}
    return {"message": text(key, state["language"], **values), "asking": item, "tries": tries}


def said(state: CallState, speaker: str, words: str | None) -> dict:
    return {"turn": state["turn"], "speaker": speaker, "text": words or "(silence)"}
