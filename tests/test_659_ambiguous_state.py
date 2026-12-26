"""#659 A state name two states share is refused, not resolved to the first of them.

The fixture playset (modctx game + minigame_mod + selection_mod, as in #643/#656) has two
states called Gotland (3 and 4, both NRD), one Uppland (1, SWE) and one Skane (2, SWE). A
second playset built here gives two states the same key, so the key clause is covered too.
Every caller that names a state says the name is ambiguous and lists the candidate ids.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import hooks, mb_ops, peace, surface_ops, world_sight
from hoi4_harness.adapters import ui_resolve
from hoi4_harness.adapters.console import ConsoleChannel, Refused
from hoi4_harness.identifiers import IdentifierIndex, Playset
from hoi4_harness.modcontext.catalog import SurfaceCatalog
from hoi4_harness.types import ActionCall

HERE = Path(__file__).parent
GAME = HERE / "fixtures" / "modctx" / "game"
MODS = [HERE / "fixtures" / "minigame_mod", HERE / "fixtures" / "selection_mod"]


@pytest.fixture(scope="module")
def index() -> IdentifierIndex:
    return IdentifierIndex.build(Playset.from_paths(GAME, MODS))


@pytest.fixture(scope="module")
def shared_key(tmp_path_factory) -> IdentifierIndex:
    """Two history files naming the same key (a mod that copied a state file and forgot it)."""
    root = tmp_path_factory.mktemp("game")
    files = {"common/country_tags/00_tags.txt": 'GER = "countries/GER.txt"\n',
             "localisation/english/state_names_l_english.yml":
                 'l_english:\n STATE_SHARED:0 "Twinland"\n STATE_9:0 "Sololand"\n',
             "history/states/7.txt":
                 'state = { id = 7 name = "STATE_SHARED" history = { owner = GER } }\n',
             "history/states/8.txt":
                 'state = { id = 8 name = "STATE_SHARED" history = { owner = POL } }\n',
             "history/states/9.txt":
                 'state = { id = 9 name = "STATE_9" history = { owner = GER } }\n'}
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(root))


def _lists_both_gotlands(text: str) -> None:
    assert "ambiguous" in text, text
    assert "3 Gotland (NRD)" in text and "4 Gotland (NRD)" in text, text
    assert "state id" in text, text


# --- resolve_state ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["Gotland", "gotland", " GOTLAND "])
def test_659_resolve_state_returns_none_for_a_shared_english_name(index, value):
    assert index.resolve_state(value) is None
    assert [s.id for s in index.state_candidates(value)] == ["3", "4"]


def test_659_resolve_state_returns_none_for_a_shared_key(shared_key):
    assert shared_key.resolve_state("STATE_SHARED") is None
    assert shared_key.resolve_state("Twinland") is None
    why = shared_key.ambiguous_state("STATE_SHARED")
    assert why and "7 Twinland (GER)" in why and "8 Twinland (POL)" in why


@pytest.mark.parametrize("value, sid", [("Uppland", "1"), ("skane", "2"), ("STATE_2", "2"),
                                        ("3", "3"), ("4", "4")])
def test_659_unique_names_keys_and_ids_resolve_as_before(index, value, sid):
    found = index.resolve_state(value)
    assert found is not None and found.id == sid
    assert index.ambiguous_state(value) is None


def test_659_unique_name_and_id_still_resolve_with_a_shared_key_present(shared_key):
    assert shared_key.resolve_state("Sololand").id == "9"
    assert shared_key.resolve_state("8").id == "8"
    assert shared_key.ambiguous_state("Atlantis") is None


# --- the orders ------------------------------------------------------------------------------


@pytest.mark.parametrize("name, extra", [("queue_construction", {"building": "industrial_complex"}),
                                         ("set_front_order", {"order": "push"})])
def test_659_the_identifier_check_refuses_a_shared_name_listing_the_ids(index, name, extra):
    result = index.check(ActionCall(name, {"state": "Gotland", **extra}), "SWE")
    assert result is not None and not result.ok and result.error_kind == "invalid_args"
    _lists_both_gotlands(result.message)
    assert index.check(ActionCall(name, {"state": "Uppland", **extra}), "SWE") is None


def _channel(index):
    driver = SimpleNamespace(dry_run=True, config=SimpleNamespace(settle_seconds=0.0),
                             _sleep=lambda s: None)
    return ConsoleChannel(driver, index=index, read_state=lambda: None, sleep=lambda s: None)


def test_659_the_console_refuses_a_shared_name_for_construction_and_front_orders(index):
    channel = _channel(index)
    call = ActionCall("queue_construction", {"state": "Gotland", "building": "civilian_factory"})
    with pytest.raises(Refused) as caught:
        channel._plan_construction(call, call.arguments, "SWE")
    _lists_both_gotlands(str(caught.value))
    call = ActionCall("set_front_order", {"state": "Gotland", "order": "push"})
    with pytest.raises(Refused) as caught:
        channel._plan_front(call, call.arguments, "SWE")
    _lists_both_gotlands(str(caught.value))
    # a unique name and an id still plan
    ok = ActionCall("set_front_order", {"state": "Uppland", "order": "push"})
    assert channel._plan_front(ok, ok.arguments, "SWE").call is ok
    ok = ActionCall("set_front_order", {"state": "4", "order": "push"})
    assert channel._plan_front(ok, ok.arguments, "SWE").call is ok


def test_659_the_ui_route_refuses_a_shared_name(index):
    with pytest.raises(ui_resolve.Unresolvable) as caught:
        ui_resolve.resolve("queue_construction", {"state": "Gotland", "building": "x"}, index, {},
                           None, wanted={"state_name"})
    _lists_both_gotlands(str(caught.value))
    done = ui_resolve.resolve("queue_construction", {"state": "Uppland", "building": "x"}, index,
                              {}, None, wanted={"state_name"})
    assert done.arguments["state_name"]


def test_659_a_mailbox_order_with_a_shared_name_is_refused_and_unique_ones_resolve(index):
    with pytest.raises(mb_ops.OpError) as caught:
        mb_ops.normalise_order({"name": "front_order", "arguments": {"state": "Gotland"}}, index)
    _lists_both_gotlands(str(caught.value))
    out = mb_ops.normalise_order({"name": "front_order", "arguments": {"state": "Skane"}}, index)
    assert out["arguments"]["state"] == "2"
    # nothing fits: unchanged, as before (the encode names what is wrong)
    out = mb_ops.normalise_order({"name": "front_order", "arguments": {"state": "Narnia"}}, index)
    assert out["arguments"]["state"] == "Narnia"


def test_659_a_peace_order_naming_a_shared_state_is_refused(index):
    with pytest.raises(hooks.OrderError) as caught:
        peace._states(["Gotland"], "take", index)
    _lists_both_gotlands(str(caught.value))
    assert peace._states(["Uppland", 4], "take", index) == ["1", "4"]


# --- the press route -------------------------------------------------------------------------


def test_659_the_press_route_lists_the_candidate_ids():
    cat = SurfaceCatalog.from_paths(GAME, MODS)
    with pytest.raises(surface_ops.PressError) as caught:
        surface_ops.resolve(cat, "SWE", "press",
                            {"item": "SWE_state_map_gui.swe_mark_click", "target": "Gotland"})
    _lists_both_gotlands(str(caught.value))
    item, target, _row, _times = surface_ops.resolve(
        cat, "SWE", "press", {"item": "SWE_state_map_gui.swe_mark_click", "target": "Uppland"})
    assert target == "1"


# --- look ------------------------------------------------------------------------------------


def test_659_look_says_a_shared_name_is_ambiguous_and_lists_the_ids(index):
    sight = world_sight.LiveSight("SWE", lambda *a, **k: None, lambda seq: {}, index=index)
    kind, target, error = sight.resolve("Gotland")
    assert target is None and error
    _lists_both_gotlands(error)
    assert sight.resolve("state Gotland")[2] is not None
    assert sight.resolve("Uppland") == ("states", [1], None)
    assert sight.resolve("3") == ("states", [3], None)
    assert sight.look("Gotland") == {"error": error}
