"""One phone call as a LangGraph graph: the calling agent, the detail agent and the human handoff.

    dial -> talk -> check_reply -> calling_agent -> detail_agent -> talk ... -> finish -> save_records

Only `talk` waits for the customer and only `check_reply` and `answer_question` use the model.
No database transaction is open while either of them waits.
"""

from langgraph.graph import END, START, StateGraph
from psycopg_pool import ConnectionPool

from repair_agent import bookings, calls, records, safety
from repair_agent.call_state import NOTHING_SAID, CallServices, CallState, Run, ask, decision, handoff, said
from repair_agent.calling_agent import calling_agent
from repair_agent.detail_agent import detail_agent, next_missing
from repair_agent.faq import find_answer
from repair_agent.language import chosen_language, key_language, names_a_language
from repair_agent.llm import ModelFailed
from repair_agent.messages import text

MAX_TURNS = 12

KEYS = {"1": "confirm", "2": "cancel", "3": "reschedule"}
LANGUAGE_KEYS = ("1", "2")

# --- Nodes -----------------------------------------------------------------------------------


def dial(state: CallState, runtime: Run) -> dict:
    services = runtime.context
    # A saved "no answer" means the program stopped after dialling. Do not dial again.
    if not calls.saved_response(services.pool, state["call_id"], 0):
        if bookings.get_visit(services.pool, state["visit_id"])["do_not_call"]:
            return handoff("Not called: the customer asked not to be called again", say=None)
        if services.channel.dial(state["attempt"]):
            if state["language"] is None:
                return ask(state, "language", "ask_language", customer=state["customer"])
            return ask(state, "menu", "greeting", customer=state["customer"], slot=state["booked_slot"])

    calls.save_no_answer(services.pool, state["call_id"], state["visit_id"], state["visit_date"], state["attempt"])
    if state["attempt"] < calls.MAX_ATTEMPTS:
        reason = "No answer, so the call will be tried once more later"
        return {"outcome": "no_answer", "decisions": [decision(state, "calling_agent", "retry", reason)]}
    return handoff(f"No answer after {calls.MAX_ATTEMPTS} calls", say=None)


def talk(state: CallState, runtime: Run) -> dict:
    """Say the next message, wait for the reply and save it."""
    services, turn = runtime.context, state["turn"] + 1
    # If the program died right after this reply was saved, use that reply. Do not ask again.
    saved = calls.saved_response(services.pool, state["call_id"], turn)
    if saved:
        reply = saved["reply"]
    else:
        reply = services.channel.ask(state["message"], state["turn"])
        calls.save_response(services.pool, state["call_id"], turn, _kind_of(reply, state["asking"]), reply)
    state = {**state, "turn": turn}
    transcript = [said(state, "agent", state["message"]), said(state, "customer", reply)]
    return {"reply": reply, "turn": turn, "transcript": transcript}


def _kind_of(reply: str | None, asking: str) -> str:
    if not reply or not reply.strip():
        return "silence"
    if asking in ("language", "menu") and _pressed_key(reply):
        valid = LANGUAGE_KEYS if asking == "language" else KEYS
        return "key" if _pressed_key(reply) in valid else "wrong_key"
    return "speech"


def _pressed_key(reply: str) -> str | None:
    """'1' or '१' (Hindi digit) both give '1'. Words give None. '02' stays '02', which is a wrong key."""
    reply = reply.strip()
    if not reply.isdecimal():
        return None
    return str(int(reply)) if len(reply) == 1 else reply


def check_reply(state: CallState, runtime: Run) -> dict:
    """Read one reply. Danger and "do not call me" are handled before anything else."""
    services, reply = runtime.context, state["reply"] or ""
    source, on_language = _kind_of(state["reply"], state["asking"]), state["asking"] == "language"
    language = chosen_language(reply) if on_language else None
    if source == "speech":
        danger, do_not_call = safety.reports_danger(reply), safety.says_do_not_call(reply)
        # A slot the customer has refused is not shown, so "any time is fine" cannot bring it back.
        booked_slot = None if state["away"] else state["booked_slot"]
        try:
            reading = services.model.read_reply(
                reply, state["message"], booked_slot, state["suggested_slot"]
            ).model_dump()
            source = services.model.name
        except ModelFailed:
            if not danger and not do_not_call and not language:
                raise
            reading, source = dict(NOTHING_SAID), "safety_words" if danger or do_not_call else "language_words"
        reading["danger"] |= danger
        reading["do_not_call"] |= do_not_call
    else:
        reading = {**NOTHING_SAID, "intent": "unclear" if on_language else KEYS.get(_pressed_key(reply), "unclear")}

    if on_language:
        # Here 1 means English, and "yes" has nothing to confirm yet. "Please cancel my visit" does count.
        if key_language(reply) or reading["intent"] == "confirm":
            reading["intent"] = "unclear"
        # "Can you speak Hindi?" is an answer to us, not a question for the FAQ.
        if reading["question"] and names_a_language(reading["question"]):
            reading["question"] = None

    update = {"reading": reading, "extracted": [{"turn": state["turn"], "source": source, "json": reading}]}
    if on_language:
        update["language"] = language
    update |= safety_handoff(services.pool, state["visit_id"], reply, reading["danger"], reading["do_not_call"])
    if "handoff" not in update and state["turn"] >= MAX_TURNS + state["tries"].get("language", 0):
        update |= handoff(f"No result after {MAX_TURNS} replies")
    return update


def safety_handoff(pool: ConnectionPool, visit_id: int, reply: str, danger: bool, do_not_call: bool) -> dict:
    """The handoff for a danger report or an opt-out. Empty if the reply has neither."""
    update = {}
    if do_not_call:
        calls.set_do_not_call(pool, visit_id)
        update = handoff("Customer asked not to be called again", say="do_not_call")
    if danger:  # second, so that its message and urgency win when a reply says both
        say = "danger_gas" if safety.mentions_gas(reply) else "danger"
        update = handoff(f"Danger reported: {reply}", urgency="urgent", say=say)
    return update


