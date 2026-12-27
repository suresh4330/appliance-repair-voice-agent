"""Load test: the same 500 customers with 1 worker process, and then with 3.

    python -m load_test.run             run the test
    python -m load_test.run --worker    one worker process (started by the test)

The model is fake and always takes the same time, so this measures the workers and the databases.
It uses its own databases, which are made at the start and dropped at the end.
"""

import os
import platform
import subprocess
import sys
import threading
import time

os.environ["LANGSMITH_TRACING"] = "false"
os.environ["LANGSMITH_TRACING_V2"] = "false"
os.environ["LANGCHAIN_TRACING_V2"] = "false"
os.environ["RETRY_DELAY_SECONDS"] = "2"

import psycopg  # noqa: E402
from psycopg.conninfo import make_conninfo  # noqa: E402

from load_test.dataset import CUSTOMERS, SEED, TECHNICIANS, WAITING, make_dataset  # noqa: E402
from repair_agent import bookings, calls, config, seed, worker  # noqa: E402
from repair_agent.app import App, open_app  # noqa: E402
from repair_agent.channel import ScriptedChannel  # noqa: E402
from tests.fakes import READINGS, FakeFaq, FakeModel  # noqa: E402

DATABASE = "repair_load_test"
POSTGRES_URL = make_conninfo(config.POSTGRES_URL, dbname=DATABASE)
MODEL_DELAY_SECONDS = 0.05


class SlowFakeModel(FakeModel):
    def read_reply(self, *args):
        time.sleep(MODEL_DELAY_SECONDS)
        return super().read_reply(*args)

    def match_question(self, *args):
        time.sleep(MODEL_DELAY_SECONDS)
        return super().match_question(*args)


def open_load_app() -> App:
    return open_app(SlowFakeModel(), FakeFaq(), postgres_url=POSTGRES_URL, mongo_db=DATABASE)


def run_as_worker() -> None:
    READINGS["11 am to 1 pm is fine"] = {"preferred_slot": "11-13", "slot_certainty": "exact"}
    app = open_load_app()
    _, replies = make_dataset()

    def channel_for(call: dict) -> ScriptedChannel:
        said = replies[call["visit_id"]]
        return ScriptedChannel(said or [], answers=said is not None, show=lambda line: None)

    print("READY", flush=True)
    worker.run_worker(app, channel_for, threading.Event())


def measure(app: App, workers: int) -> dict:
    """Load the data, start the workers, and time from the start of the day until the decision agent is done."""
    visit_date = config.tomorrow()
    data, _ = make_dataset()
    seed.load_data(app.pool, app.records, visit_date, data)
    load = os.getloadavg()[0]
    processes = [
        subprocess.Popen([sys.executable, "-m", "load_test.run", "--worker"], stdout=subprocess.PIPE, text=True)
        for _ in range(workers)
    ]
    try:
        for process in processes:
            assert process.stdout.readline().strip() == "READY"
        calls.start_day(app.pool, visit_date)
        while bookings.day_view(app.pool, visit_date)["status"] in ("calling", "deciding"):
            if any(process.poll() is not None for process in processes):
                raise RuntimeError("a worker stopped")
            time.sleep(0.2)
    finally:
        for process in processes:
            process.terminate()
            process.wait()
    return results(app, workers) | {"load": load}


