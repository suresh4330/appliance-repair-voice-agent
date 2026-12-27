"""Workers: one worker per call, takeover after a crash, and late workers that must change nothing."""

import os
import subprocess
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from repair_agent import bookings, calls, config, records, worker
from repair_agent.leases import LeaseLost, hold


@pytest.fixture(autouse=True)
def short_times(monkeypatch):
    monkeypatch.setattr(config, "LEASE_SECONDS", 1.5)
    monkeypatch.setattr(config, "RETRY_DELAY_SECONDS", 0.3)
    monkeypatch.setattr(worker, "POLL_SECONDS", 0.05)
    # The cut-off has its own tests. Here it is far away, so these tests also pass in the evening.
    monkeypatch.setattr(config, "cutoff_for", lambda visit_date: datetime.now(config.TIMEZONE) + timedelta(days=9))


def run_until(app, channel_for, status, workers=1, seconds=30):
    """Run workers in threads until the day has this status."""
    stop, deadline = threading.Event(), time.monotonic() + seconds
    with ThreadPoolExecutor(workers) as pool:
        running = [pool.submit(worker.run_worker, app, channel_for, stop) for _ in range(workers)]
        while bookings.day_view(app.pool, app.visit_date)["status"] != status and time.monotonic() < deadline:
            time.sleep(0.05)
        stop.set()
    [thread.result() for thread in running]  # raises if a worker failed
    assert bookings.day_view(app.pool, app.visit_date)["status"] == status


def day_decisions(app) -> list[tuple]:
    lines = app.records.decision_logs.find({"agent": "decision_agent"}).sort("_id")
    return [(line["customer"], line["action"], line["reason"]) for line in lines]


def everything_saved(app) -> dict:
    """All rows and documents that a call can change, to compare before and after."""
    tables = ("visits", "slot_bookings", "waiting_list", "calls", "call_responses", "human_cases", "customers",
              "checkpoints")
    with app.pool.connection() as conn:
        saved = {table: sorted(map(str, conn.execute(f"SELECT * FROM {table}").fetchall())) for table in tables}
    for name in ("call_records", "decision_logs"):
        saved[name] = list(app.records[name].find().sort("_id"))
    return saved


def expire_leases(app):
    with app.pool.connection() as conn:
        conn.execute("UPDATE calls SET lease_until = now() - interval '1 second' WHERE status = 'running'")


def test_starting_a_day_twice_makes_no_extra_calls(app, one):
    first, second = calls.start_day(app.pool, app.visit_date), calls.start_day(app.pool, app.visit_date)
    assert (first["started_now"], second["started_now"]) == (True, False)
    assert first["calls"] == second["calls"] == one("SELECT count(*) AS n FROM calls")["n"] == 10


def test_several_workers_make_each_call_once_and_decide_once(app, day_channels, monkeypatch, one):
    dialled, decided = Counter(), []
    real_decide = app.decide

    def channel_for(call):
        dialled[call["id"]] += 1
        return day_channels(call)

    def decide(*args):
        decided.append(args)
        return real_decide(*args)

    monkeypatch.setattr(app, "decide", decide)
    calls.start_day(app.pool, app.visit_date)
    run_until(app, channel_for, "done", workers=4)

    assert len(dialled) == 11 and set(dialled.values()) == {1}  # 10 customers and one second try
    assert len(decided) == 1
    assert one("SELECT max(claims) AS n FROM calls")["n"] == 1
    assert len(bookings.schedule(app.pool, app.visit_date)) == 7
    assert app.records.decision_logs.count_documents({"agent": "decision_agent"}) == 14


def test_second_try_waits_for_its_time(app, quiet, one):
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 3")
    silent = lambda call: quiet([], answers=False)  # noqa: E731
    now = datetime.now(config.TIMEZONE)
    assert worker.work_once(app, silent, now) is True
    assert worker.work_once(app, silent, now) is False  # attempt 2 is queued, but not due yet
    time.sleep(0.4)
    assert worker.work_once(app, silent, now) is True
    assert app.visit(3)["status"] == "needs_human"


