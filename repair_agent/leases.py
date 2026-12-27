"""Leases: only one worker at a time may work on a job, and a late worker cannot change anything.

A worker that claims a job gets a random token and a time limit, which it renews while it works.
If the worker dies, the limit passes and another worker claims the job, with a new token.
The old worker may still be running, only slowly. So every database use first checks the token,
in the same transaction as the change. With an old token, the change is refused.
"""

import threading
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from psycopg_pool import ConnectionPool

from repair_agent.logs import log


class LeaseLost(Exception):
    """Another worker has taken over this job."""


@dataclass(frozen=True)
class Lease:
    table: Literal["calls", "call_days"]
    key: Literal["id", "visit_date"]
    value: object
    token: UUID


class LeasedPool(ConnectionPool):
    """Stands in for the normal pool while a worker holds a lease.

    It is a ConnectionPool so that the LangGraph checkpointer accepts it too, but it opens no
    connections of its own. It borrows from the real pool.
    """

    def __init__(self, pool: ConnectionPool, lease: Lease):
        super().__init__(min_size=0, max_size=1, open=False)
        self._real_pool = pool
        self._lease = lease

    @contextmanager
    def connection(self, timeout: float | None = None):
        lease = self._lease
        with self._real_pool.connection(timeout) as conn, conn.transaction():
            # FOR UPDATE keeps the job from being claimed again until this transaction ends.
            held = conn.execute(
                f"SELECT 1 FROM {lease.table} WHERE {lease.key} = %s AND lease_token = %s FOR UPDATE",
                (lease.value, lease.token),
            ).fetchone()
            if not held:
                raise LeaseLost(str(lease.value))
            yield conn


@contextmanager
def hold(pool: ConnectionPool, lease: Lease, seconds: float):
    """Renew the lease in the background, and give the caller a pool that is safe to use."""
    stop = threading.Event()

    def renew():
        while not stop.wait(seconds / 3):
            try:
                with pool.connection() as conn:
                    conn.execute(
                        f"UPDATE {lease.table} SET lease_until = now() + make_interval(secs => %s) "
                        f"WHERE {lease.key} = %s AND lease_token = %s",
                        (seconds, lease.value, lease.token),
                    )
            except Exception as error:
                # Try again next time. If it keeps failing, the lease runs out, which is safe.
                log("lease_not_renewed", job=lease.value, error=type(error).__name__)

    thread = threading.Thread(target=renew, daemon=True)
    thread.start()
    try:
        yield LeasedPool(pool, lease)
    finally:
        stop.set()
        thread.join()
