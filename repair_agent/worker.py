"""A worker process: take a call from the queue, make it, repeat. Run several to handle more calls.

After the last call of a day, one worker also runs the decision agent, and later the cut-off.
"""

import os
import socket
import threading
from collections.abc import Callable
from datetime import datetime

from psycopg import OperationalError
from psycopg_pool import PoolTimeout

from repair_agent import calls, config
from repair_agent.app import App
from repair_agent.channel import NO_LINE, Channel
from repair_agent.leases import LeaseLost, hold
from repair_agent.logs import log

POLL_SECONDS = 0.5


def run_worker(app: App, channel_for: Callable[[dict], Channel], stop: threading.Event) -> None:
    """Work until `stop` is set. The call in progress is always finished first."""
    name = f"{socket.gethostname()}-{os.getpid()}"
    log("worker_started", worker=name)
    while not stop.is_set():
        try:
            worked = work_once(app, channel_for, datetime.now(config.TIMEZONE), name) or app.save_missing_records()
        except (OperationalError, PoolTimeout) as error:
            log("database_not_reachable", worker=name, error=type(error).__name__)
            worked = False
        if not worked:
            stop.wait(POLL_SECONDS)
    log("worker_stopped", worker=name)


def work_once(app: App, channel_for: Callable[[dict], Channel], now: datetime, name: str = "worker") -> bool:
    """Do one job, if there is one. `now` is only used for the cut-off time."""
    claimed = calls.claim_call(app.pool, name)
    if claimed:
        call, lease = claimed
        give_up = call["claims"] > 1 + config.MAX_TAKEOVERS

        def make_call(pool):
            return app.call(call, NO_LINE if give_up else channel_for(call), pool, give_up)

        _work(app, lease, call["id"], name, make_call)
        return True
    claimed = calls.claim_day(app.pool, now)
    if claimed:
        day, lease = claimed
        step = _decide if day["status"] == "deciding" else _cut_off
        _work(app, lease, f"{day['status']} {day['visit_date']}", name, lambda pool: step(app, day["visit_date"], pool))
        return True
    return False


def _decide(app: App, visit_date, pool) -> None:
    app.decide(visit_date, pool)
    calls.finish_day_step(pool, visit_date, "done")


def _cut_off(app: App, visit_date, pool) -> None:
    app.cut_off(visit_date, pool)
    calls.finish_day_step(pool, visit_date, "closed")


def _work(app: App, lease, job: str, name: str, do: Callable) -> None:
    log("job_started", job=job, worker=name)
    try:
        with hold(app.pool, lease, config.LEASE_SECONDS) as leased_pool:
            do(leased_pool)
        log("job_finished", job=job, worker=name)
    except LeaseLost:
        log("lease_lost", job=job, worker=name)  # another worker has it now, so there is nothing to do
    except Exception as error:
        # The lease is left to run out. Then a worker tries again from the last saved step.
        log("job_failed", job=job, worker=name, error=type(error).__name__)
