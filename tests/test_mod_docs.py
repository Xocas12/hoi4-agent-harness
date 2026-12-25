"""Every effect, trigger and on_action in the mod is in the 1.20 documentation (mod_docs.py).

Guards the class of bug where a keyword the game does not know silently does nothing."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import mod_docs

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def test_the_whole_mod_uses_only_documented_keywords():
    checker = mod_docs.check(MOD)
    assert checker.missing == [], checker.missing[:10]
    # the walk reached the new files' keywords, not just the old ones
    for key in ("intel_level_over", "modulo_variable", "country_event", "has_variable",
                "any_controlled_state", "on_startup"):
        assert key in checker.used, key


@pytest.mark.parametrize("snippet,word", [
    ("x = { if = { limit = { has_operative_captured = yes } log = \"a\" } }", "has_operative_captured"),
    ("x = { every_country = { limit = { is_major = yes } kidnap_operative = yes } }", "kidnap_operative"),
    ("x = { GER = { set_air_mission = { region = 1 } } }", "set_air_mission"),
    ("x = { for_loop_effect = { end = 3 add_tech_slot = 1 } }", "add_tech_slot"),
])
def test_an_undocumented_keyword_is_caught_wherever_it_hides(snippet, word):
    checker = mod_docs.check(MOD, extra=[("common/scripted_effects/zz_probe.txt", snippet)])
    assert [k for _, k, _ in checker.missing] == [word]


def test_an_unknown_on_action_and_event_field_are_caught():
    on = "on_actions = { on_operative_lost = { effect = { log = \"x\" } } }"
    ev = ("add_namespace = zz\ncountry_event = { id = zz.1 hidden = yes is_triggered_only = yes "
          "fire_twice = yes }")
    checker = mod_docs.check(MOD, extra=[("common/on_actions/zz.txt", on), ("events/zz.txt", ev)])
    assert sorted(k for _, k, _ in checker.missing) == ["fire_twice", "on_operative_lost"]


def test_arguments_of_documented_effects_are_not_mistaken_for_effects():
    text = ("x = { set_variable = { my_var = 1 } country_event = { id = a.1 hours = 2 } "
            "divisions_in_state = { state = 1 size < 2 } }")
    assert mod_docs.check(MOD, extra=[("common/scripted_effects/zz.txt", text)]).missing == []


def test_every_structural_word_says_why_it_is_allowed():
    assert all(len(reason) > 10 for reason in mod_docs.STRUCTURAL.values())


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_snapshot_matches_the_install():
    assert mod_docs.doc_index(INSTALL) == mod_docs.load_snapshot()


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_snapshot_citations_point_at_the_heading():
    docs = {}
    for key, cite in list(mod_docs.load_snapshot().items())[::40]:
        name, line = cite.rsplit(":", 1)
        rel = ("common/on_actions/_documentation.md" if name == "_documentation.md"
               else f"documentation/{name}")
        if rel not in docs:
            docs[rel] = (INSTALL / rel).read_text(encoding="utf-8", errors="replace").splitlines()
        lines = docs[rel]
        assert re.search(rf"\b{re.escape(key)}\b", lines[int(line) - 1]), (key, cite)


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_uppercase_else_is_what_vanilla_writes():
    hits = sum(1 for p in (INSTALL / "common").rglob("*.txt")
               if re.search(r"\bELSE\s*=", p.read_text(encoding="utf-8-sig", errors="replace")))
    assert hits > 50
