"""#493: relative dates in chat lagged the event ("capitulated today" 17 days on, "folded last
week" 33 days on), and the manpower trend was a 90-day rate only ("bleeding 90k a month" while
manpower rose)."""

from hoi4_harness import baked, chat_facts
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.observation.delta import trend_text

#: What the turns were shown: the State of the war and a dated news line.
FACTS = ("- Capitulated to your side (beaten, no longer fighting): POL 1939-10-04, 2 weeks ago, "
         "YUG 1941-01-24\n"
         "- [1941-03-05, 4 weeks ago] GRE capitulated")


def test_493_capitulated_today_seventeen_days_on_is_rewritten():
    text = "poland's done, capitulated today. you'll find out what's next when i move"
    assert chat_facts.stale_dates(text, FACTS, "1939-10-21", "GER") == [("today", "1939-10-04",
                                                                         "a couple weeks ago")]
    assert chat_facts.fix_dates(text, FACTS, "1939-10-21", "GER") == (
        "poland's done, capitulated a couple weeks ago. you'll find out what's next when i move")


def test_493_folded_last_week_thirty_three_days_on_is_rewritten():
    text = "greece folded last week so the whole balkans side is done now. italy got most of the scraps."
    assert chat_facts.fix_dates(text, FACTS, "1941-04-07", "GER").startswith(
        "greece folded last month so")


def test_493_a_date_that_fits_and_one_with_no_event_are_left_alone():
    assert chat_facts.fix_dates("poland capitulated today", FACTS, "1939-10-04", "GER") == \
        "poland capitulated today"
    assert chat_facts.fix_dates("greece folded last month", FACTS, "1941-04-07", "GER") == \
        "greece folded last month"
    # no dated event of the country: nothing to check against
    assert chat_facts.fix_dates("norway folded today", FACTS, "1941-04-07", "GER") == "norway folded today"
    # a war fought today is not its start
    assert chat_facts.fix_dates("the brits attacked us today", FACTS, "1941-04-07", "GER") == \
        "the brits attacked us today"


def test_493_only_the_flagged_phrase_in_the_events_clause_changes():
    assert chat_facts.fix_dates("today we push into france. poland capitulated today.", FACTS, "1939-10-21",
                                "GER") == "today we push into france. poland capitulated a couple weeks ago."
    assert chat_facts.fix_dates("Today poland capitulated.", FACTS, "1939-10-21", "GER") == \
        "A couple weeks ago poland capitulated."
    facts = FACTS + "\n- [1939-09-03] ENG declared war on GER"
    text = "britain declared on me but today i'm finally pushing into belgium."
    assert chat_facts.fix_dates(text, facts, "1940-05-10", "GER") == text


def test_493_each_country_gets_its_own_events_day():
    facts = FACTS + "\n- [1939-09-03] ENG declared war on GER"
    assert chat_facts.fix_dates("poland capitulated today and britain declared today too.", facts,
                                "1939-10-21", "GER") == \
        "poland capitulated a couple weeks ago and britain declared back in september too."


def test_493_long_gaps_name_the_month():
    assert chat_facts.phrase_for("1941-01-24", "1941-06-01") == "back in january"
    assert chat_facts.phrase_for("1940-11-24", "1941-06-01") == "back in november 1940"


def test_493_a_say_rule_with_a_relative_date_is_refused():
    refused, blocks = [], []
    files, ids = baked._compile_says(
        {"says": [{"id": "s1", "to": "HAI", "text": "greece folded last week, the balkans are done"}]},
        "GER", set(), ("HAI",), refused, blocks)
    assert ids == [] and any('"last week" will be wrong by the time it fires' in r for r in refused)


def _log(tmp_path, rows):
    log = tmp_path / "game.log"
    log.write_text("".join(
        f"[10:00:00][{d.replace('-', '.')}.12]: LLMB|v5|state|date=x|tag=GER|pp=5|stab=80|ws=30|civ=150"
        f"|mil=140|doc=20|mp={mp}|ai=1|techs=10|rslots=5|surr=0\n" for d, mp in rows), encoding="utf-8")
    return LogTailAdapter(log, country="GER").read_state()


def test_493_manpower_shows_the_last_30_days_next_to_the_90_day_trend(tmp_path):
    # Fell 300k over the first two months, then rose 60k over the last month.
    rows = [("1941-06-01", 1_400_000), ("1941-07-01", 1_250_000), ("1941-07-31", 1_100_000),
            ("1941-08-15", 1_130_000), ("1941-08-30", 1_160_000)]
    state = _log(tmp_path, rows)
    text = trend_text(state)
    assert "manpower pool +60,000/month over the last 30 days" in text, text  # #517 label
    assert "-80,000/month over 90 days" in text, text
    assert "months to zero" not in text
