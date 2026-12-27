"""#964: a focus that stops progressing wakes the model live (the alert strip's
blocked_national_focus, A27). The install writes a per-country effect that logs the running focus
and its progress to the nearest 5% once a day; ten game days at one step is a stall."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import focus_stall as FS
from hoi4_harness import hooks, mod_docs
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.responder import Responder

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
TREES = """focus_tree = {
\tid = german_focus
\tcountry = { factor = 0 modifier = { add = 10 tag = GER } }
\tfocus = { id = GER_rhineland cost = 10 }
\tfocus = { id = GER_oil cost = 10 prerequisite = { focus = GER_rhineland } }
}
focus_tree = {
\tid = italian_focus
\tcountry = { factor = 0 modifier = { add = 10 tag = ITA } }
\tfocus = { id = ITA_empire cost = 10 }
}
focus_tree = {
\tid = generic_focus
\tcountry = { factor = 1 }
\tdefault = yes
\tfocus = { id = generic_army cost = 10 }
}
"""


@pytest.fixture
def index(tmp_path):
    path = tmp_path / "game" / "common" / "national_focus" / "trees.txt"
    path.parent.mkdir(parents=True)
    path.write_text(TREES, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(tmp_path / "game"))


def test_964_the_install_writes_the_countrys_ladder_and_it_passes_the_static_check(index):
    hooks.load()
    files = FS.files(index, "GER", {}, [])
    effect = files[FS.effect_file("GER")]
    assert "llmb_GER_emit_focus_progress = {" in effect
    assert ("if = { limit = { focus_progress = { focus = GER_rhineland progress > 0 } "
            "NOT = { has_completed_focus = GER_rhineland } }") in effect
    assert ("if = { limit = { focus_progress = { focus = GER_rhineland progress > 0.35 } } "
            "set_temp_variable = { llmb_fp = 35 } }") in effect
    assert 'log = "LLMB|v5|fprog|tag=[THIS.GetTag]|id=GER_oil|p=[?llmb_fp]"' in effect
    assert "id=generic_army|" in effect                  # the generic tree a country can fall back on
    assert "ITA_empire" not in effect                    # another country's tree: not asked
    on_actions = files[FS.on_actions_file("GER")]
    assert "limit = { tag = GER llm_bridge_is_harness = yes }" in on_actions
    assert "llmb_GER_emit_focus_progress = yes" in on_actions
    checker = mod_docs.check(MOD, extra=list(files.items()))
    mine = [m for m in checker.missing if "focus_progress" in str(m[0])]
    assert mine == [], mine
    assert FS.files(index, "not a tag", {}, []) == {}


def _line(date: str, focus: str, p, tag: str = "GER") -> str:
    return f"[12:00:00][{date}.12]: LLMB|v5|fprog|tag={tag}|id={focus}|p={p}"


def _owner(tag="GER"):
    return SimpleNamespace(tag=tag, _date=lambda: "1940-03-01", interest=lambda: {tag},
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _alerts(owner, lines):
    """Through the responder's line detectors, as the live run calls them."""
    return [a for a in Responder.line_alerts(owner, list(lines)) if a.kind == "focus_stall"]


def test_964_ten_days_at_one_step_wakes_with_the_focus_progress_and_days():
    owner = _owner()
    lines = [_line(f"1940.3.{d}", "GER_oil", 35) for d in range(1, 11)]
    assert _alerts(owner, lines) == []                 # nine days: not yet
    (alert,) = _alerts(owner, [_line("1940.3.11", "GER_oil", 35)])
    assert alert.severity == 2                           # WAKE
    assert alert.text == ("Alert strip: National Focus is not progressing! GER_oil has stood at about "
                          "35% since 1940-03-01 (10 days): its conditions no longer hold. Meet them, or "
                          "the days already put in wait until they do")
    assert _alerts(owner, [_line("1940.3.12", "GER_oil", 35)]) == []     # once


def test_964_movement_clears_and_a_moving_focus_or_another_country_raises_nothing():
    owner = _owner()
    _alerts(owner, [_line(f"1940.3.{d}", "GER_oil", 35) for d in range(1, 12)])
    (cleared,) = _alerts(owner, [_line("1940.3.12", "GER_oil", 40)])
    assert cleared.text == "Alert strip cleared: National Focus GER_oil is no longer stalled (now 40%)"
    moving = [_line(f"1940.4.{d}", "GER_oil", 5 * (d // 4)) for d in range(1, 29)]
    assert _alerts(_owner(), moving) == []
    other = [_line(f"1940.5.{d}", "ITA_empire", 10, tag="ITA") for d in range(1, 29)]
    assert _alerts(owner, other) == []
    unexpanded = [_line(f"1940.6.{d}", "GER_x", "[?llmb_fp]") for d in range(1, 29)]
    assert _alerts(owner, unexpanded) == []
