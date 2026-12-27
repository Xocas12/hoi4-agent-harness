"""B34: a special project facility changing hands reaches the model as the popup a player gets
("Facility Captured in <state>" when ours falls, "Captured <facility> in <state>" when we take one),
woken through Responder.line_alerts, the live path; never for two other countries."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness import mod_docs
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_facility_on_actions.txt"
HEAD = "[12:00:00][1942.3.14.12]: LLMB|v5|"


def fac(to: str, frm: str, naval=0, air=0, land=0, nuclear=0, state=10, name="Warszawa") -> str:
    return (HEAD + f"fac|to={to}|from={frm}|state={state}|name={name}|naval={naval}|air={air}"
            f"|land={land}|nuclear={nuclear}")


def _owner(tag: str = "POL"):
    return SimpleNamespace(tag=tag, _date=lambda: "1942-03-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "facility_captured"]


def test_b34_the_mod_logs_facility_states_changing_hands_for_harness_countries_only():
    text = ON_ACTIONS.read_text(encoding="utf-8")
    assert "on_state_control_changed = {" in text
    assert "limit = { OR = { llm_bridge_is_harness = yes FROM = { llm_bridge_is_harness = yes } } }" in text
    for building in ("naval_facility", "air_facility", "land_facility", "nuclear_facility"):
        assert ("any_province_building_level = { province = { all_provinces = yes } "
                f"building = {building} level > 0 }}") in text
    assert 'log = "LLMB|v5|fac|to=[ROOT.GetTag]|from=[FROM.GetTag]|state=[FROM.FROM.GetID]' in text
    assert mod_docs.check(MOD).missing == []


def test_b34_our_facility_lost_wakes_with_the_popup_text():
    got = _alerts(_owner("POL"), [fac("GER", "POL", air=1, land=1)])
    assert len(got) == 1 and got[0].severity == A.WAKE
    assert got[0].text == ("Popup: Facility Captured in Warszawa (state 10): GER took our air facility and "
                           "land facility; the prototypes we could not move lose progress (the popup gives "
                           "the amount, the mod cannot read it)")
    assert got[0].game_date == "1942-03-14"


def test_b34_a_facility_we_take_wakes_with_the_capture_text():
    got = _alerts(_owner("GER"), [fac("GER", "POL", nuclear=1)])
    assert [a.text for a in got] == ["Popup: Captured nuclear facility in Warszawa (state 10) from POL"]


def test_b34_two_other_countries_and_empty_states_say_nothing():
    owner = _owner("ENG")
    assert _alerts(owner, [fac("GER", "POL", naval=1)]) == []
    assert _alerts(_owner("POL"), [fac("GER", "POL")]) == []
