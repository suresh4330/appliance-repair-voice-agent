"""Booking rules. Every change to a visit or a slot happens here, in one short transaction.

PostgreSQL has the final word: the partial unique indexes refuse a double booking
even if this code has a mistake.
"""

from datetime import date

from psycopg import Connection
from psycopg_pool import ConnectionPool

from repair_agent import config
from repair_agent.errors import BadRequest, Conflict, NotFound, SlotFull


def _lock_day(conn: Connection, visit_date: date) -> None:
    # Booking changes for one day run one at a time, so two moves cannot deadlock
    # and two workers cannot place the same waiting customer.
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"bookings-{visit_date}",))


def get_visit(pool: ConnectionPool, visit_id: int) -> dict:
    with pool.connection() as conn:
        return _get_visit(conn, visit_id)


def _get_visit(conn: Connection, visit_id: int) -> dict:
    visit = conn.execute(
        """SELECT v.*, c.name AS customer, c.language, c.do_not_call,
                  b.slot, b.technician_id, t.name AS technician
           FROM visits v
           JOIN customers c ON c.id = v.customer_id
           LEFT JOIN slot_bookings b ON b.visit_id = v.id AND b.active
           LEFT JOIN technicians t ON t.id = b.technician_id
           WHERE v.id = %s""",
        (visit_id,),
    ).fetchone()
    if visit is None:
        raise NotFound(f"There is no visit {visit_id}.")
    return visit


def save_details(pool: ConnectionPool, visit_id: int, problem: str | None, landmark: str | None) -> None:
    with pool.connection() as conn:
        conn.execute(
            "UPDATE visits SET problem = coalesce(%s, problem), landmark = coalesce(%s, landmark) WHERE id = %s",
            (problem, landmark, visit_id),
        )


def move_visit(pool: ConnectionPool, visit_id: int, new_slot: str) -> None:
    """Move the visit to another slot in one step. If the slot is full, nothing changes."""
    with pool.connection() as conn, conn.transaction():
        _lock_day(conn, _get_visit(conn, visit_id)["visit_date"])
        _move(conn, _get_visit(conn, visit_id), new_slot)


def _move(conn: Connection, visit: dict, new_slot: str) -> None:
    if visit["slot"] == new_slot:
        return
    _free_slot(conn, visit["id"])
    # SlotFull rolls the transaction back, so the old slot is still held.
    _take_slot(conn, visit["id"], visit["visit_date"], new_slot, preferred_technician=visit["technician_id"])


def finish_visit(pool: ConnectionPool, visit_id: int, status: str, reason: str) -> None:
    """Save the result of a finished call: confirmed, rescheduled or cancelled.

    Only a visit that is still 'booked' changes. So a repeat cannot undo what a person did since.
    """
    with pool.connection() as conn, conn.transaction():
        _lock_day(conn, _get_visit(conn, visit_id)["visit_date"])
        if _get_visit(conn, visit_id)["status"] == "booked":
            _set_status(conn, visit_id, status, reason)


def _set_status(conn: Connection, visit_id: int, status: str, reason: str) -> None:
    conn.execute(
        "UPDATE visits SET status = %s, status_reason = %s WHERE id = %s", (status, reason, visit_id)
    )
    if status == "cancelled":
        _free_slot(conn, visit_id)


def _free_slot(conn: Connection, visit_id: int, only: str | None = None) -> None:
    """Free the visit's slot. With `only`, free it only if it is that slot."""
    conn.execute(
        "UPDATE slot_bookings SET active = false WHERE visit_id = %s AND active AND slot = coalesce(%s, slot)",
        (visit_id, only),
    )


def _take_slot(
    conn: Connection, visit_id: int, visit_date: date, slot: str, preferred_technician: int | None = None
) -> None:
    """Book the first technician who is free, the preferred one first."""
    taken = conn.execute(
        """INSERT INTO slot_bookings (visit_id, technician_id, visit_date, slot)
           SELECT %(visit)s, t.id, %(date)s, %(slot)s FROM technicians t
           WHERE NOT EXISTS (SELECT 1 FROM slot_bookings b
                             WHERE b.technician_id = t.id AND b.visit_date = %(date)s
                               AND b.slot = %(slot)s AND b.active)
           ORDER BY t.id IS DISTINCT FROM %(preferred)s, t.id LIMIT 1
           ON CONFLICT (technician_id, visit_date, slot) WHERE active DO NOTHING
           RETURNING id""",
        {"visit": visit_id, "date": visit_date, "slot": slot, "preferred": preferred_technician},
    ).fetchone()
    if not taken:
        raise SlotFull(f"Slot {slot} is full. Nothing was changed.")


