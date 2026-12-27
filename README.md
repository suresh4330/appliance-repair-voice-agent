# Appliance Repair Voice Agent

**It calls tomorrow's customers, understands Hindi and English, and builds a schedule, so no technician drives to a locked home.**

![A live call in LangGraph Studio](docs/images/live-call.gif)

*A real run in LangGraph Studio. The agent asks in Hindi what is wrong. The customer answers, "There is a burning smell coming from the machine." The agent stops asking questions, tells the customer to switch it off, and sends the case to a person as urgent.*

[Flow diagrams](docs/flow.md) · [Integration design](docs/integration.md) · [Saved results](results/) · LangSmith: [a successful run](https://aws.smith.langchain.com/public/f38fd39f-aff0-4eca-b84c-eef490bbf1a2/r) and [a failed run](https://aws.smith.langchain.com/public/2331e299-5cce-4b34-81fa-58808b1d4a32/r)

## One day, for real

A repair service has 10 visits tomorrow, 3 technicians and 4 people waiting. This is the [saved run](results/full_day.txt) of that day:

| 10 customers called | Result |
|---|---|
| 2 confirmed, 2 moved to another time | on the schedule |
| 1 cancelled | slot freed |
| 5 urgent, unclear, unreachable or "do not call me" | a person decides, slot held |
| **3 of the 4 waiting customers** | placed in the free slots |

It took about 30 seconds and **less than half a cent** of model use. Every decision has a one-line reason, like this one:

```text
Lokesh   fill_from_waiting_list   Waiting list no. 2: accepts 11-13, and 11-13 was free
```

The calls are a text simulation with mock data. There is no phone line and no speech.

## Three agents, two graphs

```mermaid
flowchart LR
    subgraph one_call["phone_call: one graph per customer"]
        calling["<b>Calling agent</b><br/>1 confirm, 2 cancel,<br/>3 reschedule"] --> detail["<b>Detail agent</b><br/>problem, landmark, time<br/>as JSON"]
    end
    one_call -->|"after the last call"| decision["<b>Decision agent</b><br/>schedule, waiting list,<br/>one reason each"]
    one_call -->|"unclear or urgent"| person(["A person"])
```

![The whole day in LangGraph Studio](docs/images/studio-day.png)

## The decisions behind it

**The model reads. It never decides.** It turns a reply into JSON and picks a matching FAQ entry. Plain code makes every booking decision, so each one can be tested and explained.

**Danger comes first.** Every spoken reply is checked for danger and "do not call me" before anything else, by a word list *and* by the model. One yes is enough. If the model is down, the word list still works.

**It speaks the customer's language.** The booking data usually says Hindi or English. If it doesn't, the agent asks first: "For English, press 1. हिंदी के लिए 2 दबाएँ।" It saves the answer, so the next call doesn't ask again ([example call](results/language_question.txt)).

**Pressing 1 is not a confirmation yet.** A visit is confirmed only when the call finishes. If the customer then says "Actually, I will not be home", there is no booking to undo.

**Double booking is impossible, not just unlikely.** The code doesn't check for it. The database refuses it:

```sql
CREATE UNIQUE INDEX one_active_visit_per_technician_slot
    ON slot_bookings (technician_id, visit_date, slot) WHERE active;
```

**A price can't be made up.** The agent reads out the stored FAQ answer word for word. If the answer isn't there, it says so and passes the question to a person.

**When something breaks, the customer doesn't get lost.** LangGraph saves every step. If a worker crashes, another one continues the call from the last saved step. If the model fails, the call goes to a person.

More on each of these: [how it works](docs/how-it-works.md).

## The 8 test cases

| # | The customer | What happens |
|---|---|---|
| 1 | Presses 7 | The menu is repeated. After 3 wrong keys, a person takes over |
| 2 | Does not answer | One more call later, then a person |
| 3 | Presses 1, then "Actually, I will not be home" | Not confirmed. A new time is offered, and the old slot is freed |
| 4 | "Come sometime after lunch, maybe" | The agent offers a real slot once. Still unclear, so a person decides |
| 5 | Wants a slot that is full | The database refuses it, and the agent offers the nearest free ones |
| 6 | Reports a burning smell | Safety message, then an urgent case for a person |
| 7 | "How much will the repair cost?" | Not in the FAQ, so a person answers. The visit stays confirmed |
| 8 | "Do not call me again" | Saved, waiting calls are cancelled, and the agent says goodbye |

A visit that waits for a person keeps its slot until 8 pm the evening before. Then the slot goes to the waiting list, unless the case is urgent. [Every case in detail](docs/how-it-works.md#the-8-test-cases-in-detail) · [full conversations](results/test_cases.txt)

## Run it

You need Docker, [uv](https://docs.astral.sh/uv/), `make` and an Anthropic key.

```bash
cp -n .env.example .env   # put your Anthropic key in it
uv sync
make load                 # starts both databases and loads the mock data
```

| Then try | What you see |
|---|---|
| `make studio` | Both graphs in LangGraph Studio. In `phone_call` you are the customer: reply `1`, or a sentence in "quotes" |
| `make talk VISIT=6` | The same call in the terminal. Add `ASK=1` and the agent asks for the language first |
| `make day` | All 10 calls, the decisions and the schedule |
| `make cases` | The 8 test cases, each on fresh data |
| `make show` | Table schema, the schedule query, one MongoDB document, the human cases |
| `make test` | 179 tests with a fake model. No key and no cost |

The first run downloads a small embedding model (about 220 MB). Runs start by resetting this project's demo data. All commands, the API and the workers: [docs/usage.md](docs/usage.md).

## Two databases, two jobs

**PostgreSQL holds what must be right:** customers, technicians, visits, slot bookings, the waiting list, calls, call responses, the human queue and the final schedule. These have strict rules and links, and transactions and unique indexes keep them correct. The schedule is a view over the bookings, so the two can never disagree.

**MongoDB holds what was said:** call transcripts, the extracted JSON and the agents' decision logs. Every call has a different length and shape. It is written once and read as a whole, and no booking rule depends on it. If MongoDB is down, the day goes on and the copies are saved later.

## Where to find each part

| Part | Where |
|---|---|
| LangGraph: state, routing, human handoff | [`call_graph.py`](repair_agent/call_graph.py), [`day_graph.py`](repair_agent/day_graph.py) |
| The three agents | [`calling_agent.py`](repair_agent/calling_agent.py), [`detail_agent.py`](repair_agent/detail_agent.py), [`decision_agent.py`](repair_agent/decision_agent.py) |
| LangChain: prompts, model calls, structured output | [`llm.py`](repair_agent/llm.py), [`schemas.py`](repair_agent/schemas.py) |
| RAG over the FAQ and price list | [`faq.py`](repair_agent/faq.py), [`faq.json`](data/faq.json) |
| Booking rules and table schema | [`bookings.py`](repair_agent/bookings.py), [`001_schema.sql`](migrations/001_schema.sql) |
| Database queries for the demo | [`queries/`](queries/), with output in [`databases.txt`](results/databases.txt) |
| Integration design | [`integration.md`](docs/integration.md) |
| 10 training examples, Hindi and English | [`training_examples.jsonl`](data/training_examples.jsonl) |

This is the RAG step in LangSmith. The five closest FAQ entries go to the model, and it answers with the one that fits:

![RAG in LangSmith](docs/images/langsmith-rag.png)

## What it doesn't do

- **No real calls.** A phone line would be one new class next to the scripted and typed ones in [`channel.py`](repair_agent/channel.py).
- **Only tomorrow's visits.** A request for another day goes to a person.
- **It is careful, not clever, about danger.** "There is no smoke" also goes to a person. A false alarm is better than a missed one.
- **Some Hindi questions miss the FAQ** when the wording is very different. They go to a person too.

With 3 workers, 500 made-up customers finished 2.5 times faster than with 1, with no double bookings. That test uses a fake model, so it measures the workers, not real calls ([results](results/load_test.txt)). The full list of limits is in [how it works](docs/how-it-works.md#limits).
