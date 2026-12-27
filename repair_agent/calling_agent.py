"""Agent 1: act on the customer's choice to confirm, cancel or reschedule.

The choice is saved in the visit when the call finishes, not here.
"""

from repair_agent.call_state import CallState, Run, ask, decision, handoff
from repair_agent.messages import text

MAX_MENU_TRIES = 3


def calling_agent(state: CallState, runtime: Run) -> dict:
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
