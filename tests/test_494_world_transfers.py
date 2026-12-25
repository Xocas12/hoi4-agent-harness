"""#494: the partition of Poland (GER handing SOV its share, 1939-10-09) and ownership moving
between other countries never reached World news, and the guard cut "soviets took the eastern
half after poland folded" as a Soviet fall."""

from hoi4_harness import chat_facts
from hoi4_harness.world_news import WorldNews

PARTITION = [f"[03:41:10][1939.10.09.01]: LLMB|v5|ctl|state={s}|to=SOV|from=GER|owner=SOV"
             for s in (96, 95, 94, 93, 91, 97, 89)]


def test_494_our_states_handed_to_their_owner_are_world_news():
    news = WorldNews("GER")
    for line in PARTITION:
        news.line(line)
    text = news.text("1939-10-21")
    assert "you handed 7 states over to SOV (SOV's own now; you are not at war with them" in text, text


def test_494_ownership_between_other_countries_from_the_map_readings_is_news():
    news = WorldNews("GER")

    def reading(day, owners):
        news.line(f"[03:39:46][{day}.23]: LLMB|v5|ownbegin|n=0")
        for state, owner in owners.items():
            news.line(f"[03:39:46][{day}.23]: LLMB|v5|own|state={state}|owner={owner}|ctl={owner}")
        news.line(f"[03:39:46][{day}.23]: LLMB|v5|ownend|n={len(owners)}")

    reading("1940.06.01", {"80": "ROM", "81": "ROM", "82": "ROM", "64": "GER"})
    assert "took over" not in news.text("1940.06.01")          # the first reading is the baseline
    reading("1940.09.01", {"80": "HUN", "81": "HUN", "82": "ROM", "64": "FRA"})
    text = news.text("1940-09-01")
    assert "HUN took over 2 states ROM owned (the political map, 1940-06-01 to 1940-09-01)" in text, text
    assert "FRA took over" not in text                         # our own losses are the alerts'


def test_494_the_fall_guard_checks_the_subject_of_the_fall_only():
    news = WorldNews("GER")
    for line in PARTITION:
        news.line(line)
    facts = "- Capitulated to your side: POL 1939-10-04\n" + news.text("1939-10-21")
    text = "soviets took the eastern half after poland folded. they got their share, i got the rest lol"
    assert chat_facts.unsupported(text, facts, "GER") == []
    # the subject still has to be backed: no capitulation line for Norway
    assert chat_facts.unsupported("norway folded after poland did", facts, "GER") == [("norway", "fall")]