@pytest.mark.parametrize("hang_at", [0, 2, 4])
def test_a_killed_worker_is_replaced_and_nothing_is_duplicated(app, scripts, quiet, one, hang_at):
    replies = scripts["5"]["replies"]
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 5")

    process = subprocess.Popen(
        [sys.executable, "-m", "tests.worker_process", app.postgres_url, str(hang_at), *replies],
        stdout=subprocess.PIPE, text=True, cwd=config.ROOT, env={**os.environ, "LEASE_SECONDS": "1.5"},
    )
    assert process.stdout.readline().strip() == "HANGING"
    process.kill()  # SIGKILL: the process gets no chance to clean up
    process.wait()
    assert one("SELECT status FROM calls")["status"] == "running"

    run_until(app, lambda call: quiet(replies), "done")
    call = one("SELECT * FROM calls")
    assert (call["status"], call["outcome"], call["claims"]) == ("done", "rescheduled", 2)
    responses = one("SELECT count(*) AS n, count(DISTINCT turn) AS turns FROM call_responses")
    assert responses == {"n": len(replies), "turns": len(replies)}
    assert one("SELECT count(*) AS n FROM slot_bookings WHERE visit_id = 5 AND active")["n"] == 1
    assert app.visit(5)["slot"] == "14-16"
    assert one("SELECT count(*) AS n FROM human_cases WHERE visit_id = 5")["n"] == 0
    assert app.records.call_records.count_documents({"visit_id": 5}) == 1


@pytest.mark.parametrize("late_at", [0, 1, 4])
def test_a_late_worker_changes_nothing(app, scripts, quiet, late_at):
    """The first worker is slow at one question. Meanwhile another one takes over and finishes the call."""
    replies = scripts["5"]["replies"]
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 5")
    call, lease = calls.claim_call(app.pool, "slow")
    after_takeover = {}

    class SlowChannel:
        def dial(self, attempt):
            return True

        def say(self, text):
            pass

        def ask(self, text, turn):
            if turn == late_at:
                expire_leases(app)
                assert worker.work_once(app, lambda call: quiet(replies), datetime.now(config.TIMEZONE))
                after_takeover.update(everything_saved(app))
                return "2" if turn == 0 else "Do not call me again"  # would change a lot if it were accepted
            return replies[turn]

    with hold(app.pool, lease, seconds=60) as leased_pool, pytest.raises(LeaseLost):
        app.call(call, SlowChannel(), leased_pool)
    assert app.visit(5)["status"] == "rescheduled"
    assert everything_saved(app) == after_takeover


def test_a_late_worker_cannot_replace_the_mongodb_record(app, scripts, quiet, monkeypatch):
    """The lease is lost just before the last step, which writes to MongoDB."""
    replies = scripts["5"]["replies"]
    calls.start_day(app.pool, app.visit_date)
    call, lease = calls.claim_call(app.pool, "slow")
    real_record_outcome = calls.record_outcome

    # The last step is save_records, so no document may be written.
    def lose_lease_after(pool, *args):
        real_record_outcome(pool, *args)
        with app.pool.connection() as conn:
            conn.execute("UPDATE calls SET lease_token = gen_random_uuid() WHERE id = %s", (call["id"],))

    monkeypatch.setattr(calls, "record_outcome", lose_lease_after)
    with hold(app.pool, lease, seconds=60) as leased_pool, pytest.raises(LeaseLost):
        app.call(call, quiet(replies), leased_pool)
    assert app.records.call_records.count_documents({}) == 0


def test_a_call_that_keeps_stopping_goes_to_a_human(app, quiet, one):
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 4")

    def breaks(call):
        class Breaks:
            def dial(self, attempt):
                raise RuntimeError("the program stops here")

            def say(self, text):
                pass

        return Breaks()

    for _ in range(1 + config.MAX_TAKEOVERS):
        assert worker.work_once(app, breaks, datetime.now(config.TIMEZONE))
        assert app.visit(4)["status"] == "booked"
        expire_leases(app)
    assert worker.work_once(app, breaks, datetime.now(config.TIMEZONE))
    assert app.visit(4)["status"] == "needs_human"
    case = bookings.open_cases(app.pool)[0]
    assert case["our_failure"] and "Our call did not finish" in case["reason"]
    assert one("SELECT status, outcome FROM calls") == {"status": "done", "outcome": "failed"}


def test_a_saved_danger_report_stays_urgent_when_the_call_keeps_stopping(app, one):
    """The reply was saved, but the program stopped each time before reading it."""
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 6")
        conn.execute("UPDATE calls SET claims = %s", (1 + config.MAX_TAKEOVERS,))
    call_id = one("SELECT id FROM calls")["id"]
    calls.save_response(app.pool, call_id, 1, "speech", "There is a burning smell. Do not call me again")
    assert worker.work_once(app, None, datetime.now(config.TIMEZONE))
    case = bookings.open_cases(app.pool)[0]
    assert (case["urgency"], case["do_not_call"]) == ("urgent", True)