def free_places(pool: ConnectionPool, visit_date: date) -> list[dict]:
    """Every technician and slot with no active booking."""
    with pool.connection() as conn:
        return _free_places(conn, visit_date)


def _free_places(conn: Connection, visit_date: date) -> list[dict]:
    return conn.execute(
        """SELECT t.id AS technician_id, t.name AS technician, s.code AS slot
           FROM technicians t CROSS JOIN time_slots s
           WHERE NOT EXISTS (SELECT 1 FROM slot_bookings b
                             WHERE b.technician_id = t.id AND b.slot = s.code
                               AND b.visit_date = %s AND b.active)
           ORDER BY s.start_time, t.id""",
        (visit_date,),
    ).fetchall()


def schedule(pool: ConnectionPool, visit_date: date) -> list[dict]:
    """The final schedule of a day, by technician."""
    return day_view(pool, visit_date)["visits"]


def day_view(pool: ConnectionPool, visit_date: date) -> dict:
    """The schedule and the state of the day, both from the same moment."""
    with pool.connection() as conn, conn.transaction():
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        day = conn.execute("SELECT status, cutoff_at FROM call_days WHERE visit_date = %s", (visit_date,)).fetchone()
        visits = conn.execute(
            """SELECT technician, slot, visit_id, customer, appliance, problem, landmark, status, status_reason
               FROM final_schedule WHERE visit_date = %s ORDER BY technician_id, slot""",
            (visit_date,),
        ).fetchall()
    return {**(day or {"status": "not_started", "cutoff_at": None}), "visits": visits}


def visits_of_day(pool: ConnectionPool, visit_date: date) -> list[dict]:
    """All visits that were booked before the calls, with their place, for the decision agent."""
    with pool.connection() as conn:
        return conn.execute(
            """SELECT v.id, v.status, v.status_reason, c.name AS customer, t.name AS technician, b.slot,
                      EXISTS (SELECT 1 FROM human_cases h
                              WHERE h.visit_id = v.id AND h.call_id IS NULL) AS sent_by_decision_agent
               FROM visits v
               JOIN customers c ON c.id = v.customer_id
               LEFT JOIN slot_bookings b ON b.visit_id = v.id AND b.active
               LEFT JOIN technicians t ON t.id = b.technician_id
               WHERE v.visit_date = %s AND v.id NOT IN (SELECT visit_id FROM waiting_list WHERE visit_id IS NOT NULL)
               ORDER BY v.id""",
            (visit_date,),
        ).fetchall()


def nearest_free_slots(pool: ConnectionPool, visit_date: date, wanted: str, exclude: str | None) -> list[str]:
    """Up to two free slots, closest to the wanted one first."""
    free = {place["slot"] for place in free_places(pool, visit_date)} - {wanted, exclude}
    position = config.SLOTS.index
    return sorted(free, key=lambda slot: (abs(position(slot) - position(wanted)), position(slot)))[:2]


def hand_to_human(
    pool: ConnectionPool, visit_id: int, call_id: str | None, reason: str, urgency: str = "normal",
    release_slot: str | None = None, our_failure: bool = False,
) -> None:
    """Put the visit in the human queue. The slot stays held, unless it is release_slot.

    If the case already exists, this is a repeat, and a person may have acted since. Then nothing changes.
    """
    case_id = f"{call_id or f'visit-{visit_id}'}:visit"
    with pool.connection() as conn, conn.transaction():
        _lock_day(conn, _get_visit(conn, visit_id)["visit_date"])
        if _add_case(conn, case_id, visit_id, call_id, "visit", urgency, reason, our_failure):
            if release_slot:
                _free_slot(conn, visit_id, only=release_slot)
            _set_status(conn, visit_id, "needs_human", reason)


def add_question_case(pool: ConnectionPool, visit_id: int, call_id: str, turn: int, reason: str) -> None:
    """Ask a human to answer a question. The visit itself does not change."""
    with pool.connection() as conn:
        _add_case(conn, f"{call_id}:question:{turn}", visit_id, call_id, "question", "normal", reason)


def _add_case(conn, case_id, visit_id, call_id, kind, urgency, reason, our_failure=False) -> bool:
    """Returns False if the case is already there."""
    return conn.execute(
        """INSERT INTO human_cases (id, visit_id, call_id, kind, urgency, reason, our_failure)
           VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING""",
        (case_id, visit_id, call_id, kind, urgency, reason, our_failure),
    ).rowcount == 1


def fill_free_slots(pool: ConnectionPool, visit_date: date) -> list[dict]:
    """Give free places to waiting customers, in list order, using the slots each one accepts.

    Returns one row per waiting customer with the result and a one-line reason.
    """
    with pool.connection() as conn, conn.transaction():
        _lock_day(conn, visit_date)
        return _fill(conn, visit_date)


