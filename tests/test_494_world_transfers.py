"""#494: the partition of Poland (GER handing SOV its share, 1939-10-09) and ownership moving
between other countries never reached World news, and the guard cut "soviets took the eastern
half after poland folded" as a Soviet fall."""

from hoi4_harness import chat_facts
from hoi4_harness.world_news import WorldNews

PARTITION = [f"[03:41:10][1939.10.09.01]: LLMB|v5|ctl|state={s}|to=SOV|from=GER|owner=SOV"
             for s in (96, 95, 94, 93, 91, 97, 89)]


def _news(at_war=False):
    news = WorldNews("GER")
    news.at_war_with = lambda tag: at_war
    return news


def test_494_our_states_handed_to_their_owner_are_world_news():
    news = _news()
    for line in PARTITION:
        news.line(line)
    text = news.text("1939-10-21")
    assert "you handed 7 states over to SOV (SOV's own now; you are not at war with them" in text, text


def test_494_at_war_or_not_known_a_retaken_state_is_the_front_not_news():
    # A game loaded mid-war: no declaration in this game.log, but the ledger's war lines know.
    for at_war in (True, None):
        news = _news(at_war)
        for line in PARTITION:
            news.line(line)
        assert "handed" not in news.text("1939-10-21")
    plain = WorldNews("GER")                       # no ledger at all: nothing is told
    plain.line(PARTITION[0])
    assert "handed" not in plain.text("1939-10-21")


def test_494_ownership_between_other_countries_from_the_map_readings_is_news():
    news = WorldNews("GER")

    def reading(day, owners):
        news.line(f"[03:39:46][{day}.23]: LLMB|v5|ownbegin|n=0")
        for state, owner in owners.items():
            news.line(f"[03:39:46][{day}.23]: LLMB|v5|own|state={state}|owner={owner}|ctl={owner}")
        news.line(f"[03:39:46][{day}.23]: LLMB|v5|ownend|n={len(owners)}")

    reading("1940.06.01", {"80": "ROM", "81": "ROM", "82": "ROM", "64": "GER", "90": "HUN", "70": "CZE"})
    assert "took over" not in news.text("1940.06.01")          # the first reading is the baseline
    reading("1940.09.01", {"80": "HUN", "81": "HUN", "82": "ROM", "64": "FRA", "90": "HUN", "70": "SLO"})
    text = news.text("1940-09-01")
    assert "HUN took over 2 states ROM owned (the political map, 1940-06-01 to 1940-09-01)" in text, text
    assert "FRA took over" not in text                         # our own losses are the alerts'
    # a country that owned nothing before was released, not a conqueror
    assert "SLO now owns 1 state that CZE owned before (SLO owned none" in text, text


def test_494_a_short_reading_and_a_reload_make_no_news():
    news = WorldNews("GER")
    lines = lambda day, owners, n=None: (  # noqa: E731
        [f"[0][{day}.23]: LLMB|v5|ownbegin|n=0"]
        + [f"[0][{day}.23]: LLMB|v5|own|state={s}|owner={o}|ctl={o}" for s, o in owners.items()]
        + [f"[0][{day}.23]: LLMB|v5|ownend|n={len(owners) if n is None else n}"])
    for line in lines("1940.06.01", {"80": "ROM", "81": "ROM"}) + lines("1940.09.01", {"80": "HUN"}, n=2):
        news.line(line)
    assert "took over" not in news.text("1940-09-01")          # one own line lost: not a whole map
    news = WorldNews("GER")
    later, earlier = {"80": "HUN", "81": "HUN"}, {"80": "ROM", "81": "ROM"}
    for line in lines("1940.09.01", later) + lines("1940.06.01", earlier):
        news.line(line)
    assert "took over" not in news.text("1940-06-01")          # an earlier save loaded


def test_494_the_fall_guard_checks_the_subject_of_the_fall_only():
    news = _news()
    for line in PARTITION:
        news.line(line)
    facts = "- Capitulated to your side: POL 1939-10-04\n" + news.text("1939-10-21")
    text = "soviets took the eastern half after poland folded. they got their share, i got the rest lol"
    assert chat_facts.unsupported(text, facts, "GER") == []
    # the subject still has to be backed: no capitulation line for Norway
    assert chat_facts.unsupported("norway folded after poland did", facts, "GER") == [("norway", "fall")]
