"""A36 (#1133): divisions in no army wake the model with the alert strip's text, through the tree
detectors (alerts.run) and their debounce, with the save's date in the line; the same divisions in
the next save, divisions in an army and another country's divisions say nothing.

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12
(``countries.<TAG>.units.division`` with the id twice, ``theatres.theatre.orders_group.member``)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import alerts, hooks
from hoi4_harness.alerts import WAKE


def _division(ident: int, province: int) -> str:
    return (f"\t\t\tdivision={{\n\t\t\t\tid={{ id={ident} type=51 }}\n\t\t\t\tlocation={province}\n"
            f"\t\t\t\tid={{ id={ident} type=51 }}\n\t\t\t\torganisation=33.5\n\t\t\t}}\n")


def _army(*members: int) -> str:
    body = "".join(f"\t\t\t\t\tmember={{\n\t\t\t\t\t\tunit={{ id={m} type=51 }}\n\t\t\t\t\t}}\n"
                   for m in members)
    return ("\t\t\ttheatre={\n\t\t\t\torders_group={\n\t\t\t\t\tname=\"1st Army\"\n" + body
            + "\t\t\t\t}\n\t\t\t}\n")


def _country(tag: str, divisions: str, armies: str) -> str:
    return (f"\t{tag}={{\n\t\tstability=0.5\n\t\ttheatres={{\n" + armies + "\t\t}\n"
            "\t\tunits={\n" + divisions + "\t\t}\n\t}\n")


def _save(date: str, usa: str, jap: str = "") -> str:
    return f'HOI4txt\ndate="{date}"\ncountries={{\n' + usa + (jap or "") + "}\n"


ARMY = _army(1, 2)
BEFORE = _save("1944.11.1.12", _country("USA", _division(1, 3957) + _division(2, 3957), ARMY))
AFTER = _save("1944.12.1.12", _country("USA", _division(1, 3957) + _division(2, 3957)
                                       + _division(7, 3957) + _division(8, 4100), ARMY))


def _ctx(text: str, tag: str = "USA"):
    return SimpleNamespace(tag=tag, save_text=text, index=None)


def _found(before, after, tag="USA"):
    return [a for a in alerts.run(_ctx(before, tag), _ctx(after, tag))
            if a.kind == "unassigned_divisions"]


def test_1133_divisions_in_no_army_wake_with_the_alert_text_and_the_saves_date():
    hooks.load()
    assert "unassigned_alert.detect" in alerts.detectors()
    (alert,) = _found(BEFORE, AFTER)
    assert alert.severity == WAKE and alert.tag == "USA" and alert.game_date == "1944-12-01"
    assert alert.text == ("Alert strip: Unassigned divisions: We have some divisions not assigned to "
                          "any command group: 2 in no army (2 new, at province 3957, province 4100). "
                          "look view=armies")
    assert alert.line().endswith("(1944-12-01)")
    assert alerts.Debounce(600.0).wake([alert], WAKE) == [alert]


def test_1133_the_same_divisions_are_not_news_again_and_the_first_save_is_no_comparison():
    hooks.load()
    assert _found(AFTER, AFTER) == []
    assert [a for a in alerts.run(None, _ctx(AFTER)) if a.kind == "unassigned_divisions"] == []


def test_1133_divisions_in_an_army_say_nothing():
    hooks.load()
    placed = _save("1944.12.1.12", _country("USA", _division(1, 3957) + _division(2, 3957)
                                            + _division(7, 3957), _army(1, 2, 7)))
    assert _found(BEFORE, placed) == []


def test_1133_another_countrys_divisions_say_nothing():
    hooks.load()
    usa = _country("USA", _division(1, 3957) + _division(2, 3957), ARMY)
    jap = _country("JAP", _division(50, 900), _army())
    assert _found(_save("1944.11.1.12", usa), _save("1944.12.1.12", usa, jap)) == []
    assert len(_found(_save("1944.11.1.12", usa), _save("1944.12.1.12", usa, jap), "JAP")) == 1
