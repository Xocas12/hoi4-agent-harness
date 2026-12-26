"""#703: the mailbox slot table and the directive targets are built from the playset's country tags
at install, so a country outside the committed DEFAULT_TAGS (a released or formed nation, any
other vanilla tag, a total conversion's) gets a slot and a live order reaches it in the fake game.

The playset here is a game folder with three vanilla tags and a mod that adds KRX and QBF, read
by the install code itself (IdentifierIndex over the game plus the mod, as play-ai reads the
person's playset); KRX is the harness country and QBF the target of its order."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from hoi4_harness import baked, fakememgame, mb_ops, modgen
from hoi4_harness.fakememgame import FakeGame
from hoi4_harness.identifiers import IdentifierIndex, Mod, Playset
from memgame_helpers import session, session_ready

REPO_MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
#: What the install writes (modgen.SLOTS_FILE, modgen.MAILBOX_SLOTS_PATH), spelled out so the
#: negative control (the pre-fix source) fails on the assertions, not on a missing name.
SLOTS_FILE = "llmb_mb_slots.json"
SLOTS_PATH = "common/scripted_effects/llm_bridge_mb_slots.txt"


def _committed_slot_table() -> None:
    """A new process: the slot table is the committed one until something reads the install's."""
    reset = getattr(modgen, "use_slot_tags", None)
    if reset is not None:
        reset(modgen.MB_SLOT_TAGS)


@pytest.fixture()
def installed(tmp_path):
    game = tmp_path / "game"
    (game / "common" / "country_tags").mkdir(parents=True)
    (game / "common" / "country_tags" / "00_countries.txt").write_text(
        'GER = "countries/Germany.txt"\nSOV = "countries/Soviet Union.txt"\nPOL = "countries/Poland.txt"\n',
        encoding="utf-8")
    tc = tmp_path / "tc"
    (tc / "common" / "country_tags").mkdir(parents=True)
    (tc / "common" / "country_tags" / "01_tc.txt").write_text(
        'KRX = "countries/KRX.txt"\nQBF = "countries/QBF.txt"\n', encoding="utf-8")
    (tc / "descriptor.mod").write_text('name = "tc"\n', encoding="utf-8")
    # the installed copy of the mod: what the fake game loads, before the install writes into it
    mod = tmp_path / "mod"
    for rel in fakememgame.FILES:
        if (REPO_MOD / rel).exists():
            (mod / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(REPO_MOD / rel, mod / rel)
    # the install: the playset files (live_setup prepare -> playset_files.regenerate), then the
    # live channel's (baked.install_live_for -> mb_ops.install_live), on the merged playset
    index = IdentifierIndex.build(Playset(game, [Mod.load(tc)]))
    modgen.write_probe(mod, index)
    channel = baked.offline_channel(game, "KRX", [tc])
    baked.use_channel("KRX", channel)
    mb_ops.install_live(mod, ["KRX"], channel)
    _committed_slot_table()
    yield mod
    baked._CHANNELS.pop("KRX", None)
    _committed_slot_table()


def test_703_the_install_builds_the_slot_table_and_targets_from_the_playset_tags(installed):
    mod = installed
    table = json.loads((mod / SLOTS_FILE).read_text(encoding="utf-8"))
    n = len(modgen.DEFAULT_TAGS)
    # the committed slots keep their numbers; the playset's other tags follow, sorted
    assert table["slots"][:n] == list(modgen.DEFAULT_TAGS)
    assert table["slots"][n:] == ["KRX", "QBF"]
    slots = (mod / SLOTS_PATH).read_text(encoding="utf-8")
    assert f"limit = {{ tag = KRX }} set_variable = {{ llmb_mb_slot = {n + 1} }}" in slots
    assert f"limit = {{ tag = QBF }} set_variable = {{ llmb_mb_slot = {n + 2} }}" in slots
    # the directive targets: every tag of the playset, vanilla's first
    assert table["targets"] == ["GER", "POL", "SOV", "KRX", "QBF"]
    effects = (mod / "common" / "scripted_effects" / "llm_bridge_targets.txt").read_text(encoding="utf-8")
    assert "llm_bridge_select_QBF = {" in effects and "set_country_flag = llmb_protect_QBF" in effects
    strategy = (mod / "common" / "ai_strategy" / "llm_bridge_targets.txt").read_text(encoding="utf-8")
    assert 'type = protect id = "QBF"' in strategy
    decisions = (mod / "common" / "decisions" / "llm_bridge_target_decisions.txt").read_text(encoding="utf-8")
    assert "llmb_target_KRX = {" in decisions
    tables, _ = mb_ops.load_installed(mod, "KRX")
    assert tables.table("ai.targets") == ("GER", "POL", "SOV", "KRX", "QBF")


def test_703_a_non_vanilla_country_gets_a_slot_and_an_order_reaches_it(installed, tmp_path):
    mod = installed
    assert modgen.mb_slot("KRX") == 0                 # the committed table does not hold it
    texts = [(mod / rel).read_text(encoding="utf-8")
             for rel in (mb_ops.ops_file("KRX"), mb_ops.sub_file("KRX"),
                         "common/scripted_effects/llm_bridge_targets.txt")]
    # the hourly chain's domain hooks are files this copy does not carry: empty, as mod_texts does
    texts.append("\n".join(f"llm_bridge_{h}_hourly = {{ }}" for h in modgen.HOURLY_HOOKS))
    game = FakeGame(("KRX", "QBF"), seed=7, mod_dir=mod, extra_texts=texts, rate=2.0)
    game.advance(2)
    krx = game.vm.countries["KRX"]
    assert game.vm.get(krx, "llmb_mb_slot") == len(modgen.DEFAULT_TAGS) + 1   # the mod's own table
    s = session(game, ("KRX",), tmp_path / "run", mod_dir=mod)
    assert s.channels["KRX"].slot == len(modgen.DEFAULT_TAGS) + 1             # the harness's
    session_ready(game, s)
    ack = s.post("KRX", "ai_directive", {"directive": "protect", "target": "QBF"})
    assert getattr(ack, "ok", None) == 1, ack
    assert {"llmb_target_QBF", "llmb_protect_QBF"} <= krx.flags
    assert any("|evt|tag=KRX|kind=14|detail=protect QBF" in line for line in game.vm.log)
    assert game.vm.unknown == [], game.vm.unknown[:5]
