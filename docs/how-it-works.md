# How it works

The pictures are in [flow.md](flow.md). This page explains the rules behind them.

**The model has two jobs.** It turns free text into JSON, and it picks the FAQ entry that answers a question. Plain code does the rest: key presses, booking rules, the schedule and everything the agent says. The model is `claude-haiku-5-5`, called through LangChain with structured output.

**Safety comes first.** Every spoken reply is checked for danger and "do not call me", by a word check in plain code and by the model. If either one says yes, it counts. If the model is down, the word check still works. A reply can be both: then the case is urgent and the do-not-call flag is saved too.

**The language comes from the customer's record.** The agent speaks it from the first sentence, and understands Hindi, English or a mix in every reply. If the record has no language, the first question is "For English, press 1. हिंदी के लिए 2 दबाएँ।" A key, a spoken number, the name of a language or a whole sentence in Hindi is enough. Anything else, such as "hello" or "I do not speak Hindi", is asked again. The answer is saved for the next call. Someone who already says what they want, such as "please cancel my visit", does not have to say it twice. On this question, 1 means English and never "confirm". Danger and "do not call me" are still checked first, and until the language is known, every message is said in both languages. After 2 unclear answers the call goes on in both, and nothing is saved. The agent does not switch language later in the call.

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

**Load test.** The same 500 made-up customers (542 calls) took 118 seconds with 1 worker and 47 seconds with 3. That is 2.5 times faster. The model is fake, with a fixed 50 ms delay, so this measures the workers and the databases, not the real model. In both runs, every customer had exactly one outcome, the same in both databases and in the visit itself, no technician slot was used twice, and no call was left over. The test ends with an error if one of these checks fails. Five full runs on this computer, which was also doing other work, gave between 2.5 and 3.0 times. See [results/load_test.txt](../results/load_test.txt).

## The 8 test cases in detail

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

Full conversations are in [results/test_cases.txt](../results/test_cases.txt) and [results/full_day.txt](../results/full_day.txt). The full day also has a question that the FAQ can answer, with its source. [results/cutoff.txt](../results/cutoff.txt) shows the cut-off, and [results/three_workers_day.txt](../results/three_workers_day.txt) shows the same day made by 3 workers.

## Files

| File | What is in it |
|---|---|
| `repair_agent/day_graph.py` | The day graph, which connects the three agents |
| `repair_agent/call_graph.py` | The call graph: nodes, routes and human handoff |
| `repair_agent/calling_agent.py`, `detail_agent.py`, `decision_agent.py` | The three agents |
| `repair_agent/bookings.py` | All booking rules and the human queue |
| `repair_agent/llm.py`, `schemas.py` | Model calls, prompts and the JSON format |
| `repair_agent/faq.py`, `safety.py`, `messages.py` | FAQ search, safety words, fixed messages |
| `repair_agent/language.py` | Reads the answer to "English or Hindi?" |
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
