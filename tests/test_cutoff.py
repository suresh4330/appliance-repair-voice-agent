"""The cut-off for slots that no human has decided on."""

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta

import pytest

from repair_agent import bookings, calls, config, worker
from repair_agent.errors import Conflict


@pytest.fixture
def after_day(app, day_channels):
    app.run_day(app.visit_date, day_channels)
    return app


def case_of(app, visit_id) -> str:
    return next(case["id"] for case in bookings.open_cases(app.pool) if case["visit_id"] == visit_id)


def held(app) -> dict:
    return {case["visit_id"]: case["slot"] for case in bookings.open_cases(app.pool) if case["kind"] == "visit"}


def test_cutoff_gives_held_slots_to_the_waiting_list_but_not_urgent_ones(after_day):
    app = after_day
    result = app.cut_off(app.visit_date)
    assert sorted(row["visit_id"] for row in result["given_up"]) == [2, 3, 7, 10]
    assert held(app) == {2: None, 3: None, 6: "11-13", 7: None, 10: None}  # every case is still open
    assert app.visit(2)["status"] == "needs_human" and "cut-off" in app.visit(2)["status_reason"]

    schedule = bookings.schedule(app.pool, app.visit_date)
    assert len(schedule) == 8
    assert {row["customer"]: row["slot"] for row in schedule}["Kavya"] == "09-11"
    assert (app.visit(8)["status"], app.visit(8)["slot"]) == ("confirmed", "14-16")  # only a question is open
    assert app.records.decision_logs.count_documents({"action": "give_up_slot"}) == 4


def test_running_the_cutoff_twice_changes_nothing_more(after_day):
    app = after_day
    app.cut_off(app.visit_date)
    schedule, cases = bookings.schedule(app.pool, app.visit_date), bookings.open_cases(app.pool)
    logs = app.records.decision_logs.count_documents({})
    assert app.cut_off(app.visit_date) == {"given_up": [], "waiting": []}
    assert bookings.schedule(app.pool, app.visit_date) == schedule
    assert bookings.open_cases(app.pool) == cases
    assert app.records.decision_logs.count_documents({}) == logs


def test_a_case_that_a_human_closed_is_left_alone(after_day):
    app = after_day
    app.close_case(case_of(app, 2), "confirm")
    result = app.cut_off(app.visit_date)
    assert 2 not in [row["visit_id"] for row in result["given_up"]]
    assert (app.visit(2)["status"], app.visit(2)["slot"]) == ("confirmed", "09-11")


def test_a_human_can_still_confirm_after_the_cutoff(after_day):
    app = after_day
    app.cut_off(app.visit_date)
    app.close_case(case_of(app, 7), "confirm", "16-18")
    assert (app.visit(7)["status"], app.visit(7)["slot"]) == ("rescheduled", "16-18")


def test_a_human_and_the_cutoff_at_the_same_moment(after_day):
    """Either one may go first. The visit must end up released once, and its slot used once."""
    app = after_day
    start, case_id = threading.Barrier(3), case_of(app, 3)

    def act(do) -> str:
        start.wait()
        try:
            do()
            return "done"
        except Conflict:
            return "already closed"

    actions = [lambda: app.close_case(case_id, "release"), lambda: app.close_case(case_id, "release"),
               lambda: app.cut_off(app.visit_date)]
    with ThreadPoolExecutor(3) as pool:
        results = [thread.result() for thread in [pool.submit(act, do) for do in actions]]  # raises if one failed
    assert sorted(results[:2]) == ["already closed", "done"] and results[2] == "done"
    assert (app.visit(3)["status"], app.visit(3)["slot"]) == ("cancelled", None)
    assert len(bookings.schedule(app.pool, app.visit_date)) == 8  # Kavya got one place, not two
    given_up = {line["visit_id"] for line in app.records.decision_logs.find({"action": "give_up_slot"})}
    assert given_up - {3} == {2, 7, 10}  # visit 3 is there only if the cut-off came first
    assert app.records.decision_logs.count_documents({"customer": "Kavya", "action": "fill_from_waiting_list"}) == 1


def test_cutoff_refuses_while_calls_are_not_finished(app):
    calls.queue_first_calls(app.pool, app.visit_date)
    bookings.hand_to_human(app.pool, 1, None, "test")
    with pytest.raises(Conflict):
        app.cut_off(app.visit_date)
    assert app.visit(1)["slot"] == "09-11"


def test_workers_run_the_cutoff_once_at_its_time(app, day_channels, monkeypatch):
    monkeypatch.setattr(config, "RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr(config, "CUTOFF_TIME", time(20, 0))
    at_cutoff = config.cutoff_for(app.visit_date)
    assert (at_cutoff.hour, at_cutoff.utcoffset()) == (20, timedelta(hours=5, minutes=30))
    before = at_cutoff - timedelta(seconds=1)

    calls.start_day(app.pool, app.visit_date)
    while worker.work_once(app, day_channels, before):
        pass
    assert bookings.day_view(app.pool, app.visit_date)["status"] == "done"
    assert len(bookings.schedule(app.pool, app.visit_date)) == 7

    assert worker.work_once(app, day_channels, at_cutoff) is True
    assert bookings.day_view(app.pool, app.visit_date)["status"] == "closed"
    assert len(bookings.schedule(app.pool, app.visit_date)) == 8
    assert worker.work_once(app, day_channels, at_cutoff + timedelta(hours=1)) is False
