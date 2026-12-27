"""A68 and D24: battle plans the model is shown the way a player sees them.

A68: the alert strip's "Battle plans without divisions" (``alert_battleplans_with_no_divs``) wakes
the model when a front or offensive of one of its armies has no division assigned in a newer save
(through alerts.run and the debounce, the path the responder takes after a tree build), and view
armies lists them. A fallback line, which has no divisions until the army falls back, is not one.

D24: the map's allied plans toggle as view ``allied_plans``: the faction partners' front lines,
offensive arrows and fallback lines, whom they face and where they run; never an army name, a
commander or a division count (the toggle draws lines), never a country outside the faction.

The saves are synthetic, in the layout of a 1.20 save's ``theatres`` block (armies_view.py's
docstring; checked on the rig's 1944-12 autosave, where 18 of 423 plans had no division)."""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import alerts, hooks
from hoi4_harness.alerts import WAKE


def _order(kind: int, path: list[int], members: int = 0, front: int | None = None,
           extra: str = "") -> str:
    return ("\t\t\t\t\torder_instance={\n"
            f"\t\t\t\t\t\ttype={kind}\n\t\t\t\t\t\tpath={{ {' '.join(map(str, path))} }}\n"
            + (f"\t\t\t\t\t\troot_front={{ id={front} type=66 }}\n" if front else "")
            + extra
            + "".join(f"\t\t\t\t\t\tscheduled_member={{ id={600 + i} type=51 }}\n" for i in range(members))
            + "\t\t\t\t\t}\n")


def _army(ident: int, name: str, orders: str, divisions: int, fallback: str = "") -> str:
    return (f"\t\t\t\torders_group={{\n\t\t\t\t\tid={{ id={ident} type=53 }}\n\t\t\t\t\tname=\"{name}\"\n"
            + orders + fallback
            + "".join(f"\t\t\t\t\tmember={{\n\t\t\t\t\t\tunit={{ id={700 + i} type=51 }}\n\t\t\t\t\t}}\n"
                      for i in range(divisions))
            + "\t\t\t\t\texecution_type=1\n\t\t\t\t}\n")


def _country(tag: str, enemies: list[str], armies: str) -> str:
    front = ("\t\t\t\tfront={\n\t\t\t\t\tid={ id=77 type=66 }\n\t\t\t\t\tenemies={\n"
             + "".join(f'\t\t\t\t\t\t"{e}"\n' for e in enemies) + "\t\t\t\t\t}\n\t\t\t\t}\n")
    return (f"\t{tag}={{\n\t\tstability=0.5\n\t\ttheatres={{\n\t\t\ttheatre={{\n" + front + armies
            + "\t\t\t}\n\t\t}\n\t}\n")


def _save(date: str, countries: str) -> str:
    return f'HOI4txt\ndate="{date}"\ncountries={{\n{countries}}}\n'


FALLBACK = ("\t\t\t\t\tfallback={\n\t\t\t\t\t\ttype=2\n\t\t\t\t\t\tpath={ 200 201 }\n"
            "\t\t\t\t\t\tinstance_id=6\n\t\t\t\t\t\tfallback=yes\n\t\t\t\t\t}\n")
FIRST = _army(11, "1st Army", _order(2, [100, 101, 102], members=2, front=77), 2, FALLBACK)
SECOND_EMPTY = _army(12, "2nd Army", _order(1, [300, 301, 302], members=0), 3)
ITALY = _army(31, "Armata del Po", _order(2, [100, 101], members=4, front=77)
              + _order(1, [400, 401], members=4), 4)
BRITAIN = _army(51, "Eighth Army", _order(2, [900, 901], members=6, front=77), 6)

BEFORE = _save("1941.6.1.12", _country("GER", ["ENG"], FIRST) + _country("ITA", ["ENG"], ITALY)
               + _country("ENG", ["GER", "ITA"], BRITAIN))