def answer_question(state: CallState, runtime: Run) -> dict:
    """Speak the stored FAQ answer, or say it is not there and give the question to a human."""
    services, question = runtime.context, state["reading"]["question"]
    try:
        entry, entries = find_answer(services.faq, services.model, question)
    except ModelFailed:  # the customer's other details are fine, so the call goes on
        entry, entries = None, []
    searched = [{"id": found["id"], "score": found["score"]} for found in entries]
    if entry:
        answers = {"en": entry["answer"], "hi": entry["answer_hi"]}
        words = answers.get(state["language"]) or " ".join(answers.values())
        log = decision(state, "detail_agent", "faq_answered", f"Answered from FAQ entry '{entry['id']}'",
                       question=question, source=entry["id"], searched=searched)
    else:
        words, reason = text("faq_not_found", state["language"]), f"Question not in the FAQ: {question}"
        bookings.add_question_case(services.pool, state["visit_id"], state["call_id"], state["turn"], reason)
        log = decision(state, "detail_agent", "faq_not_found", reason, question=question,
                       searched=searched, sent_to_human=True, urgency="normal")
    services.channel.say(words)
    return {"transcript": [said(state, "agent", words)], "decisions": [log]}


def human_handoff(state: CallState, runtime: Run) -> dict:
    """Put the case in the human queue. The program does not wait for the human."""
    services, case = runtime.context, state["handoff"]
    # The slot stays held, unless the customer said they will not be home in it. Only that slot is
    # freed: after a crash, the visit may already have the new slot they agreed to.
    bookings.hand_to_human(
        services.pool, state["visit_id"], state["call_id"], case["reason"], case["urgency"],
        release_slot=state["booked_slot"] if state["away"] else None, our_failure=case["our_failure"],
    )
    log = decision(state, "human_handoff", "send_to_human", case["reason"],
                   sent_to_human=True, urgency=case["urgency"])
    update = {"outcome": "failed" if case["our_failure"] else "needs_human", "decisions": [log]}
    if case["say"]:
        words = text(case["say"], state["language"])
        services.channel.say(words)
        update["transcript"] = [said(state, "agent", words)]
    return update


def finish(state: CallState, runtime: Run) -> dict:
    """Save the result in PostgreSQL. Only here does a visit become confirmed, rescheduled or cancelled."""
    services, outcome, update = runtime.context, state["outcome"], {}
    if outcome is None:
        outcome = "confirmed" if state["booked_slot"] == state["first_slot"] else "rescheduled"
    reasons = {
        "confirmed": "Customer kept the booked time" if state["choice"] == "reschedule"
        else "Customer confirmed the visit",
        "rescheduled": f"Customer moved the visit from {state['first_slot']} to {state['booked_slot']}",
        "cancelled": "Customer cancelled",
    }
    if outcome in reasons:
        bookings.finish_visit(services.pool, state["visit_id"], outcome, reasons[outcome])
        words = text(outcome, state["language"], slot=state["booked_slot"])
        services.channel.say(words)
        update["transcript"] = [said(state, "agent", words)]
    calls.record_outcome(services.pool, state["call_id"], outcome)
    return {**update, "outcome": outcome}


def save_records(state: CallState, runtime: Run) -> None:
    """Copy the call to MongoDB. If MongoDB is down, the call is marked and copied later."""
    services = runtime.context
    if not records.save_call(services.pool, services.records, state):
        calls.mark_records_missing(services.pool, state["call_id"])


# --- Routes ----------------------------------------------------------------------------------


def after_dial(state: CallState) -> str:
    if state["handoff"]:
        return "human_handoff"
    return "finish" if state["outcome"] else "talk"


def after_check(state: CallState) -> str:
    if state["handoff"]:
        return "human_handoff"
    return "answer_question" if state["reading"]["question"] else _agent_for(state)


def _agent_for(state: CallState) -> str:
    return "calling_agent" if state["asking"] in ("language", "menu") else "detail_agent"


def after_calling_agent(state: CallState) -> str:
    if state["handoff"]:
        return "human_handoff"
    if state["outcome"]:
        return "finish"
    return "detail_agent" if state["choice"] else "talk"


def after_detail_agent(state: CallState) -> str:
    if state["handoff"]:
        return "human_handoff"
    return "finish" if state["outcome"] or next_missing(state) is None else "talk"


def build_call_graph(checkpointer=None):
    graph = StateGraph(CallState, context_schema=CallServices)
    for node in (
        dial, talk, check_reply, answer_question, calling_agent, detail_agent, human_handoff, finish, save_records
    ):
        graph.add_node(node)

    graph.add_edge(START, "dial")
    graph.add_conditional_edges("dial", after_dial, ["talk", "human_handoff", "finish"])
    graph.add_edge("talk", "check_reply")
    graph.add_conditional_edges(
        "check_reply", after_check, ["human_handoff", "answer_question", "calling_agent", "detail_agent"]
    )
    graph.add_conditional_edges("answer_question", _agent_for, ["calling_agent", "detail_agent"])
    graph.add_conditional_edges(
        "calling_agent", after_calling_agent, ["detail_agent", "talk", "finish", "human_handoff"]
    )
    graph.add_conditional_edges("detail_agent", after_detail_agent, ["talk", "finish", "human_handoff"])
    graph.add_edge("human_handoff", "finish")
    graph.add_edge("finish", "save_records")
    graph.add_edge("save_records", END)
    return graph.compile(checkpointer=checkpointer, name="phone_call")
