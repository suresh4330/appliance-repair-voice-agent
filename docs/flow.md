# Flow diagram

There are two LangGraph graphs. The **day graph** runs the whole day and connects the three agents. For each visit it runs the **call graph**, which is one phone call.

## The whole day

```mermaid
flowchart TD
    start([Start]) --> queue_calls["queue_calls<br/>one call per booked visit"]
    queue_calls --> make_calls

    subgraph make_calls["make_calls: one call graph per visit"]
        direction LR
        calling["Agent 1<br/>calling agent"] --> detail["Agent 2<br/>detail agent"]
        calling --> human["human handoff"]
        detail --> human
    end

    make_calls -->|"someone did not answer: try once more"| make_calls
    make_calls -->|"all calls finished"| review_visits

    subgraph decision["Agent 3: decision agent, after the last call"]
        review_visits["review_visits<br/>one-line reason per visit"] --> fill_free_slots["fill_free_slots<br/>waiting list, in order"]
        fill_free_slots --> save_schedule["save_schedule<br/>reasons to MongoDB"]
    end

    save_schedule --> done([Schedule ready])
    human -.-> queue[("human queue<br/>in PostgreSQL")]
    queue -.->|"a person releases or moves a visit"| waiting["its slot goes to<br/>the waiting list"]
    queue -.->|"cut-off: nobody decided. Not for urgent<br/>cases or our own failures"| waiting
```

Agents 1 and 2 run during a call. Agent 3 runs after all calls. They do not pass messages to each other directly. Agents 1 and 2 save their results in PostgreSQL, and agent 3 reads them from there.

**With workers,** `make_calls` is replaced by the queue. Each worker takes calls from the `calls` table and runs the call graph. After the last call, one worker runs the same decision agent. If that worker dies, another one runs it again, with the same result.

```mermaid
flowchart LR
    api["API<br/>start the day"] --> calls[("calls table<br/>queued")]
    calls -->|"claim one call"| workers["workers 1, 2, 3<br/>call graph"]
    workers -->|"no answer: queue again,<br/>due later"| calls
    workers -->|"worker died: lease runs out,<br/>another worker continues"| calls
    workers -->|"last call finished:<br/>one worker only"| decision["decision agent"]
    decision -->|"20:00 the evening before"| cutoff["cut-off for held slots"]
```

## One phone call

```mermaid
flowchart TD
    start([Call starts]) --> dial
    dial -->|"answered"| talk["talk<br/>say the message, save the reply"]
    dial -->|"no answer, first time"| finish
    dial -->|"no answer twice, or do-not-call flag"| human_handoff
    talk --> check_reply["check_reply<br/>1. danger and do not call me<br/>2. key press, or free text to JSON"]
    check_reply -->|"danger, do not call, or too many replies"| human_handoff
    check_reply -->|"asked a question"| answer_question["answer_question<br/>FAQ search (RAG), stored answer"]
    check_reply -->|"reply to the menu"| calling_agent["calling_agent<br/>confirm, cancel or reschedule"]
    check_reply -->|"reply to a detail question"| detail_agent["detail_agent<br/>problem, landmark, slot"]
    answer_question --> calling_agent
    answer_question --> detail_agent
    calling_agent -->|"wrong key"| talk
    calling_agent -->|"confirm or reschedule"| detail_agent
    calling_agent -->|"3 wrong keys"| human_handoff
    calling_agent -->|"cancel"| finish
    detail_agent -->|"next question"| talk
    detail_agent -->|"still unclear"| human_handoff
    detail_agent -->|"all details, or cancel"| finish
    human_handoff["human_handoff<br/>save case, reason, urgency"] --> finish["finish<br/>the visit becomes confirmed, rescheduled<br/>or cancelled in PostgreSQL"]
    finish --> save_records["save_records<br/>transcript, JSON and decisions to MongoDB"]
    save_records --> done([Call ends])
```

LangGraph saves the state to PostgreSQL after every step. The thread ID is the call ID, for example `call-2026-12-28-v4-a1` (visit 4, attempt 1).

If the model times out in `check_reply`, the graph run fails. This shows as failed in LangSmith. Then `run_call.py` continues the same saved call from `human_handoff`, so the case still reaches a person, marked as our failure. If the model only fails on a question, the question goes to a human and the call goes on.