def _fill(conn: Connection, visit_date: date) -> list[dict]:
    results = []

    def keep_waiting(person: dict, reason: str) -> None:
        conn.execute("UPDATE waiting_list SET reason = %s WHERE id = %s", (reason, person["id"]))
        results.append(_waiting_result(person, None, None, reason))

    waiting = conn.execute(
        """SELECT w.*, c.name AS customer FROM waiting_list w JOIN customers c ON c.id = w.customer_id
           WHERE w.visit_date = %s AND w.status = 'waiting' ORDER BY w.position""",
        (visit_date,),
    ).fetchall()
    for person in waiting:
        free = _free_places(conn, visit_date)
        place = next((p for slot in person["accepted_slots"] for p in free if p["slot"] == slot), None)
        accepted = " or ".join(person["accepted_slots"])
        if place is None:
            keep_waiting(person, f"Still waiting: accepts {accepted}, and no such slot is free")
            continue
        reason = f"Waiting list no. {person['position']}: accepts {accepted}, and {place['slot']} was free"
        visit = conn.execute(
            """INSERT INTO visits (customer_id, visit_date, appliance, status, problem, landmark, status_reason)
               VALUES (%s, %s, %s, 'confirmed', %s, %s, %s) ON CONFLICT DO NOTHING RETURNING id""",
            (person["customer_id"], visit_date, person["appliance"], person["problem"],
             person["landmark"], reason),
        ).fetchone()
        if visit is None:  # one visit per customer and day, also if that visit was cancelled
            keep_waiting(person, "Still waiting: already has a visit on this day")
            continue
        visit_id = visit["id"]
        _take_slot(conn, visit_id, visit_date, place["slot"], preferred_technician=place["technician_id"])
        conn.execute(
            "UPDATE waiting_list SET status = 'placed', visit_id = %s, reason = %s WHERE id = %s",
            (visit_id, reason, person["id"]),
        )
        results.append(_waiting_result(person, visit_id, place, reason))
    return results


def _waiting_result(person: dict, visit_id: int | None, place: dict | None, reason: str) -> dict:
    return {
        "waiting_id": person["id"], "customer": person["customer"], "visit_id": visit_id, "place": place,
        "reason": reason,
    }


def waiting_list(pool: ConnectionPool, visit_date: date) -> list[dict]:
    """Everyone on the list, with the place they got, if any, and the reason."""
    with pool.connection() as conn:
        return conn.execute(
            """SELECT w.id, c.name AS customer, w.status, w.visit_id, w.reason
               FROM waiting_list w JOIN customers c ON c.id = w.customer_id
               WHERE w.visit_date = %s ORDER BY w.position""",
            (visit_date,),
        ).fetchall()


def _calls_running(conn: Connection, visit_date: date) -> bool:
    """True until the last call is finished and the decision agent has started."""
    return conn.execute(
        """SELECT 1 FROM calls k JOIN visits v ON v.id = k.visit_id
           WHERE v.visit_date = %(date)s AND k.status IN ('queued', 'running')
           UNION ALL
           SELECT 1 FROM call_days WHERE visit_date = %(date)s AND status = 'calling'""",
        {"date": visit_date},
    ).fetchone() is not None


def is_decided(pool: ConnectionPool, visit_date: date) -> bool:
    """True once the calls are finished and the decision agent has looked at every visit."""
    with pool.connection() as conn:
        open_step = conn.execute(
            """SELECT 1 FROM call_days WHERE visit_date = %(date)s AND status = 'deciding'
               UNION ALL SELECT 1 FROM visits WHERE visit_date = %(date)s AND status = 'booked'""",
            {"date": visit_date},
        ).fetchone()
        return open_step is None and not _calls_running(conn, visit_date)


# --- The cut-off -------------------------------------------------------------------------------


def give_up_held_slots(pool: ConnectionPool, visit_date: date) -> dict:
    """Give slots that still wait for a human to the waiting list. Urgent cases, and cases that are
    our failure, keep theirs.

    The human case stays open, and the visit stays needs_human without a slot. Running it again
    finds nothing more to give up. The day lock keeps it apart from a human closing a case.
    """
    with pool.connection() as conn, conn.transaction():
        _lock_day(conn, visit_date)
        deciding = conn.execute(
            "SELECT 1 FROM call_days WHERE visit_date = %s AND status = 'deciding'", (visit_date,)
        ).fetchone()
        if deciding or _calls_running(conn, visit_date):
            raise Conflict(f"The calls for {visit_date} are not finished, so no slot was given up.")
        given_up = conn.execute(
            """UPDATE visits v
               SET given_up_slot = b.slot,
                   status_reason = 'Slot ' || b.slot || ' given up at the cut-off, no human had decided. '
                                   || 'Before that: ' || v.status_reason
               FROM slot_bookings b, customers c
               WHERE b.visit_id = v.id AND b.active AND c.id = v.customer_id
                 AND v.visit_date = %s AND v.status = 'needs_human'
                 AND NOT EXISTS (SELECT 1 FROM human_cases h
                                 WHERE h.visit_id = v.id AND h.status = 'open'
                                   AND (h.urgency = 'urgent' OR h.our_failure))
               RETURNING v.id AS visit_id, c.name AS customer, b.slot""",
            (visit_date,),
        ).fetchall()
        for visit in given_up:
            _free_slot(conn, visit["visit_id"])
        return {"given_up": given_up, "waiting": _fill(conn, visit_date)}


