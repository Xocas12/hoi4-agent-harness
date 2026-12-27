"""A59: a naval headquarters without an admiral wakes the model with the alert strip's text,
through the tree detectors (alerts.run) and their debounce; the same headquarters in the next save
is not news again, and another country's headquarters say nothing.

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12
(``countries.<TAG>.naval_headquarter_status.buildings``, ``navy_leader_building_module``)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import alerts, hooks
from hoi4_harness.alerts import WAKE


def _hq(ident: int, province: int, admiral: int | None) -> str:
    module = (f"\t\t\t\t\tnavy_leader_building_module={{\n\t\t\t\t\t\tcharacter={{ id={admiral} type=73 }}\n"
              "\t\t\t\t\t}\n") if admiral else ""
    return (f"\t\t\t\t{{\n\t\t\t\t\tid={{ id={ident} type=4713 }}\n\t\t\t\t\tbuilding=naval_headquarters\n"
            f"\t\t\t\t\tprovince={province}\n" + module + "\t\t\t\t}\n")


def _save(date: str, ger: str, eng: str = "") -> str:
    def country(tag, hqs):
        return (f"\t{tag}={{\n\t\tstability=0.5\n\t\tnaval_headquarter_status={{\n\t\t\tbuildings={{\n"
                + hqs + "\t\t\t}\n\t\t}\n\t}\n")
    return f'HOI4txt\ndate="{date}"\ncountries={{\n' + country("GER", ger) + country("ENG", eng) + "}\n"


BEFORE = _save("1941.6.1.12", _hq(1, 241, 1856), _hq(9, 11374, None))
AFTER = _save("1941.7.1.12", _hq(1, 241, 1856) + _hq(2, 6389, None), _hq(9, 11374, None))


def _ctx(text: str, tag: str = "GER"):
    return SimpleNamespace(tag=tag, save_text=text, index=None)


def _found(before, after, tag="GER"):
    return [a for a in alerts.run(_ctx(before, tag), _ctx(after, tag)) if a.kind == "headquarter_admiral"]


def test_a59_a_headquarters_without_an_admiral_wakes_with_the_alert_text():
    hooks.load()
    assert "hq_admiral_alert.detect" in alerts.detectors()
    (alert,) = _found(BEFORE, AFTER)
    assert alert.severity == WAKE and alert.tag == "GER" and alert.game_date == "1941-07-01"
    assert alert.text == ("Alert strip: An admiral can be assigned to the naval headquarters: province "
                          "6389 (no admiral assigned; look view=naval_headquarters)")
    assert alerts.Debounce(600.0).wake([alert], WAKE) == [alert]


def test_a59_the_same_headquarters_is_not_news_again_and_the_first_save_is_no_comparison():
    hooks.load()
    assert _found(AFTER, AFTER) == []
    assert [a for a in alerts.run(None, _ctx(AFTER)) if a.kind == "headquarter_admiral"] == []


def test_a59_another_countrys_headquarters_say_nothing():
    hooks.load()
    eng_new = _save("1941.7.1.12", _hq(1, 241, 1856), _hq(9, 11374, None) + _hq(10, 500, None))
    assert _found(BEFORE, eng_new, "GER") == []


def test_a59_a_new_headquarters_with_an_admiral_says_nothing():
    hooks.load()
    staffed = _save("1941.7.1.12", _hq(1, 241, 1856) + _hq(3, 6325, 1900), _hq(9, 11374, None))
    assert _found(BEFORE, staffed) == []
