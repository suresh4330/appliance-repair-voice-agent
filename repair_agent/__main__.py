"""Command line: python -m repair_agent <command>. See the README or --help."""

import argparse
import os
import signal
import sys
import threading
import time
from datetime import UTC, datetime

import httpx
from pymongo.errors import PyMongoError

from repair_agent import bookings, config, tracing
from repair_agent.app import App, open_app
from repair_agent.channel import ScriptedChannel, TypedChannel
from repair_agent.errors import BadRequest, Conflict, NotFound
from repair_agent.logs import setup_logging
from repair_agent.seed import forget_language, load_conversations

STACK_DAY_LIMIT_SECONDS = 300


def cases(app: App, args) -> None:
    """Run each test case on fresh data, so one case cannot change another."""
    print(f"Test cases. Model: {app.model.name}. Run at {_now()}.")
    for script in load_conversations():
        if args.only and script["id"] != args.only or not (script["id"][0].isdigit() or args.only):
            continue
        visit_date = app.reset()
        if script.get("forget_language"):
            forget_language(app.pool, script["visit_id"])
        before = app.visit(script["visit_id"])
        print(f"\n=== Case {script['id']}: {script['title']} ===")
        print(f"  Customer {before['customer']}, visit {before['id']}, {before['technician']} at {before['slot']}")
        channel = ScriptedChannel(script["replies"], script.get("answers", True))
        _call_twice_if_needed(app, script["visit_id"], visit_date, channel)
        _print_result(app, script["visit_id"])
    print(f"\nModel use: {app.model.usage_line()}")


def _call_twice_if_needed(app: App, visit_id: int, visit_date, channel) -> None:
    state = app.call_visit(visit_id, visit_date, channel)
    if state["outcome"] == "no_answer":
        print("  (waits for the second round)")
        app.call_visit(visit_id, visit_date, channel, attempt=2)


def _print_questions(app: App) -> None:
    """Each question a customer asked, with the FAQ entry that answered it."""
    try:
        rows = list(app.records.decision_logs.find({"question": {"$exists": True}}).sort("visit_id"))
    except PyMongoError:
        print("  MongoDB cannot be read now. When it is back, run: make save-records")
        return
    for row in rows:
        result = f"answered from FAQ entry '{row['source']}'" if "source" in row else "not in the FAQ, sent to a human"
        print(f"  Question on visit {row['visit_id']}: {row['question']} -> {result}")


def _print_result(app: App, visit_id: int) -> None:
    visit = app.visit(visit_id)
    place = f"{visit['technician']} at {visit['slot']}" if visit["slot"] else "no slot (freed)"
    on_schedule = "yes" if visit["status"] in ("confirmed", "rescheduled") else "no"
    print(f"  RESULT: {visit['status']}, {place}, on schedule: {on_schedule}")
    print(f"    reason: {visit['status_reason']}")
    if visit["do_not_call"]:
        print("    do-not-call flag: saved")
    for case in bookings.open_cases(app.pool):
        if case["visit_id"] == visit_id:
            ours = ", our failure" if case["our_failure"] else ""
            print(f"    human queue: {case['kind']} ({case['urgency']}{ours}): {case['reason']}")
    _print_questions(app)


def day(app: App, args) -> None:
    """The full day: 10 calls, then the decision agent."""
    visit_date = app.reset()
    scripts = _day_scripts()
    print(f"Calls for visits on {visit_date}. Model: {app.model.name}. Run at {_now()}.")

    def channel_for(call: dict) -> ScriptedChannel:
        script = scripts[call["visit_id"]]
        print(f"\n--- {call['id']}: {script['title']} ---")
        return ScriptedChannel(script["replies"], script.get("answers", True))

    result = app.run_day(visit_date, channel_for)
    print("\n=== Decision agent: one line for each choice ===")
    for d in result["decisions"]:
        print(f"  {d['customer']:<9}{d['action']:<24}{d['reason']}")
    print("\n=== Customer questions ===")
    _print_questions(app)
    show_schedule(app, args)
    show_queue(app, args)
    print(f"\nModel use: {app.model.usage_line()}")


def _day_scripts() -> dict[int, dict]:
    return {script["visit_id"]: script for script in load_conversations() if script["in_day"]}


