"""The same two graphs, opened in LangGraph Studio with `make studio`.

The agents are not changed. Studio only sends an input, so this file adds what the command line
normally adds: fresh mock data, the first state and the services. In `phone_call` you are the
customer: the graph stops at `talk`, and your reply in Studio continues it. Studio reads the reply
as JSON, so type `1`, or a sentence in "quotes". Without quotes it sends an empty reply.
"""

import asyncio

from langgraph.types import interrupt

from repair_agent import calls, tracing  # noqa: F401  (tracing: keeps LangSmith off, like the other commands)
from repair_agent.app import open_app
from repair_agent.call_graph import build_call_graph
from repair_agent.call_state import CallServices, first_state
from repair_agent.channel import NO_LINE, ScriptedChannel
from repair_agent.day_graph import build_day_graph
from repair_agent.decision_agent import DayServices
from repair_agent.faq import Faq
from repair_agent.llm import ClaudeModel
from repair_agent.seed import load_conversations


class StudioChannel:
    """The person in Studio is the customer."""

    def dial(self, attempt: int) -> bool:
        return True

    def ask(self, text: str, turn: int) -> str | None:
        return str(interrupt(text)).strip() or None

    def say(self, text: str) -> None:
        pass  # shown in the transcript


app = open_app(ClaudeModel(), Faq())


def _start_call(given: dict) -> dict:
    visit_id, visit_date = int(given.get("visit_id") or 6), app.reset()
    call = {"id": calls.queue_call(app.pool, visit_id, visit_date, 1), "visit_id": visit_id, "attempt": 1}
    calls.start_call(app.pool, call["id"])
    return first_state(call, app.visit(visit_id), app.model.name)


def _start_day(given: dict) -> dict:
    return {"visit_date": str(app.reset()), "decisions": []}


def _make_call(call: dict, give_up: bool = False) -> dict:
    script = next(s for s in load_conversations() if s["in_day"] and s["visit_id"] == call["visit_id"])
    line = ScriptedChannel(script["replies"], script.get("answers", True), show=lambda text: None)
    return app.call(call, NO_LINE if give_up else line, give_up=give_up)


def _for_studio(graph, services, start, form: dict):
    """Give the graph its services, and turn Studio's short input into the full first state."""

    class StudioGraph(type(graph)):
        async def astream(self, input, config=None, **options):
            if isinstance(input, dict):  # a new run; a reply arrives as a Command
                input = await asyncio.to_thread(start, input)
            async for part in super().astream(input, config, **{**options, "context": services}):
                yield part

        def get_input_jsonschema(self, config=None) -> dict:
            return {"title": "Input", "type": "object", "properties": form}

        def get_context_jsonschema(self) -> None:
            return None  # the services are database connections, not something to fill in

    graph.__class__ = StudioGraph
    return graph


phone_call = _for_studio(
    build_call_graph(),
    CallServices(app.pool, app.records, app.model, app.faq, StudioChannel()),
    _start_call,
    form={"visit_id": {"title": "Visit Id", "type": "integer", "default": 6}},
)
visit_day = _for_studio(build_day_graph(), DayServices(app.pool, app.records, _make_call), _start_day, form={})
