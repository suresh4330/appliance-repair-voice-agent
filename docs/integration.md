# Integration design

How this would plug into an existing booking platform. Parts marked **built** exist in this repository. The rest is a design.

```mermaid
flowchart LR
    platform["Booking platform"] -->|"1. visit.booked webhook"| api["Agent API"]
    api --> pg[("PostgreSQL<br/>bookings, call queue,<br/>human queue")]
    pg --> worker["Call workers"]
    worker <-->|"2. call and speech"| phone["Phone provider"]
    phone -->|"3. call.status webhook"| api
    worker --> model["Model API"]
    worker --> mongo[("MongoDB<br/>transcripts, decisions")]
    pg --> outbox["Outbox sender"]
    outbox -->|"4. visit.updated webhook"| platform
    staff["Staff screen"] -->|"5. confirm or release"| api
```

## APIs and webhooks

| Direction | Call | What it does |
|---|---|---|
| Platform to agent | `POST /webhooks/visits` | A visit was booked, changed or cancelled. Upsert by the platform's visit ID. |
| Platform to agent | `POST /days/{date}/calls` | Start the day's calls. Safe to send twice (**built**) |
| Platform to agent | `GET /days/{date}/schedule` | The final schedule by technician (**built**) |
| Phone provider to agent | `POST /webhooks/calls` | Answered, no answer, key pressed, speech text or hung up. |
| Staff to agent | `GET /cases`, `POST /cases/{id}/close` | See open cases. Confirm, release or answered (**built**) |
| Agent to platform | `visit.updated` webhook | New status, technician, slot and reason, after every change. |

The built routes need an API key. Webhooks are signed (HMAC with a timestamp). A `visit.booked` event looks like this:

```json
{"event_id": "evt_81f2", "type": "visit.booked", "visit_id": "BK-1042", "booking_version": 3,
 "customer": {"name": "Asha", "phone": "+91 00000 00001", "language": "hi"},
 "appliance": "refrigerator", "date": "2026-12-28", "slot": "09-11", "technician_id": "T-1"}
```

The event ID, the booking change and the message we send back (`outbox`) are saved in **one transaction**. So either all three happen or none. An event ID we already have is ignored. An old event that arrives late is ignored too: we store `booking_version` with the visit, and only a higher version may change it.

## Database tables

| Table | Use | State |
|---|---|---|
| `customers`, `technicians`, `time_slots`, `visits`, `slot_bookings`, `waiting_list` | Booking data and rules | **built** |
| `calls`, `call_days` | Call attempts, also used as the queue, and the state of each day | **built** |
| `call_responses`, `human_cases` | Every reply, and the human queue | **built** |
| `final_schedule` (view) | Tomorrow's schedule | **built** |
| `webhook_events` | Event IDs already handled | to add |
| `outbox` | Changes still to be sent to the platform | to add |

`visits` would also get `external_id` and `booking_version` columns. One system must own the slots. Here it is our PostgreSQL. If the platform must own them, `move_visit` would call its booking API and keep the old slot when the API says no.

## Failure handling

| What fails | What happens |
|---|---|
| Customer does not answer | One more call later, then a human (**built**) |
| Model is slow or down | Timeout, one retry, then a human (**built**) |
| Two customers want the same slot | The database refuses the second one, and the agent offers other slots (**built**) |
| A worker stops during a call | Its lease runs out, and another worker continues from the last saved step. After 2 takeovers, a human (**built**) |
| A slow worker comes back too late | Its old lease token is refused, so it changes nothing (**built**) |
| No human decides on a held slot | At the cut-off, the evening before, it goes to the waiting list. Urgent cases and our own failures keep theirs (**built**) |
| MongoDB is down | The day goes on in PostgreSQL. What is missing is marked and copied later (**built**) |
| Phone provider is down | Calls stay in the queue. After a time limit, the visits go to a human |
| Platform does not accept our webhook | The row stays in `outbox` and is sent again with longer waits. After 24 hours it raises an alert |
| A webhook arrives twice or late | Its event ID is known, or its version is old, so nothing changes |

## Growing past this size

- **More calls:** run more workers (**built**, measured in `results/load_test.txt`).
- **Real phone calls:** a phone class next to `ScriptedChannel`. A call should then pause between replies, not hold a worker.
- **More cities:** a `region` column in technicians, visits and the booking lock.
- **More data:** FAQ vectors in `pgvector`, old checkpoints deleted, and a time limit for transcripts.
