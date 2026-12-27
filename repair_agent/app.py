"""Builds the pieces and connects them. The command line, the workers and the API all start here."""

from dataclasses import dataclass
from datetime import date

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg_pool import ConnectionPool
from pymongo.database import Database

from repair_agent import bookings, calls, config, db, records, seed
from repair_agent.call_graph import build_call_graph
from repair_agent.call_state import CallServices
from repair_agent.channel import NO_LINE, Channel
from repair_agent.day_graph import build_day_graph
from repair_agent.decision_agent import (
    DayServices,
    build_decision_graph,
    cutoff_decisions,
    visit_decisions,
    waiting_list_decisions,
)
from repair_agent.errors import BadRequest
from repair_agent.llm import Model
from repair_agent.run_call import run_call


@dataclass
class App:
    """`pool` arguments below are for workers, which pass a pool that checks their lease."""

    pool: ConnectionPool
    records: Database
    model: Model | None
    faq: object

    def reset(self) -> date:
        """Fresh mock data for tomorrow."""
        visit_date = config.tomorrow()
        seed.load_mock_data(self.pool, self.records, visit_date)
        return visit_date

    def call(
        self, call: dict, channel: Channel, pool: ConnectionPool | None = None, give_up: bool = False
    ) -> dict:
        pool = pool or self.pool
        graph = build_call_graph(PostgresSaver(pool))
        return run_call(graph, CallServices(pool, self.records, self.model, self.faq, channel), call, give_up)

    def call_visit(self, visit_id: int, visit_date: date, channel: Channel, attempt: int = 1) -> dict:
        call_id = calls.queue_call(self.pool, visit_id, visit_date, attempt)
        return self.call({"id": call_id, "visit_id": visit_id, "attempt": attempt}, channel)

    def run_day(self, visit_date: date, channel_for) -> dict:
        """The whole day in this process. `channel_for(call)` gives the channel to that customer."""

        def make_call(call: dict, give_up: bool = False) -> dict:
            return self.call(call, NO_LINE if give_up else channel_for(call), give_up=give_up)

        services = DayServices(self.pool, self.records, make_call)
        return build_day_graph().invoke({"visit_date": str(visit_date), "decisions": []}, context=services)

    def decide(self, visit_date: date, pool: ConnectionPool | None = None) -> dict:
        """Only the decision agent, for a day whose calls were made by workers."""
        services = DayServices(pool or self.pool, self.records)
        return build_decision_graph().invoke({"visit_date": str(visit_date), "decisions": []}, context=services)

    def cut_off(self, visit_date: date, pool: ConnectionPool | None = None) -> dict:
        """Give up the slots that still wait for a human, and offer them to the waiting list."""
        pool = pool or self.pool
        result = bookings.give_up_held_slots(pool, visit_date)
        self._save_decisions(pool, visit_date, cutoff_decisions(pool, visit_date))
        return result

    def close_case(self, case_id: str, action: str, slot: str | None = None) -> list[dict]:
        """A person closes a case. Returns what happened on the waiting list, if a slot became free."""
        case = bookings.get_case(self.pool, case_id)
        if (case["kind"] == "question") != (action == "answered"):
            raise BadRequest(f"A {case['kind']} case cannot be closed with '{action}'.")
        if slot and action != "confirm":
            raise BadRequest("A slot can only be given with 'confirm'.")
        if action == "confirm":
            results = bookings.confirm_case(self.pool, case_id, slot)
        elif action == "release":
            results = bookings.release_case(self.pool, case_id)
        else:
            results = bookings.answer_case(self.pool, case_id)
        if results:
            self._save_decisions(self.pool, self.visit(case["visit_id"])["visit_date"], [])
        return results

    def _save_decisions(self, pool: ConnectionPool, visit_date: date, decisions: list[dict]) -> None:
        """Save these lines and the waiting list lines in MongoDB, or mark the day so it is done later."""
        if not records.save_decisions(pool, self.records, decisions + waiting_list_decisions(pool, visit_date)):
            calls.mark_day_records_missing(pool, visit_date)

    def save_missing_records(self) -> bool:
        """Copy one call or day that MongoDB missed. False if there is none, or MongoDB is still down."""
        graph = build_call_graph(PostgresSaver(self.pool))

        def save_call(call_id: str) -> bool:
            state = graph.get_state({"configurable": {"thread_id": call_id}}).values
            return records.save_call(self.pool, self.records, state)

        return (calls.save_one_missing(self.pool, "calls", "id", "status = 'done'", save_call)
                or calls.save_one_missing(self.pool, "call_days", "visit_date", "status IN ('done', 'closed')",
                                          self.save_day_decisions))

    def save_day_decisions(self, visit_date: date) -> bool:
        """Copy all decision lines of a day again."""
        lines = (visit_decisions(self.pool, visit_date) + waiting_list_decisions(self.pool, visit_date)
                 + cutoff_decisions(self.pool, visit_date))
        return records.save_decisions(self.pool, self.records, lines)

    def visit(self, visit_id: int) -> dict:
        return bookings.get_visit(self.pool, visit_id)


def open_app(
    model: Model | None = None, faq=None, postgres_url: str = config.POSTGRES_URL, mongo_db: str = config.MONGO_DB
) -> App:
    pool = db.open_pool(postgres_url)
    db.prepare(pool)
    return App(pool, records.open_records(mongo_db), model, faq)
