"""What each call does: the 8 cases, retries, failures, repeated saves and the do-not-call flag."""

import pytest
from pymongo.collection import Collection
from pymongo.errors import AutoReconnect

from repair_agent import bookings, calls
from repair_agent.channel import ScriptedChannel
from repair_agent.llm import ModelFailed
from repair_agent.schemas import FaqMatch
from tests.fakes import VISIT_CHARGE, BrokenModel, FakeModel

# case id: (visit status, slot after the call, open human case as (kind, urgency))
EXPECTED = {
    "1": ("needs_human", "09-11", ("visit", "normal")),
    "1b": ("confirmed", "09-11", None),
    "3": ("rescheduled", "16-18", None),
    "3b": ("needs_human", None, ("visit", "normal")),
    "4": ("needs_human", "16-18", ("visit", "normal")),
    "4b": ("rescheduled", "14-16", None),
    "5": ("rescheduled", "14-16", None),
    "5b": ("needs_human", "11-13", ("visit", "normal")),
    "6": ("needs_human", "11-13", ("visit", "urgent")),
    "7": ("confirmed", "14-16", ("question", "normal")),
    "8": ("needs_human", "16-18", ("visit", "normal")),
    "normal-confirm": ("confirmed", "09-11", None),
    "normal-cancel": ("cancelled", None, None),
}


@pytest.mark.parametrize("case_id", EXPECTED)
def test_case_outcome(app, scripts, quiet, case_id):
    script = scripts[case_id]
    app.call_visit(script["visit_id"], app.visit_date, quiet(script["replies"]))
    visit = app.visit(script["visit_id"])
    status, slot, human_case = EXPECTED[case_id]
    assert (visit["status"], visit["slot"]) == (status, slot)
    assert [(c["kind"], c["urgency"]) for c in bookings.open_cases(app.pool)] == ([human_case] if human_case else [])


def test_no_answer_is_tried_once_more_then_goes_to_a_human(app, quiet):
    first = app.call_visit(3, app.visit_date, quiet([], answers=False))
    assert first["outcome"] == "no_answer"
    waiting = calls.unfinished_calls(app.pool, app.visit_date)
    assert [(c["visit_id"], c["attempt"]) for c in waiting] == [(3, 2)]

    second = app.call(waiting[0], quiet([], answers=False))
    assert second["outcome"] == "needs_human"
    assert app.visit(3)["slot"] == "09-11"  # still held
    assert calls.unfinished_calls(app.pool, app.visit_date) == []


def test_do_not_call_cancels_a_waiting_retry_and_is_never_dialled_again(app, quiet, one):
    calls.queue_call(app.pool, 10, app.visit_date, attempt=2)
    app.call_visit(10, app.visit_date, quiet(["Do not call me again"]))
    assert app.visit(10)["do_not_call"] is True
    assert one("SELECT status FROM calls WHERE visit_id = 10 AND attempt = 2")["status"] == "cancelled"

    class MustNotDial:
        def dial(self, attempt):
            raise AssertionError("dialled a customer who said do not call")

    app.call_visit(10, app.visit_date, MustNotDial(), attempt=3)


@pytest.mark.parametrize("model", [FakeModel(), BrokenModel()])
@pytest.mark.parametrize("reply", [
    "The machine is in flames. Do not call me again", "There is smoke. Stop calling me please",
])
def test_danger_and_do_not_call_never_hide_each_other(app, quiet, one, reply, model):
    """The fake model sees neither of the two, so both come from the word check."""
    app.model = model
    calls.queue_call(app.pool, 6, app.visit_date, attempt=2)
    state = app.call_visit(6, app.visit_date, quiet([reply]))
    case = bookings.open_cases(app.pool)[0]
    assert (case["urgency"], case["do_not_call"]) == ("urgent", True)
    assert "switch the appliance off" in state["transcript"][-1]["text"] or "बंद कर दें" in state["transcript"][-1]["text"]
    assert one("SELECT status FROM calls WHERE attempt = 2")["status"] == "cancelled"


def test_the_model_alone_can_report_both(app, quiet):
    app.call_visit(6, app.visit_date, quiet(["It sounds dangerous and I want no more calls"]))
    case = bookings.open_cases(app.pool)[0]
    assert (case["urgency"], case["do_not_call"]) == ("urgent", True)


def test_gas_has_its_own_message(app, quiet):
    state = app.call_visit(5, app.visit_date, quiet(["1", "I smell gas near the geyser"]))
    last = state["transcript"][-1]["text"]
    assert "Do not touch any switch" in last and "switch the appliance off" not in last


