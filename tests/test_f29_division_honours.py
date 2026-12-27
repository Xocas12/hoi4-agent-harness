"""F29: the medals our divisions hold and their field officers' experience reach the model as the
division panel and commander window show them: view ``division_honours``, never another country's.

The save is synthetic, in the layout of the rig's 1.20 autosave of 1944-12
(``countries.<TAG>.units.division[].army_history.unit_medals.history.history_queue``,
``held_officer.experience``, ``division_templates``; division_honours.py's docstring)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import hooks


def _division(ident: int, template: int, medals: list[tuple[str, str, str]], exp: float | None) -> str:
    queue = "".join(f"\t\t\t\t\t\t\t{{\n\t\t\t\t\t\t\t\tunit_medals={key}\n"
                    f"\t\t\t\t\t\t\t\tdate=\"{date}\"\n"
                    f"\t\t\t\t\t\t\t\tarmy_names=\"{army}\"\n\t\t\t\t\t\t\t}}\n"
                    for key, date, army in medals)
    history = ("\t\t\t\tarmy_history={\n\t\t\t\t\tunit_medals={\n"
               f"\t\t\t\t\t\tamount={len(medals)}\n\t\t\t\t\t\thistory={{\n\t\t\t\t\t\t\thistory_queue={{\n"
               + queue + "\t\t\t\t\t\t\t}\n\t\t\t\t\t\t}\n\t\t\t\t\t}\n\t\t\t\t}\n") if medals else ""
    officer = f"\t\t\t\theld_officer={{\n\t\t\t\t\texperience={exp}\n\t\t\t\t}}\n" if exp is not None else ""
    return (f"\t\t\tdivision={{\n\t\t\t\tid={{ id={ident} type=48 }}\n"
            f"\t\t\t\tdivision_template_id={{ id={template} type=49 }}\n" + history + officer + "\t\t\t}\n")


def _country(tag: str, divisions: str) -> str:
    return f"\t{tag}={{\n\t\tstability=0.5\n\t\tunits={{\n" + divisions + "\t\t}\n\t}\n"


SAVE = ('HOI4txt\ndate="1944.12.1.12"\n'
        "division_templates={\n"
        "\tdivision_template={\n\t\tid={ id=11 type=49 }\n\t\tname=\"Infantry Division\"\n"
        "\t\tcountry=\"ENG\"\n\t}\n"
        "\tdivision_template={\n\t\tid={ id=22 type=49 }\n\t\tname=\"Panzer-Division\"\n"
        "\t\tcountry=\"GER\"\n\t}\n"
        "}\ncountries={\n"
        + _country("ENG",
                   _division(126, 11, [("mentioned_in_dispatches", "1943.9.3.12", "126th Infantry Division")],
                             557.25)
                   + _division(127, 11, [], 12.0)
                   + _division(128, 11, [], None))
        + _country("GER", _division(900, 22, [("iron_cross_medal", "1941.7.1.12", "Barbarossa")], 300.0))
        + "}\n")


def _ctx(tmp_path, tag: str = "ENG"):
    path = tmp_path / "autosave.hoi4"
    path.write_text(SAVE, encoding="utf-8")
    return hooks.ViewContext(SimpleNamespace(states={}), tag, tag, path, None)


def _ask(ctx, ident: str | None = None) -> dict:
    hooks.load()
    return hooks.VIEWS["division_honours"].fn(ctx, ident)


def test_f29_view_lists_our_medals_when_and_where_and_officer_experience(tmp_path):
    out = _ask(_ctx(tmp_path))
    assert out["view"] == "division_honours" and out["country"] == "ENG"
    assert out["divisions_with_medals"] == 1
    first, second = out["divisions"]
    assert first["division"] == "Infantry Division (division 126)"
    assert first["medals"] == ["Mentioned In Dispatches (1943.9.3, 126th Infantry Division)"]
    assert first["field_officer_experience"] == 557
    assert second == {"division": "Infantry Division (division 127)", "field_officer_experience": 12}
    # a division with neither a medal nor an officer is not listed; GER's medals are not ours
    assert "128" not in str(out) and "Barbarossa" not in str(out) and "iron" not in str(out).lower()
    assert "not yet granted are not read" in out["note"]


def test_f29_another_countrys_divisions_are_refused(tmp_path):
    out = _ask(_ctx(tmp_path), "GER")
    assert "error" in out and "Barbarossa" not in str(out)


def test_f29_view_is_registered_for_the_model():
    hooks.load()
    assert "division_honours" in hooks.VIEWS and "division_honours" in hooks.PLUGINS