def given_up_visits(pool: ConnectionPool, visit_date: date) -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(
            """SELECT v.id AS visit_id, c.name AS customer, v.given_up_slot AS slot
               FROM visits v JOIN customers c ON c.id = v.customer_id
               WHERE v.visit_date = %s AND v.given_up_slot IS NOT NULL ORDER BY v.id""",
            (visit_date,),
        ).fetchall()


# --- The human queue ---------------------------------------------------------------------------


def open_cases(pool: ConnectionPool) -> list[dict]:
    with pool.connection() as conn:
        return conn.execute(
            """SELECT h.id, h.kind, h.urgency, h.our_failure, h.reason, h.visit_id, c.name AS customer,
                      c.do_not_call, v.status AS visit_status, b.slot
               FROM human_cases h
               JOIN visits v ON v.id = h.visit_id
               JOIN customers c ON c.id = v.customer_id
               LEFT JOIN slot_bookings b ON b.visit_id = v.id AND b.active
               WHERE h.status = 'open'
               ORDER BY (h.urgency = 'urgent') DESC, h.created_at"""
        ).fetchall()


def get_case(pool: ConnectionPool, case_id: str) -> dict:
    with pool.connection() as conn:
        return _get_case(conn, case_id)


def _get_case(conn: Connection, case_id: str) -> dict:
    case = conn.execute("SELECT * FROM human_cases WHERE id = %s", (case_id,)).fetchone()
    if case is None:
        raise NotFound(f"There is no case {case_id}.")
    return case


def confirm_case(pool: ConnectionPool, case_id: str, slot: str | None = None) -> list[dict]:
    """A human confirms the visit, in its held slot or in a new one.

    If the held slot becomes free, it is offered to the waiting list. Returns those results.
    """
    with pool.connection() as conn, conn.transaction():
        visit = _close_case(conn, case_id, "confirmed")
        held = visit["slot"]
        if held is None and slot is None:
            raise BadRequest("This visit has no slot. Give one, for example 14-16.")
        if slot is None or slot == held:
            _set_status(conn, visit["id"], "confirmed", "A human confirmed the visit")
            return []
        _move(conn, visit, slot)
        _set_status(conn, visit["id"], "rescheduled", f"A human agreed {slot} with the customer")
        return _offer_free_slots(conn, visit["visit_date"]) if held else []


def release_case(pool: ConnectionPool, case_id: str) -> list[dict]:
    """A human releases the visit. Its slot goes to the waiting list. Returns those results."""
    with pool.connection() as conn, conn.transaction():
        visit = _close_case(conn, case_id, "released")
        _set_status(conn, visit["id"], "cancelled", "A human released the visit")
        return _offer_free_slots(conn, visit["visit_date"])


def answer_case(pool: ConnectionPool, case_id: str) -> list[dict]:
    """A human has answered the customer's question. The visit does not change."""
    with pool.connection() as conn, conn.transaction():
        _close_case(conn, case_id, "answered")
    return []


def _offer_free_slots(conn: Connection, visit_date: date) -> list[dict]:
    # While customers are still being called, they come first. The decision agent fills slots at the end.
    return [] if _calls_running(conn, visit_date) else _fill(conn, visit_date)


def _close_case(conn: Connection, case_id: str, resolution: str) -> dict:
    """Close this one case and return its visit.

    If two people act at the same moment, the second one waits for the lock and then gets a Conflict.
    """
    visit_id = _get_case(conn, case_id)["visit_id"]
    _lock_day(conn, _get_visit(conn, visit_id)["visit_date"])
    closed = conn.execute(
        """UPDATE human_cases SET status = 'closed', resolution = %s, closed_at = now()
           WHERE id = %s AND status = 'open'""",
        (resolution, case_id),
    ).rowcount
    if not closed:
        raise Conflict(f"Case {case_id} is already closed.")
    return _get_visit(conn, visit_id)
