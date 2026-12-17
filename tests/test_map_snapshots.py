"""Track 6: the daily ring of province control behind the momentum map (pure Python)."""

from __future__ import annotations

import pytest

from hoi4_harness.map_snapshots import (
    RING_FILE,
    DifferentGame,
    NoMomentum,
    Ring,
    day_key,
    day_number,
    owner_change_share,
)


def _world(n: int = 13000, tag: str = "SOV") -> dict[int, str]:
    return {p: (tag if p % 3 else "GER") for p in range(1, n + 1)}


OWNERS = {s: ("SOV" if s % 2 else "GER") for s in range(1, 801)}


def test_dates_count_365_day_years():
    assert day_number("1936.1.1") == 1936 * 365
    assert day_number("1937.1.1.12") - day_number("1936.12.31") == 1
    assert day_number("1937.3.1") - day_number("1937.2.28") == 1   # no leap years in HOI4
    assert day_key("1941.5.1.17") == "1941.5.1"
    with pytest.raises(ValueError):
        day_number("player=SOV")


def test_window_compares_newest_with_n_days_before(tmp_path):
    ring = Ring(tmp_path)
    base = _world()
    ring.add("1941.6.1.1", base, OWNERS)
    day2 = dict(base)
    for p in range(1, 41):
        day2[p] = "GER"
    ring.add("1941.6.8.1", day2, OWNERS)
    day3 = dict(day2)
    for p in range(41, 51):
        day3[p] = "GER"
    ring.add("1941.6.15.1", day3, OWNERS)

    w = ring.window(7)
    assert (w.old_date, w.new_date, w.days) == ("1941.6.8", "1941.6.15", 7)
    assert len(w.changed()) == sum(1 for p in range(41, 51) if base[p] != "GER")
    w = ring.window(30)       # older than the ring: the oldest kept day answers, with its real span
    assert (w.old_date, w.days) == ("1941.6.1", 14)
    assert all(new == "GER" for _, new in w.changed().values())


def test_a_day_costs_about_a_kilobyte_and_survives_reload(tmp_path):
    ring = Ring(tmp_path)
    world = _world()
    ring.add("1941.6.1", world, OWNERS)
    first = ring.size_bytes()
    for day in range(2, 12):
        for p in range(day * 40, day * 40 + 40):     # 40 provinces change a day
            world[p] = "GER" if world[p] == "SOV" else "SOV"
        ring.add(f"1941.6.{day}", world, OWNERS)
    per_day = (ring.size_bytes() - first) / 10
    assert per_day < 1024, per_day
    again = Ring(tmp_path)
    assert again.dates() == ring.dates()
    assert again.latest()[1] == world
    assert again.window(5).changed() == ring.window(5).changed()


def test_same_day_replaces_and_a_reload_rewinds(tmp_path):
    ring = Ring(tmp_path)
    ring.add("1941.6.1.3", {1: "SOV"}, {1: "SOV"})
    ring.add("1941.6.2.3", {1: "SOV"}, {1: "SOV"})
    assert ring.add("1941.6.2.20", {1: "GER"}) is True
    assert ring.dates() == ["1941.6.1", "1941.6.2"]
    assert ring.latest()[1] == {1: "GER"}
    assert ring.add("1941.6.2.21", {1: "GER"}) is False       # nothing new: no write
    ring.add("1941.6.3", {1: "GER"})
    ring.add("1941.6.2", {1: "SOV"})                         # the person loaded an older save
    assert ring.dates() == ["1941.6.1", "1941.6.2"]


def test_refuses_two_games_and_a_single_day(tmp_path):
    ring = Ring(tmp_path)
    ring.add("1940.5.7", _world(), OWNERS)
    with pytest.raises(NoMomentum):
        ring.window(7)
    other = {s: ("GER" if s % 5 == 0 else o) for s, o in OWNERS.items()}   # ~10% flipped
    assert owner_change_share(OWNERS, other) > 0.05
    ring.add("1940.5.20", _world(), other)
    with pytest.raises(DifferentGame, match="different game, no momentum"):
        ring.window(30)
    near = dict(OWNERS)
    near[1] = "GER"                                                     # one state: a peace deal
    ring2 = Ring(tmp_path / "b")
    ring2.add("1940.5.7", _world(), OWNERS)
    ring2.add("1940.5.20", _world(), near)
    assert ring2.window(30).days == 13


def test_keeps_a_bounded_number_of_days_and_tolerates_a_torn_file(tmp_path):
    ring = Ring(tmp_path, keep_days=10)
    for day in range(1, 29):
        ring.add(f"1941.2.{day}", {1: "SOV" if day % 2 else "GER"}, {1: "SOV"})
    assert ring.dates()[0] == "1941.2.18"
    (tmp_path / RING_FILE).write_bytes(b"not zlib")
    assert Ring(tmp_path).dates() == []
