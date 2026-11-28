"""Event and news windows in an independent campaign (issue #125), against the fake game only.

The fake puts a window over the screen that takes every click until its answer is clicked: what an
event does in the real game. Nothing here touches the real game or sends real input. The probe
the guard uses is the fake's (the real one reads a screen pixel against a colour nobody has
measured yet), and the points are the test's own numbers."""

from __future__ import annotations

import json

import pytest

from campaign_helpers import say
from hoi4_harness.adapters.event_windows import EventGuard, EventOpen, EventSighting, PixelProbe
from hoi4_harness.types import ActionCall
from test_independent_hands import Recorder, make_world, play, results

OPTION1, NEWS_CLOSE = (960, 620), (1500, 300)
POINTS = {"event.option1": OPTION1, "event.news_close": NEWS_CLOSE}
GUARDED = {"event_windows": {"settle": 0}}
RESEARCH = [say("research", ("start_research", {"technology": "infantry_at"}),
                ("advance_time", {"days": 30, "reason": "x"}))]


def world_with(tmp_path, *, guarded=True, points=True, **options):
    world = make_world(tmp_path, points=POINTS if points else None,
                       **(GUARDED if guarded else {}), **options)
    world.fake.event_ui = {"option1": OPTION1, "news_close": NEWS_CLOSE}
    return world


def driver_of(world):
    return world.env.adapter.writer.router.driver


def events_record(tmp_path):
    path = tmp_path / "run" / "events.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_an_open_news_window_eats_the_research_click_when_nothing_guards(tmp_path):
    """The bug as it was seen live: the click went to the event and the research was rejected."""
    world = world_with(tmp_path, guarded=False)
    world.fake.open_event("news", "Rhineland")
    play(world, Recorder(RESEARCH))
    result = results(tmp_path)["start_research"]
    assert result["is_error"] and "not in any research slot" in result["content"]
    assert world.fake.event_swallowed
    assert "event windows: NOT guarded" in world.log


def test_a_news_window_is_closed_before_the_research_runs_and_the_record_says_so(tmp_path):
    world = world_with(tmp_path)
    world.fake.open_event("news", "Rhineland")
    play(world, Recorder(RESEARCH))
    result = results(tmp_path)["start_research"]
    assert not result["is_error"], result
    assert "infantry_at" in {s.technology for s in world.fake.world.state.research}
    assert world.fake.event_swallowed == []                  # no research click met the window
    assert [(a["kind"], a["title"], a["answered"]) for a in world.fake.event_answers] == [
        ("news", "Rhineland", "closed")]
    assert "news event window was open" in result["content"]
    assert "events_answered" in result["content"]
    assert [(r["tool"], r["kind"], r["closed"]) for r in events_record(tmp_path)] == [
        ("start_research", "news", True)]
    assert "event windows: guarded" in world.log


def test_a_country_event_gets_its_first_option(tmp_path):
    world = world_with(tmp_path)
    world.fake.open_event("country", "Some decision")
    play(world, Recorder(RESEARCH))
    assert not results(tmp_path)["start_research"]["is_error"]
    assert [a["answered"] for a in world.fake.event_answers] == ["option 1"]
    assert events_record(tmp_path)[0]["answer"].startswith("first option")


def test_windows_stacked_on_each_other_are_all_closed(tmp_path):
    world = world_with(tmp_path)
    world.fake.open_event("news", "a")
    world.fake.open_event("country", "b")
    play(world, Recorder(RESEARCH))
    assert not results(tmp_path)["start_research"]["is_error"]
    assert [a["kind"] for a in world.fake.event_answers] == ["country", "news"]


def test_a_window_that_opens_during_the_run_is_closed_before_the_next_tool(tmp_path):
    world = world_with(tmp_path)
    world.fake.event_script = {"1936-01-15": ("news", "Rhineland")}
    script = [say("wait", ("advance_time", {"days": 20, "reason": "x"})),
              say("research", ("start_research", {"technology": "infantry_at"}),
                  ("advance_time", {"days": 10, "reason": "x"}))]
    play(world, Recorder(script))
    assert not results(tmp_path)["start_research"]["is_error"]
    assert [a["title"] for a in world.fake.event_answers] == ["Rhineland"]
    assert world.fake.event_swallowed == []


def test_a_window_with_no_recorded_answer_waits_and_nothing_is_clicked(tmp_path):
    world = world_with(tmp_path, points=False)
    world.fake.open_event("news", "Rhineland")
    clicks = len(world.fake.gui.calls)
    play(world, Recorder(RESEARCH))
    result = results(tmp_path)["start_research"]
    assert result["is_error"]
    assert "event.news_close" in result["content"] and "Nothing was clicked" in result["content"]
    assert len(world.fake.gui.calls) == clicks and world.fake.event_swallowed == []
    assert world.fake.events_open                           # still waiting for a person
    assert "cannot be closed until these points are recorded" in world.log
    assert "event.news_close" in world.log


