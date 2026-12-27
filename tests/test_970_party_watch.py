"""#970: other countries' party popularity, ruling party and elections, live (G1). The diplomacy
screen draws them at any intel level; the mod logs each watched country's pie when it changes, the
view `parties` gives the newest, and the model hears of a government change, a non-ruling party
passing half, and an election."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import hooks, mod_docs
from hoi4_harness import party_watch as PW
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def pw(date: str, of: str, rul: int, d, c, f, n, el=400, maj=1, tag="GER") -> str:
    return (f"[12:00:00][{date}.12]: LLMB|v5|pw|tag={tag}|of={of}|maj={maj}|rul={rul}|d={d}|c={c}|"
            f"f={f}|n={n}|el={el}")


def _owner(tag="GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1939-01-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "parties"]


def test_970_the_mod_logs_the_pie_on_change_for_watched_countries_and_passes_the_static_check():
    effect = (MOD / "common" / "scripted_effects" / "llm_bridge_party_watch.txt").read_text(encoding="utf-8")
    assert "party_popularity_100@fascism" in effect and "days_until_next_election" in effect
    assert ("OR = {\n\t\t\t\tis_major = yes\n\t\t\t\tis_neighbor_of = ROOT\n\t\t\t\thas_war_with = ROOT\n"
            "\t\t\t\tis_in_faction_with = ROOT") in effect
    assert "NOT = { check_variable = { llmb_pw_f = llmb_pw_last_f } }" in effect
    on_actions = (MOD / "common" / "on_actions" / "llm_bridge_party_watch_on_actions.txt").read_text(
        encoding="utf-8")
    assert "limit = { llm_bridge_is_harness = yes }" in on_actions
    missing = [m for m in mod_docs.check(MOD).missing if "party_watch" in str(m[0])]
    assert missing == [], missing


def test_970_a_government_change_in_a_major_wakes_with_the_pie():
    owner = _owner()
    assert _alerts(owner, [pw("1939.3.1", "FRA", 1, 48, 10, 30, 12)]) == []       # first read
    (alert,) = _alerts(owner, [pw("1939.3.9", "FRA", 3, 20, 9, 55, 16)])
    assert alert.severity == 2 and alert.own is False
    assert alert.text == ("FRA's government changed: the fascism party now rules (was democratic); "
                          "support: democratic 20%, communism 9%, fascism 55%, neutrality 16%")


def test_970_half_the_country_and_an_election_are_notes_for_a_minor():
    owner = _owner()
    _alerts(owner, [pw("1939.3.1", "HOL", 1, 60, 5, 30, 5, el=40, maj=0)])
    (half,) = _alerts(owner, [pw("1939.3.20", "HOL", 1, 40, 5, 51, 4, el=21, maj=0)])
    assert half.severity == 1
    assert half.text == ("In HOL the fascism party now has 51% support while the democratic party "
                         "rules; support: democratic 40%, communism 5%, fascism 51%, neutrality 4%")
    (election,) = _alerts(owner, [pw("1939.4.12", "HOL", 1, 45, 5, 46, 4, el=1460, maj=0)])
    assert election.text == ("HOL held elections: the democratic party rules; support: democratic 45%, "
                             "communism 5%, fascism 46%, neutrality 4%")


def test_970_nothing_for_small_moves_the_own_country_or_an_unexpanded_line():
    owner = _owner()
    lines = [pw("1939.3.1", "ENG", 1, 70, 5, 5, 20), pw("1939.3.5", "ENG", 1, 69, 6, 5, 20),
             pw("1939.3.1", "GER", 3, 10, 5, 80, 5), pw("1939.3.9", "GER", 1, 60, 5, 30, 5),
             "[12:00:00][1939.3.9.12]: LLMB|v5|pw|tag=GER|of=ITA|maj=1|rul=3|d=[?llmb_pw_d]|c=1|f=2|n=3|el=1"]
    assert _alerts(owner, lines) == []


def test_970_the_parties_view_gives_the_newest_pie_with_its_date_and_next_election():
    hooks.load()
    for line in (pw("1939.3.1", "SOV", 2, 2, 80, 3, 15, el=-1),
                 pw("1939.3.1", "USA", 1, 70, 3, 2, 25, el=605),
                 pw("1939.5.2", "USA", 1, 66, 3, 2, 29, el=544)):
        hooks.notes(line, "GER")
    usa = hooks.VIEWS["parties"].fn(hooks.ViewContext(tag="GER"), "usa")
    text = json.dumps(usa, sort_keys=True)
    assert '"as_of": "1939-05-02"' in text and '"ruling_party": "democratic"' in text
    assert '"popularity_percent": {"communism": 3, "democratic": 66, "fascism": 2, "neutrality": 29}' in text
    assert '"next_election": "1940-10-28"' in text                  # 1939-05-02 + 544 game days
    sov = hooks.VIEWS["parties"].fn(hooks.ViewContext(tag="GER"), "SOV")
    assert sov["next_election"] == "none (no elections)"
    hol = hooks.VIEWS["parties"].fn(hooks.ViewContext(tag="GER"), "BHU")
    assert "no live reading" in hol["note"] and "view=politics id=BHU" in hol["note"]
    assert PW.parties in [v.fn for v in hooks.VIEWS.values()]