def talk(app: App, args) -> None:
    """You type as the customer of one visit."""
    visit_date = app.reset()
    if args.ask_language:
        forget_language(app.pool, args.visit)
    print(f"You are {app.visit(args.visit)['customer']}. Type 1, 2, 3 or any sentence. An empty line is silence.\n")
    _call_twice_if_needed(app, args.visit, visit_date, TypedChannel())
    _print_result(app, args.visit)
    print(f"\nModel use: {app.model.usage_line()}")


def show_schedule(app: App, args) -> None:
    rows = bookings.schedule(app.pool, config.tomorrow())
    print("\n=== Tomorrow's schedule by technician ===")
    for row in rows:
        print(f"  {row['technician']:<8}{row['slot']:<8}{row['customer']:<9}{row['appliance']:<17}{row['status']}")


def show_queue(app: App, args) -> None:
    """Only a slot that waits for a decision is "held". A visit with just a question is booked as normal."""
    print("\n=== Human queue ===")
    for case in bookings.open_cases(app.pool):
        word = "held" if case["visit_status"] == "needs_human" else "booked"
        slot = f"{case['slot']} {word}" if case["slot"] else "no slot"
        notes = " [DO NOT CALL]" * case["do_not_call"] + " [our failure]" * case["our_failure"]
        print(f"  visit {case['visit_id']:<4}{case['customer']:<9}{case['kind']:<10}{case['urgency']:<8}{slot:<14}"
              f"{case['reason']}{notes}")


def human(app: App, args) -> None:
    """A person closes the oldest open case of a visit."""
    kind = "question" if args.action == "answered" else "visit"
    case = next((c for c in bookings.open_cases(app.pool) if (c["visit_id"], c["kind"]) == (args.visit, kind)), None)
    if case is None:
        raise NotFound(f"Visit {args.visit} has no open {kind} case.")
    results = app.close_case(case["id"], args.action, args.slot)
    print(f"Visit {args.visit}: closed the {kind} case as '{args.action}'. It was: {case['reason']}")
    _print_waiting(results)
    show_schedule(app, args)


def _print_waiting(results: list[dict]) -> None:
    for row in results:
        print(f"  {row['customer']}: {row['reason']}")


def cutoff(app: App, args) -> None:
    """Give up slots that no human has decided on. Workers do this by themselves in the evening."""
    visit_date = config.tomorrow()
    automatic = bookings.day_view(app.pool, visit_date)["cutoff_at"] or config.cutoff_for(visit_date)
    print(f"Cut-off for {visit_date}, run by hand at {_now()}. "
          f"Workers run it by themselves at {automatic.astimezone(config.TIMEZONE):%Y-%m-%d %H:%M} IST.")
    result = app.cut_off(visit_date)
    for row in result["given_up"]:
        print(f"  Visit {row['visit_id']} ({row['customer']}) gives up {row['slot']}. The human case stays open.")
    if not result["given_up"]:
        print("  No slot to give up.")
    print("Waiting list:")
    _print_waiting(result["waiting"])
    show_schedule(app, args)
    show_queue(app, args)


def save_records(app: App, args) -> None:
    """After a MongoDB failure: copy everything that is missing. Workers do this by themselves."""
    copied = 0
    while app.save_missing_records():
        copied += 1
    print(f"Copied {copied} missing records.")
    if not bookings.is_decided(app.pool, config.tomorrow()):
        print("Tomorrow's visits are not decided yet, so there are no decisions to copy.")
    elif app.save_day_decisions(config.tomorrow()):
        print("MongoDB is up to date.")
    else:
        print("MongoDB is still down.")


def worker(app: App, args) -> None:
    """Make queued calls until stopped. The mock customers answer from data/conversations.json."""
    from repair_agent.worker import run_worker

    scripts = _day_scripts()

    def channel_for(call: dict) -> ScriptedChannel:
        script = scripts.get(call["visit_id"], {"replies": [], "answers": False})
        return ScriptedChannel(script["replies"], script.get("answers", True), show=lambda line: None)

    stop = threading.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        signal.signal(name, lambda number, frame: stop.set())
    run_worker(app, channel_for, stop)


