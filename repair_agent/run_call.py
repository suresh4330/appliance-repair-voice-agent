"""Run one phone call, or continue one that stopped half-way."""

from repair_agent import bookings, calls, safety
from repair_agent.call_graph import safety_handoff
from repair_agent.call_state import CallServices, first_state, handoff
from repair_agent.llm import ModelFailed
from repair_agent.logs import log


def run_call(graph, services: CallServices, call: dict, give_up: bool = False) -> dict:
    """`call` is a row of the calls table. Its ID is the thread ID, so the saved state is found again.

    If the model fails, the graph run fails too, and shows as failed in LangSmith. The same
    saved call is then continued from the human handoff, so the customer is not forgotten.
    `give_up` sends a call that stopped too often the same way.
    """
    call_id = call["id"]
    thread = {"configurable": {"thread_id": call_id}}
    saved = graph.get_state(thread)
    if saved.values and not saved.next:  # finished earlier, but the queue was not updated
        calls.complete_call(services.pool, call_id)
        return saved.values

    log("call_continued" if saved.next else "call_started", call_id=call_id, visit_id=call["visit_id"])
    calls.start_call(services.pool, call_id)
    # Giving None instead of a first state means "continue from the last saved step".
    start = None
    if not saved.next:
        start = first_state(call, bookings.get_visit(services.pool, call["visit_id"]), services.model.name)
    # If only `finish` is left, the customer's choice is complete. Then the call simply finishes.
    decided = saved.values.get("handoff") or saved.values.get("outcome") or saved.next == ("finish",)
    if give_up and not decided:
        _send_to_human(graph, services, call, "Our call did not finish", start)
        start = None
    try:
        state = graph.invoke(start, thread, context=services, durability="sync")  # save before each next step
    except ModelFailed as error:
        log("model_failed", call_id=call_id, error=str(error))
        _send_to_human(graph, services, call, f"Our model did not work ({error})")
        state = graph.invoke(None, thread, context=services, durability="sync")
    calls.complete_call(services.pool, call_id)
    log("call_finished", call_id=call_id, visit_id=call["visit_id"], outcome=state["outcome"])
    return state


def _send_to_human(graph, services: CallServices, call: dict, reason: str, start: dict | None = None) -> None:
    """Change the saved state so that the call continues at human_handoff.

    The customer's last words may not have been read yet, so they get the safety word check here.
    A danger report or an opt-out is then the reason. Otherwise it is our failure.
    """
    words = calls.last_words(services.pool, call["id"])
    case = safety_handoff(
        services.pool, call["visit_id"], words, safety.reports_danger(words), safety.says_do_not_call(words)
    ) or handoff(
        f"{reason}, so a person must take over. Customer's last words: {words or 'none'}", our_failure=True
    )
    # Counts as the result of check_reply, whose next step for a handoff is human_handoff.
    graph.update_state(
        {"configurable": {"thread_id": call["id"]}}, {**(start or {}), **case}, as_node="check_reply"
    )
