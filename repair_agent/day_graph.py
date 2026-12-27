"""The whole day as a LangGraph graph. This is where the three agents connect.

    queue_calls -> make_calls (calling agent + detail agent, one call graph per visit)
                       |  loops once more for people who did not answer
                       v
                decision agent: review_visits -> fill_free_slots -> save_schedule

The decision agent runs after all calls are finished. With workers, the calls come from
the queue instead, and one worker runs the same decision agent after the last call.
"""

from langgraph.graph import END, START, StateGraph

from repair_agent import calls
from repair_agent.decision_agent import DayServices, DayState, Run, build_decision_graph
from repair_agent.logs import log


def queue_calls(state: DayState, runtime: Run) -> dict:
    calls.queue_first_calls(runtime.context.pool, state["visit_date"])
    return {"rounds": 0}


def make_calls(state: DayState, runtime: Run) -> dict:
    """Make every waiting call. One broken call must not stop the others."""
    services, rounds = runtime.context, state["rounds"] + 1
    for call in calls.unfinished_calls(services.pool, state["visit_date"]):
        try:
            services.make_call(call)
        except Exception as error:
            log("call_crashed", call_id=call["id"], error=type(error).__name__)
    if rounds == calls.MAX_ATTEMPTS:  # no more rounds, so a call that is still open goes to a human
        for call in calls.unfinished_calls(services.pool, state["visit_date"]):
            services.make_call(call, give_up=True)
    return {"rounds": rounds}


def after_calls(state: DayState, runtime: Run) -> str:
    waiting = calls.unfinished_calls(runtime.context.pool, state["visit_date"])
    return "make_calls" if waiting and state["rounds"] < calls.MAX_ATTEMPTS else "decision_agent"


def build_day_graph():
    graph = StateGraph(DayState, context_schema=DayServices)
    graph.add_node(queue_calls)
    graph.add_node(make_calls)
    graph.add_node("decision_agent", build_decision_graph())
    graph.add_edge(START, "queue_calls")
    graph.add_edge("queue_calls", "make_calls")
    graph.add_conditional_edges("make_calls", after_calls, ["make_calls", "decision_agent"])
    graph.add_edge("decision_agent", END)
    return graph.compile(name="visit_day")
