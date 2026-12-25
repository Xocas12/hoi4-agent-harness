"""#511: the live espionage table wrote ``mission = propaganda``, which 1.20 rejects.

Rehearsal 8's error.log: 222 lines of "propaganda not in script_enum_operative_mission_type" from
common/ai_strategy/llmb_GER_espionage_live.txt. The ``mission`` of an ``operative_mission``
ai_strategy takes only the ids of ``script_enum_operative_mission_type`` (common/script_enums.txt);
propaganda has an AI scorer with targets but is not in that enum. These tests read the accepted set
from the install's own file (or a fake playset's), never from the harness's constant, and check
that every block the harness writes names only those ids and that the order refuses the others."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_espionage as te
from hoi4_harness import baked, espionage, mb_ops, spy_page
from test_413_espionage_live import INSTALL, _ops, _tables

_ENUM = re.compile(r"script_enum_operative_mission_type\s*=\s*\{([^{}]*)\}")
_MISSION = re.compile(r"type = operative_mission mission = (\w+)")


def _enum_of(path: Path) -> set[str]:
    """The ids the file's script_enum_operative_mission_type lists, parsed here on its own."""
    text = "\n".join(line.split("#", 1)[0] for line in path.read_text(encoding="utf-8-sig").splitlines())
    return set(re.findall(r"\w+", _ENUM.search(text).group(1)))


def _order(index, args, tag="GER"):
    return baked._order(SimpleNamespace(index=index), tag, {"name": "spy_mission", "arguments": args})


# --- against the 1.20 install (read only) ----------------------------------------------------


@pytest.fixture(scope="module")
def install():
    if not (INSTALL / "common" / "script_enums.txt").is_file():
        pytest.skip("needs the HOI4 install (read only)")
    return baked.offline_channel(INSTALL, "GER").index


@pytest.fixture(scope="module")
def accepted():
    if not (INSTALL / "common" / "script_enums.txt").is_file():
        pytest.skip("needs the HOI4 install (read only)")
    return _enum_of(INSTALL / "common" / "script_enums.txt")


def test_511_the_install_rejects_propaganda(accepted):
    # the premise, from the install's own files: propaganda has a scorer that names targets, but
    # the strategy's enum does not list it
    scorers = (INSTALL / "common/scorers/country/operative_mission_scorer.txt").read_text(
        encoding="utf-8-sig")
    assert "operative_mission_propaganda_scorer" in scorers
    assert "propaganda" not in accepted
    assert {"build_intel_network", "counter_intelligence", "root_out_resistance"} <= accepted


def test_511_the_live_table_names_only_the_installs_mission_ids(install, accepted):
    for tag in ("GER", "SOV", "ENG"):
        written = set(_MISSION.findall(espionage.live_strategy_file(install, tag)))
        assert written, tag
        assert written <= accepted, (tag, written - accepted)


def test_511_the_harness_reads_the_installs_enum(install, accepted):
    assert set(espionage.catalog(install).strategy_missions) == accepted
    assert set(espionage.LIVE_MISSIONS) <= accepted


def test_511_spy_mission_writes_only_accepted_ids_and_refuses_propaganda(install, accepted):
    cat = espionage.catalog(install)
    for mission in sorted(cat.missions):
        target = "GER" if mission in espionage.SELF_MISSIONS else "POL"
        try:
            lines, _ = _order(install, {"mission": mission, "target": target})
        except baked.PlanError as err:
            assert mission not in accepted or not cat.missions[mission], (mission, str(err))
            continue
        assert mission in accepted, mission
        assert lines
    with pytest.raises(baked.PlanError, match="script_enum_operative_mission_type"):
        _order(install, {"mission": "propaganda", "target": "POL"})


def test_511_the_missions_view_says_propaganda_is_refused(install):
    missions = espionage._missions(install)["missions"]
    assert "refuses" in missions["propaganda"]
    assert missions["build_intel_network"].startswith("the AI considers")


# --- a fake playset: the enum is read from the playset, not assumed --------------------------


