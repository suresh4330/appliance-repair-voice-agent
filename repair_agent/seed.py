"""Load the mock data. This deletes everything in the project's databases first."""

import json
from datetime import date

from psycopg_pool import ConnectionPool
from pymongo.database import Database

from repair_agent import config
from repair_agent.errors import Conflict

# This computer, or the service names in compose.yaml.
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "postgres", "mongo"}


def load_mock_data(pool: ConnectionPool, records: Database, visit_date: date) -> None:
    data = json.loads((config.ROOT / "data" / "mock_data.json").read_text(encoding="utf-8"))
    load_data(pool, records, visit_date, data)


def load_data(pool: ConnectionPool, records: Database, visit_date: date, data: dict) -> None:
    with pool.connection() as conn, conn.transaction():
        for host in (conn.info.host, records.client.address[0]):
            if host not in LOCAL_HOSTS:
                raise Conflict(f"Nothing was erased: the database on '{host}' is not on this computer.")
        conn.execute(
            """TRUNCATE customers, technicians, visits, slot_bookings, waiting_list, calls, call_responses,
                        call_days, human_cases, checkpoints, checkpoint_blobs, checkpoint_writes RESTART IDENTITY"""
        )
        for row in data["technicians"]:
            conn.execute("INSERT INTO technicians (id, name) VALUES (%(id)s, %(name)s)", row)
        for row in data["customers"]:
            conn.execute(
                "INSERT INTO customers (id, name, phone, language) VALUES (%(id)s, %(name)s, %(phone)s, %(language)s)",
                row,
            )
        for row in data["visits"]:
            row = {**row, "visit_date": visit_date}
            conn.execute(
                """INSERT INTO visits (id, customer_id, visit_date, appliance)
                   VALUES (%(id)s, %(customer_id)s, %(visit_date)s, %(appliance)s)""", row,
            )
            conn.execute(
                """INSERT INTO slot_bookings (visit_id, technician_id, visit_date, slot)
                   VALUES (%(id)s, %(technician_id)s, %(visit_date)s, %(slot)s)""", row,
            )
        # New visits for waiting customers continue after the mock IDs.
        conn.execute("SELECT setval(pg_get_serial_sequence('visits', 'id'), (SELECT max(id) FROM visits))")
        for row in data["waiting_list"]:
            conn.execute(
                """INSERT INTO waiting_list (id, customer_id, visit_date, position, accepted_slots,
                                             appliance, problem, landmark)
                   VALUES (%(id)s, %(customer_id)s, %(visit_date)s, %(position)s, %(accepted_slots)s,
                           %(appliance)s, %(problem)s, %(landmark)s)""",
                {**row, "visit_date": visit_date},
            )
    records.call_records.delete_many({})
    records.decision_logs.delete_many({})


def forget_language(pool: ConnectionPool, visit_id: int) -> None:
    """For the demo and the tests: as if this customer had never chosen a language."""
    with pool.connection() as conn:
        conn.execute(
            "UPDATE customers SET language = NULL WHERE id = (SELECT customer_id FROM visits WHERE id = %s)",
            (visit_id,),
        )


def load_conversations() -> list[dict]:
    return json.loads((config.ROOT / "data" / "conversations.json").read_text(encoding="utf-8"))
