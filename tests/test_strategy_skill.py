"""The play guide: an index in the prompt that combines with other packs, four levels behind it, and
the Claude Code skill made from both. The numbers are tested in test_1032_guide_levels.py.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from hoi4_harness import guidance
from hoi4_harness.agent.prompts import build_system

ROOT = Path(__file__).resolve().parents[1]
GAME = Path(os.environ.get("HOI4_GAME_DIR")
            or "C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def test_packs_combine_in_order_with_a_plus():
    both = guidance.load("rival+strategy")
    assert guidance.load("rival") in both and guidance.load("strategy") in both
    assert both.index(guidance.load("rival")[:40]) < both.index("Hearts of Iron IV: a guide you can open")
    assert "Hearts of Iron IV: a guide you can open" in build_system(guidance="rival+strategy")


def test_the_committed_skill_is_the_index_and_the_levels():
    folder = (ROOT / guidance.SKILL_PATH).parent
    files = guidance.skill_files()
    assert {p.name for p in folder.iterdir()} == set(files)
    for name, text in files.items():
        assert (folder / name).read_text(encoding="utf-8") == text, name
    assert files["SKILL.md"].startswith("---\nname: hoi4-strategy\ndescription: ")


def test_the_guide_has_general_sections_for_any_playset_and_vanilla_ones():
    general = "\n".join(f"{x.title}\n{x.body}" for x in _all_sections() if not x.vanilla)
    vanilla = "\n".join(x.body for x in _all_sections() if x.vanilla)
    for idea in ("Organization and strength", "Combat width", "Supply", "Production",
                 "Research", "Judging your country and choosing a plan", "Reading a mod"):
        assert idea in general, idea
    assert "urban 80" not in general and "urban 80" in vanilla


def test_the_guide_names_the_grand_doctrines_the_game_has():
    guide = guidance.full_guide()
    for grand in ("Mobile Warfare", "Superior Firepower", "Grand Battleplan", "Mass Assault"):
        assert grand in guide


def _all_sections() -> list:
    return [s for level in guidance.LEVELS for s in guidance.sections(level)]


def _terrain_widths(game: Path) -> dict[str, int]:
    text = (game / "common" / "terrain" / "00_terrain.txt").read_text(encoding="utf-8-sig")
    cats = text[text.find("categories"):]
    out = {}
    for m in re.finditer(r"\n\t(\w+)\s*=\s*\{(.*?)\n\t\}", cats, re.S):
        width = re.search(r"\n\s*combat_width\s*=\s*(\d+)", m.group(2))
        if width:
            out[m.group(1)] = int(width.group(1))
    return out


def test_the_sheets_file_numbers_match_the_installed_game():
    if not (GAME / "common" / "terrain" / "00_terrain.txt").exists():
        pytest.skip("HOI4 is not installed here")
    sheet = guidance.full_guide()
    widths = _terrain_widths(GAME)
    expected = {"plains": 70, "hills": 70, "desert": 70, "forest": 60, "jungle": 60,
                "mountain": 50, "marsh": 50, "urban": 80}
    assert {k: widths[k] for k in expected} == expected
    assert "Plains, hills and desert 70; forest and jungle 60; mountain and marsh 50; urban 80" in sheet
    economic = (GAME / "common" / "ideas" / "_economic.txt").read_text(encoding="utf-8-sig")
    for law, share in (("civilian_economy", "0.35"), ("partial_economic_mobilisation", "0.25"),
                       ("war_economy", "0.2"), ("tot_economic_mobilisation", "0.15")):
        start = economic.index(f"\t\t{law} = {{")
        following = re.compile(r"^\t\t\w+ = \{", re.M).search(economic, start + 5)
        block = economic[start:following.start() if following else None]
        assert re.search(r"consumer_goods_expected_value\s*=\s*" + re.escape(share) + r"\b",
                         block), law
    doctrines = (GAME / "common" / "doctrines" / "grand_doctrines" / "land_grand_doctrines.txt"
                 ).read_text(encoding="utf-8-sig")
    for ident in ("new_mobile_warfare", "superior_firepower", "grand_battleplan", "mass_assault"):
        assert re.search(rf"^{ident}\s*=", doctrines, re.M), ident


NEW_PART_ONE_SECTIONS = (
    "Navy", "Air", "Logistics in depth", "Intelligence", "Special projects, scientists and facilities",
    "Industrial organisations (MIOs)", "Trade and the market",
    "Occupation, resistance, compliance and collaboration", "Diplomacy actions",
    "Research and doctrines", "Leaders", "Division design", "Battle plans and the front AI",
    "Elections, coups, civil wars and ideology drift", "Victory and surrender",
)


def _part_one_sections() -> dict[str, str]:
    return {s.title: s.body for s in _all_sections() if not s.vanilla}


def test_part_one_covers_navy_air_logistics_and_the_rest():
    sections = _part_one_sections()
    for name in NEW_PART_ONE_SECTIONS:
        assert name in sections, name
        assert len(sections[name].split()) > 60, name


def test_the_new_part_one_sections_carry_no_vanilla_numbers():
    sections = _part_one_sections()
    for name in NEW_PART_ONE_SECTIONS:
        body = re.sub(r"\b1\.\d\d\b", "", sections[name])  # patch versions are not game numbers
        assert not re.search(r"\d", body), (name, re.search(r".{20}\d.{20}", body, re.S))
        assert "[files]" not in body, name


def test_the_unattended_packs_teach_how_to_break_a_stalemate():
    for pack in ("world-conquest", "rival"):
        text = guidance.load(pack)
        assert "**Breaking a stalemate.**" in text, pack
        paragraph = text.split("**Breaking a stalemate.**")[1].split("\n")[0]
        for tool in ("set_front_order", "order=push", "order=reserve", "steer_army", "steer_production",
                     "view=fronts"):
            assert tool in paragraph, (pack, tool)
        assert "not to wait" in paragraph
