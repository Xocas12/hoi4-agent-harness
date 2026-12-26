"""#790 The top 50 Workshop mods measured from their public source: what the static runs found."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from hoi4_harness.modcontext import cheats
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MINIGAME = HERE / "fixtures" / "minigame_mod"


def test_790_a_state_transfer_tool_is_a_cheat_mod_by_its_name():
    # State Transfer Tool (1367081844) hands any state to any country; its name has no cheat word
    assert "state transfer" in cheats.cheat_mod("State Transfer Tool")
    assert cheats.cheat_mod("State Transfer Tool MP")
    # negative controls: names that only share a word
    assert not cheats.cheat_mod("Peace Deals")
    assert not cheats.cheat_mod("Transfer of Power")
    assert not cheats.cheat_mod("State Rework")
    assert not cheats.cheat_mod("Kaiserreich")


def test_790_its_items_are_refused_unless_allow_cheats(tmp_path):
    mod = tmp_path / "stt"
    shutil.copytree(MINIGAME, mod)
    desc = mod / "descriptor.mod"
    text = desc.read_text(encoding="utf-8-sig")
    desc.write_text(re.sub(r'(?m)^\s*name\s*=\s*"[^"]*"', 'name="State Transfer Tool"', text, count=1),
                    encoding="utf-8")
    refused = SurfaceCatalog.from_paths(GAME, [mod], allow_cheats=False)
    allowed = SurfaceCatalog.from_paths(GAME, [mod], allow_cheats=True)
    plain = SurfaceCatalog.from_paths(GAME, [MINIGAME], allow_cheats=False)
    pressable = [i for i in plain.items("SWE") if i.fidelity == "yes" and i.action
                 and i.source == "Minigame Test Mod"]
    assert pressable, "the fixture mod has pressable items"
    for item in pressable:
        got = refused.item("SWE", item.id)
        assert got.fidelity == "no" and "state transfer" in got.fidelity_reason, item.id
        assert allowed.item("SWE", item.id).fidelity == "yes", item.id