def test_a_window_that_will_not_close_stops_the_tool_after_a_few_answers(tmp_path):
    world = world_with(tmp_path)
    world.fake.event_ui = {"option1": (5, 5), "news_close": (5, 5)}      # the answer misses it
    world.fake.open_event("news", "stuck")
    play(world, Recorder(RESEARCH))
    result = results(tmp_path)["start_research"]
    assert result["is_error"] and "still open" in result["content"]
    assert not any(line.startswith("research:") for line in world.fake.ui_log)
    assert len(world.fake.event_swallowed) == 3             # the three answers, nothing else


def test_a_click_is_refused_while_a_window_is_open_even_mid_path(tmp_path):
    world = world_with(tmp_path)
    driver = driver_of(world)
    world.fake.open_event("country", "mid-path")
    with pytest.raises(EventOpen, match="country event window is open"):
        driver.click_at((100, 200), label="slot")
    with pytest.raises(EventOpen):
        driver.click("event.option1")
    assert world.fake.event_swallowed == []
    result = driver.apply(ActionCall("start_research", {"technology": "infantry_at"}))
    assert [a["kind"] for a in world.fake.event_answers] == ["country"]   # cleared first
    assert result.message.startswith("Before this, a country event window was open")


def test_no_window_means_no_extra_click(tmp_path):
    world = world_with(tmp_path)
    play(world, Recorder(RESEARCH))
    assert not results(tmp_path)["start_research"]["is_error"]
    assert world.fake.event_answers == []
    assert not (tmp_path / "run" / "events.jsonl").exists()


def test_keyboard_only_tools_do_not_need_the_guard(tmp_path):
    world = world_with(tmp_path)
    world.fake.open_event("news", "Rhineland")
    play(world, Recorder([say("go", ("advance_time", {"days": 5, "reason": "x"}))]))
    assert world.fake.events_open and world.fake.event_answers == []


# --- the probe -----------------------------------------------------------------------------------


def test_the_pixel_probe_matches_a_colour_within_its_tolerance():
    pixels = {(10, 10): (30, 40, 50), (20, 20): (0, 0, 0)}
    probe = PixelProbe({"news": {"x": 10, "y": 10, "rgb": [32, 38, 55], "tolerance": 8},
                        "country": {"x": 20, "y": 20, "rgb": [0, 0, 200]}},
                       grab=lambda x, y: pixels[(x, y)])
    assert probe() == EventSighting("news")
    pixels[(20, 20)] = (5, 0, 190)
    assert probe() == EventSighting("country")      # a country event sits over a news window
    pixels[(10, 10)] = (90, 40, 50)
    pixels[(20, 20)] = (0, 0, 0)
    assert probe() is None


def test_a_bad_probe_spec_is_refused_naming_the_field():
    with pytest.raises(ValueError, match="event_windows.probes.news"):
        PixelProbe({"news": {"x": 1}})
    with pytest.raises(ValueError, match="unknown kind"):
        PixelProbe({"menu": {"x": 1, "y": 1, "rgb": [0, 0, 0]}})


def test_a_profile_with_no_probes_starts_unguarded(tmp_path):
    world = make_world(tmp_path)
    play(world, Recorder(RESEARCH))
    assert "event windows: NOT guarded: no event_windows probes" in world.log
    assert driver_of(world).event_guard is None


def test_the_guard_lists_the_points_its_answers_click():
    guard = EventGuard(lambda: None)
    assert guard.needed_points() == ["event.news_close", "event.option1"]
    assert guard.missing({"event.option1": (1, 1)}) == ["event.news_close"]


# --- issue #125: the policy, end to end on the fake game ------------------------------------------


def test_125_refuse_policy_stops_the_research_and_says_why_while_the_window_stays(tmp_path):
    world = world_with(tmp_path, guarded=False, event_windows={"settle": 0, "policy": "refuse"})
    world.fake.open_event("country", "Some decision")
    clicks = len(world.fake.gui.calls)
    play(world, Recorder(RESEARCH))
    result = results(tmp_path)["start_research"]
    assert result["is_error"] and "policy is refuse" in result["content"]
    assert len(world.fake.gui.calls) == clicks and world.fake.event_swallowed == []
    assert world.fake.events_open and world.fake.event_answers == []
    assert events_record(tmp_path)[0]["answer"] == "refused the tool (policy refuse)"


def test_125_refuse_policy_still_closes_a_news_window_and_the_research_runs(tmp_path):
    world = world_with(tmp_path, guarded=False, event_windows={"settle": 0, "policy": "refuse"})
    world.fake.open_event("news", "Rhineland")
    play(world, Recorder(RESEARCH))
    assert not results(tmp_path)["start_research"]["is_error"]
    assert [a["kind"] for a in world.fake.event_answers] == ["news"]


# --- the OCR probe (live 11-28: windows of every size piled up in a game the player owns) ----------

