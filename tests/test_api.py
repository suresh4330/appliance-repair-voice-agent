"""The API: the key, starting a day, the schedule, closing cases and clear errors."""

import pytest
from fastapi.testclient import TestClient
from psycopg import OperationalError

from repair_agent import bookings
from repair_agent.api import create_api

KEY = "test-key"


@pytest.fixture
def api(app):
    return TestClient(create_api(app, KEY), headers={"X-API-Key": KEY}, raise_server_exceptions=False)


def test_api_does_not_start_without_a_key(app):
    with pytest.raises(SystemExit):
        create_api(app, " ")


@pytest.mark.parametrize("headers", [{}, {"X-API-Key": "wrong"}, {"X-API-Key": "é"}])
def test_every_route_except_health_needs_the_key(app, headers):
    api = TestClient(create_api(app, KEY))
    headers = {name: value.encode() for name, value in headers.items()}
    date = app.visit_date
    for method, path in [("GET", "/cases"), ("GET", f"/days/{date}/schedule"), ("POST", f"/days/{date}/calls"),
                         ("POST", "/cases/x/close"), ("GET", "/openapi.json"), ("GET", "/docs")]:
        assert api.request(method, path, headers=headers).status_code == 401
    assert api.get("/health").json() == {"ok": True, "postgresql": True, "mongodb": True}


def test_starting_a_day_twice(app, api):
    first, second = api.post(f"/days/{app.visit_date}/calls"), api.post(f"/days/{app.visit_date}/calls")
    assert (first.status_code, first.json()["calls"], first.json()["started_now"]) == (202, 10, True)
    assert (second.status_code, second.json()["calls"], second.json()["started_now"]) == (202, 10, False)


def test_schedule_and_closing_a_case(app, api):
    bookings.hand_to_human(app.pool, 1, None, "test")
    case = api.get("/cases").json()[0]
    assert (case["do_not_call"], case["visit_status"], case["slot"]) == (False, "needs_human", "09-11")
    case_id = case["id"]
    closed = api.post(f"/cases/{case_id}/close", json={"action": "release"})
    assert (closed.status_code, closed.json()["status"]) == (200, "cancelled")
    assert closed.json()["waiting_list"][0]["customer"] == "Kavya"
    assert "Kavya" in [visit["customer"] for visit in api.get(f"/days/{app.visit_date}/schedule").json()["visits"]]
    assert api.post(f"/cases/{case_id}/close", json={"action": "release"}).status_code == 409  # already closed


def test_errors_are_clear(app, api):
    bookings.hand_to_human(app.pool, 1, None, "test")
    case = f"/cases/{bookings.open_cases(app.pool)[0]['id']}/close"
    assert api.post("/days/not-a-date/calls").status_code == 400
    assert api.post("/days/2020-01-01/calls").status_code == 400  # not tomorrow
    assert api.post("/cases/none/close", json={"action": "release"}).status_code == 400  # not a case ID
    assert api.post("/cases/visit-99:visit/close", json={"action": "release"}).status_code == 404
    assert api.post(case, json={"action": "explode"}).status_code == 400
    assert api.post(case, json={"action": "answered"}).status_code == 400  # it is not a question
    full = api.post(case, json={"action": "confirm", "slot": "11-13"})
    assert full.status_code == 409 and "full" in full.json()["error"]
    assert app.visit(1)["slot"] == "09-11" and len(bookings.open_cases(app.pool)) == 1  # nothing changed


def test_unexpected_errors_do_not_show_details(app, api, monkeypatch):
    def fails(error):
        def raise_it(*args):
            raise error
        return raise_it

    monkeypatch.setattr(bookings, "open_cases", fails(RuntimeError("secret detail")))
    broken = api.get("/cases")
    assert broken.status_code == 500 and "secret" not in broken.text
    monkeypatch.setattr(bookings, "open_cases", fails(OperationalError("host and password")))
    assert api.get("/cases").status_code == 503


def test_health_reports_a_database_that_is_down(app, api, monkeypatch):
    class Down:
        def command(self, name):
            from pymongo.errors import ServerSelectionTimeoutError
            raise ServerSelectionTimeoutError()

    monkeypatch.setattr(app, "records", Down())
    health = api.get("/health")
    assert (health.status_code, health.json()) == (503, {"ok": False, "postgresql": True, "mongodb": False})
