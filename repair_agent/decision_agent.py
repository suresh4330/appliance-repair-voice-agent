"""Agent 3: build tomorrow's schedule after all calls are finished.

It reads the results from PostgreSQL, so it does not matter which process made the calls.
"""

import operator
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from psycopg_pool import ConnectionPool
from pymongo.database import Database

from repair_agent import bookings, calls, config, records


@dataclass
class DayServices:
    pool: ConnectionPool
    records: Database
    make_call: Callable[..., object] | None = None  # runs the call graph for one row of the calls table


class DayState(TypedDict, total=False):
    visit_date: str
    rounds: int
    decisions: Annotated[list[dict], operator.add]


Run = Runtime[DayServices]


def review_visits(state: DayState, runtime: Run) -> dict:
    """Part 1: one line per visit. A visit whose call gave no result goes to a human."""
    pool = runtime.context.pool
    for visit in bookings.visits_of_day(pool, state["visit_date"]):
        if visit["status"] == "booked":
            bookings.hand_to_human(pool, visit["id"], None, "The call did not give a result", our_failure=True)
    return {"decisions": visit_decisions(pool, state["visit_date"])}


def fill_free_slots(state: DayState, runtime: Run) -> dict:
    """Part 2: offer free slots to the waiting list, in order."""
    bookings.fill_free_slots(runtime.context.pool, state["visit_date"])
    return {"decisions": waiting_list_decisions(runtime.context.pool, state["visit_date"])}


def save_schedule(state: DayState, runtime: Run) -> None:
    """Part 3: the schedule itself is already in PostgreSQL. This saves the reasons in MongoDB."""
    services = runtime.context
    if not records.save_decisions(services.pool, services.records, state["decisions"]):
        calls.mark_day_records_missing(services.pool, state["visit_date"])


def build_decision_graph():
    graph = StateGraph(DayState, context_schema=DayServices)
    for node in (review_visits, fill_free_slots, save_schedule):
        graph.add_node(node)
    graph.add_edge(START, "review_visits")
    graph.add_edge("review_visits", "fill_free_slots")
    graph.add_edge("fill_free_slots", "save_schedule")
    graph.add_edge("save_schedule", END)
    return graph.compile(name="decision_agent")


# The lines below are always read from PostgreSQL. So they can be made again after a crash or a
# MongoDB failure, with the same IDs.


def visit_decisions(pool: ConnectionPool, visit_date: date | str) -> list[dict]:
    decisions = []
    for visit in bookings.visits_of_day(pool, visit_date):
        action, reason = "schedule", f"{visit['status_reason']}; {visit['technician']} at {visit['slot']}"
        if visit["status"] == "needs_human":
            place = f"{visit['slot']} is held" if visit["slot"] else "its slot is freed"
            action, reason = "hold_for_human", f"{visit['status_reason']}; {place}"
        elif visit["status"] == "cancelled":
            action, reason = "free_slot", visit["status_reason"]
        # sent_to_human marks the step that sent the case. For most cases that was the call, not this review.
        decisions.append(_decision(visit_date, f"visit-{visit['id']}", visit["customer"], action, reason, visit["id"],
                                   sent_to_human=visit["sent_by_decision_agent"]))
    return decisions


def waiting_list_decisions(pool: ConnectionPool, visit_date: date | str) -> list[dict]:
    return [
        _decision(visit_date, f"waiting-{row['id']}", row["customer"],
                  "fill_from_waiting_list" if row["status"] == "placed" else "keep_waiting",
                  row["reason"], row["visit_id"])
        for row in bookings.waiting_list(pool, visit_date)
    ]


def cutoff_decisions(pool: ConnectionPool, visit_date: date | str) -> list[dict]:
    return [
        _decision(visit_date, f"visit-{row['visit_id']}", row["customer"], "give_up_slot",
                  f"Slot {row['slot']} given up at the cut-off, no human had decided", row["visit_id"])
        for row in bookings.given_up_visits(pool, visit_date)
    ]


def _decision(visit_date, key: str, customer: str, action: str, reason: str, visit_id: int | None,
              sent_to_human: bool = False) -> dict:
    return {
        "_id": f"decision-{visit_date}-{key}-{action}", "visit_date": str(visit_date), "visit_id": visit_id,
        "customer": customer, "agent": "decision_agent", "action": action, "reason": reason,
        "sent_to_human": sent_to_human,
        "at": datetime.now(config.TIMEZONE).isoformat(timespec="seconds"),
    }
