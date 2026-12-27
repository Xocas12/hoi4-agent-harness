"""#830: a country's generals and admirals winning and losing battles reach its model
(docs/perception-coverage.md rows B18, F10): the mod's battle hooks, the alerts, the world news."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts, event_lines, world_news
from hoi4_harness.modcontext.script import parse
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_events2_on_actions.txt"


def _line(body: str, day: str = "1941.07.02") -> str:
    return f"[12:00:00][{day}.10]: LLMB|v5|happen|{body}"


def _hooks() -> dict:
    out = {}
    for key, _, value in parse(ON_ACTIONS.read_text(encoding="utf-8-sig")):
        if key == "on_actions":
            for on, _, body in value:
                if not on.startswith(("on_army_leader_", "on_navy_leader_")):
                    continue        # the file's other hooks (#836, #837)
                effect = next(v for k, _, v in body if k == "effect")
                branch = next(v for k, _, v in effect if k == "if")
                out[on] = {k: v for k, _, v in branch}
    return out


def test_830_the_mod_logs_every_battle_of_a_harness_country_with_its_leader():
    hooks = _hooks()
    want = {
        "on_army_leader_won_combat": "k=battle|dom=land|won=1|tag=[FROM.GetTag]|leader=[ROOT.GetName]",
        "on_army_leader_lost_combat": "k=battle|dom=land|won=0|tag=[FROM.GetTag]|leader=[ROOT.GetName]",
        "on_navy_leader_won_combat": "k=battle|dom=naval|won=1|tag=[FROM.GetTag]|leader=[THIS.GetName]",
        "on_navy_leader_lost_combat": "k=battle|dom=naval|won=0|tag=[FROM.GetTag]|leader=[THIS.GetName]",
    }
    assert set(hooks) == set(want)
    for on, fields in want.items():
        assert hooks[on]["log"].strip('"') == "LLMB|v5|happen|" + fields, on
        # only a harness country's battles: the owner (FROM) is tested, nobody else's is logged
        assert hooks[on]["limit"] == [("FROM", "=", [("llm_bridge_is_harness", "=", "yes")])], on


def test_830_a_lost_naval_battle_wakes_and_a_won_one_is_a_note():
    got = event_lines.detect_lines(
        [_line("k=battle|dom=naval|won=0|tag=ENG|leader=Andrew Cunningham"),
         _line("k=battle|dom=naval|won=1|tag=ENG|leader=James Somerville")], "ENG")
    assert [(a.kind, a.severity) for a in got] == [("battle_lost", alerts.WAKE), ("battle_won", alerts.NOTE)]
    assert got[0].text == "your admiral (Andrew Cunningham) lost a naval battle"
    assert got[0].game_date == "1941-07-02"


def test_830_land_losses_are_notes_until_a_day_has_several_then_one_wake():
    tally = event_lines.BattleTally()
    lost = [_line(f"k=battle|dom=land|won=0|tag=GER|leader={g}")
            for g in ("Erwin Rommel", "Heinz Guderian", "Erwin Rommel")]
    first = event_lines.detect_lines(lost[:2], "GER", tally=tally)
    assert [a.severity for a in first] == [alerts.NOTE, alerts.NOTE]
    third = event_lines.detect_lines(lost[2:], "GER", tally=tally)
    wakes = [a for a in third if a.severity >= alerts.WAKE]
    assert len(wakes) == 1
    assert wakes[0].text == "your generals lost 3 land battles on 1941-07-02 (Erwin Rommel, Heinz Guderian)"
    # the next day starts again from none
    nxt = event_lines.detect_lines([_line("k=battle|dom=land|won=0|tag=GER|leader=X", "1941.07.03")],
                                   "GER", tally=tally)
    assert [a.severity for a in nxt] == [alerts.NOTE]


def test_830_another_countrys_battles_reach_nobody():
    line = _line("k=battle|dom=naval|won=0|tag=ENG|leader=Andrew Cunningham")
    assert event_lines.detect_lines([line], "GER") == []
    assert world_news.parse(line, "GER") == []
    feed = world_news.WorldNews("GER")
    assert feed.line(line) == [] and feed.text() == ""


def test_830_own_battles_are_world_news_lines_counted_per_leader():
    feed = world_news.WorldNews("GER")
    for day in ("1941.07.02", "1941.07.02", "1941.07.04"):
        feed.line(_line("k=battle|dom=land|won=0|tag=GER|leader=Erwin Rommel", day))
    feed.line(_line("k=battle|dom=land|won=1|tag=GER|leader=Heinz Guderian", "1941.07.04"))
    text = feed.text()
    assert "- [1941-07-04, today] your general (Erwin Rommel) lost a land battle (x3)" in text
    assert "- [1941-07-04, today] your general (Heinz Guderian) won a land battle" in text


def test_830_an_unexpanded_leader_name_is_left_out():
    got = event_lines.detect_lines([_line("k=battle|dom=land|won=1|tag=GER|leader=[ROOT.GetName]")], "GER")
    assert got[0].text == "your general won a land battle"


def test_830_the_responder_line_detectors_carry_the_battle_alerts():
    fake = SimpleNamespace(tag="ENG", llm_tags=(), person="", _date=lambda: "1941-07-02",
                           interest=lambda: {"ENG"}, _push=lambda *a, **k: None, _log=lambda *a: None,
                           perception=object())
    lines = [_line("k=battle|dom=naval|won=0|tag=ENG|leader=Andrew Cunningham")]
    got = Responder.line_alerts(fake, lines)
    assert any(a.kind == "battle_lost" and a.severity == alerts.WAKE for a in got)


def test_830_the_fast_path_hands_happen_lines_to_the_world_feed():
    from hoi4_harness import perception

    assert b"happen" in perception._WORLD_KINDS