def stack_day(app: App, args) -> None:
    """Start tomorrow's calls through the API and wait for the workers in Docker to finish."""
    visit_date = config.tomorrow()
    address, headers = f"http://127.0.0.1:{config.API_PORT}", {"X-API-Key": os.getenv("AGENT_API_KEY", "")}
    answer = httpx.post(f"{address}/days/{visit_date}/calls", headers=headers)
    print(f"POST /days/{visit_date}/calls -> {answer.status_code} {answer.text}")
    answer.raise_for_status()
    deadline = time.monotonic() + STACK_DAY_LIMIT_SECONDS
    while True:
        day = httpx.get(f"{address}/days/{visit_date}/schedule", headers=headers).json()
        # Late in the evening the cut-off is due as soon as the calls are done, so wait for it too.
        cutoff_due = day["status"] == "done" and datetime.fromisoformat(day["cutoff_at"]) <= datetime.now(UTC)
        if day["status"] in ("done", "closed") and not cutoff_due:
            break
        if time.monotonic() > deadline:
            sys.exit(f"Stopped waiting after {STACK_DAY_LIMIT_SECONDS} seconds. The last status was '{day['status']}'. "
                     "See: docker compose logs worker")
        time.sleep(1)
    print(f"GET /days/{visit_date}/schedule -> status {day['status']}, {len(day['visits'])} visits")
    with app.pool.connection() as conn:
        rows = conn.execute("SELECT id, worker, outcome FROM calls ORDER BY ended_at").fetchall()
    print("\n=== Which worker made each call ===")
    for row in rows:
        print(f"  {row['id']:<26}{row['worker']:<18}{row['outcome']}")
    show_schedule(app, args)
    show_queue(app, args)


def api(app: App, args) -> None:
    import uvicorn

    from repair_agent.api import create_api

    # A container listens on all its own addresses; compose.yaml publishes the port on 127.0.0.1 only.
    uvicorn.run(create_api(app, os.getenv("AGENT_API_KEY", "")), host=config.API_HOST, port=config.API_PORT)


def _now() -> str:
    return datetime.now(config.TIMEZONE).strftime("%Y-%m-%d %H:%M IST")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m repair_agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("load", help="create the tables and load fresh mock data")
    one = commands.add_parser("cases", help="run the 8 test cases, each on fresh data")
    one.add_argument("--only", help="run one conversation, for example 4b or normal-confirm")
    whole = commands.add_parser("day", help="run all 10 calls and the decision agent")
    typed = commands.add_parser("talk", help="type as the customer yourself")
    typed.add_argument("--visit", type=int, default=8)
    typed.add_argument("--ask-language", action="store_true", help="as if the customer's language is not known")
    for command in (one, whole):  # not the typed mode, where a person may type something private
        command.add_argument("--trace", action="store_true", help="send this run to LangSmith")
        command.add_argument("--force-timeout", action="store_true", help="make every model call time out")
    commands.add_parser("schedule", help="show tomorrow's schedule")
    commands.add_parser("queue", help="show the open human cases")
    person = commands.add_parser("human", help="close a human case")
    person.add_argument("action", choices=["confirm", "release", "answered"])
    person.add_argument("visit", type=int)
    person.add_argument("--slot", choices=config.SLOTS, help="confirm in this slot instead")
    commands.add_parser("cutoff", help="give up slots that no human has decided on")
    commands.add_parser("save-records", help="after a MongoDB failure, copy what is missing")
    commands.add_parser("worker", help="make queued calls until stopped")
    commands.add_parser("api", help="start the HTTP API")
    commands.add_parser("stack-day", help="start the day through the API and wait for the workers")
    return parser


def main() -> None:
    args = _parser().parse_args()
    setup_logging()
    model = faq = None
    if args.command in ("cases", "day", "talk", "worker"):
        # Imported here because loading the embedding model takes a few seconds.
        from repair_agent.faq import Faq
        from repair_agent.llm import ClaudeModel

        if not os.getenv("ANTHROPIC_API_KEY"):
            sys.exit("ANTHROPIC_API_KEY is empty. Put it in .env first.")
        model = ClaudeModel(timeout=0.01, max_retries=0) if getattr(args, "force_timeout", False) else ClaudeModel()
        faq = Faq()
    app = open_app(model, faq)
    commands = {
        "cases": cases, "day": day, "talk": talk, "schedule": show_schedule, "queue": show_queue, "human": human,
        "cutoff": cutoff, "save-records": save_records, "worker": worker, "api": api, "stack-day": stack_day,
    }
    try:
        if args.command == "load":
            print(f"Loaded mock data for {app.reset()}.")
        else:
            with tracing.tracing(getattr(args, "trace", False)):
                commands[args.command](app, args)
    except (BadRequest, NotFound, Conflict) as error:  # for example, a visit that is not waiting for a human
        sys.exit(str(error))
    finally:
        app.pool.close()


if __name__ == "__main__":
    main()