def results(app: App, workers: int) -> dict:
    """Everything is read from the data, not from what the workers report."""
    checks = {
        "calls made": "SELECT count(*) AS n FROM calls",
        "customers with exactly one final outcome": """
            SELECT count(*) AS n FROM (SELECT visit_id FROM calls WHERE status = 'done' AND outcome <> 'no_answer'
                                       GROUP BY visit_id HAVING count(*) = 1) one_outcome""",
        "calls left queued or running": "SELECT count(*) AS n FROM calls WHERE status IN ('queued', 'running')",
        "calls taken over": "SELECT count(*) AS n FROM calls WHERE claims > 1",
        "technician slots used twice": """
            SELECT count(*) AS n FROM (SELECT 1 FROM slot_bookings WHERE active
                                       GROUP BY technician_id, visit_date, slot HAVING count(*) > 1) twice""",
        "visits with two slots": """
            SELECT count(*) AS n FROM (SELECT 1 FROM slot_bookings WHERE active
                                       GROUP BY visit_id HAVING count(*) > 1) twice""",
        "customers whose visit status matches their call": """
            SELECT count(*) AS n FROM calls k JOIN visits v ON v.id = k.visit_id
            WHERE k.outcome <> 'no_answer'
              AND v.status = CASE k.outcome WHEN 'failed' THEN 'needs_human' ELSE k.outcome END""",
        "visits still without a decision": "SELECT count(*) AS n FROM visits WHERE status = 'booked'",
        "waiting customers placed": "SELECT count(*) AS n FROM waiting_list WHERE status = 'placed'",
    }
    with app.pool.connection() as conn:
        found = {name: conn.execute(sql).fetchone()["n"] for name, sql in checks.items()}
        times = conn.execute(
            """SELECT extract(epoch FROM max(k.ended_at) - min(d.started_at))::float AS calls,
                      extract(epoch FROM min(d.decided_at) - min(d.started_at))::float AS total
               FROM calls k, call_days d"""
        ).fetchone()
        found["outcomes"] = {row["outcome"]: row["n"] for row in conn.execute(
            "SELECT outcome, count(*) AS n FROM calls GROUP BY outcome ORDER BY outcome")}
        found["calls per worker"] = [row["n"] for row in conn.execute(
            "SELECT count(*) AS n FROM calls GROUP BY worker ORDER BY n")]
        postgres = {row["id"]: row["outcome"] for row in conn.execute("SELECT id, outcome FROM calls")}
    mongodb = {call["_id"]: call["outcome"] for call in app.records.call_records.find({}, {"outcome": 1})}
    found["calls with the same outcome in both databases"] = len(postgres.items() & mongodb.items())
    return {"workers": workers, "seconds": times["calls"], "total": times["total"],
            "rate": found["calls made"] / times["calls"], "found": found}


def report(runs: list[dict]) -> None:
    one, three = runs
    print("Load test")
    print("This measures the workers and the databases. It does not measure the real model.\n")
    print(f"Machine: {platform.system()} {platform.machine()}, {os.cpu_count()} CPU cores. "
          "Workers run on the machine, databases in Docker on the same machine.")
    print(f"Settings: {CUSTOMERS} customers, {TECHNICIANS} technicians, {WAITING} on the waiting list, seed {SEED}, "
          f"fake model with a fixed delay of {MODEL_DELAY_SECONDS * 1000:.0f} ms per model call.\n")
    for run in runs:
        print(f"{run['workers']} worker(s): {run['seconds']:.1f} s for all calls, {run['rate']:.1f} calls per second. "
              f"With the decision agent: {run['total']:.1f} s. Machine load before the run: {run['load']:.1f}.")
    print(f"Speed-up with 3 workers: {one['seconds'] / three['seconds']:.2f} times (3.00 would be perfect).\n")
    print(f"{'Checked in the data afterwards':<48}{'1 worker':>10}{'3 workers':>11}")
    for name in one["found"]:
        if name not in ("outcomes", "calls per worker"):
            print(f"{name:<48}{one['found'][name]:>10}{three['found'][name]:>11}")
    for run in runs:
        print(f"\n{run['workers']} worker(s), outcomes: {run['found']['outcomes']}")
        print(f"{run['workers']} worker(s), calls per worker: {run['found']['calls per worker']}")


def failed_checks(run: dict) -> list[str]:
    """The names of the checks that are not as they must be."""
    found = run["found"]
    must_be = {
        "customers with exactly one final outcome": CUSTOMERS,
        "customers whose visit status matches their call": CUSTOMERS, "calls left queued or running": 0,
        "technician slots used twice": 0, "visits with two slots": 0, "visits still without a decision": 0,
        "calls with the same outcome in both databases": found["calls made"],
    }
    return [f"{run['workers']} worker(s): {name} is {found[name]}, not {value}"
            for name, value in must_be.items() if found[name] != value]


def main() -> None:
    with psycopg.connect(config.POSTGRES_URL, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)")
        conn.execute(f"CREATE DATABASE {DATABASE}")
        app = open_load_app()
        try:
            runs = [measure(app, workers) for workers in (1, 3)]
            report(runs)
        finally:
            app.pool.close()
            conn.execute(f"DROP DATABASE {DATABASE} WITH (FORCE)")
            app.records.client.drop_database(DATABASE)
    problems = failed_checks(runs[0]) + failed_checks(runs[1])
    print("\nAll checks passed." if not problems else "\nFAILED: " + "; ".join(problems))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    run_as_worker() if "--worker" in sys.argv else main()
