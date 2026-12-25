"""The focus screen without an id is one line per focus, on the real game files (skipped without
the install): live 12-16 Germany's screen was 33k characters on every look."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import focus_info

GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
BASE = "1d1f4ff"          # the commit before the summary: "today's output" for id=<focus>

pytestmark = pytest.mark.skipif(not (GAME / "common" / "national_focus").is_dir(),
                                reason="the game install is not on this machine")


@pytest.fixture(scope="module")
def index():
    from hoi4_harness import baked

    return baked.offline_channel(GAME, "GER").index


def _before():
    """focus_info as it was at BASE, loaded beside the current one."""
    root = Path(__file__).resolve().parents[1]
    try:
        text = subprocess.run(["git", "-C", str(root), "show", f"{BASE}:src/hoi4_harness/focus_info.py"],
                              capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("the base commit is not in this checkout")
    spec = importlib.util.spec_from_loader("hoi4_harness._focus_info_before", loader=None)
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "hoi4_harness"
    sys.modules[spec.name] = module
    exec(compile(text, "focus_info_before.py", "exec"), module.__dict__)
    return module


def test_the_german_summary_is_under_6k_with_short_gists(index):
    out = focus_info.view(index, "GER", None, [], None)
    assert out["can_start"] and len(json.dumps(out)) < 6000
    for line in out["can_start"]:
        assert ": " in line
        gist = line.split(": ", 1)[1]
        assert len(gist) <= focus_info.GIST_CHARS
    # A tree well along (the real 1941 GER had 123 done): still under 6k.
    focuses = index.focuses_for("GER")
    done = sorted(focuses)[: len(focuses) // 2]
    assert len(json.dumps(focus_info.view(index, "GER", None, done, None))) < 6000


def test_an_id_gives_todays_full_block_unchanged(index):
    before = _before()
    for ident in ("GER_remilitarize_the_rhineland", "GER_the_four_year_plan",
                  "GER_construct_the_reichsautobahn"):
        now = focus_info.view(index, "GER", ident, [], None)
        assert "error" not in now and now["reward"]
        assert now == before.view(index, "GER", ident, [], None)
    # id=all is what no id gave before.
    assert focus_info.view(index, "GER", "all", [], None) == before.view(index, "GER", None, [], None)
