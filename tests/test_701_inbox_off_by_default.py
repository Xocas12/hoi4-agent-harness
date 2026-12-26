"""#701: the inbox does not work in HOI4 1.20, so its daily hook is gated off by default.

The mod ships the switch ``llm_bridge_inbox_on`` as ``always = no`` and the on_daily hook tests
it before it fires ``llmb_inbox.1``: no hidden event per harness country per day for nothing.
An Inbox that writes the mod folder (the opt-in ``--transport inbox``) turns it on.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from hoi4_harness import inbox as inbox_mod
from hoi4_harness.inbox import SWITCH_FILE, Inbox, switch_on

REPO_MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def _daily_block() -> str:
    text = (REPO_MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt").read_text(
        encoding="utf-8")
    return text[text.index("on_daily"):text.index("on_weekly")]


def test_701_the_shipped_switch_is_off():
    text = (REPO_MOD / SWITCH_FILE).read_text(encoding="utf-8")
    assert re.search(r"llm_bridge_inbox_on\s*=\s*\{\s*always\s*=\s*no\s*\}", text)
    assert switch_on(REPO_MOD) is False


def test_701_the_daily_hook_fires_the_inbox_only_behind_the_switch():
    block = _daily_block()
    fires = [m.start() for m in re.finditer(r"country_event\s*=\s*\{\s*id\s*=\s*llmb_inbox\.1", block)]
    assert len(fires) == 1
    # The nearest limit before the fire names the switch.
    limit = block[:fires[0]].rsplit("limit", 1)[1]
    assert "llm_bridge_inbox_on = yes" in limit


def test_701_an_inbox_that_writes_the_mod_turns_the_switch_on(tmp_path):
    mod = tmp_path / "llm_bridge"
    shutil.copytree(REPO_MOD / "common" / "scripted_triggers", mod / "common" / "scripted_triggers")
    assert switch_on(mod) is False
    Inbox(mod).ensure()
    assert switch_on(mod) is True
    assert "always = yes" in (mod / SWITCH_FILE).read_text(encoding="utf-8")


def test_701_posting_turns_the_switch_on_too(tmp_path):
    mod = tmp_path / "llm_bridge"
    Inbox(mod, clock=lambda: 1.0).post(["effect POL llm_bridge_emit_state"])
    assert switch_on(mod) is True


def test_701_the_switch_text_round_trips():
    assert "always = no" in inbox_mod.switch_text(False)
    assert "always = yes" in inbox_mod.switch_text(True)
