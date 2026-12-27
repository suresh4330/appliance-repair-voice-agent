"""A customer whose language is not known is asked for it first."""

import pytest

from repair_agent import bookings
from repair_agent.call_state import NOTHING_SAID
from repair_agent.language import chosen_language
from repair_agent.schemas import CustomerReply
from repair_agent.seed import forget_language
from tests.fakes import VISIT_CHARGE, BrokenModel, FakeModel

QUESTION = "For English, press 1. हिंदी के लिए 2 दबाएँ।"
EN_MENU, HI_MENU = "Press 1 to confirm", "पक्की करने के लिए 1 दबाएँ"


class SetModel(FakeModel):
    """Reads only what a test tells it. Finds nothing in any other reply, so the plain-code checks count."""

    def __init__(self, readings):
        super().__init__()
        self.readings = readings

    def read_reply(self, reply, question, booked_slot, suggested_slot):
        return CustomerReply(**{**NOTHING_SAID, **self.readings.get(reply, {})})


@pytest.fixture
def call(app, quiet):
    """Call Harish (visit 8), whose saved language is removed first."""

    def make(*replies, model=None, **readings):
        app.model = model or SetModel(readings.get("readings", {}))
        forget_language(app.pool, 8)
        state = app.call_visit(8, app.visit_date, quiet(list(replies)))
        return state, [line["text"] for line in state["transcript"] if line["speaker"] == "agent"]

    return make


@pytest.mark.parametrize("reply, language, menu, other_menu", [
    ("1", "en", EN_MENU, HI_MENU), ("2", "hi", HI_MENU, EN_MENU), ("Hindi please", "hi", HI_MENU, EN_MENU),
])
def test_the_choice_is_used_and_saved(app, call, reply, language, menu, other_menu):
    state, agent = call(reply, "2")
    assert QUESTION in agent[0] and EN_MENU not in agent[0]
    assert menu in agent[1] and other_menu not in agent[1]
    assert app.visit(8)["language"] == language
    assert state["outcome"] == "cancelled"  # the second "2" was the menu


def test_the_next_call_does_not_ask_again(app, call, quiet):
    call("2")
    state = app.call_visit(8, app.visit_date, quiet(["2"]), attempt=2)
    assert HI_MENU in state["transcript"][0]["text"] and QUESTION not in state["transcript"][0]["text"]


def test_1_for_english_never_confirms_the_visit(app, call):
    state, _ = call("1")  # then silence
    assert state["choice"] is None and state["outcome"] == "needs_human"
    assert state["extracted"][0]["json"]["intent"] == "unclear"
    assert app.visit(8)["status"] == "needs_human"


def test_danger_comes_before_the_language(app, call):
    state, agent = call("there is a burning smell")
    assert [c["urgency"] for c in bookings.open_cases(app.pool)] == ["urgent"]
    assert "switch the appliance off now" in agent[-1] and "अभी बंद कर दें" in agent[-1]  # both languages
    assert app.visit(8)["language"] is None


def test_do_not_call_is_kept_on_the_language_question(app, call):
    call("मुझे दोबारा कॉल मत करना")
    assert app.visit(8)["do_not_call"] is True


def test_without_a_clear_answer_the_call_goes_on_in_both_languages(app, call):
    state, agent = call("7", "hmm", "2")
    assert QUESTION in agent[0] and QUESTION in agent[1]
    assert EN_MENU in agent[2] and HI_MENU in agent[2]
    assert state["outcome"] == "cancelled" and app.visit(8)["language"] is None


@pytest.mark.parametrize("reply, language", [
    # as a number, pressed or spoken
    ("1", "en"), ("२", "hi"), ("1.", "en"), ("one", "en"), ("press 2", "hi"), ("एक", "en"), ("वन", "en"), ("दो", "hi"),
    # by name, in several spellings
    ("English", "en"), ("अंग्रेज़ी में", "en"), ("इंग्लिश", "en"), ("इंगलिश", "en"), ("अंगरेजी", "en"), ("angrezi", "en"),
    ("हिंदी", "hi"), ("हिन्दी में बोलिए", "hi"), ("Can you speak in Hindi?", "hi"),
    # a whole sentence in Hindi
    ("कौन बोल रहा है?", "hi"),
    # not clear, so we ask again
    ("3", None), ("हैलो", None), ("जी हाँ", None), ("Hindi or English?", None), ("I do not speak Hindi", None),
    ("I don't know English", None), ("अंग्रेज़ी नहीं आती", None), ("who is this?", None), ("", None),
])
def test_chosen_language(reply, language):
    assert chosen_language(reply) == language


def test_a_request_on_the_language_question_is_not_lost(app, call):
    state, _ = call("मुझे विज़िट रद्द करनी है", readings={"मुझे विज़िट रद्द करनी है": {"intent": "cancel"}})
    assert state["outcome"] == "cancelled" and app.visit(8)["language"] == "hi"
    assert [d["action"] for d in state["decisions"]] == ["language", "cancel"]


@pytest.mark.parametrize("reply, intent", [("yes", "confirm"), ("one", "confirm"), ("two", "cancel")])
def test_yes_or_a_spoken_number_decides_nothing_about_the_visit(app, call, reply, intent):
    state, _ = call(reply, readings={reply: {"intent": intent}})  # then silence
    assert state["choice"] is None and state["outcome"] == "needs_human"


def test_asking_for_a_language_is_not_a_question_for_the_faq(app, call):
    reply = "Can you speak in Hindi?"
    state, agent = call(reply, "2", readings={reply: {"intent": "question", "question": reply}})
    assert HI_MENU in agent[1] and bookings.open_cases(app.pool) == []


def test_a_real_question_is_still_answered(app, call):
    reply = "Hindi please. विज़िट का चार्ज कितना है?"
    _, agent = call(reply, "2", readings={reply: {"intent": "question", "question": "विज़िट का चार्ज कितना है?"}})
    assert agent[1] == VISIT_CHARGE["answer_hi"] and HI_MENU in agent[2]


def test_a_clear_language_does_not_need_the_model(app, call):
    state, agent = call("Hindi please", "2", model=BrokenModel())
    assert HI_MENU in agent[1] and state["outcome"] == "cancelled"
    assert state["extracted"][0]["source"] == "language_words"


def test_the_language_question_does_not_use_up_replies(app, call, monkeypatch):
    monkeypatch.setattr("repair_agent.call_graph.MAX_TURNS", 2)
    state, _ = call("hmm", "hmm", "7", "2")  # 2 replies about the language, then 2 at the menu
    assert state["outcome"] == "needs_human" and state["turn"] == 4
