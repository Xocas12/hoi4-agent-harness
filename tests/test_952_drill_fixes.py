"""#952: the rig run on 2026-12-27 found three drill checks that could not pass."""
from __future__ import annotations

import re
import sys
from pathlib import Path

from hoi4_harness.inbox import Inbox

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import perception_drill as D  # noqa: E402

VALUES = {"tag": "GER", "enemy": "SOV", "enemy2": "ROM", "state": "64", "enemy_state": "219"}

# Copied from the rig's game.log, 2026-12-27 11:24:04 (1942.10.11)
AL = ("LLMB|v5|al|tag=GER|kind=1|name=Walther Nehring|skill=5|units=21|fight=17|off=0|def=17|"
      "river=0|plan=0.38463|ent=0.59207|cmb=0.39199|offs=0|defs=0.608|ready=0.14285|plans=0|"
      "cold=0.07203|coldn=6|hot=0.29318|hotn=15|atk=5|dfn=3|pln=3|log=5")


def test_952_d4_is_accepted_by_the_inbox_as_a_state_inside_the_country(tmp_path):
    (d4,) = D.plan({"D4"}, VALUES)
    inbox = Inbox(mod_dir=tmp_path, log_path=tmp_path / "game.log")
    inbox.post(d4["effects"])
    text = (tmp_path / "common" / "scripted_effects" / "llm_bridge_inbox.txt").read_text(encoding="utf-8")
    assert "limit = { tag = GER" in text
    assert "64 = { add_dynamic_modifier = { modifier = kurdish_agitation days = 90 } }" in text


def test_952_f5_matches_the_army_leader_line_the_rig_wrote():
    (f5,) = D.plan({"F5"}, VALUES)
    where, pattern = f5["checks"][0]
    assert where == "log"
    assert re.search(pattern, AL)
    assert not re.search(pattern, AL.replace("name=Walther Nehring", "name=[THIS.GetName]"))


def test_952_a60_reads_only_the_log():
    (a60,) = D.plan({"A60"}, VALUES)
    assert {w for w, _ in a60["checks"]} == {"log"}
