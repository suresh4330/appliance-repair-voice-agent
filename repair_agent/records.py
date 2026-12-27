"""MongoDB: one document per call, and one per agent decision.

Every write is an upsert on a fixed _id, so repeating it never creates a second document.
Bookings do not depend on MongoDB. If it is down, the functions here return False, and the
caller marks the call or the day so that the copy is saved later.
"""

from psycopg_pool import ConnectionPool
from pymongo import MongoClient, ReplaceOne
from pymongo.database import Database
from pymongo.errors import PyMongoError

from repair_agent import config
from repair_agent.logs import log


def open_records(name: str = config.MONGO_DB) -> Database:
    return MongoClient(config.MONGO_URL, serverSelectionTimeoutMS=3000)[name]


def save_call(pool: ConnectionPool, records: Database, state: dict) -> bool:
    """Save one call from its LangGraph state."""
    call = {
        "_id": state["call_id"], "visit_id": state["visit_id"], "visit_date": state["visit_date"],
        "attempt": state["attempt"], "language": state["language"], "model": state["model"],
        "outcome": state["outcome"], "transcript": state["transcript"], "extracted": state["extracted"],
        "details": {"appliance_problem": state["problem"], "address_landmark": state["landmark"],
                    "preferred_slot": state["agreed_slot"]},
    }
    return _save(pool, records, [call], state["decisions"])


def save_decisions(pool: ConnectionPool, records: Database, decisions: list[dict]) -> bool:
    return _save(pool, records, [], decisions)


def _save(pool: ConnectionPool, records: Database, call_records: list[dict], decisions: list[dict]) -> bool:
    try:
        # MongoDB cannot check a worker's lease. Holding this connection keeps the lease checked and
        # locked in PostgreSQL while we write, so a late worker cannot replace a newer document.
        with pool.connection():
            for collection, documents in ((records.call_records, call_records), (records.decision_logs, decisions)):
                if documents:
                    collection.bulk_write([ReplaceOne({"_id": d["_id"]}, d, upsert=True) for d in documents])
        return True
    except PyMongoError as error:
        log("records_not_saved", error=type(error).__name__)
        return False
