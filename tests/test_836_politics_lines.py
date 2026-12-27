"""#836: elections, civil wars, border wars and expired war goals reach the model
(docs/perception-coverage.md rows B26, B12, A48, G33): the mod's hooks and daily look, the alerts,
the world news, and who is told of what."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts, event_lines, world_news
from hoi4_harness.modcontext.script import parse
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_events2_on_actions.txt"


def _line(body: str, day: str = "1938.07.29") -> str:
    return f"[12:00:00][{day}.10]: LLMB|v5|happen|{body}"


def _blocks() -> dict:
    for key, _, value in parse(ON_ACTIONS.read_text(encoding="utf-8-sig")):
        if key == "on_actions":
            return {on: body for on, _, body in value}
    raise KeyError("on_actions")


def _logs(tree) -> list[str]:
    out = []
    for k, _, v in tree:
        if k == "log":
            out.append(v.strip('"'))
        elif isinstance(v, list):
            out += _logs(v)
    return out


def _flags(tree, word: str) -> list[str]:
    out = []
    for k, _, v in tree:
        if k == word and isinstance(v, str):
            out.append(v)
        elif isinstance(v, list):
            out += _flags(v, word)
    return out


def test_836_the_mod_hooks_election_border_war_lost_and_wargoal_expire():
    blocks = _blocks()
    assert _logs(blocks["on_new_term_election"]) == ["LLMB|v5|happen|k=election|tag=[ROOT.GetTag]"]
    assert _logs(blocks["on_wargoal_expire"]) == [
        "LLMB|v5|happen|k=wargoal_expired|tag=[ROOT.GetTag]|other=[FROM.GetTag]"]
    assert _logs(blocks["on_border_war_lost"]) == [
        "LLMB|v5|happen|k=border_war_lost|state=[ROOT.GetID]|tag=[ROOT.Owner.GetTag]"
        "|ctl=[ROOT.Controller.GetTag]"]


def test_836_the_daily_look_prints_each_civil_and_border_war_start_and_end_once():
    daily = _blocks()["on_daily"]
    assert _logs(daily) == [
        "LLMB|v5|happen|k=civil_war|tag=[THIS.GetTag]|on=1",
        "LLMB|v5|happen|k=civil_war|tag=[THIS.GetTag]|on=0",
        "LLMB|v5|happen|k=border_war|tag=[THIS.GetTag]|on=1",
        "LLMB|v5|happen|k=border_war_with|tag=[PREV.GetTag]|other=[THIS.GetTag]",
        "LLMB|v5|happen|k=border_war|tag=[THIS.GetTag]|on=0",
    ]
    # each start sets the flag its end clears: one line each, whoever looked first
    assert _flags(daily, "set_country_flag") == ["llmb_ev2_civil_war", "llmb_ev2_border_war"]
    assert _flags(daily, "clr_country_flag") == ["llmb_ev2_civil_war", "llmb_ev2_border_war"]
    # run only by a harness country's tick
    branch = next(v for k, _, v in next(v for k, _, v in daily if k == "effect") if k == "if")
    assert ("limit", "=", [("llm_bridge_is_harness", "=", "yes")]) in branch


def test_836_own_election_and_expired_war_goal_wake_and_are_own_news():
    lines = [_line("k=election|tag=USA"), _line("k=wargoal_expired|tag=USA|other=JAP"),
             _line("k=wargoal_expired|tag=USA|other=[FROM.GetTag]")]
    got = event_lines.detect_lines(lines, "USA")
    assert [(a.kind, a.severity) for a in got] == [
        ("election", alerts.WAKE), ("wargoal_expired", alerts.WAKE), ("wargoal_expired", alerts.WAKE)]
    assert got[1].text == "your war goal against JAP expired unused"
    assert got[2].text == "a war goal of yours expired unused"
    feed = world_news.WorldNews("USA")
    for line in lines:
        feed.line(line)
    text = feed.text()
    assert "your country held an election" in text and "your war goal against JAP expired unused" in text


def test_836_anothers_election_and_war_goal_reach_nobody():
    lines = [_line("k=election|tag=USA"), _line("k=wargoal_expired|tag=USA|other=JAP")]
    assert event_lines.detect_lines(lines, "JAP") == []
    feed = world_news.WorldNews("JAP")
    assert [feed.line(x) for x in lines] == [[], []] and feed.text() == ""


def test_836_a_civil_war_is_world_news_for_all_and_wakes_its_own_and_its_allies():
    start = _line("k=civil_war|tag=SPR|on=1", "1936.07.17")
    end = _line("k=civil_war|tag=SPR|on=0", "1939.04.01")
    assert [a.text for a in event_lines.detect_lines([start], "SPR")] == [
        "a civil war is being fought in your country"]
    assert event_lines.detect_lines([start], "GER") == []                  # far away: news only
    woke = event_lines.detect_lines([start], "GER", interest={"SPR", "ITA"})  # an ally's
    assert [(a.kind, a.severity) for a in woke] == [("civil_war", alerts.WAKE)]
    feed = world_news.WorldNews("ENG")
    feed.line(start)
    assert "a civil war is being fought in SPR" in feed.text()
    feed.line(end)
    text = feed.text()
    assert "SPR's civil war is over" in text and "being fought in SPR" not in text


def test_836_a_border_war_names_both_sides_and_wakes_the_countries_in_it():
    lines = [_line("k=border_war|tag=SOV|on=1"), _line("k=border_war_with|tag=SOV|other=JAP")]
    assert {a.severity for a in event_lines.detect_lines(lines, "JAP")} == {alerts.WAKE}
    assert event_lines.detect_lines(lines, "GER") == []
    feed = world_news.WorldNews("GER")
    for line in lines:
        feed.line(line)
    text = feed.text()
    assert "SOV is in a border war with JAP" in text and "SOV is in a border war\n" not in text
    feed.line(_line("k=border_war|tag=SOV|on=0", "1938.08.11"))
    assert "SOV's border war is over" in feed.text()
    mine = world_news.WorldNews("JAP")
    mine.line(lines[1])
    assert "SOV is in a border war with you" in mine.text()


def test_836_a_decided_border_war_names_the_state_and_wakes_its_owner():
    line = _line("k=border_war_lost|state=408|tag=SOV|ctl=SOV")
    got = event_lines.detect_lines([line], "SOV")
    assert [a.text for a in got] == ["a border war over state 408 (yours) was decided"]
    assert event_lines.detect_lines([line], "GER") == []
    feed = world_news.WorldNews("GER")
    feed.line(line)
    assert "a border war over state 408 (SOV's) was decided" in feed.text()


def test_836_the_responder_passes_its_interest_for_an_allys_civil_war():
    fake = SimpleNamespace(tag="GER", llm_tags=(), person="", _date=lambda: "1936-07-17",
                           interest=lambda: {"GER", "SPR"}, _push=lambda *a, **k: None,
                           _log=lambda *a: None, perception=object())
    got = Responder.line_alerts(fake, [_line("k=civil_war|tag=SPR|on=1", "1936.07.17")])
    assert any(a.kind == "civil_war" and a.severity == alerts.WAKE for a in got)
