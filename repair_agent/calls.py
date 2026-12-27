"""Call attempts and customer responses in PostgreSQL.

The calls table is also the queue: a 'queued' row is a call that still has to be made.
"""

from collections.abc import Callable
from datetime import date, datetime

from psycopg import Connection
from psycopg_pool import ConnectionPool

from repair_agent import config
from repair_agent.errors import NotFound
from repair_agent.leases import Lease

MAX_ATTEMPTS = 2


def call_id_for(visit_id: int, visit_date: date, attempt: int) -> str:
    """The same attempt always gets the same ID. A second call is a new attempt, so a new ID."""
    return f"call-{visit_date}-v{visit_id}-a{attempt}"


def queue_first_calls(pool: ConnectionPool, visit_date: date) -> None:
    with pool.connection() as conn:
        visits = conn.execute(
            "SELECT id FROM visits WHERE visit_date = %s AND status = 'booked' ORDER BY id", (visit_date,)
        ).fetchall()
    for visit in visits:
        queue_call(pool, visit["id"], visit_date, attempt=1)


def queue_call(pool: ConnectionPool, visit_id: int, visit_date: date, attempt: int) -> str:
    call_id = call_id_for(visit_id, visit_date, attempt)
    with pool.connection() as conn:
        conn.execute(
            "INSERT INTO calls (id, visit_id, attempt) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (call_id, visit_id, attempt),
        )
    return call_id


def save_no_answer(pool: ConnectionPool, call_id: str, visit_id: int, visit_date: date, attempt: int) -> None:
    """Save "no answer" and queue the next try, together. Repeating it changes nothing.

    The delay is for workers. `make day` makes second calls after its first round instead.
    """
    with pool.connection() as conn, conn.transaction():
        _save_response(conn, call_id, 0, "no_answer", None)
        if attempt < MAX_ATTEMPTS:
            conn.execute(
                """INSERT INTO calls (id, visit_id, attempt, run_after)
                   VALUES (%s, %s, %s, now() + make_interval(secs => %s)) ON CONFLICT DO NOTHING""",
                (call_id_for(visit_id, visit_date, attempt + 1), visit_id, attempt + 1, config.RETRY_DELAY_SECONDS),
            )


def unfinished_calls(pool: ConnectionPool, visit_date: date) -> list[dict]:
    """Queued calls, plus calls that started but never finished."""
    with pool.connection() as conn:
        return conn.execute(
            """SELECT k.id, k.visit_id, k.attempt FROM calls k JOIN visits v ON v.id = k.visit_id
               WHERE v.visit_date = %s AND k.status IN ('queued', 'running')
               ORDER BY k.attempt, k.visit_id""",
            (visit_date,),
        ).fetchall()


def start_call(pool: ConnectionPool, call_id: str) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE calls SET status = 'running' WHERE id = %s AND status = 'queued'", (call_id,))


def record_outcome(pool: ConnectionPool, call_id: str, outcome: str) -> None:
    with pool.connection() as conn:
        conn.execute(
            "UPDATE calls SET outcome = %s, ended_at = coalesce(ended_at, now()) WHERE id = %s", (outcome, call_id)
        )


def complete_call(pool: ConnectionPool, call_id: str) -> None:
    """Take the call off the queue. Done last."""
    with pool.connection() as conn:
        conn.execute(
            "UPDATE calls SET status = 'done', lease_token = NULL, lease_until = NULL WHERE id = %s", (call_id,)
        )


def saved_response(pool: ConnectionPool, call_id: str, turn: int) -> dict | None:
    with pool.connection() as conn:
        return conn.execute(
            "SELECT reply FROM call_responses WHERE call_id = %s AND turn = %s", (call_id, turn)
        ).fetchone()


def save_response(pool: ConnectionPool, call_id: str, turn: int, kind: str, reply: str | None) -> None:
    with pool.connection() as conn:
        _save_response(conn, call_id, turn, kind, reply)


