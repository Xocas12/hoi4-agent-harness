"""#1033: which DLCs this install has decides which rows of the perception checklist apply. The DLCs the
game ships to everybody sit in integrated_dlc/, and a surface gated on a DLC not owned is "not
applicable", with the file and line of the gate."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from hoi4_harness import dlc

ROOT = Path(__file__).resolve().parents[1]
GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
DOC = (ROOT / "docs" / "perception-coverage.md").read_text(encoding="utf-8")
ROWS = {r["id"]: r for r in json.loads(
    (ROOT / "docs" / "perception-coverage.json").read_text(encoding="utf-8"))["rows"]}
needs_game = pytest.mark.skipif(not (GAME / "integrated_dlc").is_dir(), reason="needs the 1.20 install")


def _pack(root: Path, folder: str, name: str | None) -> None:
    (root / folder).mkdir(parents=True)
    if name:
        (root / folder / "x.dlc").write_text(f'name = "{name}"\n', encoding="utf-8")


def test_1033_the_integrated_dlcs_count_as_installed(tmp_path):
    _pack(tmp_path / "dlc", "dlc028_la_resistance", "La Resistance")
    _pack(tmp_path / "dlc", "dlc023_man_the_guns", None)             # empty in dlc/, as in 1.20.2.1
    _pack(tmp_path / "integrated_dlc", "dlc023_man_the_guns", "Man the Guns")
    assert [x.name for x in dlc.read_installed(tmp_path)] == ["Man the Guns", "La Resistance"]


@needs_game
def test_1033_this_install_has_man_the_guns_and_not_thunder_at_our_gates():
    names = {x.name for x in dlc.read_installed(GAME)}
    assert {"Man the Guns", "Waking the Tiger", "Together for Victory", "Death or Dishonor"} <= names
    if "Thunder at Our Gates" in names:
        pytest.skip("this install owns it, so F28 and F35 need another look")


def test_1033_a_row_for_a_dlc_not_owned_is_not_applicable_and_names_the_gate():
    na = {rid: r for rid, r in ROWS.items() if r["status"] == "not applicable"}
    assert set(na) == {"F28", "F35"}
    for rid, r in na.items():
        assert (r["sensed"], r["reaches"]) == ("none", "none"), rid
        assert "Thunder at Our Gates" in r["where"] + r["item"], rid
        assert re.search(r"\.(txt|yml):\d+", r["where"]), rid
        row = next(line for line in DOC.splitlines() if line.startswith(f"| {rid} |"))
        assert "not supported by the harness for an owner of that DLC" in row, rid
    assert "common/units/hq_support.txt:32" in na["F28"]["where"]


@needs_game
def test_1033_every_file_and_line_the_new_rows_cite_holds_the_key_they_name():
    lines = (GAME / "common/units/hq_support.txt").read_text(encoding="utf-8-sig").splitlines()
    assert "required_dlc" in lines[31] and "Thunder at Our Gates" in lines[31]
    checked = 0
    for rid in ("F33", "F34", "F35", "F36", "F37", "G54", "G55"):
        for key, file, n in re.findall(r"`([A-Z_]+[a-z0-9]*)\*?`, ((?:localisation|common)/[\w/.]+):(\d+)",
                                       ROWS[rid]["where"]):
            text = (GAME / file).read_text(encoding="utf-8-sig").splitlines()[int(n) - 1]
            assert key in text, (rid, key, text[:80])
            checked += 1
    assert checked == 8


def test_1033_the_surfaces_the_checklist_lacked_have_rows():
    for rid in ("F33", "F34", "F35", "F36", "F37", "G54", "G55", "G56"):
        assert "#1033" in ROWS[rid]["where"], rid


def test_1033_the_counts_script_knows_the_status():
    path = ROOT / "scripts" / "perception_counts.py"
    spec = importlib.util.spec_from_file_location("perception_counts", path)
    counts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(counts)
    total, by_section = counts.count(DOC)
    assert total["not applicable"] == by_section["F"]["not applicable"] == 2
    assert total["covered"] + total["partial"] + total["gap"] + total["elsewhere"] + 2 == total["items"]
    assert "\n".join(counts.table(total, by_section)) in DOC