AFTER = _save("1941.7.1.12", _country("GER", ["ENG"], FIRST + SECOND_EMPTY)
              + _country("ITA", ["ENG"], ITALY) + _country("ENG", ["GER", "ITA"], BRITAIN))


def _tree_ctx(text: str, tag: str = "GER"):
    return SimpleNamespace(tag=tag, save_text=text, index=None)


def test_a68_a_plan_without_divisions_wakes_through_the_tree_alerts_and_their_debounce():
    hooks.load()
    assert "armies_view.detect_empty_plans" in alerts.detectors()
    found = [a for a in alerts.run(_tree_ctx(BEFORE), _tree_ctx(AFTER))
             if a.kind == "battleplans_with_no_divs"]
    (alert,) = found
    assert alert.severity == WAKE and alert.tag == "GER" and alert.game_date == "1941-07-01"
    assert alert.text == ("Alert strip: Battle plans without divisions: 2nd Army: offensive (provinces "
                          "300 -> 302) (no division is assigned to the plan; look view=armies)")
    assert alerts.Debounce(600.0).wake(found, WAKE) == found
    # the 1st Army's fallback line has no divisions either: that is how fallback lines are
    assert "1st Army" not in alert.text
    # the same plan in the next save is not news again; the first save is no comparison
    assert [a for a in alerts.run(_tree_ctx(AFTER), _tree_ctx(AFTER))
            if a.kind == "battleplans_with_no_divs"] == []
    assert [a for a in alerts.run(None, _tree_ctx(AFTER)) if a.kind == "battleplans_with_no_divs"] == []


def test_a68_view_armies_lists_the_plans_without_divisions(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_text(AFTER, encoding="utf-8")
    hooks.load()
    out = hooks.VIEWS["armies"].fn(hooks.ViewContext(None, "GER", "GER", path, None), None)
    json.dumps(out)
    assert out["plans_without_divisions"] == ["2nd Army: offensive (provinces 300 -> 302)"]


def _view_ctx(tmp_path, tag: str = "GER"):
    path = tmp_path / "autosave.hoi4"
    path.write_text(AFTER, encoding="utf-8")
    states = {1: SimpleNamespace(id=1, name="Cyrenaica", provinces=[100, 101]),
              2: SimpleNamespace(id=2, name="Egypt", provinces=[400, 401])}
    world = SimpleNamespace(factions=[("Axis", "fascism", ["GER", "ITA"])],
                            relations={("war_relation", "GER", "ENG"): {},
                                       ("war_relation", "ITA", "ENG"): {}})
    return hooks.ViewContext(SimpleNamespace(states=states), tag, tag, path, world)


def test_d24_the_allied_plans_toggle_shows_the_partners_lines_and_nothing_of_their_armies(tmp_path):
    hooks.load()
    out = hooks.VIEWS["allied_plans"].fn(_view_ctx(tmp_path), None)
    text = json.dumps(out)
    assert out["view"] == "allied_plans"
    assert out["plans"] == {"ITA": ["front against ENG; runs Cyrenaica (1) (2 provinces)",
                                    "offensive; runs Egypt (2) (2 provinces)"]}
    # the toggle draws lines: no army names, commanders or division counts
    assert "Armata" not in text and "divisions" not in text.replace("divisions are not", "")
    # an enemy's plans are not on the toggle, nor our own
    assert "ENG" not in out["plans"] and "GER" not in out["plans"] and "Eighth" not in text


def test_d24_a_country_outside_the_faction_is_refused(tmp_path):
    hooks.load()
    view = hooks.VIEWS["allied_plans"]
    refused = view.fn(_view_ctx(tmp_path), "ENG")
    assert "not in your faction" in refused["error"]
    one = view.fn(_view_ctx(tmp_path), "ita")
    assert list(one["plans"]) == ["ITA"]
    alone = view.fn(_view_ctx(tmp_path, "ENG"), None)
    assert alone["plans"] == {} and "no faction partners" in alone["note"]