PROPAGANDA_SCORER = """
operative_mission_propaganda_scorer = {
	targets = {
		target_array = potential_and_current_enemies
		target_array = global.majors
	}
}
"""


def _playset(tmp_path, enum: str | None, mod_enum: str | None = None):
    index = te._index(tmp_path)
    scorers = tmp_path / "common/scorers/country/operative_mission_scorer.txt"
    scorers.write_text(te.SCORERS + PROPAGANDA_SCORER, encoding="utf-8")
    game = tmp_path / "game"
    mods = []
    if enum is not None:
        (game / "common").mkdir(parents=True)
        (game / "common" / "script_enums.txt").write_text(
            f"script_enum_operative_mission_type = {{\n\t{enum}\n}}\n", encoding="utf-8")
    if mod_enum is not None:
        mod = tmp_path / "mod"
        (mod / "common").mkdir(parents=True)
        (mod / "common" / "script_enums.txt").write_text(
            f"script_enum_operative_mission_type = {{ {mod_enum} }}\n", encoding="utf-8")
        mods.append(SimpleNamespace(path=mod))
    index.playset.game_dir = game
    index.playset.mods = mods
    return index


V120 = "build_intel_network\n\tcounter_intelligence\n\tquiet_network\n\troot_out_resistance\n\tcontrol_trade"


def test_511_a_playset_whose_enum_lacks_propaganda_gets_no_propaganda_block(tmp_path):
    index = _playset(tmp_path, V120)
    accepted = _enum_of(tmp_path / "game/common/script_enums.txt")
    written = set(_MISSION.findall(espionage.live_strategy_file(index, "SOV")))
    assert written and written <= accepted
    assert "propaganda" not in written
    with pytest.raises(baked.PlanError, match="script_enum_operative_mission_type"):
        _order(index, {"mission": "propaganda", "target": "POL"}, "SOV")
    lines, _ = _order(index, {"mission": "build_intel_network", "target": "POL"}, "SOV")
    assert lines


def test_511_a_mod_that_adds_propaganda_to_the_enum_may_order_it(tmp_path):
    index = _playset(tmp_path, V120, mod_enum="build_intel_network propaganda")
    assert espionage.catalog(index).strategy_missions == ("build_intel_network", "propaganda")
    lines, _ = _order(index, {"mission": "propaganda", "target": "POL"}, "SOV")
    assert lines


def test_511_without_a_readable_enum_the_1_20_set_applies(tmp_path):
    index = _playset(tmp_path, None)
    assert "propaganda" not in espionage.catalog(index).strategy_missions
    with pytest.raises(baked.PlanError, match="script_enum_operative_mission_type"):
        _order(index, {"mission": "propaganda", "target": "POL"}, "SOV")


def test_511_the_live_op_and_the_levers_no_longer_offer_propaganda(tmp_path):
    index = _playset(tmp_path, V120)
    tables = _tables(espionage.live_targets(index))
    op_name, op_args = mb_ops.order_to_op({"name": "spy_mission", "arguments": {
        "mission": "propaganda", "target": "POL"}}, mb_ops.op_table(_ops()))
    with pytest.raises(mb_ops.OpError):
        mb_ops.encode(op_name, op_args, _ops(), tables)
    offered = re.search(r"spy_mission \(([^:]*):", "\n".join(spy_page.LEVERS)).group(1)
    assert "propaganda" not in offered
    spec = espionage.hooks.ORDERS["spy_mission"]
    described = re.search(r"on a mission \(([^)]*)\)", spec.description).group(1)
    assert "propaganda" not in described


def test_511_the_game_dirs_enum_is_read_not_assumed(tmp_path):
    # a game dir whose enum differs from 1.20's: the harness must follow the file
    index = _playset(tmp_path, "build_intel_network\n\tpropaganda")
    assert espionage.catalog(index).strategy_missions == ("build_intel_network", "propaganda")
    with pytest.raises(baked.PlanError, match="script_enum_operative_mission_type"):
        _order(index, {"mission": "counter_intelligence"}, "SOV")
