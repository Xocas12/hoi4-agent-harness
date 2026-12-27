"""#935: energy, invasions landing, trains, coups, expeditionaries, mines, deployments and the
production totals reach the model: the alert texts it is woken with, the brief's Factories line it
reads in every prompt, and the production_totals view."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness import country_watch as CW
from hoi4_harness import hooks, mod_docs
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.observation.render import render_full
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
EFFECT = MOD / "common" / "scripted_effects" / "llm_bridge_country_watch.txt"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_country_watch_on_actions.txt"
STATE = ("[12:00:00][1940.6.{d}.12]: LLMB|v5|state|date=x|tag=GER|pp=120|stab=72|ws=64|civ=40|mil=60"
         "|doc=10|mp=1234000")


def cw(day: int, tag: str = "GER", energy=100, trains=400, ndiv=100, nships=50, coup=0, coal=2,
       extra=(), cthr=10, mthr=2) -> list[str]:
    head = f"[12:00:00][1940.6.{day}.12]: LLMB|v5|"
    return ([head + f"cw|tag={tag}|energy={energy}|coal={coal}|coalp=12|cthr={cthr}|mthr={mthr}"
             f"|ndiv={ndiv}|nships={nships}|trains={trains}|coup={coup}"]
            + [head + e.format(tag=tag) for e in extra] + [head + f"cwend|tag={tag}"])


def _owner(tag: str = "GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1940-06-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "country_watch"]


def test_935_the_mod_reads_documented_variables_for_harness_countries_only():
    text = EFFECT.read_text(encoding="utf-8")
    for source in ("energy_ratio", "resource@coal", "resource_produced@coal", "convoy_threat",
                   "mine_threat", "num_divisions", "num_ships", "num_equipment@train_equipment",
                   "total_equipment_produced_infantry", "total_equipment_produced_train"):
        pattern = r"set_temp_variable = \{ llmb_c[a-z0-9_]* = " + re.escape(source) + " }"
        assert re.search(pattern, text), source
    for trigger in ("is_target_of_coup = yes", "has_naval_invasion_against_state = { state = var:llmb_cw_st "
                    "activated = yes }", "has_mined = { target = PREV", "has_mined = { target = ROOT",
                    "received_expeditionary_forces = { sender = PREV"):
        assert trigger in text, trigger
    # a planned invasion is not read: the game shows only those its intel detects
    assert "preparation" not in text.split("llm_bridge_emit_country_watch = {", 1)[1]
    hooks_text = ON_ACTIONS.read_text(encoding="utf-8")
    assert hooks_text.count("llm_bridge_is_harness = yes") == 2
    assert mod_docs.check(MOD).missing == []


def test_935_insufficient_energy_wakes_with_the_numbers_and_clears():
    owner = _owner()
    assert _alerts(owner, cw(1)) == []
    (up,) = _alerts(owner, cw(2, energy=81.5, coal=-4))
    assert up.severity == A.WAKE
    assert up.text == ("Alert strip: Insufficient Energy (energy 82% of demand, coal balance -4): every "
                       "factory gives less, construction speed and factory and dockyard output are reduced")
    assert _alerts(owner, cw(3, energy=80)) == []                        # still low: said once
    (down,) = _alerts(owner, cw(4, energy=100))
    assert down.text.startswith("Alert strip cleared: Insufficient Energy (energy 100% of demand")


def test_935_an_invasion_landing_is_urgent_with_invader_and_state():
    owner = _owner()
    _alerts(owner, cw(1))
    landing = ("cwinv|tag={tag}|by=ENG|state=29|name=Normandie",)
    (alert,) = _alerts(owner, cw(2, extra=landing))
    assert alert.severity == A.URGENT
    assert alert.text == "Alert strip: Dangerous Naval Invasion: ENG is landing at Normandie (state 29)"
    assert _alerts(owner, cw(3, extra=landing)) == []
    (over,) = _alerts(owner, cw(4))
    assert over.severity == A.NOTE and "ENG at Normandie (state 29) is no longer under way" in over.text


def test_935_trains_lost_coup_expeditionaries_recalled_and_deployments():
    owner = _owner()
    _alerts(owner, cw(1, extra=("cwexp|tag={tag}|from=ITA|n=5",)))
    texts = {a.text: a.severity for a in _alerts(owner, cw(2, trains=370, coup=1, ndiv=103, nships=51))}
    assert texts == {
        "Alert strip: Losing Trains: 400 -> 370 (-30 since the day before)": A.WAKE,
        "Alert strip: External political influences: a coup is being staged against us (the game "
        "names the country on the alert; the mod can tell only that there is one)": A.WAKE,
        "Alert strip: Expeditionary Forces are called back: ITA's forces with us (were 5+) are gone": A.WAKE,
        "3 divisions deployed (now 103)": A.NOTE,
        "1 ship launched (now 51)": A.NOTE,
    }


def test_935_another_countrys_lines_raise_nothing():
    owner = _owner()
    _alerts(owner, cw(1, tag="ENG"))
    assert _alerts(owner, cw(2, tag="ENG", energy=10, trains=0, coup=1)) == []


def test_935_the_factories_line_carries_the_readings_in_every_prompt(tmp_path):
    lines = [STATE.format(d=1)] + cw(1, energy=91, coal=-3, trains=410, cthr=14.2, mthr=3, extra=(
        "cwinv|tag={tag}|by=ENG|state=29|name=Normandie", "cwmine|tag={tag}|on=ENG|n=500",
        "cwmine|tag={tag}|by=ENG|n=100", "cwexp|tag={tag}|from=ITA|n=5"))
    lines += cw(1, tag="ENG", energy=5, trains=1)                       # never GER's
    path = tmp_path / "game.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    adapter = LogTailAdapter(path, country="GER")
    adapter.poll()
    state = adapter.read_state()
    brief = render_full(state, max_events=0).splitlines()
    line = next(x for x in brief if x.startswith("Factories: "))
    assert line.endswith(" | energy 91% of demand (coal balance -3, 12 produced) | convoy danger 14%, "
                         "mine danger 3% | trains 410 | our mines on ENG 500+ | enemy mines on our coast: "
                         "ENG 100+ | expeditionary forces with us: ITA 5+ | INVASION LANDING: ENG at "
                         "Normandie (state 29)")
    assert line in brief[1:8]                       # inside the INDEX Now cut


def test_935_production_totals_view(monkeypatch):
    hooks.load()
    monkeypatch.setattr(CW, "_STORE", {})
    line = ("[12:00:00][1941.1.1.12]: LLMB|v5|cwstat|tag=GER|infantry=123456|armor=2345|train=0"
            "|fighter=[?llmb_cs12]")
    assert hooks.notes(line, "GER") == []
    ctx = SimpleNamespace(tag="GER")
    out = json.dumps(hooks.VIEWS["production_totals"].fn(ctx, None), sort_keys=True)
    assert '"produced": {"armor": 2345, "infantry": 123456}' in out
    assert '"as_of": "1941-01-01"' in out
    assert "error" in hooks.VIEWS["production_totals"].fn(ctx, "ENG")



def _trains_bit(tmp_path, tail: str) -> str:
    lines = [STATE.format(d=1)] + cw(1, trains=410)
    lines[1] += tail
    path = tmp_path / f"game{abs(hash(tail))}.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    adapter = LogTailAdapter(path, country="GER")
    adapter.poll()
    brief = render_full(adapter.read_state(), max_events=0).splitlines()
    line = next(x for x in brief if x.startswith("Factories: "))
    return next(b for b in line.split(" | ") if b.startswith("trains "))


def test_1143_f23_trains_have_and_needed_on_the_brief_and_in_the_mod(tmp_path):
    effect = EFFECT.read_text(encoding="utf-8")
    assert ("if = { limit = { get_supply_vehicles_temp = { var = llmb_cw_trainsw type = train "
            "need = yes } } }") in effect
    assert "|trainsw=[?llmb_cw_trainsw]\"" in effect
    assert _trains_bit(tmp_path, "|trainsw=520") == "trains 410 of 520 needed"
    # not set by the game (-1), not expanded, or an older mod: the stock alone
    for tail in ("|trainsw=-1", "|trainsw=[?llmb_cw_trainsw]", ""):
        assert _trains_bit(tmp_path, tail) == "trains 410", tail
