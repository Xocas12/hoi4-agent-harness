"""#474: the command map reads which player commands exist and which of them the game's AI posts,
from the executable as a file; the probe compares a running image with it, reading only."""

import struct

import pytest

from cmdmap_helpers import BASE, build, loader
from hoi4_harness import cmdmap

COMMANDS = {
    "CMoveCommand": ("ai", "session"),
    "COrderNewFrontCommand": ("ai",),
    "CPauseGame": ("session",),
    "CSetGameSpeedCommand": (),
}


def test_474_commands_are_the_classes_deriving_from_ccommand():
    result = cmdmap.command_map(build(COMMANDS))
    assert sorted(result["classes"]) == sorted(COMMANDS)
    assert "CNotACommand" not in result["classes"] and "CCommand" not in result["classes"]
    move = result["classes"]["CMoveCommand"]
    assert move["slots"] == 3 and move["overrides"] == [0] and len(move["builders"]) == 1


def test_474_each_class_is_attributed_to_the_paths_that_post_it():
    classes = cmdmap.command_map(build(COMMANDS))["classes"]
    assert {n: c["posted_by"] for n, c in classes.items()} == {
        "CMoveCommand": ["ai", "session"], "COrderNewFrontCommand": ["ai"],
        "CPauseGame": ["session"], "CSetGameSpeedCommand": []}


def test_474_post_functions_are_found_by_their_text_not_by_address():
    result = cmdmap.command_map(build(COMMANDS))
    assert len(result["post"]["session"]) == 1 and len(result["post"]["ai"]) == 1
    assert result["post"]["ai"][0]["rva"] != result["post"]["session"][0]["rva"]


def test_474_negative_no_ai_assert_means_no_class_is_called_ai_posted():
    """Without the AI wrapper's assert text nothing can be told apart as the AI's path, and the
    map says so instead of guessing."""
    result = cmdmap.command_map(build(COMMANDS, ai_assert=b"some other assert"))
    assert result["post"]["ai"] == []
    assert all("ai" not in c["posted_by"] for c in result["classes"].values())


def test_474_not_an_image_is_refused():
    with pytest.raises(cmdmap.NotAnImage):
        cmdmap.command_map(b"not a PE file at all" * 10)


def test_474_plain_names():
    assert cmdmap.plain(".?AVCMoveCommand@@") == "CMoveCommand"
    assert cmdmap.plain(".?AVCCancelRaidCommand@NNet@NRaids@@") == "NRaids::NNet::CCancelRaidCommand"


def test_474_probe_passes_on_the_same_image_loaded_elsewhere():
    data = build(COMMANDS)
    report = cmdmap.verify_running(data, loader(data, 0x7FF700000000), 0x7FF700000000)
    assert report["ok"] and report["problems"] == []
    assert report["post_functions"] == 2 and report["vtables"] == len(COMMANDS)


def test_474_negative_probe_fails_on_another_build():
    data = build(COMMANDS)
    other = loader(build(COMMANDS, timestamp=999), BASE)
    report = cmdmap.verify_running(data, other, BASE)
    assert not report["ok"] and "PE timestamp" in report["problems"][0]


def test_474_negative_probe_fails_on_a_patched_function_or_vtable():
    data = build(COMMANDS)
    result = cmdmap.command_map(data)
    read = loader(data, BASE)
    read.mem[result["post"]["ai"][0]["rva"]] ^= 0xFF
    report = cmdmap.verify_running(data, read, BASE)
    assert not report["ok"] and any("ai post" in p for p in report["problems"])

    read = loader(data, BASE)
    struct.pack_into("<Q", read.mem, result["classes"]["CPauseGame"]["vtable"], BASE + 0x1000)
    report = cmdmap.verify_running(data, read, BASE)
    assert not report["ok"] and any("CPauseGame vtable" in p for p in report["problems"])