def test_model_failure_is_our_failure_and_keeps_the_last_words(app, scripts, quiet):
    app.model = BrokenModel()
    state = app.call_visit(8, app.visit_date, quiet(scripts["7"]["replies"]))
    case = bookings.open_cases(app.pool)[0]
    assert (state["outcome"], app.visit(8)["status"], case["our_failure"]) == ("failed", "needs_human", True)
    assert "AnthropicTimeoutError" in case["reason"] and "How much will the repair cost?" in case["reason"]


def test_a_question_that_cannot_be_looked_up_goes_to_a_human_and_the_call_goes_on(app, scripts, quiet):
    class FaqDown(FakeModel):
        def match_question(self, *args):
            raise ModelFailed("AnthropicTimeoutError")

    app.model = FaqDown()
    state = app.call_visit(8, app.visit_date, quiet(scripts["7"]["replies"]))
    assert state["outcome"] == "confirmed"
    assert [case["kind"] for case in bookings.open_cases(app.pool)] == ["question"]


def test_the_stored_faq_answer_is_spoken_word_for_word(app, scripts, quiet):
    state = app.call_visit(1, app.visit_date, quiet(scripts["normal-confirm"]["replies"]))
    assert VISIT_CHARGE["answer_hi"] in [line["text"] for line in state["transcript"]]


def test_a_wrong_but_real_faq_entry_is_still_spoken_word_for_word(app, scripts, quiet):
    """The model may pick a wrong entry. It can never change a price."""
    class PicksWrong(FakeModel):
        def match_question(self, *args):
            return FaqMatch(entry_id="visit-charge")

    app.model = PicksWrong()
    state = app.call_visit(8, app.visit_date, quiet(scripts["7"]["replies"]))
    assert VISIT_CHARGE["answer"] in [line["text"] for line in state["transcript"]]


def test_an_unknown_faq_entry_from_the_model_counts_as_not_found(app, scripts, quiet):
    class Invents(FakeModel):
        def match_question(self, *args):
            return FaqMatch(entry_id="repair-cost")

    app.model = Invents()
    app.call_visit(8, app.visit_date, quiet(scripts["7"]["replies"]))
    assert bookings.open_cases(app.pool)[0]["kind"] == "question"


def test_a_visit_is_confirmed_only_when_the_call_finishes(app):
    """The line drops after "1" and a new slot. The new slot is held, but nothing is confirmed."""
    replies = ["1", "Actually, I will not be home", "Come between 4 and 6 pm instead"]

    class LineDrops:
        def dial(self, attempt):
            return True

        def say(self, text):
            pass

        def ask(self, text, turn):
            if turn == len(replies):
                raise ConnectionError()
            return replies[turn]

    app.run_day(app.visit_date, lambda call: LineDrops() if call["visit_id"] == 4 else quiet_no_answer())
    assert (app.visit(4)["status"], app.visit(4)["slot"]) == ("needs_human", "16-18")
    case = next(case for case in bookings.open_cases(app.pool) if case["visit_id"] == 4)
    assert case["our_failure"] and "Come between 4 and 6 pm instead" in case["reason"]


def quiet_no_answer():
    return ScriptedChannel([], answers=False, show=lambda line: None)


@pytest.mark.parametrize(("replies", "expected"), [
    # They agree to 14-16, then want another time, and then only give the landmark. All details are
    # there, but no time is agreed any more, so this must not end as "rescheduled".
    (["3", "2 to 4 pm is fine", "The AC is not cooling", "Maybe the evening instead", "Opposite the post office"],
     ("needs_human", "14-16")),
    (["3", "2 to 4 pm is fine", "The AC is not cooling", "Another time, please", "Opposite the post office"],
     ("needs_human", "14-16")),
    # Not home, and wants another day: a human, and the refused slot is freed.
    (["1", "Come the day after, I am not home tomorrow"], ("needs_human", None)),
])
def test_an_old_agreement_does_not_count_after_the_customer_changes_their_mind(app, quiet, replies, expected):
    app.call_visit(5, app.visit_date, quiet(replies))
    assert (app.visit(5)["status"], app.visit(5)["slot"]) == expected


