"""#837: an MIO size-up, a finished special project, leader level-ups, aces and the pride of the
fleet sunk reach the model live (docs/perception-coverage.md rows A16, B27, B19): the mod's hooks,
the alerts, the world news, and who is told of what."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import alerts, bridge_check, event_lines, mod_docs, world_news
from hoi4_harness.modcontext.script import parse

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_events2_on_actions.txt"
GAME = Path(__file__).parent / "fixtures" / "playset" / "game"


def _line(body: str, day: str = "1942.03.14") -> str:
    return f"[12:00:00][{day}.10]: LLMB|v5|happen|{body}"


def _logs(tree) -> list[str]:
    out = []
    for k, _, v in tree:
        if k == "log":
            out.append(v.strip('"'))
        elif isinstance(v, list):
            out += _logs(v)
    return out


def _blocks() -> dict:
    for key, _, value in parse(ON_ACTIONS.read_text(encoding="utf-8-sig")):
        if key == "on_actions":
            return {on: body for on, _, body in value}
    raise KeyError("on_actions")


def test_837_the_mod_logs_each_happening_with_the_names_the_game_gives():
    b = _blocks()
    want = {
        "on_mio_size_increased": "k=mio_size|tag=[ROOT.Owner.GetTag]|mio=[ROOT.GetName]",
        "on_project_completion": "k=project_done|tag=[ROOT.GetTag]|project=[FROM.GetName]",
        "on_unit_leader_level_up":
            "k=level_up|tag=[FROM.GetTag]|leader=[ROOT.GetName]|skill=[ROOT.GetLeaderSkill]",
        "on_ace_promoted":
            "k=ace|ev=promoted|tag=[ROOT.GetTag]|ace=[FROM.GetFullName]|type=[FROM.GetAceType]",
        "on_ace_killed": "k=ace|ev=killed|tag=[ROOT.GetTag]|ace=[FROM.GetFullName]",
        "on_ace_killed_on_accident": "k=ace|ev=accident|tag=[ROOT.GetTag]|ace=[FROM.GetFullName]",
        "on_ace_killed_by_ace":
            "k=ace|ev=killed_by_ace|tag=[ROOT.GetTag]|ace=[FROM.GetFullName]|enemy=[PREV.GetFullName]",
        "on_aces_killed_each_other":
            "k=ace|ev=both_killed|tag=[ROOT.GetTag]|ace=[FROM.GetFullName]|enemy=[PREV.GetFullName]",
        "on_ace_killed_other_ace":
            "k=ace|ev=killed_enemy|tag=[ROOT.GetTag]|ace=[FROM.GetFullName]|enemy=[PREV.GetFullName]",
        "on_non_ace_killed_other_ace": "k=ace|ev=enemy_killed|tag=[ROOT.GetTag]|enemy=[FROM.GetFullName]",
        "on_pride_of_the_fleet_sunk": "k=pride_sunk|tag=[ROOT.GetTag]|other=[FROM.GetTag]",
    }
    for on, fields in want.items():
        assert _logs(b[on]) == ["LLMB|v5|happen|" + fields], on


def test_837_on_project_completion_is_accepted_by_the_static_checks_with_its_reason():
    assert "12_wuw_on_actions.txt:1806" in mod_docs.PROBED_ON_ACTIONS["on_project_completion"]
    report = bridge_check.check_tokens(GAME)
    assert "on_project_completion" in report.on_actions_found and report.on_actions_missing == []


def test_837_mio_size_and_finished_project_wake_and_are_news():
    lines = [_line("k=mio_size|tag=GER|mio=Krupp"), _line("k=project_done|tag=GER|project=Jet Engine")]
    got = event_lines.detect_lines(lines, "GER")
    assert [(a.kind, a.severity) for a in got] == [("mio_size", alerts.WAKE), ("project_done", alerts.WAKE)]
    assert got[0].text == "your military-industrial organisation Krupp grew a size (a trait point to spend)"
    assert got[1].text == "your special project Jet Engine is finished"
    feed = world_news.WorldNews("GER")
    for line in lines:
        feed.line(line)
    assert "Krupp grew a size" in feed.text() and "Jet Engine is finished" in feed.text()


def test_837_leader_levels_and_aces_are_notes_and_news():
    lines = [_line("k=level_up|tag=GER|leader=Erwin Rommel|skill=4"),
             _line("k=ace|ev=promoted|tag=GER|ace=Adolf Galland|type=Fighter Ace"),
             _line("k=ace|ev=killed_by_ace|tag=GER|ace=Werner Molders|enemy=Douglas Bader"),
             _line("k=ace|ev=enemy_killed|tag=GER|enemy=[FROM.GetFullName]")]
    got = event_lines.detect_lines(lines, "GER")
    assert [a.severity for a in got] == [alerts.NOTE] * 4
    assert [a.text for a in got] == [
        "Erwin Rommel gained a skill level (now 4)",
        "a pilot of yours became an ace: Adolf Galland (Fighter Ace)",
        "your ace Werner Molders was shot down by the enemy ace Douglas Bader",
        "your pilots shot down the enemy ace (unnamed)",
    ]
    feed = world_news.WorldNews("GER")
    for line in lines:
        feed.line(line)
    assert "Erwin Rommel gained a skill level (now 4)" in feed.text()


def test_837_pride_of_the_fleet_wakes_its_owner_and_tells_the_sinker():
    line = _line("k=pride_sunk|tag=ENG|other=GER")
    eng = event_lines.detect_lines([line], "ENG")
    ger = event_lines.detect_lines([line], "GER")
    assert [(a.severity, a.text) for a in eng] == [(alerts.WAKE, "the pride of your fleet was sunk by GER")]
    assert [(a.severity, a.text) for a in ger] == [(alerts.NOTE, "you sank the pride of ENG's fleet")]
    feed = world_news.WorldNews("GER")
    feed.line(line)
    assert "you sank the pride of ENG's fleet" in feed.text()


def test_837_another_countrys_progress_reaches_nobody():
    lines = [_line("k=mio_size|tag=SOV|mio=Uralvagonzavod"), _line("k=project_done|tag=SOV|project=X"),
             _line("k=level_up|tag=SOV|leader=Zhukov|skill=5"),
             _line("k=ace|ev=promoted|tag=SOV|ace=Pokryshkin"),
             _line("k=pride_sunk|tag=ENG|other=GER")]
    assert event_lines.detect_lines(lines, "ITA") == []
    feed = world_news.WorldNews("ITA")
    assert [feed.line(x) for x in lines] == [[]] * 5 and feed.text() == ""
