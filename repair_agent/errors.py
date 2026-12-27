"""Errors a person can cause. The API turns them into 400, 404 and 409, the terminal into one line."""


class BadRequest(Exception):
    """The request does not make sense."""


class NotFound(Exception):
    """The visit, case or day does not exist."""


class Conflict(Exception):
    """The request is fine, but not in the current state."""


class SlotFull(Conflict):
    """No technician is free in the slot that was asked for."""