@pytest.mark.parametrize("last", ["9 to 11 am please", "Maybe the evening instead"])
def test_a_handoff_about_the_slot_leaves_no_agreed_slot(app, quiet, last):
    """Free slots were offered and 14-16 was agreed. Then they want a full or a vague time."""
    state = app.call_visit(5, app.visit_date, quiet(["3", "9 to 11 am please", "2 to 4 pm is fine", last]))
    assert (state["outcome"], state["turn"], state["agreed_slot"]) == ("needs_human", 4, None)


def test_a_day_is_decided_only_after_the_decision_agent(app, day_channels, quiet):
    app.call_visit(8, app.visit_date, quiet(["2"]))  # as after `make talk`: one call, nine visits still open
    assert bookings.is_decided(app.pool, app.visit_date) is False
    app.visit_date = app.reset()
    app.run_day(app.visit_date, day_channels)
    assert bookings.is_decided(app.pool, app.visit_date) is True


def test_a_refused_slot_is_not_shown_to_the_model_again(app, scripts, quiet):
    app.call_visit(4, app.visit_date, quiet(scripts["3"]["replies"]))
    assert app.model.shown_slots == ["11-13", None, "16-18", "16-18"]


def test_an_old_suggestion_is_forgotten(app, quiet):
    replies = ["1", "The microwave does not heat, and I live behind Central School", "Come sometime after lunch, maybe",
               "9 to 11 am please"]
    state = app.call_visit(7, app.visit_date, quiet(replies))  # 14-16 was suggested, then 09-11 was full
    assert state["suggested_slot"] is None


def test_no_answer_is_not_dialled_again_after_a_crash(app, one, monkeypatch):
    """The program stops right after "no answer" is saved."""
    dialled = []

    class NoAnswer:
        def dial(self, attempt):
            dialled.append(attempt)
            return False

    real_save = calls.save_no_answer

    def stops_after_saving(*args):
        real_save(*args)
        monkeypatch.setattr(calls, "save_no_answer", real_save)
        raise RuntimeError("the program stops here")

    monkeypatch.setattr(calls, "save_no_answer", stops_after_saving)
    with pytest.raises(RuntimeError):
        app.call_visit(3, app.visit_date, NoAnswer())
    assert one("SELECT count(*) AS n FROM calls WHERE visit_id = 3")["n"] == 2  # both were saved together
    state = app.call_visit(3, app.visit_date, NoAnswer())
    assert (state["outcome"], dialled) == ("no_answer", [1])


@pytest.mark.parametrize(("key", "kind"), [("1", "key"), ("१", "key"), ("7", "wrong_key"), ("02", "wrong_key")])
def test_only_one_digit_is_a_key(app, quiet, one, key, kind):
    app.call_visit(1, app.visit_date, quiet([key]))
    assert one("SELECT kind FROM call_responses WHERE turn = 1")["kind"] == kind


def test_a_crashed_call_continues_from_the_saved_step(app, scripts, quiet, one):
    replies = scripts["5"]["replies"]

    class LineDrops:
        def dial(self, attempt):
            return True

        def say(self, text):
            pass

        def ask(self, text, turn):
            if turn == 3:
                raise ConnectionError("the program died here")
            return replies[turn]

    with pytest.raises(ConnectionError):
        app.call_visit(5, app.visit_date, LineDrops())
    call = calls.unfinished_calls(app.pool, app.visit_date)[0]
    state = app.call(call, quiet(replies))

    assert state["outcome"] == "rescheduled"
    assert one("SELECT count(*) AS n FROM call_responses WHERE call_id = %s", call["id"])["n"] == len(replies)


def test_a_mongodb_failure_does_not_block_the_day(app, day_channels, monkeypatch):
    def is_down(*args, **kwargs):
        raise AutoReconnect("MongoDB is down")

    with monkeypatch.context() as patch:
        patch.setattr(Collection, "bulk_write", is_down)
        app.run_day(app.visit_date, day_channels)
        assert app.save_missing_records() is False  # still down
    assert len(bookings.schedule(app.pool, app.visit_date)) == 7
    assert calls.unfinished_calls(app.pool, app.visit_date) == []
    assert app.records.call_records.count_documents({}) == 0

    while app.save_missing_records():
        pass
    assert app.save_day_decisions(app.visit_date)
    assert app.records.call_records.count_documents({}) == 11
    assert app.records.decision_logs.count_documents({"agent": "decision_agent"}) == 14
    everything = app.records.decision_logs.count_documents({})
    app.save_day_decisions(app.visit_date)
    assert app.records.decision_logs.count_documents({}) == everything  # same IDs, no duplicates
