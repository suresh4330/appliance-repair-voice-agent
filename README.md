# Repair visit agent

A home appliance repair service has 10 visits booked for tomorrow. This program "calls" each customer by text, confirms the visit, collects details and builds tomorrow's schedule, so technicians do not reach locked homes.

It has three agents, connected with LangGraph:

1. **Calling agent:** "Press 1 to confirm tomorrow's visit, 2 to cancel, 3 to reschedule."
2. **Detail agent:** asks for the appliance problem, an address landmark and the preferred time slot, in Hindi or English, and turns the reply into JSON.
3. **Decision agent:** builds the schedule, fills free slots from the waiting list and gives a one-line reason for each choice.

Unclear and urgent cases go to a human. All data is mock data. There are no real phone calls.

- [Flow diagram](docs/flow.md)
- [Integration design](docs/integration.md)
- [Saved results](results/)
- LangSmith traces: [one successful run](https://aws.smith.langchain.com/public/f38fd39f-aff0-4eca-b84c-eef490bbf1a2/r) (the whole day) and [one failed run](https://aws.smith.langchain.com/public/2331e299-5cce-4b34-81fa-58808b1d4a32/r) (a forced model timeout)

## Setup

You need Docker, [uv](https://docs.astral.sh/uv/) and `make`. uv installs Python 3.13 by itself if it is missing.

```bash
cp -n .env.example .env # keeps an .env you already have; put your Anthropic key in it
uv sync
make load               # starts both databases and loads the mock data
```

`make load`, `cases`, `day`, `talk`, `results`, `stack-day`, the trace commands and each new run in `make studio` first **erase this project's demo data** in both databases, and load it again.

The LangSmith key is only needed for the two trace commands. The first run downloads the embedding model (about 220 MB).

## Commands

| Command | What it does |
|---|---|
| `make cases` | Runs the 8 test cases and 4 variants, each on fresh data |
| `make day` | Runs all 10 calls and then the decision agent |
| `make cutoff` | After `make day`: gives slots that no human decided on to the waiting list |
| `make save-records` | After a MongoDB failure: copies what is missing |
| `make talk` | You type as the customer. `make talk VISIT=4` picks another visit |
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

### With workers and the API (optional)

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

## How each test case is handled

| # | Customer | What the agent does | Result |
|---|---|---|---|
| 1 | Presses 7 | Saves the wrong key and repeats the menu. After 3 wrong keys, a human takes over | Slot held, not on the schedule |
| 2 | Does not answer | Saves "no answer" and calls once more after the first round. Then a human takes over | Slot held, not on the schedule |
| 3 | Presses 1, then "Actually, I will not be home" | Undoes the confirmation. Offers another time or cancelling | Moved to 4 to 6 pm, old slot freed. With no clear choice, a human takes over and the old slot is freed |
| 4 | "Come sometime after lunch, maybe" | Suggests 2 to 4 pm, if it is free, and asks once. If it is full, offers the nearest free slots | Still unclear, so a human takes over and the slot is held. If they say yes, the visit moves |
| 5 | Asks for a full slot | The database refuses it. The agent offers the nearest free slots | Moved to a free slot. If none suits, the old slot is held and a human takes over |
| 6 | Burning smell | Tells them to switch the appliance off, and to unplug it only if it is safe. A gas smell has its own message: touch no switch, go outside | Urgent human case, slot held |
| 7 | "How much will the repair cost?" | Says it is not in the price list or FAQ, and continues the call | The question goes to a human. The visit stays confirmed |
| 8 | "Do not call me again" | Saves the flag, cancels any waiting call and ends politely | A human decides about the visit, slot held |

Full conversations are in [results/test_cases.txt](results/test_cases.txt) and [results/full_day.txt](results/full_day.txt). The full day also has a question that the FAQ can answer, with its source. [results/cutoff.txt](results/cutoff.txt) shows the cut-off, and [results/three_workers_day.txt](results/three_workers_day.txt) shows the same day made by 3 workers.

## How it works

**The model has two jobs.** It turns free text into JSON, and it picks the FAQ entry that answers a question. Plain code does the rest: key presses, booking rules, the schedule and everything the agent says. The model is `claude-haiku-5-5`, called through LangChain with structured output.

**Safety comes first.** Every spoken reply is checked for danger and "do not call me", by a word check in plain code and by the model. If either one says yes, it counts. If the model is down, the word check still works. A reply can be both: then the case is urgent and the do-not-call flag is saved too.

**A visit is confirmed only when the call finishes.** A new slot is held at once, but if the call breaks off, the visit goes to a human and not on the schedule.

**FAQ search (RAG).** `data/faq.json` has 10 entries with fixed fees only, in English and Hindi. The questions are embedded on this machine with a small multilingual model. The model gets the 5 closest entries and picks one, or none. The agent then speaks the stored answer word for word, so a price cannot be changed. If no entry fits, a human gets the question and the call goes on.

**No double booking.** Two partial unique indexes in PostgreSQL do this:

- one active visit per technician, date and slot
- one active slot per visit

Old bookings stay in the table with `active = false`, so a freed slot can be used again. Moving a visit frees the old slot and takes the new one in one transaction. If the new slot is full, nothing changes.

**Repeating is safe.** Every row and document has a fixed ID, such as `call-2026-12-28-v4-a1`. If a step runs again after a crash, it does not create duplicates, and it does not undo what a person did in the meantime. PostgreSQL is written first and MongoDB second. If MongoDB is down, the day goes on. The call is marked, and its record is copied later from LangGraph's saved state. Workers do this by themselves. Without workers, run `make save-records`.

**Held slots have a cut-off.** A slot that waits for a human stays empty until someone decides. At 20:00 Indian time on the evening before the visits, every held slot is given to the waiting list. Two kinds of cases keep their slot: urgent ones (danger), and those where our own system failed. The human case stays open, and a human can still confirm the visit in another free slot. Workers do this by themselves (`CUTOFF_TIME` changes the time). Without workers, run `make cutoff`. If the calls finish after that time, workers run the cut-off straight away. The cost: some customers who still wanted the visit lose their slot. For example, those who missed both calls, or who confirmed but whose time stayed unclear.

**Several workers can share the calls.** The `calls` table is the queue.

- A worker claims a call with `FOR UPDATE SKIP LOCKED`, so two workers never get the same one.
- The claim is a lease: a random token and a 30 second limit, which the worker renews while it works. If the worker dies, the limit passes, and another worker continues the call from LangGraph's saved state.
- A slow worker may come back after its lease was taken. Every database use of a call first checks the token in the same transaction, so the old worker can change nothing. This covers LangGraph's saved state and the MongoDB write too.
- After 2 takeovers, the call goes to a human.
- The worker that finds no calls left for the day runs the decision agent. The day's row changes status in one statement, so only one worker gets it. If that worker dies, another one runs it again, with the same result.

**When the model fails,** the call has a 20 second timeout and one retry. After that the graph run fails, and the same saved call continues at the human handoff. The case is marked as our failure and shows the customer's last words. A call that was stopped too often ends the same way.

**Load test.** The same 500 made-up customers (542 calls) took 118 seconds with 1 worker and 47 seconds with 3. That is 2.5 times faster. The model is fake, with a fixed 50 ms delay, so this measures the workers and the databases, not the real model. In both runs, every customer had exactly one outcome, the same in both databases and in the visit itself, no technician slot was used twice, and no call was left over. The test ends with an error if one of these checks fails. Five full runs on this computer, which was also doing other work, gave between 2.5 and 3.0 times. See [results/load_test.txt](results/load_test.txt).

## Why each kind of data is in its database

**PostgreSQL** holds customers, technicians, visits, slot bookings, the waiting list, calls, call responses, the human queue and the final schedule. These have strict rules and links between them. Transactions and unique indexes are what stop a double booking. LangGraph's saved state is also here.

**MongoDB** holds call transcripts, extracted JSON and agent decision logs. Each call is one document with a different length and shape. It is written once, read as a whole, and no booking rule depends on it.

The final schedule is a view over the bookings, not a second table, so the two can never disagree.

## Files

| File | What is in it |
|---|---|
| `repair_agent/day_graph.py` | The day graph, which connects the three agents |
| `repair_agent/call_graph.py` | The call graph: nodes, routes and human handoff |
| `repair_agent/calling_agent.py`, `detail_agent.py`, `decision_agent.py` | The three agents |
| `repair_agent/bookings.py` | All booking rules and the human queue |
| `repair_agent/llm.py`, `schemas.py` | Model calls, prompts and the JSON format |
| `repair_agent/faq.py`, `safety.py`, `messages.py` | FAQ search, safety words, fixed messages |
| `repair_agent/channel.py` | How the customer is reached: scripted or typed |
| `repair_agent/run_call.py` | Runs a call, continues a stopped one, handles a model failure |
| `repair_agent/worker.py`, `leases.py` | The worker loop, and the rule that stops a late worker |
| `repair_agent/api.py` | The HTTP API |
| `repair_agent/studio.py`, `langgraph.json` | The same two graphs, opened in LangGraph Studio |
| `Dockerfile`, `compose.yaml` | One image for the API and the workers, and all services |
| `load_test/` | The load test |
| `migrations/`, `queries/` | Table schema and the demo queries |
| `data/training_examples.jsonl` | 10 training examples in Hindi, English and a mix |

Logs are JSON lines in `logs/agent.jsonl`, with the call ID. Phone numbers are masked in logs and traces.

## LangSmith traces

Tracing is off by default. It is only on for commands with `--trace`, such as the two `make trace-` commands. Set `LANGSMITH_ENDPOINT` in `.env` to the region of your account.

- `make trace-good` sends one run called `phone_call`, with status success.
- `make trace-failed` makes a real model call with a timeout that is too short. It sends three runs with the same thread ID. The `phone_call` run with status **error** is the failed one. The other two show the same call continuing to the human handoff.
- `uv run python -m repair_agent day --trace` sends the whole day as one run called `visit_day`, with all three agents in it.

## Limits

- It is a text simulation. There is no phone line and no speech.
- "Try once more later" is short here: after the first round in `make day`, and 10 seconds with workers (`RETRY_DELAY_SECONDS`).
- Each worker makes one call at a time. For more calls at once, run more workers.
- A worker whose lease ran out may keep working until another one takes the call over. From then on it cannot change anything. A worker that hangs but does not stop keeps its lease; for model calls, the timeout prevents this.
- Workers can finish the calls in a different order than `make day`, so a customer can get a different technician.
- Only tomorrow's slots can be booked. If a customer asks for another day, a human takes over.
- Waiting customers are placed using the times they already accepted. They are not called again.
- The safety word check is careful, not clever. "There is no smoke" also counts as danger and goes to a human. A slot kept by an urgent case or by our failure stays empty until a person decides.
- The test conversations are scripted. A real customer may say things we did not try. Unclear replies go to a human.
- If the program keeps stopping before a reply is read, the word check runs and a person sees the customer's words, but the model does not read that reply.
- Decision reasons are kept in PostgreSQL. If MongoDB was down, its later copy shows the state at copy time.
- Don't use `make talk` or `make day` while the workers are running a day.
- The FAQ search can miss a question if its wording is very different, more often in Hindi. Then it goes to a human.
- MongoDB has no password here. Both databases only accept connections from this computer.
