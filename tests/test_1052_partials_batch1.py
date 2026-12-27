"""#1052 (partials batch 1 of #1051): A9, the INDEX alert strip's "no national focus selected";
A47, an autonomy level change named as the game names it (the subject, the overlord and the new
autonomy state), not "autonomy level changed between you and SLO"."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import autonomy_watch as AW
from hoi4_harness import hooks, mod_docs
from hoi4_harness import world_file as W
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.responder import Responder
from hoi4_harness.types import GameState

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"

PUPPET = "autonomy_state = {\n\tid = autonomy_puppet\n\tdefault = yes\n\tis_puppet = yes\n}\n"
REICH = "autonomy_state = {\n\tid = autonomy_reichskommissariat\n\tis_puppet = yes\n}\n"
NORDIC = "autonomy_state = {\n\tid = autonomy_aat_defense_council_member\n}\n"   # 1.20, aat_
LOC = ("l_english:\n autonomy_puppet: \"Puppet\"\n"
       " autonomy_reichskommissariat: \"Reichskommissariat\"\n"
       " autonomy_aat_defense_council_member: \"Nordic Defense Council Member\"\n")


def _index(tmp_path: Path) -> IdentifierIndex:
    game = tmp_path / "game"
    states = game / "common" / "autonomous_states"
    states.mkdir(parents=True)
    (states / "puppet.txt").write_text(PUPPET, encoding="utf-8")
    (states / "reichskommissariat.txt").write_text(REICH, encoding="utf-8")
    (states / "zz_nordic.txt").write_text(NORDIC, encoding="utf-8")
    english = game / "localisation" / "english"
    english.mkdir(parents=True)
    (english / "autonomy_l_english.yml").write_text(LOC, encoding="utf-8-sig")
    return IdentifierIndex.build(Playset.from_paths(game))


def _owner(tag: str, index=None):
    return SimpleNamespace(tag=tag, _date=lambda: "1941-05-02", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None,
                           channel=SimpleNamespace(index=index))


def _au(tag: str, role: str, other: str, name: str, lvl: str) -> str:
    return (f"[12:00:00][1941.5.2.12]: LLMB|v5|au|tag={tag}|role={role}|other={other}|"
            f"oname={name}|lvl={lvl}")


def test_1052_a9_the_index_says_no_national_focus_selected_only_when_none_runs():
    def strip(**state) -> list[str]:
        return W.alerts(W.Sources(me="GER", player="ENG", state=GameState(country="GER", **state)))

    assert "no national focus selected" in strip()
    assert "no national focus selected" not in strip(national_focus="GER_rhineland")
    assert "no national focus selected" not in strip(unknown_fields=["national_focus"])


def test_1052_a47_the_mod_logs_the_new_autonomy_state_for_either_side_and_passes_the_static_check(
        tmp_path):
    index = _index(tmp_path)
    assert AW.states(index) == ["autonomy_puppet", "autonomy_reichskommissariat",
                                "autonomy_aat_defense_council_member"]
    hooks.load()
    assert "autonomy_watch" in hooks.PLUGINS
    files = AW.files(index, "GER", None, [])
    text = files[AW.REL]
    assert ("if = { limit = { ROOT = { has_autonomy_state = autonomy_reichskommissariat } } "
            'log = "LLMB|v5|au|tag=[FROM.GetTag]|role=overlord|other=[ROOT.GetTag]|'
            'oname=[ROOT.GetName]|lvl=autonomy_reichskommissariat" }') in text
    assert "limit = { ROOT = { llm_bridge_is_harness = yes } }" in text
    assert "limit = { FROM = { llm_bridge_is_harness = yes } }" in text
    assert mod_docs.check(MOD, extra=[(AW.REL, text)]).missing == []


def test_1052_a47_the_overlord_hears_the_subject_and_the_level_by_their_names(tmp_path):
    owner = _owner("GER", _index(tmp_path))
    alerts = [a for a in Responder.line_alerts(owner, [
        _au("GER", "overlord", "SLO", "Slovakia", "autonomy_reichskommissariat"),
        "[12:00:00][1941.5.2.12]: LLMB|v5|dlc|date= 12:00, 2 May, 1941|tag=GER|k=autonomy|other=SLO",
        _au("GER", "overlord", "NOR", "Norway", "autonomy_aat_defense_council_member"),
    ]) if "utonomy" in a.text]
    assert [(a.kind, a.severity, a.text) for a in alerts] == [
        ("autonomy", 2, "Autonomy level changed: Slovakia, your subject, is now at level Reichskommissariat"),
        ("autonomy", 2, "Autonomy level changed: Norway, your subject, is now at level "
                        "Nordic Defense Council Member")]


def test_1052_a47_the_subject_hears_its_overlord_and_the_cleaned_id_without_an_index():
    alerts = [a for a in Responder.line_alerts(_owner("SLO"), [
        _au("SLO", "subject", "GER", "German Reich", "autonomy_puppet"),
        _au("GER", "overlord", "SLO", "Slovakia", "autonomy_puppet"),          # not SLO's line
        _au("SLO", "subject", "GER", "German Reich", "[?nothing]"),             # did not expand
    ]) if a.kind == "autonomy"]
    assert [a.text for a in alerts] == [
        "Autonomy level changed: you are now German Reich's subject at level Puppet"]
