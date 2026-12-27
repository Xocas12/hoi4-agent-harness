"""G54 and G56: Automatic Importing and the naval treaty's members, as the model is shown them
(views ``auto_importing`` and ``naval_treaty``, through hooks.VIEWS).

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12
(``countries.<TAG>.resources.auto_import_*``, ``politics.ideas``, the global flag
``MTG_naval_treaty_signatories``; trade_treaty.py's docstring)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import hooks


def _country(tag: str, enabled: str, budget: int, fuel: str, topping: str, ideas: str = "") -> str:
    return (f"\t{tag}={{\n\t\tstability=0.5\n\t\tpolitics={{\n\t\t\tideas={{\n\t\t\t\t{ideas}\n"
            "\t\t\t}\n\t\t}\n\t\tresources={\n\t\t\tdirty=no\n"
            f"\t\t\tauto_import_enabled={enabled}\n\t\t\tauto_import_fuel_topping={topping}\n"
            f"\t\t\tmax_factories_for_auto_import={budget}\n\t\t\tauto_import_prioritize_fuel={fuel}\n"
            "\t\t}\n\t}\n")


SAVE = ('HOI4txt\ndate="1936.6.1.12"\nflags={\n\tMTG_naval_treaty_signatories={\n\t\tvalue=3\n'
        '\t\tdate="1936.1.1.12"\n\t}\n}\ncountries={\n'
        + _country("GER", "yes", 6, "yes", "yes", "MTG_naval_treaty_cheating")
        + _country("ENG", "no", 0, "no", "no", "MTG_naval_treaty_adherent")
        + _country("JAP", "no", 0, "yes", "no", "some_other_idea")
        + _country("USA", "no", 0, "yes", "no", "MTG_naval_treaty_adherent_reduced")
        + "}\n")


def _ask(tmp_path, view: str, tag: str = "GER", ident: str | None = None) -> dict:
    path = tmp_path / "autosave.hoi4"
    path.write_text(SAVE, encoding="utf-8")
    hooks.load()
    return hooks.VIEWS[view].fn(hooks.ViewContext(SimpleNamespace(states={}), tag, tag, path, None), ident)


def test_g54_automatic_importing_on_with_its_budget_and_oil_first(tmp_path):
    out = _ask(tmp_path, "auto_importing")
    assert out["automatic_importing"] == "on" and out["factory_budget"] == 6
    assert out["prioritize_oil_when_fuel_is_low"] is True and out["oil_first_now"] is True
    assert out["manual_trades"] == "blocked while Automatic Importing is on"
    eng = _ask(tmp_path, "auto_importing", "ENG")
    assert eng["automatic_importing"] == "off" and "manual_trades" not in eng
    assert eng["prioritize_oil_when_fuel_is_low"] is False


def test_g54_another_countrys_trade_screen_is_refused(tmp_path):
    assert "error" in _ask(tmp_path, "auto_importing", ident="ENG")


def test_g56_the_treaty_window_lists_every_country_with_a_treaty_idea(tmp_path):
    out = _ask(tmp_path, "naval_treaty", "JAP")
    assert out["members"] == ["ENG", "GER", "USA"]          # JAP holds none of the four ideas
    assert out["signatories_flag"] == 3
