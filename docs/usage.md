# Commands

Set up the project first, as shown in the [README](../README.md#run-it).

`make load`, `cases`, `day`, `talk`, `results`, `stack-day`, the trace commands and each new run in `make studio` first **erase this project's demo data** in both databases, and load it again.

| Command | What it does |
|---|---|
| `make cases` | Runs the 8 test cases and 4 variants, each on fresh data |
| `make day` | Runs all 10 calls and then the decision agent |
| `make cutoff` | After `make day`: gives slots that no human decided on to the waiting list |
| `make save-records` | After a MongoDB failure: copies what is missing |
| `make talk` | You type as the customer. `make talk VISIT=4` picks another visit. With `ASK=1`, the customer's language is not known, so the agent asks for it first |
| `make studio` | Opens both graphs in LangGraph Studio. Run `phone_call` and answer as the customer (`1`, or a sentence in "quotes"), or run `visit_day` for the whole day |
| `make test` | Runs the tests with a fake model. No key and no cost |
| `make show` | Table schema, schedule query, one MongoDB document, human cases |
| `make trace-good`, `make trace-failed` | Send one successful and one failed run to LangSmith |
| `make results` | Runs everything again and saves the output in `results/` |
| `make down`, `make clean` | Stop the databases. `clean` also deletes their data |

After `make day`, a person can close the open cases:

```bash
uv run python -m repair_agent queue                          # open cases, urgent first
uv run python -m repair_agent human release 3                # free the slot; the waiting list gets it
uv run python -m repair_agent human release 7                # nobody is waiting now, so the slot stays free
uv run python -m repair_agent human confirm 2 --slot 16-18   # confirm in another slot; the old one is offered to the waiting list
uv run python -m repair_agent human confirm 10               # confirm in the held slot
uv run python -m repair_agent human answered 8               # the question was answered
```

## With workers and the API (optional)

The commands above need only the databases. The same calls can also be made by several worker processes in Docker, started through a small HTTP API. This needs `AGENT_API_KEY` in `.env` (any long random text).

| Command | What it does |
|---|---|
| `make stack` | Builds the image and starts the databases, the API and 3 workers |
| `make stack-day` | Loads the mock data, starts the day through the API, waits and shows the result |
| `make load-test` | 500 made-up customers with 1 worker and then 3, with a fake model |

**In the evening:** after 20:00 the cut-off runs as soon as the calls finish, so `make stack-day` shows 8 visits and not 7. To see the day before its cut-off, start the stack with `CUTOFF_TIME=23:59 make stack`.

`make results` also starts this stack, so it needs `AGENT_API_KEY` too.

`docker compose up --scale worker=3` also works. The API listens on `127.0.0.1:8000`:

```bash
set -a; source .env; set +a      # makes AGENT_API_KEY available to curl
curl http://127.0.0.1:8000/health
curl -H "X-API-Key: $AGENT_API_KEY" -X POST http://127.0.0.1:8000/days/2026-12-28/calls
curl -H "X-API-Key: $AGENT_API_KEY" http://127.0.0.1:8000/days/2026-12-28/schedule
curl -H "X-API-Key: $AGENT_API_KEY" http://127.0.0.1:8000/cases
curl -H "X-API-Key: $AGENT_API_KEY" -H "Content-Type: application/json" \
     -d '{"action": "release"}' http://127.0.0.1:8000/cases/CASE_ID/close
```

The date must be tomorrow, because every message says "tomorrow". The actions are `confirm` (with an optional `"slot": "14-16"`), `release` and `answered`. Errors are 400 (bad input), 401 (no key), 404 (not found) and 409 (for example, the slot is full or the case is already closed).

## LangSmith traces

The LangSmith key is only needed for the two trace commands. Tracing is off by default. It is only on for commands with `--trace`, such as the two `make trace-` commands. Set `LANGSMITH_ENDPOINT` in `.env` to the region of your account.

- `make trace-good` sends one run called `phone_call`, with status success.
- `make trace-failed` makes a real model call with a timeout that is too short. It sends three runs with the same thread ID. The `phone_call` run with status **error** is the failed one. The other two show the same call continuing to the human handoff.
- `uv run python -m repair_agent day --trace` sends the whole day as one run called `visit_day`, with all three agents in it.
