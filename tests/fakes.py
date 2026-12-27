"""A fake model and a fake FAQ search. They know the replies used in the tests and nothing else."""

from repair_agent.call_state import NOTHING_SAID
from repair_agent.llm import ModelFailed
from repair_agent.schemas import CustomerReply, FaqMatch

UNCLEAR = {}
READINGS = {
    "Actually, I will not be home": {"intent": "unavailable"},
    "Come between 4 and 6 pm instead": {"preferred_slot": "16-18", "slot_certainty": "exact"},
    "The washing machine does not spin": {"appliance_problem": "does not spin"},
    "Near City Mall, gate 2": {"address_landmark": "near City Mall, gate 2"},
    "The microwave does not heat, and I live behind Central School": {
        "appliance_problem": "does not heat", "address_landmark": "behind Central School"},
    "Come sometime after lunch, maybe": {"preferred_slot": "14-16", "slot_certainty": "vague"},
    "Hmm, I am not sure, it depends on my work": UNCLEAR,
    "9 to 11 am please": {"preferred_slot": "09-11", "slot_certainty": "exact"},
    "2 to 4 pm is fine": {"preferred_slot": "14-16", "slot_certainty": "exact"},
    "The AC is not cooling": {"appliance_problem": "not cooling"},
    "Opposite the post office": {"address_landmark": "opposite the post office"},
    "How much will the repair cost?": {"intent": "question", "question": "How much will the repair cost?"},
    "The water purifier is leaking": {"appliance_problem": "leaking"},
    "Next to Lotus Park": {"address_landmark": "next to Lotus Park"},
    "Yes, that time is fine": {"preferred_slot": "14-16", "slot_certainty": "exact"},
    "The machine is in flames. Do not call me again": {"danger": False, "do_not_call": False},
    "There is smoke. Stop calling me please": {},
    "It sounds dangerous and I want no more calls": {"danger": True, "do_not_call": True},
    "There is a burning smell": {},
    "मशीन से जलने की बदबू आ रही है": {},
    "I smell gas near the geyser": {},
    "Do not call me again": {},
    "Come the day after, I am not home tomorrow": {"intent": "unavailable", "slot_certainty": "otherday"},
    "Maybe the evening instead": {"intent": "reschedule", "preferred_slot": "16-18", "slot_certainty": "vague"},
    "Another time, please": {"intent": "reschedule"},
    "cancel it": {"intent": "cancel"},
    "The geyser gives no hot water": {"appliance_problem": "no hot water"},
    "Near the water tank": {"address_landmark": "near the water tank"},
    "Yes, that is fine": {"preferred_slot": "09-11", "slot_certainty": "exact"},
    "I don't know": UNCLEAR,
    "Let me think about it": UNCLEAR,
    "Yes, that works": {"preferred_slot": "14-16", "slot_certainty": "exact"},
    "No, neither of those works for me": UNCLEAR,
    "फ्रिज ठंडा नहीं कर रहा है। और विज़िट का चार्ज कितना है?": {
        "appliance_problem": "not cooling", "question": "विज़िट का चार्ज कितना है?"},
    "हनुमान मंदिर के आगे": {"address_landmark": "in front of Hanuman temple"},
    "हाँ, यही समय ठीक है": {"preferred_slot": "09-11", "slot_certainty": "exact"},
}
VISIT_CHARGE = {"id": "visit-charge", "question": "How much is the visit charge?", "question_hi": "",
                "answer": "The visit and inspection charge is 299 rupees.", "answer_hi": "चार्ज 299 रुपये है।",
                "score": 0.9}


class FakeModel:
    name = "fake-model"

    def __init__(self):
        self.shown_slots = []  # the booked slot the model was told about, per reply

    def read_reply(self, reply, question, booked_slot, suggested_slot) -> CustomerReply:
        self.shown_slots.append(booked_slot)
        return CustomerReply(**{**NOTHING_SAID, "intent": "details", **READINGS[reply]})

    def match_question(self, question, entries) -> FaqMatch:
        return FaqMatch(entry_id="visit-charge" if "चार्ज" in question else None)


class BrokenModel(FakeModel):
    def read_reply(self, *args):
        raise ModelFailed("AnthropicTimeoutError")


class FakeFaq:
    def search(self, question: str) -> list[dict]:
        return [VISIT_CHARGE]
