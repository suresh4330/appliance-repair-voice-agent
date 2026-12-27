"""Safety words, phone masking and the training examples. No database needed."""

import json

import pytest

from repair_agent import config
from repair_agent.logs import mask_phones
from repair_agent.safety import reports_danger, says_do_not_call
from repair_agent.schemas import CustomerReply
from repair_agent.tracing import clean


@pytest.mark.parametrize(("reply", "danger"), [
    ("There is a burning smell", True), ("मशीन से धुआँ निकल रहा है", True), ("jalne ki badbu aa rahi hai", True),
    ("The machine is in flames", True), ("I smell gas", True), ("The gas is leaking", True), ("I got a shock", True),
    ("LPG is leaking", True), ("The cylinder is leaking", True), ("सिलेंडर से गैस लीक हो रही है", True),
    ("Something is burning", True), ("करंट आ रहा है", True), ("isme current aa raha hai", True),
    ("Near the fire station", False), ("करंट नहीं आ रहा", False), ("मंदिर के आगे", False),
    ("The fridge is not cooling", False),
])
def test_danger_words(reply, danger):
    assert reports_danger(reply) is danger


@pytest.mark.parametrize(("reply", "stop"), [
    ("Do not call me again", True), ("don't call me", True), ("मुझे दोबारा कॉल मत करना", True),
    ("Stop calling me please", True), ("मुझे कॉल मत करना", True), ("mujhe call mat karna", True), ("Don't call", True),
    ("कॉल मत करना", True), ("Don't call me back", True), ("Don't call me back before 10", False),
    ("Ring the bell, don't call", False), ("If the gate is open don't call", False), ("मुझे फोन नहीं आया", False),
    ("मुझे 10 बजे से पहले कॉल मत करना", False), ("Don't call me before 10 am", False), ("Call me later", False),
])
def test_do_not_call_words(reply, stop):
    assert says_do_not_call(reply) is stop


@pytest.mark.parametrize(("written", "masked"), [
    ("+91 00000 00007", "******07"), ("0000000008", "******08"), ("000000-00009", "******09"),
    ("00 00 00 00 11", "******11"), ("(000) 000-0012", "(******12"),
    ("call-2026-12-28-v1-a1 at 09-11", "call-2026-12-28-v1-a1 at 09-11"),
    ("2026-12-28 09-11 11-13 14-16", "2026-12-28 09-11 11-13 14-16"),
    ("2026-12-27T00:31:39+05:30", "2026-12-27T00:31:39+05:30"),
])
def test_phone_numbers_are_masked_but_dates_and_slots_are_not(written, masked):
    assert mask_phones(f"at {written} now") == f"at {masked} now"


def test_traces_do_not_show_local_paths():
    traceback = f'File "{config.ROOT}/repair_agent/llm.py", line 1'
    assert clean(traceback) == 'File "./repair_agent/llm.py", line 1'


def test_training_examples_match_the_schema():
    lines = (config.ROOT / "data" / "training_examples.jsonl").read_text(encoding="utf-8").splitlines()
    examples = [json.loads(line) for line in lines]
    assert len(examples) == 10
    for example in examples:
        assert set(example["input"]) == {"question", "booked_slot", "suggested_slot", "reply"}
        assert CustomerReply.model_validate(example["output"]).model_dump() == example["output"]
    assert {e["output"]["intent"] for e in examples} >= {"cancel", "unavailable", "question", "details"}
