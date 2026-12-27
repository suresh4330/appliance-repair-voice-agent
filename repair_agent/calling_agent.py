"""Agent 1: act on the customer's choice to confirm, cancel or reschedule.

The choice is saved in the visit when the call finishes, not here. A customer whose language
is not known is asked for it first.
"""

from repair_agent import calls
from repair_agent.call_state import CallState, Run, ask, decision, handoff
from repair_agent.messages import text

MAX_MENU_TRIES = 3
MAX_LANGUAGE_TRIES = 2


def calling_agent(state: CallState, runtime: Run) -> dict:
    if state["asking"] != "language":
        return _act_on_choice(state)

    language, log = state["language"], []
    if language:
        calls.save_language(runtime.context.pool, state["visit_id"], language)
        name = {"en": "English", "hi": "Hindi"}[language]
        log = [decision(state, "calling_agent", "language", f"Customer chose {name}")]
    update = _after_language(state)
    return update | {"decisions": log + update.get("decisions", [])}


def _after_language(state: CallState) -> dict:
    """Go on to the menu. Without a clear answer, the call goes on in both languages and nothing is saved."""
    if state["reading"]["intent"] in ("cancel", "reschedule", "unavailable"):  # already said what they want
        return _act_on_choice(state)
    if not state["language"] and state["tries"]["language"] < MAX_LANGUAGE_TRIES:
        return ask(state, "language", "ask_language", customer=state["customer"])
    return ask(state, "menu", "greeting", customer=state["customer"], slot=state["booked_slot"])


def _act_on_choice(state: CallState) -> dict:
    reading = state["reading"]
    intent = reading["intent"]
    if intent == "cancel":
        return {"outcome": "cancelled", "decisions": [
            decision(state, "calling_agent", "cancel", "Customer cancelled")]}
    if intent == "confirm":
        return {"choice": "confirm", "decisions": [
            decision(state, "calling_agent", "confirm", "Customer confirmed the visit")]}
    if intent in ("reschedule", "unavailable"):
        return {"choice": "reschedule", "decisions": [
            decision(state, "calling_agent", "reschedule", "Customer wants another time")]}

    if reading["question"]:  # the question was answered, so repeat the menu without counting a try
        return {"message": text("menu_again", state["language"])}
    if state["tries"]["menu"] >= MAX_MENU_TRIES:
        return handoff(f"No valid choice after {MAX_MENU_TRIES} tries")
    return ask(state, "menu", "menu_again")

