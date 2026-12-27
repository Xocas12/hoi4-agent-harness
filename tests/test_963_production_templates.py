"""#963: the alert strip's No Template reaches the model as a header line (A11)."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import hooks
from hoi4_harness import production_templates as PT

UNITS = """sub_units = {
\tinfantry = {
\t\tgroup = infantry
\t\tcombat_width = 2
\t\tneed = {
\t\t\tinfantry_equipment = 100
\t\t}
\t}
\tartillery_brigade = {
\t\tcombat_width = 3
\t\tneed = { artillery_equipment = 12 }
\t}
\tfighter = {
\t\tneed = { fighter_equipment = 1 }   # a plane: no combat_width
\t}
}
"""
EQUIPMENT = """equipments = {
\tinfantry_equipment = {
\t\tis_archetype = yes
\t}
\tinfantry_equipment_1 = {
\t\tarchetype = infantry_equipment
\t}
\tartillery_equipment = {
\t\tis_archetype = yes
\t}
\tartillery_equipment_2 = {
\t\tarchetype = artillery_equipment
\t}
\tfighter_equipment_1 = {
\t\tarchetype = fighter_equipment
\t}
\ttrain_equipment_1 = {
\t\tarchetype = train_equipment
\t}
}
"""


def _index(tmp_path):
    units = tmp_path / "common" / "units"
    (units / "equipment").mkdir(parents=True)
    (units / "infantry.txt").write_text(UNITS, encoding="utf-8")
    (units / "equipment" / "land.txt").write_text(EQUIPMENT, encoding="utf-8")
    files = {"common/units": [units / "infantry.txt", units / "equipment" / "land.txt"]}
    return SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])))


def _line(eq: int, factories: int) -> str:
    return (f"\t\t\tmilitary_lines={{\n\t\t\t\tid={{ id={eq} type=56 }}\n"
            f"\t\t\t\tactive_factories={factories}\n"
            f"\t\t\t\trequested_factories={factories}\n"
            f"\t\t\t\tequipment_variant_index={{ id={eq} type=70 }}\n\t\t\t}}\n")


def _template(tag: str, units: list[str]) -> str:
    regs = "".join(f"\t\t\t{u}={{ x=0 y={i} }}\n" for i, u in enumerate(units))
    return (f"\tdivision_template={{\n\t\tid={{ id=1 type=52 }}\n\t\tname=\"T\"\n\t\tcountry=\"{tag}\"\n"
            f"\t\tregiments={{\n{regs}\t\t}}\n\t}}\n")


def save(templates: str) -> str:
    equipments = "".join(f"\t{name}={{\n\t\tid={{ id={i} type=70 }}\n\t\tcreator=\"GER\"\n\t}}\n"
                         for i, name in ((1, "infantry_equipment_1"), (2, "artillery_equipment_2"),
                                         (3, "fighter_equipment_1"), (4, "train_equipment_1")))
    lines = _line(1, 20) + _line(2, 6) + _line(3, 15) + _line(4, 2)
    return ("HOI4txt\ndate=\"1940.1.1.12\"\n"
            f"countries={{\n\tGER={{\n\t\tproduction={{\n{lines}\t\t}}\n\t}}\n}}\n"
            f"equipments={{\n{equipments}}}\n"
            f"division_templates={{\n{templates}}}\n")


def _ctx(tmp_path, text: str, tag: str = "GER"):
    path = tmp_path / "save.hoi4"
    path.write_text(text, encoding="utf-8")
    return hooks.ViewContext(index=_index(tmp_path), tag=tag, save_path=path)


def test_963_a_line_no_template_uses_is_named_with_its_factories(tmp_path):
    ctx = _ctx(tmp_path, save(_template("GER", ["infantry"]) + _template("FRA", ["artillery_brigade"])))
    (line,) = PT._government(ctx)
    assert line.startswith("- alert strip, No Template: you are producing equipment that none of "
                           "your division templates uses: ")
    assert "artillery_equipment_2 (artillery_equipment, 6 factories)" in line
    # used by a template, a plane, a train: never named
    assert "infantry_equipment_1" not in line
    assert "fighter" not in line and "train" not in line


def test_963_nothing_when_every_land_line_has_a_template(tmp_path):
    ctx = _ctx(tmp_path, save(_template("GER", ["infantry", "artillery_brigade"])))
    assert PT._government(ctx) == []


def test_963_the_header_hook_is_registered():
    hooks.load()
    assert PT._government in hooks.GOVERNMENT
    assert "production_templates" in hooks.PLUGINS
