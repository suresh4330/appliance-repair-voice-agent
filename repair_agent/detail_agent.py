"""Agent 2: collect the problem, the landmark and the preferred slot, one question at a time.

A new slot is booked at once, so nobody else can take it. The visit only becomes
confirmed or rescheduled when the call finishes.
"""

from psycopg_pool import ConnectionPool

from repair_agent import bookings
from repair_agent.call_state import CallState, Run, ask, decision, handoff

MAX_DETAIL_TRIES = 2


def detail_agent(state: CallState, runtime: Run) -> dict:
    pool, reading = runtime.context.pool, state["reading"]
    intent, wanted = reading["intent"], reading["preferred_slot"]

    if intent == "cancel":
        return {"outcome": "cancelled", "decisions": [
            decision(state, "detail_agent", "cancel", "Customer cancelled while giving details")]}

    update = {
        "problem": reading["appliance_problem"] or state["problem"],
        "landmark": reading["address_landmark"] or state["landmark"],
        "suggested_slot": None,  # a suggestion only counts for the very next reply
        "decisions": [],
    }
    bookings.save_details(pool, state["visit_id"], update["problem"], update["landmark"])

    will_be_away = intent == "unavailable" and not state["away"]
    if will_be_away:
        reason = "Customer will not be home in the booked slot, so it is not confirmed"
        update |= {"away": True, "agreed_slot": None,
                   "decisions": [decision(state, "detail_agent", "undo_confirmation", reason)]}
    elif intent == "reschedule" and not wanted:  # "another time, please"
        update |= {"choice": "reschedule", "agreed_slot": None}
    if reading["slot_certainty"] == "otherday":
        return update | handoff("Customer wants a day other than tomorrow")
    if will_be_away and not wanted:
        return update | ask(state, "slot", "offer_new_time")

    state = {**state, **update}
    if wanted:
        slot_update = _handle_slot(state, pool, wanted, reading["slot_certainty"] == "exact")
        slot_update["decisions"] = update["decisions"] + slot_update.get("decisions", [])
        update |= slot_update
        if "message" in update or "handoff" in update:
            return update
        state = {**state, **update}

    missing = next_missing(state)
    if missing is None:
        return update
    if reading["question"] and intent == "question" and state["asking"] == missing:
        # Only a question, and it was answered. Ask the same thing again without counting a try.
        update.pop("suggested_slot")
        return update
    if state["tries"].get(missing, 0) >= MAX_DETAIL_TRIES:
        return update | handoff(f"No clear answer about the {missing}. Last reply: {state['reply'] or 'silence'}")
    if missing != "slot":
        return update | ask(state, missing, f"ask_{missing}")
    if state["away"]:
        return update | ask(state, "slot", "offer_new_time")
    if state["choice"] == "confirm":
        return update | ask(state, "slot", "ask_slot_booked", slot=state["booked_slot"])
    return update | ask(state, "slot", "ask_slot")


def next_missing(state: CallState) -> str | None:
    """Someone who changes the time is asked for the slot first. Others are asked for it last."""
    values = {"problem": state["problem"], "landmark": state["landmark"], "slot": state["agreed_slot"]}
    slot_first = state["choice"] == "reschedule" or state["away"]
    order = ["slot", "problem", "landmark"] if slot_first else ["problem", "landmark", "slot"]
    return next((item for item in order if not values[item]), None)


def _handle_slot(state: CallState, pool: ConnectionPool, wanted: str, certain: bool) -> dict:
    """Book a clear choice, suggest a slot for a vague one, or offer free slots if it is full."""
    booked = state["booked_slot"]
    # Until the customer agrees again, no slot is agreed. The next unclear reply goes to a human.
    not_agreed = {"agreed_slot": None, "tries": {**state["tries"], "slot": MAX_DETAIL_TRIES}}

    if certain and wanted == booked:
        return {"agreed_slot": booked, "away": False}
    if certain:
        try:
            bookings.move_visit(pool, state["visit_id"], wanted)
            log = decision(state, "detail_agent", "move", f"Slot changed from {booked} to {wanted}")
            return {"agreed_slot": wanted, "booked_slot": wanted, "away": False, "decisions": [log]}
        except bookings.SlotFull:
            pass  # the old slot is still held; offer free ones below
    elif state["tries"].get("slot", 0) >= MAX_DETAIL_TRIES:
        return {**not_agreed, **handoff(f"Preferred time still unclear. Last reply: {state['reply']}")}
    elif wanted == booked or wanted in {p["slot"] for p in bookings.free_places(pool, state["visit_date"])}:
        log = decision(state, "detail_agent", "suggest_slot", f"Reply was vague, so {wanted} was suggested")
        return {**ask(state, "slot", "suggest_slot", slot=wanted), **not_agreed,
                "suggested_slot": wanted, "decisions": [log]}

    log = decision(state, "detail_agent", "slot_full", f"{wanted} is full, so the old slot is still held")
    options = bookings.nearest_free_slots(pool, state["visit_date"], wanted, exclude=booked)
    if state["offered_free_slots"] or not options:
        return {**not_agreed, **handoff(f"Wanted {wanted}, which is full, and no free slot suited"),
                "decisions": [log]}
    return {**ask(state, "slot", "slot_full", wanted=wanted, options=options), **not_agreed,
            "offered_free_slots": True, "decisions": [log]}
