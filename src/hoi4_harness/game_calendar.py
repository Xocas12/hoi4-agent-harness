"""The game's calendar: HOI4 years have 365 days and no February 29 (#706).

``datetime.date`` counts the real calendar, so on game dates it gives 1940-02-29 (a day the game
does not have) and one day too many per leap year crossed. Count game dates here instead; keep
``datetime`` for real wall-clock dates (log timestamps, file times, deadlines).

Dates are read leniently, as the game and the harness write them: ``1941-06-01``, ``1941.6.1``,
``1941.6.1.12`` (the hour is ignored by the day functions). Day numbers count from year 0, so only
differences between them mean anything.
"""

from __future__ import annotations

import re

MONTH_DAYS = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
#: Days of the year before the first of each month.
MONTH_START = (0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334)
YEAR_DAYS = 365

_DATE = re.compile(r'^\s*"?(\d{1,5})[.-](\d{1,2})[.-](\d{1,2})(?:[.T ]\d[\d:.]*)?"?\s*$')


def parse(value) -> tuple[int, int, int] | None:
    """``(year, month, day)`` of a game date, or None when ``value`` is not one."""
    m = _DATE.match(value) if isinstance(value, str) else None
    if not m:
        return None
    year, month, day = int(m[1]), int(m[2]), int(m[3])
    if not 1 <= month <= 12 or not 1 <= day <= MONTH_DAYS[month - 1]:
        return None
    return year, month, day


def ymd_number(year: int, month: int, day: int) -> int:
    """The day number of ``year.month.day``; ValueError when the game has no such day."""
    if not 1 <= month <= 12 or not 1 <= day <= MONTH_DAYS[month - 1]:
        raise ValueError(f"not a game day: {year}.{month}.{day}")
    return year * YEAR_DAYS + MONTH_START[month - 1] + day - 1


def day_number(value) -> int:
    """The day number of a game date; ValueError when ``value`` is not one."""
    found = parse(value)
    if found is None:
        raise ValueError(f"not a game date: {value!r}")
    return ymd_number(*found)


def days_between(earlier, later) -> int:
    """Game days from ``earlier`` to ``later`` (negative when ``later`` is before it)."""
    return day_number(later) - day_number(earlier)


def from_number(number: int) -> str:
    """The ISO date (``YYYY-MM-DD``) of a day number."""
    year, rest = divmod(int(number), YEAR_DAYS)
    month = 12
    while MONTH_START[month - 1] > rest:
        month -= 1
    return f"{year:04d}-{month:02d}-{rest - MONTH_START[month - 1] + 1:02d}"


def iso(year: int, month: int, day: int) -> str:
    """``YYYY-MM-DD`` of a game day; ValueError when the game has no such day."""
    return from_number(ymd_number(year, month, day))


def add_days(value, days: int) -> str:
    """The ISO date ``days`` game days after ``value`` (before it when negative)."""
    return from_number(day_number(value) + int(days))
