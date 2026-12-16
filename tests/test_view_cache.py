"""Rendered views kept per save: a second look costs nothing, a new save invalidates, errors are
never kept, and a screen opened again under a newer save says what changed since."""

from __future__ import annotations

import os
import time

from hoi4_harness import baked
from hoi4_harness import world_public as P
from hoi4_harness.view_cache import ViewCache
from live_front_feed import FedReader as LiveFrontReader
from test_world_public import SAVE


def _save(folder, data=SAVE, age=60.0):
    path = folder / "autosave.hoi4"
    path.write_bytes(data)
    when = time.time() - age
    os.utime(path, (when, when))
    return path


class Counter:
    """own_query: every screen it renders is counted, and each is slow like a real one."""

    def __init__(self, delay=0.2):
        self.calls: list[tuple] = []
        self.delay = delay
        self.answer = "first"

    def __call__(self, view, ident):
        self.calls.append((view, ident))
        time.sleep(self.delay)
        if view == "broken":
            return {"error": "the save could not be read"}
        return {"view": view, "id": ident, "text": f"{view} says {self.answer}\nline two"}


def watch_on(tmp_path, counter):
    watch = P.WorldWatch(tmp_path, None, "GER", me="SOV", own_query=counter)
    _save(tmp_path)
    assert watch.check()
    return watch


def test_the_cache_keeps_two_saves_and_never_keeps_an_error():
    cache = ViewCache()
    a, b, c = ("a", 1.0, 1), ("b", 2.0, 2), ("c", 3.0, 3)
    assert cache.put(a, "focus", None, {"x": 1}) and cache.get(a, "focus") == {"x": 1}
    got = cache.get(a, "focus")
    got["x"] = 99                                     # a copy: the caller may add to it
    assert cache.get(a, "focus") == {"x": 1}
    assert not cache.put(a, "focus", "id", {"error": "no"}) and cache.get(a, "focus", "id") is None
    cache.put(b, "focus", None, {"x": 2})
    cache.put(c, "focus", None, {"x": 3})
    assert cache.keys() == [b, c] and cache.get(a, "focus") is None
    cache.clear_except(c)
    assert cache.keys() == [c]


def test_a_second_look_is_served_from_the_cache_in_under_a_second(tmp_path):
    counter = Counter()
    watch = watch_on(tmp_path, counter)
    counter.calls.clear()
    first = watch.query("economy", None)
    started = time.time()
    second = watch.query("economy", None)
    assert time.time() - started < 1.0 and second == first
    assert counter.calls == [("economy", None)]       # rendered once
    assert watch.cache.hits >= 1


def test_errors_are_not_cached(tmp_path):
    counter = Counter(delay=0)
    watch = watch_on(tmp_path, counter)
    counter.calls.clear()
    assert "error" in watch.query("broken", None)
    assert "error" in watch.query("broken", None)
    assert counter.calls == [("broken", None), ("broken", None)]


def test_a_new_save_invalidates_after_it_is_read(tmp_path):
    counter = Counter(delay=0)
    watch = watch_on(tmp_path, counter)
    old = watch.save_key
    watch.query("economy", None)
    _save(tmp_path, SAVE.replace(b'date="1937.6.1.12"', b'date="1937.7.1.12"'), age=30)
    # Until the new save is read the old screens still serve.
    assert watch.cache.has(old, "economy", None)
    assert watch.check()
    assert watch.save_key != old and watch.cache.keys() in ([], [watch.save_key])
    counter.calls.clear()
    watch.query("economy", None)
    assert counter.calls == [("economy", None)]


def test_prewarm_renders_the_usual_screens_once_and_stops_for_a_newer_save(tmp_path):
    counter = Counter(delay=0)
    watch = watch_on(tmp_path, counter)
    counter.calls.clear()
    done = watch.prewarm()
    assert "economy" in done and "fronts" in done and "public" in done
    assert ("economy", None) in counter.calls
    counter.calls.clear()
    assert watch.prewarm() == []                      # all cached already
    # A newer save on disk: prewarming stops before rendering anything for the old one.
    watch.cache.clear_except(None)
    _save(tmp_path, SAVE.replace(b'date="1937.6.1.12"', b'date="1937.7.1.12"'), age=10)
    assert watch.prewarm() == [] and counter.calls == []


def test_the_public_screen_without_an_id_is_a_summary(tmp_path):
    watch = watch_on(tmp_path, Counter(delay=0))
    out = watch.query("public", None)
    assert out["counts"]["wars"] == 1 and len(str(out)) < P.PUBLIC_SUMMARY_CHARS
    assert any("Comintern" in line for line in out["majors"])
    assert watch.query("public", "LAT")["facts"]            # id=TAG as before


def test_the_plugins_get_the_one_decoded_text(tmp_path, monkeypatch):
    from hoi4_harness import hooks

    watch = watch_on(tmp_path, Counter(delay=0))
    monkeypatch.setattr(hooks, "save_text", lambda path: (_ for _ in ()).throw(AssertionError("read again")))
    ctx = watch._context()
    assert ctx.text().startswith("HOI4txt") and ctx.text() is watch.save_text()


# --- the sight: since your last look, changes, map, everything -----------------------------------


