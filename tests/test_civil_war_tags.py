"""Civil-war tags and volunteers in the brief. Live 11-29 Germany's brief showed battles of D02
and D08 and divisions "out of supply in Extremadura, Vladivostok" while at peace: its volunteers
in the Spanish and a Soviet civil war. The model logged a "POL skirmish" it could not explain."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.world import _abroad_lines, _civil_war_line, dynamic_tags


def save_text(filler: int = 130_000) -> str:
    big = "\t\tdivision={ id=1 }\n" * (filler // 20)
    return ("date=\"1938.1.15.3\"\ncountries={\n"
            "\tGER={\n\t\tcapital=64\n\t}\n"
            f"\tD02={{\n{big}\t\toriginal_tag=\"SPR\"\n\t}}\n"
            "\tD08={\n\t\tpolitics={\n\t\t\toriginal_tag=\"XXX\"\n\t\t}\n"
            "\t\toriginal_tag=\"SOV\"\n\t}\n"
            "\tD09={\n\t\tcapital=1\n\t}\n"
            "\tPOL={\n\t\toriginal_tag=\"POL\"\n\t}\n"
            "}\n")


def test_dynamic_tags_are_read_with_their_parent_even_deep_in_the_block():
    # 126k characters into the block on the live 1938 save; a nested original_tag is skipped.
    assert dynamic_tags(save_text()) == {"D02": "SPR", "D08": "SOV"}
    assert dynamic_tags("no countries here") == {}


class Layer:
    pass


def pic_with(own, owners, enemies=(), dynamic=None):
    world = SimpleNamespace(owner_of=lambda province, layer: owners.get(province),
                            enemies=set(enemies), dynamic=dynamic or {})
    return SimpleNamespace(me="GER", own=own, world=world)


def div(province, state):
    return SimpleNamespace(province=province, state=state)


def test_divisions_in_land_of_a_country_we_are_not_at_war_with_are_called_volunteers():
    own = [div(1, 10), div(2, 10), div(3, 20), div(4, 30), div(5, 40)]
    owners = {1: "D02", 2: "D02", 3: "D08", 4: "GER", 5: "POL"}
    names = {10: "Extremadura", 20: "Vladivostok", 40: "Silesia"}.get
    lines = _abroad_lines(pic_with(own, owners, enemies={"POL"}), Layer(), names)
    assert lines == ["  Abroad, not at war with the owner (volunteers or access; battles there "
                     "are not wars of yours): 2 in D02's land (Extremadura); 1 in D08's land "
                     "(Vladivostok)"]


def test_nothing_abroad_means_no_line():
    assert _abroad_lines(pic_with([div(4, 30)], {4: "GER"}), Layer(), str) == []
    assert _abroad_lines(pic_with([div(4, 30)], {4: "D02"}), None, str) == []


def test_the_civil_war_tags_mentioned_are_named_by_their_parent():
    pic = pic_with([], {}, dynamic={"D01": "SPR", "D02": "SPR", "D06": "POL", "D08": "SOV"})
    shown = "Sevilla: D01 attack vs SPR; Extremadura: SPR vs D02\n  2 in D08's land"
    assert _civil_war_line(pic, shown) == [
        "  Civil-war sides (split from a country by a civil war): D08 from SOV; D01, D02 from SPR"]
    assert _civil_war_line(pic, "no tags here") == []
