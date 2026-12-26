"""#427 (rehearsal 8): the surface probe used triggers in scopes they do not support.

At load, ``llmb_GER_surface_probe.txt``: "Invalid scope type for trigger exists" 32 times
(``195 = { exists = yes }``: a state-targeted decision's target got the country trigger
``exists``); at run time ``is_capital: Invalid Scope, supported: State, provided: Country`` 4,314
times (a state-targeted decision looped over countries). The catalog read the documented key
``state_trigger`` while every vanilla file writes ``state_target``, so neither was known to target
states. ``scope_check`` walks a generated file with the triggers and effects documentation's
"Supported Scopes" and reports every keyword used where it cannot be.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import scope_check as C
from hoi4_harness import surface_ops
from hoi4_harness import surface_probe as P
from hoi4_harness.modcontext.catalog import SurfaceCatalog

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
FIXTURE_MOD = HERE / "fixtures" / "surface_mod"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_install = pytest.mark.skipif(not (INSTALL / "common").is_dir(),
                                   reason="needs the HOI4 install (read only)")
MAJORS = ("GER", "SOV", "USA", "JAP", "ROM", "ENG", "ITA", "FRA", "CHI")


@pytest.fixture(scope="module")
def vanilla():
    if not (INSTALL / "common").is_dir():
        pytest.skip("needs the HOI4 install (read only)")
    return SurfaceCatalog.from_paths(INSTALL)


def _probe(cat, tag: str) -> str:
    return next(v for k, v in P.mod_files_for(cat, tag).items() if k.endswith("surface_probe.txt"))


def test_427_the_check_finds_the_two_rehearsal_errors():
    exists = "llmb_GER_surface_probe = {\n\tif = { limit = { 195 = { exists = yes } } log = x }\n}"
    (found,) = C.check_scripted_effects(exists)
    assert (found.line, found.name, found.scope, found.supported) == (2, "exists", "STATE", ("COUNTRY",))
    capital = ("p = { if = { limit = { any_country = { NOT = { tag = ROOT } ROOT = { PREV = "
               "{ AND = { is_capital = yes } } } } } } }")
    (found,) = C.check_scripted_effects(capital)
    assert (found.name, found.scope) == ("is_capital", "COUNTRY")


def test_427_the_check_follows_scopes_and_says_nothing_it_cannot_prove():
    fine = ("p = { if = { limit = { capital_scope = { is_capital = yes OWNER = { exists = yes } } "
            "any_owned_state = { NOT = { has_state_flag = f } } 195 = { is_capital = yes } "
            "NOT = { exists = no } AND = { tag = GER } FROM = { is_capital = yes } "
            "var:x = { is_capital = yes } } every_owned_state = { limit = { is_capital = yes } "
            "set_state_flag = f } } }")
    assert C.check_scripted_effects(fine) == []
    # NOT and AND look like country tags; they keep the scope they are in
    found = C.check_scripted_effects("p = { 195 = { NOT = { exists = yes } } }")
    assert [f.name for f in found] == ["exists"]
    # random_list's weights are not state ids
    assert C.check_scripted_effects("p = { random_list = { 50 = { add_political_power = 10 } } }") == []
    # an effect is checked against the effects documentation
    assert [f.name for f in C.check_scripted_effects("p = { 195 = { add_political_power = 1 } }")] \
        == ["add_political_power"]


def test_427_the_snapshot_holds_the_documented_scopes():
    table = C.load_snapshot()
    assert table["trigger"]["exists"] == ["COUNTRY"]
    assert table["trigger"]["is_capital"] == ["STATE"]
    assert "any_country" not in table["trigger"]                     # supported everywhere


@needs_install
def test_427_the_snapshot_matches_the_install():
    assert C.doc_scopes(INSTALL) == C.load_snapshot()


def test_427_fixture_probe_and_press_files_load_without_a_scope_error():
    cat = SurfaceCatalog.from_paths(GAME, [FIXTURE_MOD])
    assert C.check_scripted_effects(_probe(cat, "FIN")) == []
    assert C.check_scripted_effects(surface_ops.dispatch_text(cat, "FIN", ["FIN", "SWE", "GER"])) == []


@needs_install
@pytest.mark.parametrize("tag", MAJORS)
def test_427_vanilla_probe_has_no_trigger_in_a_wrong_scope(vanilla, tag):
    """The load check: what the game would report as "Invalid scope type" / "Invalid Scope"."""
    found = C.check_scripted_effects(_probe(vanilla, tag))
    assert found == [], [str(f) for f in found[:10]]


@needs_install
@pytest.mark.parametrize("tag", ("GER", "SOV", "CHI"))
def test_427_vanilla_press_tree_has_no_trigger_in_a_wrong_scope(vanilla, tag):
    found = C.check_scripted_effects(surface_ops.dispatch_text(vanilla, tag, ["GER", "SOV", "ENG"]))
    assert found == [], [str(f) for f in found[:10]]


@needs_install
def test_427_state_targeted_decisions_are_known_as_such(vanilla):
    europe = vanilla.item("GER", "recruit_in_europe_state")
    assert europe is not None and europe.extra["target_kind"] == "state"
    # #661 made a state target with no list a supported one: the press names a state the
    # target_trigger accepts, so the reason says that rather than refusing it (#793)
    assert europe.fidelity != "no"
    assert "any state the target_trigger accepts" in europe.fidelity_reason
    # a state-targeted decision with a listed target is checked in that state, never with exists
    listed = [it for it in vanilla.items("GER") if it.kind == "targeted_decision"
              and it.targets and all(t.isdigit() for t in it.targets)]
    assert listed
    for it in listed:
        assert "target_exists" not in [c.label for c in it.guard], it.id
        assert it.extra["target_kind"] == "state"
    # its targets are an array the game fills (GER.african_colonial_states_array) of states
    # (state_target = yes): "state" since the catalog reads state_target first; the probe treats
    # "state" and "game" alike, never looping it over countries (#793)
    arm = vanilla.item("GER", "GER_arm_resistance_decision")
    assert arm.extra["target_kind"] in ("state", "game")


@needs_install
def test_427_a_state_target_is_never_looped_over_countries(vanilla):
    layout = P.build_layout(vanilla, "GER")
    assert "recruit_in_europe_state" not in {e.key.split(":", 1)[1] for c in layout.chunks for e in c.entries}
    for chunk in layout.chunks:
        for entry in chunk.entries:
            item = vanilla.item("GER", entry.key.split(":", 1)[1])
            if item is not None and item.kind == "targeted_decision" and \
                    item.extra.get("target_kind") in ("state", "game"):
                assert not item.targets or all(t.isdigit() for t in item.targets)