def _save_response(conn: Connection, call_id: str, turn: int, kind: str, reply: str | None) -> None:
    conn.execute(
        """INSERT INTO call_responses (id, call_id, turn, kind, reply)
           VALUES (%s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING""",
        (f"{call_id}:{turn}", call_id, turn, kind, reply),
    )


def last_words(pool: ConnectionPool, call_id: str) -> str:
    """The last thing the customer said in this call, or an empty text."""
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT reply FROM call_responses WHERE call_id = %s AND kind = 'speech' ORDER BY turn DESC LIMIT 1",
            (call_id,),
        ).fetchone()
    return row["reply"] if row else ""


def save_language(pool: ConnectionPool, visit_id: int, language: str) -> None:
    """Remember the language the customer chose, so that the next call does not ask again."""
    with pool.connection() as conn:
        conn.execute(
            "UPDATE customers SET language = %s WHERE id = (SELECT customer_id FROM visits WHERE id = %s)",
            (language, visit_id),
        )


def set_do_not_call(pool: ConnectionPool, visit_id: int) -> None:
    """Save the flag and cancel every call still waiting for this customer, in one step."""
    with pool.connection() as conn, conn.transaction():
        customer_id = conn.execute(
            """UPDATE customers SET do_not_call = true
               WHERE id = (SELECT customer_id FROM visits WHERE id = %s) RETURNING id""",
            (visit_id,),
        ).fetchone()["id"]
        conn.execute(
            """UPDATE calls SET status = 'cancelled', outcome = 'do_not_call'
               WHERE status = 'queued' AND visit_id IN (SELECT id FROM visits WHERE customer_id = %s)""",
            (customer_id,),
        )


# --- For the workers ---------------------------------------------------------------------------


def start_day(pool: ConnectionPool, visit_date: date) -> dict:
    """Queue the day's calls for the workers. Starting the same day again changes nothing."""
    with pool.connection() as conn, conn.transaction():
        # One transaction: a worker must never see a started day without its calls.
        started = conn.execute(
            "INSERT INTO call_days (visit_date, cutoff_at) VALUES (%s, %s) ON CONFLICT DO NOTHING RETURNING 1",
            (visit_date, config.cutoff_for(visit_date)),
        ).fetchone()
        if started:
            visits = conn.execute(
                "SELECT id FROM visits WHERE visit_date = %s AND status = 'booked' ORDER BY id", (visit_date,)
            ).fetchall()
            if not visits:
                raise NotFound(f"There are no visits to call for on {visit_date}.")
            # A terminal run that was stopped leaves calls "running" with no lease. Queue them again.
            conn.execute(
                """UPDATE calls SET status = 'queued' WHERE status = 'running' AND lease_token IS NULL
                   AND visit_id IN (SELECT id FROM visits WHERE visit_date = %s)""",
                (visit_date,),
            )
            with conn.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO calls (id, visit_id, attempt) VALUES (%s, %s, 1) ON CONFLICT DO NOTHING",
                    [(call_id_for(visit["id"], visit_date, 1), visit["id"]) for visit in visits],
                )
        day = conn.execute(
            """SELECT d.visit_date, d.status, count(k.id) AS calls
               FROM call_days d JOIN visits v ON v.visit_date = d.visit_date LEFT JOIN calls k ON k.visit_id = v.id
               WHERE d.visit_date = %s GROUP BY d.visit_date""",
            (visit_date,),
        ).fetchone()
    return {**day, "started_now": bool(started)}