def test_a_screen_opened_again_under_a_newer_save_says_what_changed(tmp_path):
    counter = Counter(delay=0)
    watch = watch_on(tmp_path, counter)
    sight = baked.GameSight(watch)
    sight.ready.set()
    first = sight.lookup("economy", None)
    assert "since_your_last_look" not in first
    assert "since_your_last_look" not in sight.lookup("economy", None)     # same save: no diff
    assert sight.changes()["lines"] == ["nothing you looked at before has changed"]
    counter.answer = "second"
    _save(tmp_path, SAVE.replace(b'date="1937.6.1.12"', b'date="1937.7.1.12"'), age=30)
    assert watch.check()
    listed = sight.changes()["lines"]
    assert len(listed) == 1 and listed[0].startswith("economy: changed since you looked (1937-06-01)")
    again = sight.lookup("economy", None)
    diff = again["since_your_last_look"]
    assert diff == {"from": "1937-06-01", "added": ["text: economy says second"],
                    "removed": ["text: economy says first"]}
    assert again["text"] == "economy says second\nline two"        # the screen itself unchanged
    assert len(str(diff)) <= baked.DIFF_CHARS + 200


def test_the_map_lays_live_control_over_the_save_and_is_keyed_by_seq(tmp_path):
    data = SAVE.replace(b"faction={", b"states={ 1={ owner=\"SOV\" } 2={ owner=\"LAT\" } }\nfaction={")
    counter = Counter(delay=0)
    watch = P.WorldWatch(tmp_path, None, "GER", me="SOV", own_query=counter)
    _save(tmp_path, data)
    assert watch.check()
    reader = LiveFrontReader(tmp_path / "game.log", "SOV")
    sight = baked.GameSight(watch, front=reader)
    sight.ready.set()
    first = sight.lookup("map", None)
    assert not any("occupies" in line for line in first["lines"])
    reader.add("1937-06-05", 2, "D04", "LAT", "LAT")
    second = sight.lookup("map", None)
    assert any("occupies 1 state(s) owned by" in line for line in second["lines"])
    assert "live control of 1937-06-05" in second["as_of"]
    assert "since_your_last_look" in second
    assert watch.world.controllers == {}               # the save's world is not touched
    assert sight.lookup("map", "D04")["lines"]


def test_everything_serves_one_section_of_the_full_picture(tmp_path):
    watch = watch_on(tmp_path, Counter(delay=0))
    sight = baked.GameSight(watch)
    sight.ready.set()
    index = sight.lookup("everything", None)
    assert set(index["sections"]) == {"government", "own", "map", "elsewhere", "other_player",
                                      "capitulated"}
    other = sight.lookup("everything", "other_player")["text"]
    assert other.startswith("About GER (GER), the other player:")
    assert "Elsewhere:" in sight.lookup("everything", "elsewhere")["text"]
    assert "error" in sight.lookup("everything", "nonsense")
    # The sections put together are the text the chat used to get.
    parts = watch.sections
    assert all(parts[k] in watch.text for k in ("government", "header", "elsewhere") if parts[k])


def test_every_look_names_its_save_and_a_failed_read_keeps_the_last_good_cache(tmp_path):
    counter = Counter(delay=0)
    watch = watch_on(tmp_path, counter)
    sight = baked.GameSight(watch)
    sight.ready.set()
    first = sight.lookup("economy", None)
    assert first["save_date"] == "1937-06-01" and "save_note" not in first
    watch._failed("autosave.hoi4: cut short")
    counter.calls.clear()
    again = sight.lookup("economy", None)
    assert counter.calls == []                        # still served from the last good save
    assert again["save_date"] == "1937-06-01" and "cut short" in again["save_note"]


class LiveState:
    """OwnView._state's surface: the live date and telemetry tick the live views read."""

    def __init__(self):
        self.date, self.telemetry_ticks = "1937-06-02", 10

    def __call__(self):
        return self


class LiveEconomy:
    """own_query whose economy screen carries the live top bar, as world.WorldObserver._economy_live
    does, and counts its renders."""

    def __init__(self, state):
        self.state, self.stab, self.calls = state, 64.0, []

    def __call__(self, view, ident):
        self.calls.append(view)
        return {"view": view, "stability": f"{self.stab:.1f}% (top bar, {self.state.date})"}


def test_live_parts_of_a_cached_view_follow_the_live_tick(tmp_path):
    """Review of f2831ab: a view with live parts (economy's top bar, view_extras, intel bands,
    claims) was cached for the whole save, so its live numbers froze for up to a month."""
    state = LiveState()
    live = LiveEconomy(state)
    watch = P.WorldWatch(tmp_path, None, "GER", me="SOV", own_query=live, state=state)
    _save(tmp_path)
    assert watch.check()
    watch.prewarm()
    sight = baked.GameSight(watch)
    sight.ready.set()
    first = sight.lookup("economy", None)
    assert first["stability"] == "64.0% (top bar, 1937-06-02)"
    renders = len(live.calls)
    assert sight.lookup("economy", None)["stability"] == first["stability"]
    assert len(live.calls) == renders                 # same tick: from the cache
    live.stab, state.date, state.telemetry_ticks = 31.0, "1937-06-25", 33
    assert sight.lookup("economy", None)["stability"] == "31.0% (top bar, 1937-06-25)"
    # A view from the save alone stays cached across ticks.
    assert "public" in P.SAVE_ONLY and watch.cache.has(watch.save_key, "public", None)
