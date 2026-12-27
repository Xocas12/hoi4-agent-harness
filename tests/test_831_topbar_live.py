"""#831 (perception package P1): the top bar's numbers, logged live on the state line, reach the
brief's Factories line, which the INDEX Now block pushes in every prompt."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import mod_docs, topbar_alerts
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.observation.render import render_full

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
TELEMETRY = MOD / "common" / "scripted_effects" / "llm_bridge_telemetry.txt"

BASE = ("[12:00:00][1940.6.1.12]: LLMB|v5|state|date=x|tag=GER|pp=120|stab=72|ws=64|civ=40|mil=60|doc=10"
        "|mp=1234000")
LIVE = ("|fuel_k=412.5|max_fuel_k=760|convoys=301.000|cp=45.2|cas_k=120|avail_civ=3|fuelr=54.2|cpg=0.9"
        "|civp=5|avail_mil=2|avail_doc=1|tension=42|gneed_k=30.5|rs_oil=-12|rs_rubber=-4|rs_steel=8"
        "|xpa=12|xpn=3|xpr=40")

NEW = {  # field -> (variable, documented source)
    "fuelr": ("llmb_fuelr", "fuel_ratio"),
    "cpg": ("llmb_cpg", "command_power_daily"),
    "civp": ("llmb_civp", "num_of_civilian_factories_available_for_projects"),
    "avail_mil": ("llmb_avail_mil", "num_of_available_military_factories"),
    "avail_doc": ("llmb_avail_doc", "num_of_available_naval_factories"),
    "tension": ("llmb_tension", "global.threat"),
    "gneed_k": ("llmb_gneed_k", "garrison_manpower_need"),
    "xpa": ("llmb_xpa", "army_experience"),
    "xpn": ("llmb_xpn", "navy_experience"),
    "xpr": ("llmb_xpr", "air_experience"),
    **{f"rs_{r}": (f"llmb_rs_{r}", f"resource@{r}") for r in topbar_alerts.RESOURCES},
}


def _state(tmp_path, *lines: str):
    path = tmp_path / "game.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    adapter = LogTailAdapter(path, country="GER")
    adapter.poll()
    return adapter.read_state()


def _factories(state) -> str:
    return next(line for line in render_full(state).splitlines() if line.startswith("Factories: "))


def test_831_the_state_line_logs_the_top_bar_from_documented_variables():
    text = TELEMETRY.read_text(encoding="utf-8")
    log = re.search(r'log = "(LLMB\|v5\|state\|[^"]*)"', text)[1]
    snapshot = mod_docs.load_snapshot()
    for name, (var, source) in NEW.items():
        assert f"|{name}=[?{var}]" in log, name
        assert f"set_temp_variable = {{ {var} = {source} }}" in text, var
        assert source.split("@")[0].removeprefix("global.") in snapshot, source
    # the six already logged before #831, which the reader now keeps
    for name in ("fuel_k", "max_fuel_k", "convoys", "cp", "cas_k", "avail_civ"):
        assert f"|{name}=[?llmb_{name}]" in log, name
    for var in ("llmb_fuelr", "llmb_tension"):
        assert f"multiply_temp_variable = {{ {var} = 100 }}" in text, var
    assert "divide_temp_variable = { llmb_gneed_k = 1000 }" in text
    assert mod_docs.check(MOD).missing == []


def test_831_the_reader_keeps_every_top_bar_number(tmp_path):
    state = _state(tmp_path, BASE + LIVE)
    assert state.known("fuel") and state.fuel == 412500
    assert state.known("convoys") and state.convoys == 301
    bar = state.raw["topbar"]
    assert bar.get("cp") == 45.2 and bar.get("cpg") == 0.9 and bar.get("cas_k") == 120
    assert bar.get("avail_mil") == 2 and bar.get("avail_doc") == 1 and bar.get("civp") == 5
    assert bar.get("rs_oil") == -12 and bar.get("tension") == 42 and bar.get("xpr") == 40


def test_831_the_factories_line_shows_the_top_bar_and_is_in_the_index_now_cut(tmp_path):
    later = BASE.replace("1940.6.1.12", "1940.6.3.12") + LIVE.replace("fuel_k=412.5", "fuel_k=406.5")
    state = _state(tmp_path, BASE + LIVE, later)
    line = _factories(state)
    assert line == ("Factories: 40 civ / 60 mil / 10 dockyards | fuel 406k of 760k (54%, -3.0k/day) | "
                    "convoys 301 | command power 45 (+0.90/day) | casualties 120k | civilian factories "
                    "free 3 (5 for a new construction) | IDLE 2 military factories, 1 dockyard | "
                    "SHORT OF oil -12, rubber -4 | garrison manpower need 30.5k | experience army 12, "
                    "navy 3, air 40 | world tension 42%")
    # world_file's INDEX Now block keeps the brief's lines 1-7 and the live block (responder
    # ._live_now) lines 1-8: the Factories line is inside both.
    assert line in render_full(state, max_events=0).splitlines()[1:8]
    assert "fuel" not in ",".join(state.unknown_fields) and "convoys" not in state.unknown_fields


def test_831_an_older_line_leaves_them_out_and_an_unexpanded_token_is_not_zero(tmp_path):
    old = _state(tmp_path, BASE)
    assert "fuel" in old.unknown_fields and "convoys" in old.unknown_fields
    assert _factories(old) == "Factories: 40 civ / 60 mil / 10 dockyards"
    broken = _state(tmp_path, BASE + "|fuel_k=[?llmb_fuel_k]|cp=[?llmb_cp]|avail_mil=[?llmb_avail_mil]"
                    "|rs_oil=[?llmb_rs_oil]|tension=17")
    line = _factories(broken)
    assert "fuel" not in line and "command power" not in line and "IDLE" not in line
    assert "SHORT" not in line and line.endswith("| world tension 17%")
    assert "fuel" in broken.unknown_fields


def test_831_the_daily_fuel_change_forgets_a_reload_to_an_earlier_day():
    bar = None
    for day, fuel in (("1940-06-01", 400), ("1940-06-01", 398), ("1940-06-03", 390)):
        bar = topbar_alerts.update(bar, {"fuel_k": str(fuel)}, day)
    assert bar.fuel_per_day_k == -4.0
    bar = topbar_alerts.update(bar, {"fuel_k": "500"}, "1940-05-20")
    assert bar.fuel_per_day_k is None