def test_474_post_recipe_finds_the_generic_post_and_its_singleton():
    from cmdmap_helpers import SINK_OFFSET
    data = build(COMMANDS, sizes={"CMoveCommand": 0x40, "COrderNewFrontCommand": 0xF0})
    r = cmdmap.post_recipe(data, commands=("CMoveCommand", "COrderNewFrontCommand", "CPauseGame"))
    assert r["generic_post"] is not None
    assert r["generic_post"]["sink_vtable_offset"] == SINK_OFFSET
    assert r["generic_post"]["singleton_rva"] is not None
    assert r["session_post"]["rva"] == cmdmap.command_map(data)["post"]["session"][0]["rva"]
    assert r["operator_new"] is not None


def test_474_post_recipe_reads_object_size_and_ctor_per_command():
    data = build(COMMANDS, sizes={"CMoveCommand": 0x40, "COrderNewFrontCommand": 0xF0})
    r = cmdmap.post_recipe(data, commands=("CMoveCommand", "COrderNewFrontCommand"))
    assert r["commands"]["CMoveCommand"]["size"] == 0x40
    assert r["commands"]["COrderNewFrontCommand"]["size"] == 0xF0
    mp = cmdmap.command_map(data)["classes"]
    assert r["commands"]["CMoveCommand"]["ctor"] in mp["CMoveCommand"]["builders"]


def test_474_negative_recipe_is_none_for_a_stack_built_command():
    """A command whose caller does not use operator_new has no size/ctor recipe, and the map says
    None instead of guessing."""
    data = build(COMMANDS, sizes={"CMoveCommand": 0x40, "CPauseGame": 0x20},
                 no_opnew=("CPauseGame",))
    r = cmdmap.post_recipe(data, commands=("CMoveCommand", "CPauseGame"))
    assert r["commands"]["CMoveCommand"]["size"] == 0x40
    assert r["commands"]["CPauseGame"] is None


def test_474_negative_no_generic_post_without_the_session_tail():
    """If no AI function tail-calls the session post after loading a singleton, there is no generic
    post to bake, rather than a wrong one."""
    data = build(COMMANDS, ai_assert=b"some other assert")
    r = cmdmap.post_recipe(data)
    assert r["generic_post"] is None


def test_479_post_recipe_finds_the_local_user_getter_before_a_constructor():
    """Every command constructor takes the sender's name; the recipe finds how the UI reads it (the
    game-state global and the getter) from a site that then calls a command constructor."""
    data = build(COMMANDS, sizes={"CMoveCommand": 0x40}, local_user="CPauseGame")
    u = cmdmap.post_recipe(data)["local_user"]
    assert u is not None and u["prologue"].startswith("405348")
    img = cmdmap.read_image(data)
    assert img.is_func(u["rva"]) and img.off(u["game_global_rva"]) is not None


def test_479_negative_no_local_user_without_a_constructor_call():
    """The same getter shape followed by a call to something that is not a command constructor is
    not taken: the recipe says None rather than baking a wrong function into the DLL."""
    data = build(COMMANDS, sizes={"CMoveCommand": 0x40}, local_user="CPauseGame",
                 local_user_ctor=False)
    assert cmdmap.post_recipe(data)["local_user"] is None


def test_479_post_recipe_finds_the_commands_own_validity_slot():
    """The DLL asks each command whether it is valid before posting, through the same vtable slot
    the AI wrapper calls; the recipe reads that slot from the wrapper's body."""
    from cmdmap_helpers import VALID_OFFSET
    r = cmdmap.post_recipe(build(COMMANDS))
    assert r["generic_post"]["valid_vtable_offset"] == VALID_OFFSET


def test_479_negative_no_validity_slot_when_the_wrapper_does_not_ask():
    r = cmdmap.post_recipe(build(COMMANDS, valid_call=False))
    assert r["generic_post"] is not None and r["generic_post"]["valid_vtable_offset"] is None
