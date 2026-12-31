"""#706: game dates are counted on the game's calendar (365-day years, no February 29), not on
``datetime.date``'s real one."""

import re
from pathlib import Path

import pytest

from hoi4_harness import (
    alerts,
    dlc_page,
    event_steer,
    game_calendar,
    perception,
    prod_ledger,
    war_ledger,
    world_file,
    world_news,
)
from hoi4_harness.adapters import clock, logtail
from hoi4_harness.micro.sim import FrontSim

SRC = Path(__file__).resolve().parents[1] / "src" / "hoi4_harness"


def test_706_one_helper_gives_a_day_number_and_add_days_on_a_365_day_year():
    assert game_calendar.day_number("1937-01-01") - game_calendar.day_number("1936-01-01") == 365
    assert game_calendar.day_number("1941.6.22.12") == game_calendar.day_number("1941-06-22")
    assert game_calendar.add_days("1936-12-31", 1) == "1937-01-01"
    assert game_calendar.add_days("1940-03-01", -1) == "1940-02-28"
    with pytest.raises(ValueError):
        game_calendar.day_number("1940-02-29")              # a day the game does not have
    with pytest.raises(ValueError):
        game_calendar.day_number("not a date")


def test_706_add_days_does_not_give_february_29():
    assert dlc_page._add_days("1940-02-01", 28) == "1940-03-01"
    assert event_steer._add_days("1940-02-01", 28) == "1940-03-01"
    assert game_calendar.add_days("1940-02-01", 28) == "1940-03-01"
    sim = FrontSim(start="1940-02-01")
    sim.day += 28
    assert sim.date_string() == "1940-03-01"


@pytest.mark.parametrize("days", [
    game_calendar.days_between,
    clock.days_between,
    world_file.days_between,
    prod_ledger.days,
    alerts._days,
    war_ledger._days,
    world_news._days,
    perception._days_between,
    logtail._days,
])
def test_706_february_28_to_march_1_is_one_day(days):
    assert days("1940-02-28", "1940-03-01") == 1


@pytest.mark.parametrize("days", [
    game_calendar.days_between,
    clock.days_between,
    world_file.days_between,
    prod_ledger.days,
    alerts._days,
    war_ledger._days,
    world_news._days,
    perception._days_between,
    logtail._days,
])
def test_706_1936_01_01_to_1941_06_22_is_1997_days(days):
    assert days("1936-01-01", "1941-06-22") == 1997


def test_706_hour_counts_cross_a_leap_year_as_the_game_does():
    a, b = perception.game_hour((1940, 2, 28, 0)), perception.game_hour((1940, 3, 1, 0))
    assert b - a == 24


#: datetime arithmetic that is left on purpose: real wall-clock times, and the fake game whose
#: calendar is a datetime.date throughout (a test double, not a reader of game dates).
WALL_CLOCK_OR_FAKE = {"adapters/mock.py", "fakegame.py", "adapters/unit_orders.py",
                      "campaign/inbox.py", "campaign/preflight.py",
                      "llm_status.py"}       # a usage limit's reset time (#1271)
_DATE_MATH = re.compile(r"date\.fromisoformat|\.toordinal\(\)|\bdate\(\d|timedelta\(days")


def test_706_the_date_sites_use_the_helper():
    found = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith("_vendor") or rel in WALL_CLOCK_OR_FAKE:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _DATE_MATH.search(line) or re.search(r"\bfrom datetime import (date|timedelta)\b", line):
                found.append(f"{rel}:{n}: {line.strip()}")
    # campaign/runner.py and surrender.py count whole months, where leap days do not matter
    found = [f for f in found if not f.startswith(("campaign/runner.py", "surrender.py"))]
    assert not found, "\n".join(found)
