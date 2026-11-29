"""#246 item 8 (c): the sovereign guidance says what nobody runs in a model-owned country and no
longer claims the model runs "diplomacy" (diplomacy_act does guarantees and leaving a faction)."""

from __future__ import annotations

from pathlib import Path

import hoi4_harness.guidance as G

TEXT = (Path(G.__file__).parent / "sovereign.md").read_text(encoding="utf-8")


def test_what_nobody_runs_is_listed():
    assert "**What nobody runs.**" in TEXT
    for thing in ("war goals and declarations", "military access", "resource trade", "peace conference"):
        assert thing in TEXT, thing


def test_diplomacy_is_named_as_what_the_tool_does():
    run = TEXT.split("**What you run.**")[1].split("\n")[0]
    assert "guarantees and leaving a faction (`diplomacy_act`)" in run
    assert ", diplomacy," not in run
