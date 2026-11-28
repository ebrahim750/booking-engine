"""Night arithmetic.

A stay is a half-open interval of *nights*: check-in is included, check-out is
not. That is the same convention iCal uses for all-day events, so the two agree
without conversion — the classic off-by-one in booking systems comes from mixing
"nights" and "days" between the calendar and the database.
"""

from __future__ import annotations

from datetime import date, timedelta


def nights_between(check_in: date, check_out: date) -> list[date]:
    """Return each night of the stay: check-out day is not occupied."""
    if check_out <= check_in:
        return []
    return [check_in + timedelta(days=offset) for offset in range((check_out - check_in).days)]


def stay_length(check_in: date, check_out: date) -> int:
    return max((check_out - check_in).days, 0)


def covers(night: date, start: date, end: date) -> bool:
    """Half-open containment: `start` is inside, `end` is not."""
    return start <= night < end