from types import SimpleNamespace as _NS  # noqa: E402

from hoi4_harness.adapters.event_windows import (  # noqa: E402
    DEFAULT_ANSWERS,
    CombinedProbe,
    OcrProbe,
)


def _lines(*texts):
    return [_NS(text=t) for t in texts]


def test_the_ocr_probe_names_a_news_window_and_a_popup_and_nothing_else():
    screens = [_lines("World News", "Great news!"), _lines("Belgian equipment seized", "OK"),
               _lines("Army 6", "Hannover")]
    clock = [0.0]
    probe = OcrProbe(lambda: screens.pop(0), ttl=0, clock=lambda: clock[0])
    kinds = []
    for _ in range(3):
        clock[0] += 1
        seen = probe()
        kinds.append(seen.kind if seen else None)
    assert kinds == ["news", "popup", None]


def test_the_ocr_probe_keeps_its_answer_for_ttl_and_invalidate_drops_it():
    reads = []
    clock = [0.0]
    probe = OcrProbe(lambda: reads.append(1) or _lines("OK"), ttl=3, clock=lambda: clock[0])
    probe()
    probe()
    assert len(reads) == 1
    probe.invalidate()
    probe()
    assert len(reads) == 2
    clock[0] += 5
    probe()
    assert len(reads) == 3


def test_an_unreadable_screen_is_not_seen_as_a_window():
    def boom():
        raise RuntimeError("no OCR")
    assert OcrProbe(boom)() is None


def test_the_pixel_probe_comes_first_in_the_combined_probe():
    combined = CombinedProbe(lambda: EventSighting("country"), lambda: EventSighting("news"))
    assert combined().kind == "country"
    assert CombinedProbe(lambda: None, lambda: EventSighting("popup"))().kind == "popup"


def test_a_popup_is_answered_with_return():
    assert DEFAULT_ANSWERS["popup"][0] == {"press": "enter"}


def test_the_config_takes_ocr_without_pixel_probes(tmp_path):
    from hoi4_harness.adapters.event_windows import guard_from_config
    guard = guard_from_config({"ocr": lambda: _lines("World News")}, tmp_path, sleep=lambda s: None)
    assert guard.probe().kind == "news"


def test_ocr_slips_on_ok_and_world_news_still_count():
    """Live 11-28 the "Research Finished!" popup's button read as "0k"."""
    clock = [0.0]
    for texts, kind in ((("RESEARCH FINISHED!", "0k"), "popup"), (("Wor1d News",), "news")):
        clock[0] += 10
        assert OcrProbe(lambda t=texts: _lines(*t), clock=lambda: clock[0])().kind == kind


def test_a_popup_is_closed_by_clicking_the_ok_the_ocr_read():
    """Live 11-28: Return left "Research Finished!" open three times; its Ok was read at a point."""
    from hoi4_harness.adapters.event_windows import EventGuard

    class Line:
        def __init__(self, text, centre):
            self.text, self.centre = text, centre

    screens = [[Line("RESEARCH FINISHED!", (960, 390)), Line("0k", (1180, 616))], []]
    probe = OcrProbe(lambda: screens[0] if len(screens) > 1 else [], ttl=0)
    clicks = []

    class Driver:
        config = _NS(coordinates={})
        log = []

        def click_event_option(self, point, label):
            clicks.append(point)
            screens.pop(0)

        def run_event_steps(self, steps):
            raise AssertionError("the recorded steps are not used when the Ok was read")

    guard = EventGuard(probe, sleep=lambda s: None)
    answered = guard.clear(Driver(), "assign_army_front")
    assert clicks == [(1180, 616)]
    assert answered[0]["closed"] and "clicked its Ok" in answered[0]["answer"]


def test_the_front_tools_warning_is_not_taken_for_a_popup():
    assert OcrProbe(lambda: _lines("Warning", "Ok"))() is None


def test_under_the_model_policy_an_event_the_reader_cannot_name_is_answered_blind():
    """Live 11-28: an unidentified event under policy model refused every mouse tool while
    choose_event_option refused too: a deadlock."""
    from hoi4_harness.adapters.event_windows import EventGuard

    open_ = [True]
    steps_run = []

    class Driver:
        config = _NS(coordinates={"event.option1": (1, 1)})
        log = []

        def run_event_steps(self, steps):
            steps_run.append(steps)
            open_[0] = False

    guard = EventGuard(lambda: EventSighting("country") if open_[0] else None,
                       sleep=lambda s: None, policy="model")
    guard.reading = True
    guard.namer = lambda: ""                 # the reader could not identify it
    answered = guard.clear(Driver(), "assign_army_front")
    assert steps_run and answered[0]["answer"].startswith("first option")
    open_[0] = True
    guard.namer = lambda: "Second Vienna Award"
    with pytest.raises(Exception, match="your country's event"):
        guard.clear(Driver(), "assign_army_front")
