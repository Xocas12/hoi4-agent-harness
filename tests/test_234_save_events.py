"""#234 item 6: events the AI answered and events on their way, from the save."""

from __future__ import annotations

from hoi4_harness import save_events as SE

SAVE = (
    'HOI4txt\nfired_event_names={\n\tid=news.55\tid=MUN_czech.6\tid=wuw_GER_diplomacy.90'
    '\tid=germany_mefo_bills.1\tid=ww_congo.8\n}\npending_events={\n}\n'
    "countries={\n\tGER={\n\t\tdelayed_event={\n\t\t\tevent=\"GER_inner_circle_himmler.02\"\n"
    "\t\t\thours=8\n\t\t\tdays=8\n\t\t\tmonths=0\n\t\t\tscope={\n\t\t\t\tcountry=\"GER\"\n"
    "\t\t\t}\n\t\t}\n\t\tdelayed_event={\n\t\t\tevent=\"GER_inner_circle_goebbels.02\"\n"
    "\t\t\thours=5\n\t\t\tdays=28\n\t\t\tmonths=1\n\t\t}\n\t}\n\tSOV={\n\t\tcapital=1\n\t}\n}\n"
)


def test_234_the_fired_set_and_the_scheduled_events_are_read():
    assert SE.fired(SAVE) == {"news.55", "MUN_czech.6", "wuw_GER_diplomacy.90",
                              "germany_mefo_bills.1", "ww_congo.8"}
    assert SE.delayed(SAVE, "GER") == [("GER_inner_circle_himmler.02", 8),
                                       ("GER_inner_circle_goebbels.02", 58)]
    assert SE.delayed(SAVE, "SOV") == []


def test_234_only_the_countrys_events_and_world_news_count():
    ids = {"news.55", "MUN_czech.6", "wuw_GER_diplomacy.90", "germany_mefo_bills.1", "ww_congo.8",
           "generic.1"}
    assert SE.relevant(ids, "GER", ("germany",)) == [
        "germany_mefo_bills.1", "news.55", "wuw_GER_diplomacy.90"]


def test_234_the_brief_names_them_by_title():
    titles = {"news.55.t": "The Munich Agreement",
              "GER_inner_circle_himmler.02.t": "Himmler's Plan [Root.GetName]"}
    lines = SE.brief_lines(["news.55", "wuw_GER_diplomacy.90"],
                           [("GER_inner_circle_himmler.02", 8)], titles)
    assert lines[0] == ("  Events since the last save (the game's AI chose the options): "
                        "The Munich Agreement (news.55), wuw_GER_diplomacy.90")
    # An event is not seen before it fires (fog audit row 34): the scheduled one is not printed.
    assert len(lines) == 1 and "himmler" not in " ".join(lines).lower()
    assert SE.brief_lines([], [], {}) == []
