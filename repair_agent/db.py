"""PostgreSQL connection pool and the numbered SQL migrations."""

import time
from contextlib import contextmanager

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from repair_agent import config

_SETUP_LOCK = 1


def open_pool(url: str = config.POSTGRES_URL) -> ConnectionPool:
    # autocommit: each statement stands alone unless the code opens a transaction.
    # The LangGraph checkpointer needs both autocommit and dict rows.
    return ConnectionPool(
        url, min_size=1, max_size=10, open=True, timeout=10,
        kwargs={"autocommit": True, "row_factory": dict_row},
    )


def prepare(pool: ConnectionPool) -> None:
    """Create or update all tables. Safe when several workers start at the same moment."""
    with _one_at_a_time(pool):
        _migrate(pool)
        PostgresSaver(pool).setup()  # LangGraph makes its own tables; they are not in our SQL files


@contextmanager
def _one_at_a_time(pool: ConnectionPool):
    with pool.connection() as conn:
        # Try and sleep, do not wait inside PostgreSQL: LangGraph builds an index CONCURRENTLY,
        # and that would wait for us while we wait for it.
        while not conn.execute("SELECT pg_try_advisory_lock(%s) AS ok", (_SETUP_LOCK,)).fetchone()["ok"]:
            time.sleep(0.2)
        try:
            yield
        finally:
            conn.execute("SELECT pg_advisory_unlock(%s)", (_SETUP_LOCK,))


def _migrate(pool: ConnectionPool) -> None:
    """Run each migrations/NNN_name.sql file once, in order."""
    with pool.connection() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name text PRIMARY KEY)")
        done = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted((config.ROOT / "migrations").glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