def test_an_opt_out_found_after_our_failure_is_not_our_failure(app, one):
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 6")
        conn.execute("UPDATE calls SET claims = %s", (1 + config.MAX_TAKEOVERS,))
    calls.save_response(app.pool, one("SELECT id FROM calls")["id"], 1, "speech", "Do not call me again")
    assert worker.work_once(app, None, datetime.now(config.TIMEZONE))
    case = bookings.open_cases(app.pool)[0]
    assert (case["our_failure"], case["do_not_call"]) == (False, True)  # so it follows the normal cut-off rule


@pytest.mark.parametrize(("case_id", "stop_in", "expected"), [
    # Everything was agreed and only `finish` was left: the confirmation counts.
    ("1b", "finish_visit", ("confirmed", "09-11")),
    # The visit had just moved, but the state was not saved: the new slot is kept for the human.
    ("3", "save_moved_slot", ("needs_human", "16-18")),
])
def test_the_last_takeover_keeps_what_the_customer_agreed(app, scripts, quiet, one, monkeypatch, case_id, stop_in,
                                                          expected):
    script = scripts[case_id]
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> %s", (script["visit_id"],))
    name = "finish_visit" if stop_in == "finish_visit" else "move_visit"
    real = getattr(bookings, name)

    def stops(*args):
        if name == "move_visit":
            real(*args)
        raise RuntimeError("the program stops here")

    with monkeypatch.context() as patch:
        patch.setattr(bookings, name, stops)
        for _ in range(1 + config.MAX_TAKEOVERS):
            assert worker.work_once(app, lambda call: quiet(script["replies"]), datetime.now(config.TIMEZONE))
            expire_leases(app)
    assert worker.work_once(app, None, datetime.now(config.TIMEZONE))
    visit = app.visit(script["visit_id"])
    assert (visit["status"], visit["slot"]) == expected


def test_the_second_try_waits_until_the_first_is_finished(app, quiet, one, monkeypatch):
    """The program stops after "no answer" was saved. The customer opted out meanwhile."""
    monkeypatch.setattr(config, "RETRY_DELAY_SECONDS", 0)
    calls.start_day(app.pool, app.visit_date)
    with app.pool.connection() as conn:
        conn.execute("DELETE FROM calls WHERE visit_id <> 3")
    first, _ = calls.claim_call(app.pool, "stopped")
    calls.save_no_answer(app.pool, first["id"], 3, app.visit_date, 1)
    assert calls.claim_call(app.pool, "other") is None  # attempt 2 is due, but attempt 1 is still open
    expire_leases(app)
    calls.set_do_not_call(app.pool, 3)
    assert worker.work_once(app, lambda call: quiet([]), datetime.now(config.TIMEZONE))
    assert one("SELECT outcome FROM calls WHERE attempt = 1")["outcome"] == "no_answer"


def test_a_call_left_by_a_stopped_terminal_run_is_queued_again(app, one):
    call_id = calls.queue_call(app.pool, 1, app.visit_date, attempt=1)
    calls.start_call(app.pool, call_id)
    calls.start_day(app.pool, app.visit_date)
    assert one("SELECT status FROM calls WHERE id = %s", call_id)["status"] == "queued"


def test_workers_copy_the_records_that_mongodb_missed(app, day_channels, monkeypatch):
    real_save, down = records._save, [True]
    monkeypatch.setattr(records, "_save", lambda *args: False if down else real_save(*args))
    calls.start_day(app.pool, app.visit_date)
    run_until(app, day_channels, "done", workers=2)
    assert app.records.call_records.count_documents({}) == 0
    down.clear()
    while app.save_missing_records():
        pass
    assert app.records.call_records.count_documents({}) == 11
    assert len(day_decisions(app)) == 14


def test_a_stopped_decision_agent_is_run_again_with_the_same_result(app, day_channels, monkeypatch):
    calls.start_day(app.pool, app.visit_date)
    real_finish, before = calls.finish_day_step, []

    def stops_once(*args):
        if not before:
            before.extend(day_decisions(app))
            raise RuntimeError("the program stops here")
        real_finish(*args)

    monkeypatch.setattr(calls, "finish_day_step", stops_once)
    run_until(app, day_channels, "done", workers=2)
    assert len(before) == 14 and day_decisions(app) == before
    assert len(bookings.schedule(app.pool, app.visit_date)) == 7
