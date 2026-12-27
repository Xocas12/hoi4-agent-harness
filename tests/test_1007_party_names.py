"""#1007: the party alerts and the parties view name a country the way the game does (Italy), from
the pw line's name=[THIS.GetName]; a line with no name, or one that did not expand, falls back to
the tag."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import hooks
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def pw(date, of, rul, d, c, f, n, name=None, el=-1):
    tail = f"|name={name}" if name is not None else ""
    return (f"[12:00:00][{date}.12]: LLMB|v5|pw|tag=HAI|of={of}|maj=1|rul={rul}|d={d}|c={c}|f={f}|"
            f"n={n}|el={el}{tail}")


def _owner():
    return SimpleNamespace(tag="GER", _date=lambda: "1942-07-19", interest=lambda: {"GER"},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "parties"]


def test_1007_the_pw_line_carries_the_games_name_for_the_country():
    effect = (MOD / "common" / "scripted_effects" / "llm_bridge_party_watch.txt").read_text(encoding="utf-8")
    assert "|el=[?llmb_pw_el]|name=[THIS.GetName]\"" in effect


def test_1007_a_government_change_names_italy_not_ita():
    owner = _owner()
    _alerts(owner, [pw("1942.7.19", "ITA", 3, 74, 0, 23, 3, name="Italy")])
    (alert,) = _alerts(owner, [pw("1942.8.5", "ITA", 1, 74, 0, 24, 2, name="Italy", el=1227)])
    assert alert.text.startswith("Italy's government changed: the democratic party now rules (was fascism)")
    assert alert.tag == "ITA" and alert.key == "pw|rul|ITA|democratic"


def test_1007_no_name_or_an_unexpanded_name_falls_back_to_the_tag():
    owner = _owner()
    _alerts(owner, [pw("1942.7.19", "HOL", 1, 60, 5, 30, 5, name="[THIS.GetName]")])
    (alert,) = _alerts(owner, [pw("1942.7.29", "HOL", 1, 40, 5, 51, 4, name="[THIS.GetName]")])
    assert alert.text.startswith("In HOL the fascism party now has 51% support")
    owner = _owner()
    _alerts(owner, [pw("1942.7.19", "ROM", 3, 10, 5, 80, 5)])
    (alert,) = _alerts(owner, [pw("1942.7.29", "ROM", 1, 60, 5, 30, 5)])
    assert alert.text.startswith("ROM's government changed")


def test_1007_the_parties_view_gives_the_name():
    hooks.load()
    hooks.notes(pw("1942.8.5", "ITA", 1, 74, 0, 24, 2, name="Italy", el=1227), "GER")
    ita = hooks.VIEWS["parties"].fn(hooks.ViewContext(tag="GER"), "ITA")
    assert ita["name"] == "Italy" and ita["country"] == "ITA"
