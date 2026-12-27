"""Booking rules: no double booking, one slot per visit, and the waiting list."""

import threading

import psycopg
import pytest

from repair_agent import bookings, calls
from repair_agent.errors import BadRequest

BOOK = "INSERT INTO slot_bookings (visit_id, technician_id, visit_date, slot) VALUES (%s, %s, %s, %s)"


def cancel(app, visit_id):
    bookings.finish_visit(app.pool, visit_id, "cancelled", "test")


def case_of(app, visit_id):
    return next(case["id"] for case in bookings.open_cases(app.pool) if case["visit_id"] == visit_id)


def test_database_refuses_the_same_slot_from_two_connections(app):
    """Both connections insert directly, so only the index can stop the second one."""
    # Imran is free at 14-16. Free the two visits first, so only the technician slot is contested.
    cancel(app, 9)
    cancel(app, 10)
    results = []

    def second_booking():
        with app.pool.connection() as conn:
            try:
                conn.execute(BOOK, (10, 3, app.visit_date, "14-16"))
                results.append("booked")
            except psycopg.errors.UniqueViolation:
                results.append("refused")

    with app.pool.connection() as first:
        with first.transaction():
            first.execute(BOOK, (9, 3, app.visit_date, "14-16"))
            thread = threading.Thread(target=second_booking)
            thread.start()
            thread.join(timeout=0.5)
            assert thread.is_alive()  # it waits, because the first booking is not saved yet
        thread.join(timeout=5)
    assert results == ["refused"]


def test_two_customers_moving_to_the_last_free_place(app):
    """16-18 has one free place. One visit gets it and the other keeps its old slot."""
    start = threading.Barrier(2)
    results = {}

    def move(visit_id):
        start.wait()
        try:
            bookings.move_visit(app.pool, visit_id, "16-18")
            results[visit_id] = "moved"
        except bookings.SlotFull:
            results[visit_id] = "full"

    threads = [threading.Thread(target=move, args=(visit_id,)) for visit_id in (4, 5)]
    [t.start() for t in threads]
    [t.join(timeout=10) for t in threads]

    assert sorted(results.values()) == ["full", "moved"]
    loser = next(visit_id for visit_id, result in results.items() if result == "full")
    assert (app.visit(loser)["slot"], app.visit(loser)["status"]) == ("11-13", "booked")


def test_a_visit_cannot_have_two_active_slots(app):
    with app.pool.connection() as conn, pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(BOOK, (1, 3, app.visit_date, "14-16"))


def test_a_cancelled_slot_can_be_booked_again(app):
    cancel(app, 1)
    bookings.move_visit(app.pool, 4, "09-11")
    assert (app.visit(4)["technician"], app.visit(4)["slot"]) == ("Ravi", "09-11")


def test_waiting_list_uses_order_and_accepted_slots(app):
    cancel(app, 4)  # frees 11-13. 14-16 and 16-18 have one free place each
    results = bookings.fill_free_slots(app.pool, app.visit_date)
    places = {row["customer"]: row["place"] and row["place"]["slot"] for row in results}
    assert places == {"Kavya": None, "Lokesh": "11-13", "Mary": "14-16", "Naveen": "16-18"}

    again = bookings.fill_free_slots(app.pool, app.visit_date)
    assert [row["customer"] for row in again] == ["Kavya"]  # nobody is placed twice


def test_a_waiting_customer_with_a_visit_that_day_does_not_block_the_others(app):
    with app.pool.connection() as conn:  # Kavya, first on the list, is the customer of cancelled visit 4
        conn.execute("UPDATE waiting_list SET customer_id = 4, accepted_slots = '{11-13}' WHERE id = 1")
    cancel(app, 4)
    results = bookings.fill_free_slots(app.pool, app.visit_date)
    assert "already has a visit" in results[0]["reason"]
    assert [row["place"]["slot"] for row in results[1:]] == ["11-13", "14-16", "16-18"]


def test_moving_to_the_same_slot_does_nothing(app, one):
    bookings.move_visit(app.pool, 1, "09-11")
    assert one("SELECT count(*) AS n FROM slot_bookings WHERE visit_id = 1")["n"] == 1


def test_human_release_gives_the_slot_to_the_waiting_list(app):
    bookings.hand_to_human(app.pool, 1, None, "test")
    results = app.close_case(case_of(app, 1), "release")
    assert results[0]["customer"] == "Kavya" and results[0]["place"]["slot"] == "09-11"
    assert app.visit(1)["status"] == "cancelled"
    assert bookings.open_cases(app.pool) == []


def test_release_while_customers_are_being_called_leaves_the_slot_free(app):
    calls.queue_first_calls(app.pool, app.visit_date)
    bookings.hand_to_human(app.pool, 1, None, "test")
    assert app.close_case(case_of(app, 1), "release") == []
    assert ("Ravi", "09-11") in [(p["technician"], p["slot"]) for p in bookings.free_places(app.pool, app.visit_date)]


def test_human_confirming_in_a_new_slot_gives_the_old_one_to_the_waiting_list(app):
    bookings.hand_to_human(app.pool, 1, None, "test")
    results = app.close_case(case_of(app, 1), "confirm", "16-18")
    assert (app.visit(1)["status"], app.visit(1)["slot"]) == ("rescheduled", "16-18")
    assert results[0]["customer"] == "Kavya" and results[0]["place"]["slot"] == "09-11"
    saved = app.records.decision_logs.find_one({"customer": "Kavya", "action": "fill_from_waiting_list"})
    assert saved["reason"] == results[0]["reason"]


def test_human_can_confirm_only_with_a_slot(app):
    bookings.hand_to_human(app.pool, 4, None, "test", release_slot="11-13")
    with pytest.raises(BadRequest):
        app.close_case(case_of(app, 4), "confirm")
    app.close_case(case_of(app, 4), "confirm", "14-16")
    assert (app.visit(4)["status"], app.visit(4)["slot"]) == ("rescheduled", "14-16")


def test_repeating_a_step_after_a_person_acted_changes_nothing(app):
    bookings.hand_to_human(app.pool, 1, None, "test")
    app.close_case(case_of(app, 1), "confirm")
    bookings.hand_to_human(app.pool, 1, None, "test", release_slot="09-11")
    bookings.finish_visit(app.pool, 1, "cancelled", "test")
    assert (app.visit(1)["status"], app.visit(1)["slot"]) == ("confirmed", "09-11")
    assert bookings.open_cases(app.pool) == []


def test_answering_one_question_leaves_the_other_open(app):
    call_id = calls.queue_call(app.pool, 8, app.visit_date, attempt=1)
    bookings.add_question_case(app.pool, 8, call_id, 2, "first question")
    bookings.add_question_case(app.pool, 8, call_id, 3, "second question")
    app.close_case(f"{call_id}:question:2", "answered")
    assert [case["reason"] for case in bookings.open_cases(app.pool)] == ["second question"]
