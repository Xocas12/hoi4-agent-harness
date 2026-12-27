"""A44 (#1103): a production line on a design the game marks outdated wakes the model with the alert
strip's text, through the tree detectors (alerts.run) and their debounce. The same line in the
next save is not news again, an up-to-date design says nothing, and another country's lines say
nothing.

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12: the top-level
``equipments`` entries carry ``obsolete=yes``, and ``countries.<TAG>.production.military_lines``
and ``naval_lines`` name their design in ``equipment_variant_index``."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import alerts, hooks
from hoi4_harness.alerts import WAKE


def _design(kind: str, ident: int, creator: str, *, name: str = "", obsolete: bool = False) -> str:
    return (f"\t{kind}={{\n\t\tid={{ id={ident} type=70 }}\n"
            + (f'\t\tname="{name}"\n' if name else "") + "\t\tmax_version=0\n"
            + ("\t\tobsolete=yes\n" if obsolete else "") + "\t\tis_frame=no\n"
            + f'\t\tcreator="{creator}"\n\t}}\n')


def _line(kind: str, ident: int, design: int, factories: int) -> str:
    return (f"\t\t\t{kind}={{\n\t\t\t\tid={{ id={ident} type=56 }}\n\t\t\t\tactive_factories={factories}\n"
            f"\t\t\t\tequipment_variant_index={{ id={design} type=70 }}\n\t\t\t}}\n")


EQUIPMENT = (_design("infantry_equipment_1", 1, "GER", obsolete=True)
             + _design("infantry_equipment_2", 2, "GER")
             + _design("ship_hull_heavy_2", 3, "GER", name="Bismarck", obsolete=True)
             + _design("infantry_equipment_1", 4, "ENG", obsolete=True))


def _save(date: str, ger: str, eng: str = "", equipment: str = EQUIPMENT) -> str:
    def country(tag, lines):
        return f"\t{tag}={{\n\t\tstability=0.5\n\t\tproduction={{\n" + lines + "\t\t}\n\t}\n"
    return (f'HOI4txt\ndate="{date}"\ncountries={{\n' + country("GER", ger) + country("ENG", eng)
            + "}\nequipments={\n" + equipment + "}\n")


BEFORE = _save("1941.6.1.12", _line("military_lines", 10, 2, 8))
AFTER = _save("1941.7.1.12", _line("military_lines", 10, 2, 8) + _line("military_lines", 11, 1, 3)
              + _line("naval_lines", 12, 3, 1))


def _ctx(text: str, tag: str = "GER"):
    return SimpleNamespace(tag=tag, save_text=text, index=None)


def _found(before, after, tag="GER"):
    return [a for a in alerts.run(_ctx(before, tag), _ctx(after, tag)) if a.kind == "outdated_equipment"]


def test_a44_a_line_on_an_outdated_design_wakes_with_the_alert_text():
    hooks.load()
    assert "outdated_alert.detect" in alerts.detectors()
    (alert,) = _found(BEFORE, AFTER)
    assert alert.severity == WAKE and alert.tag == "GER" and alert.game_date == "1941-07-01"
    assert alert.text == (
        "Alert strip: Outdated equipment in production: We are producing the following outdated "
        "equipment: infantry_equipment_1 (line 11, 3 factories); ship_hull_heavy_2 'Bismarck' "
        "(line 12, 1 dockyard). Outdated is the game's own mark on the design (Decommission sets "
        "it, and the game sets it on older models); a line with no factories is listed too. "
        "Look view=production.")
    assert alerts.Debounce(600.0).wake([alert], WAKE) == [alert]


def test_a44_the_same_lines_are_not_news_again_and_the_first_save_is_no_comparison():
    hooks.load()
    assert _found(AFTER, AFTER) == []
    assert [a for a in alerts.run(None, _ctx(AFTER)) if a.kind == "outdated_equipment"] == []


def test_a44_an_up_to_date_design_says_nothing():
    hooks.load()
    fresh = _save("1941.7.1.12", _line("military_lines", 10, 2, 8) + _line("military_lines", 13, 2, 4))
    assert _found(BEFORE, fresh) == []


def test_a44_a_design_decommissioned_under_a_running_line_wakes():
    hooks.load()
    marked = EQUIPMENT.replace("\tinfantry_equipment_2={\n\t\tid={ id=2 type=70 }\n\t\tmax_version=0\n",
                               "\tinfantry_equipment_2={\n\t\tid={ id=2 type=70 }\n\t\tmax_version=0\n"
                               "\t\tobsolete=yes\n")
    (alert,) = _found(BEFORE, _save("1941.7.1.12", _line("military_lines", 10, 2, 8), equipment=marked))
    assert "infantry_equipment_2 (line 10, 8 factories)" in alert.text


def test_a44_another_countrys_lines_say_nothing():
    hooks.load()
    eng_new = _save("1941.7.1.12", _line("military_lines", 10, 2, 8),
                    _line("military_lines", 20, 4, 5))
    assert _found(BEFORE, eng_new, "GER") == []
    assert len(_found(BEFORE, eng_new, "ENG")) == 1
