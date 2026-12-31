"""#1317: the economy look shows fuel as the fuel tooltip does: the live stock and change a day,
and the fuel the oil left after use gives, from the playset's defines, before modifiers."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import topbar_alerts
from hoi4_harness import world as W
from hoi4_harness.identifiers import Playset
from hoi4_harness.types import GameState

DEFINES = """NDefines = {
NCountry = {
\tBASE_FUEL_GAIN_PER_OIL = 2,\t\t\t\t\t\t-- base amount of fuel gained hourly per excess oil
\tBASE_FUEL_GAIN = 2.0,\t\t\t\t\t\t\t-- base amount of fuel gained hourly, independent of excess oil
}
}
"""


def _index(tmp_path, per_oil: str | None = None):
    game = tmp_path / "game" / "common" / "defines"
    game.mkdir(parents=True)
    (game / "00_defines.lua").write_text(DEFINES, encoding="utf-8")
    mods = []
    if per_oil is not None:
        mod = tmp_path / "mod"
        (mod / "common" / "defines").mkdir(parents=True)
        (mod / "descriptor.mod").write_text('name="Fuel Mod"\n', encoding="utf-8")
        (mod / "common" / "defines" / "zz_fuel.lua").write_text(
            f"NDefines.NCountry.BASE_FUEL_GAIN_PER_OIL = {per_oil}\n", encoding="utf-8")
        mods.append(mod)
    return SimpleNamespace(playset=Playset.from_paths(tmp_path / "game", mods))


def _state() -> GameState:
    state = GameState()
    bar = topbar_alerts.update(None, {"fuel_k": "400", "max_fuel_k": "760"}, "1939-09-01")
    bar = topbar_alerts.update(bar, {"fuel_k": "396.4", "max_fuel_k": "760"}, "1939-09-02")
    state.raw = {"topbar": bar}
    return state


def test_1317_economy_look_gives_live_fuel_and_the_fuel_spare_oil_gives(tmp_path):
    data = {"resources": {"oil": {"prod": 40, "cons": 25, "imp": 0, "exp": 0, "net": 15}},
            "fuel": {"stock": 390000, "max": 760000}}
    out = W._fuel_live(_index(tmp_path), _state(), data)
    fuel = out["fuel"]
    assert fuel["stock"] == "396k of 760k (1939-09-02, live)"     # the newest state line
    assert fuel["per_day"] == "-3.6k a day (live, from one day to the next)"
    # (2 + 2 * 15) an hour, 24 hours: 768 a day before the fuel gain factor and refineries
    assert fuel["from_oil"].startswith("15 oil left after use -> 768 fuel a day before modifiers")
    assert "fuel gain factor and refineries change it" in fuel["from_oil"]


def test_1317_a_mods_defines_win_and_no_spare_oil_gives_the_base_gain(tmp_path):
    index = _index(tmp_path, per_oil="3")
    data = {"resources": {"oil": {"net": -4}}}
    out = W._fuel_live(index, GameState(), data)
    assert out["fuel"]["from_oil"].startswith("0 oil left after use -> 48 fuel a day")
    data = {"resources": {"oil": {"net": 10}}}
    assert "-> 768 fuel a day" in W._fuel_live(index, GameState(), data)["fuel"]["from_oil"]


def test_1317_without_an_oil_reading_nothing_is_invented(tmp_path):
    assert W._fuel_live(_index(tmp_path), GameState(), {"x": 1}) == {"x": 1}
