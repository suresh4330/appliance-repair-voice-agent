"""A thin HTTP API on top of the same functions the terminal uses.

Every route except /health needs the X-API-Key header. Making the calls is the workers' job.
"""

import hmac
from datetime import date
from typing import Annotated, Literal

from fastapi import FastAPI, Path, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg import OperationalError
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict
from pymongo.errors import PyMongoError

from repair_agent import bookings, calls, config
from repair_agent.app import App
from repair_agent.errors import BadRequest, Conflict, NotFound
from repair_agent.logs import log

# For example call-2026-12-28-v3-a2:visit or call-2026-12-28-v8-a1:question:2
CASE_ID = r"^(call-\d{4}-\d\d-\d\d-v\d+-a\d+|visit-\d+):(visit|question:\d+)$"


class CloseCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["confirm", "release", "answered"]
    slot: Literal["09-11", "11-13", "14-16", "16-18"] | None = None


def create_api(app: App, api_key: str) -> FastAPI:
    if not api_key.strip():
        raise SystemExit("AGENT_API_KEY is empty. Put it in .env first.")
    # The built-in documentation pages are off, because they would be open without a key.
    api = FastAPI(title="Repair visit agent", docs_url=None, redoc_url=None, openapi_url=None)

    @api.middleware("http")
    async def check_key(request: Request, call_next):
        # Checked before routing, so a new route can never be open by mistake.
        given = request.headers.get("X-API-Key", "")
        if request.url.path != "/health" and not hmac.compare_digest(given.encode(), api_key.encode()):
            return _error(401, "The X-API-Key header is missing or wrong.")
        return await call_next(request)

    @api.get("/health")
    def health() -> JSONResponse:
        databases = {"postgresql": _answers(lambda: _ping_postgres(app)),
                     "mongodb": _answers(lambda: app.records.command("ping"))}
        ok = all(databases.values())
        return JSONResponse({"ok": ok, **databases}, status_code=200 if ok else 503)

    @api.post("/days/{visit_date}/calls", status_code=202)
    def start_calls(visit_date: date) -> dict:
        """Queue the day's calls. Sending it twice makes no extra calls."""
        if visit_date != config.tomorrow():  # every message to the customer says "tomorrow"
            raise BadRequest(f"Only tomorrow's calls can be started, which is {config.tomorrow()}.")
        return calls.start_day(app.pool, visit_date)

    @api.get("/days/{visit_date}/schedule")
    def schedule(visit_date: date) -> dict:
        return {"visit_date": visit_date, **bookings.day_view(app.pool, visit_date)}

    @api.get("/cases")
    def open_cases() -> list[dict]:
        return bookings.open_cases(app.pool)

    @api.post("/cases/{case_id}/close")
    def close_case(case_id: Annotated[str, Path(pattern=CASE_ID)], body: CloseCase) -> dict:
        waiting = app.close_case(case_id, body.action, body.slot)
        visit = app.visit(bookings.get_case(app.pool, case_id)["visit_id"])
        return {"visit_id": visit["id"], "status": visit["status"], "slot": visit["slot"],
                "waiting_list": [{"customer": row["customer"], "reason": row["reason"]} for row in waiting]}

    for error_type, status in {BadRequest: 400, NotFound: 404, Conflict: 409}.items():
        api.add_exception_handler(error_type, lambda request, error, status=status: _error(status, str(error)))
    api.add_exception_handler(RequestValidationError, _bad_input)
    for error_type in (OperationalError, PoolTimeout, PyMongoError):
        api.add_exception_handler(error_type, _database_down)
    api.add_exception_handler(Exception, _unexpected)
    return api


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _bad_input(request: Request, error: RequestValidationError) -> JSONResponse:
    first = error.errors()[0]
    where = ".".join(str(part) for part in first["loc"])
    return _error(400, f"{where}: {first['msg']}")


def _database_down(request: Request, error: Exception) -> JSONResponse:
    log("api_database_error", path=request.url.path, error=type(error).__name__)
    return _error(503, "A database is not reachable. Try again later.")


def _unexpected(request: Request, error: Exception) -> JSONResponse:
    log("api_error", path=request.url.path, error=type(error).__name__)
    return _error(500, "Something went wrong. The details are in the log.")


def _ping_postgres(app: App) -> None:
    with app.pool.connection(timeout=2) as conn:
        conn.execute("SELECT 1")


def _answers(ping) -> bool:
    try:
        ping()
        return True
    except (OperationalError, PoolTimeout, PyMongoError):
        return False
