"""The full day: calls, then the decision agent."""

from repair_agent import bookings, calls
from tests.fakes import BrokenModel


def _schedule(app):
    with app.pool.connection() as conn:
        rows = conn.execute("SELECT technician, slot, customer FROM final_schedule").fetchall()
    return {(row["technician"], row["slot"]): row["customer"] for row in rows}


def test_full_day_schedule(app, day_channels):
    app.run_day(app.visit_date, day_channels)
    assert _schedule(app) == {
        ("Ravi", "09-11"): "Asha", ("Ravi", "11-13"): "Lokesh", ("Ravi", "14-16"): "Harish",
        ("Meena", "11-13"): "Mary", ("Meena", "14-16"): "Naveen",
        ("Imran", "14-16"): "Esha", ("Imran", "16-18"): "Dev",
    }
    assert app.records.decision_logs.count_documents({"agent": "decision_agent"}) == 14
    sent = app.records.decision_logs.find({"sent_to_human": True})
    assert sorted(d["visit_id"] for d in sent) == [2, 3, 6, 7, 8, 10]  # visit 8 is only a question
    assert app.records.call_records.count_documents({}) == 11  # 10 customers and one retry


def test_every_visit_has_an_outcome_even_if_calls_crash(app):
    def broken_channel(call):
        raise RuntimeError("no phone line")

    app.run_day(app.visit_date, broken_channel)
    assert {app.visit(visit_id)["status"] for visit_id in range(1, 11)} == {"needs_human"}
    assert len(bookings.open_cases(app.pool)) == 10
    assert calls.unfinished_calls(app.pool, app.visit_date) == []
    assert app.records.call_records.count_documents({"outcome": "failed"}) == 10
    assert app.cut_off(app.visit_date)["given_up"] == []  # our failure, so every slot is kept


def test_day_with_no_working_model_sends_nobody_to_an_unconfirmed_home(app, day_channels):
    app.model = BrokenModel()
    app.run_day(app.visit_date, day_channels)
    # The waiting list still fills the two places that were free and the one that was cancelled by key press.
    assert set(_schedule(app).values()) <= {"Kavya", "Lokesh", "Mary", "Naveen"}