def claim_call(pool: ConnectionPool, worker: str) -> tuple[dict, Lease] | None:
    """Take one call whose time has come, or one whose worker stopped renewing its lease.

    SKIP LOCKED makes workers pass over a row that another worker is taking at this moment.
    """
    with pool.connection() as conn:
        call = conn.execute(
            """UPDATE calls SET status = 'running', worker = %s, claims = claims + 1,
                      lease_token = gen_random_uuid(), lease_until = now() + make_interval(secs => %s)
               WHERE id = (SELECT k.id FROM calls k
                           JOIN visits v ON v.id = k.visit_id
                           JOIN call_days d ON d.visit_date = v.visit_date
                           WHERE d.status = 'calling'
                             AND ((k.status = 'queued' AND k.run_after <= now())
                                  OR (k.status = 'running' AND k.lease_until < now()))
                             AND NOT EXISTS (SELECT 1 FROM calls earlier  -- first finish the first try
                                             WHERE earlier.visit_id = k.visit_id AND earlier.attempt < k.attempt
                                               AND earlier.status IN ('queued', 'running'))
                           ORDER BY k.run_after, k.visit_id
                           LIMIT 1 FOR UPDATE OF k SKIP LOCKED)
               RETURNING id, visit_id, attempt, claims, lease_token""",
            (worker, config.LEASE_SECONDS),
        ).fetchone()
    return (call, Lease("calls", "id", call["id"], call["lease_token"])) if call else None


def claim_day(pool: ConnectionPool, now: datetime) -> tuple[dict, Lease] | None:
    """Take the next step of a day: the decision agent after the last call, or the cut-off at its time.

    Changing the status in one statement means that only one worker gets each step.
    """
    with pool.connection() as conn:
        day = conn.execute(
            """UPDATE call_days
               SET status = CASE WHEN status IN ('calling', 'deciding') THEN 'deciding' ELSE 'cutting_off' END,
                   lease_token = gen_random_uuid(), lease_until = now() + make_interval(secs => %(lease)s)
               WHERE visit_date = (
                   SELECT d.visit_date FROM call_days d
                   WHERE (d.status = 'calling' AND NOT EXISTS (
                             SELECT 1 FROM calls k JOIN visits v ON v.id = k.visit_id
                             WHERE v.visit_date = d.visit_date AND k.status IN ('queued', 'running')))
                      OR (d.status = 'done' AND d.cutoff_at <= %(now)s)
                      OR (d.status IN ('deciding', 'cutting_off') AND d.lease_until < now())
                   ORDER BY d.visit_date LIMIT 1 FOR UPDATE SKIP LOCKED)
               RETURNING visit_date, status, lease_token""",
            {"lease": config.LEASE_SECONDS, "now": now},
        ).fetchone()
    return (day, Lease("call_days", "visit_date", day["visit_date"], day["lease_token"])) if day else None


def finish_day_step(pool: ConnectionPool, visit_date: date, status: str) -> None:
    """`done` after the decision agent, `closed` after the cut-off."""
    with pool.connection() as conn:
        conn.execute(
            """UPDATE call_days SET status = %s, decided_at = coalesce(decided_at, now()),
                      lease_token = NULL, lease_until = NULL WHERE visit_date = %s""",
            (status, visit_date),
        )


# --- Copies that MongoDB missed ----------------------------------------------------------------


def mark_records_missing(pool: ConnectionPool, call_id: str) -> None:
    with pool.connection() as conn:
        conn.execute("UPDATE calls SET records_missing = true WHERE id = %s", (call_id,))


def mark_day_records_missing(pool: ConnectionPool, visit_date: date | str) -> None:
    """Does nothing for `make day`, which has no row here. `make save-records` covers that day."""
    with pool.connection() as conn:
        conn.execute("UPDATE call_days SET records_missing = true WHERE visit_date = %s", (visit_date,))


def save_one_missing(pool: ConnectionPool, table: str, key: str, done: str, save: Callable[[object], bool]) -> bool:
    """Find one marked row, call `save` with its key, and clear the mark if that worked.

    The row stays locked meanwhile, so two workers do not save the same one.
    """
    with pool.connection() as conn, conn.transaction():
        row = conn.execute(
            f"SELECT {key} FROM {table} WHERE records_missing AND {done} LIMIT 1 FOR UPDATE SKIP LOCKED"
        ).fetchone()
        if row is None or not save(row[key]):
            return False
        conn.execute(f"UPDATE {table} SET records_missing = false WHERE {key} = %s", (row[key],))
        return True
