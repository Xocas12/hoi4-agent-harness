"""#869: COrderAssignCommand, divisions into an existing army as a player drops them on its card.
The builder (orderassign.py) takes the army and the divisions from a save; the layout needs the
class tests (#537, #542) and stays ``static``. Nothing here is posted into a game."""

import copy
import struct

import pytest

from hoi4_harness import cmdchannel, orderassign
from test_537_order_group_guarded import _channel, _entries, _Game, _save


def test_869_the_layout_is_the_card_drop_behind_the_class_tests():
    cmd = cmdchannel.load_layouts()["commands"]["COrderAssignCommand"]
    assert cmd["status"] == "static" and cmd["needs"] == "class_tests"
    assert {f["name"]: int(f["offset"], 16) for f in cmd["fields"]} == {
        "order_type": 0x40, "order_id": 0x44, "value": 0x48, "flag_4c": 0x4C}
    assert [(a["offset"], a["fields"]) for a in cmd["appends"]] == [("0x28", ["unit_type", "unit_id"])]
    assert "#869" in cmd["evidence"] and "0x10f6039" in cmd["effect"]
    with pytest.raises(ValueError, match="class"):       # not without the DLL's word on the tests
        cmdchannel.recipe_for("COrderAssignCommand", allow_static=True, order_type=53,
                              order_id=15318, value=0, flag_4c=1, unit_type=[51], unit_id=[300])


def test_869_the_army_and_the_divisions_come_from_the_save():
    assert orderassign.placement(_save(), "hai", 15318, [300]) == {
        "order_type": 53, "order_id": 15318, "value": 0, "flag_4c": 1,
        "unit_type": [51], "unit_id": [300]}


@pytest.mark.parametrize("army, divisions, why", [
    (15318, [276], "division 276 is in army 15318 already"),
    (15318, [17237], "division 17237 is in no army of HAI"),     # another country's division
    (15318, [9], "division 9 is in no army of HAI"),             # a reinforcement request
    (1, [300], "HAI has no army 1"),                             # another country's army
    (2, [300], "HAI has no army 2"),                             # a theatre's id is no army
    (15318, [], "no division named"),
    (15318, [300, 300], "named twice"),
    (15318, list(range(6)), "do not fit one post"),
    (15318, ["300"], "whole numbers"),
])
def test_869_what_the_save_does_not_show_is_refused(army, divisions, why):
    with pytest.raises(orderassign.OrderAssignError, match=why):
        orderassign.placement(_save(), "HAI", army, divisions)


def test_869_the_post_is_made_only_behind_the_class_tests():
    game = _Game()
    ack = orderassign.post(_channel(game), _save(), "HAI", 15318, [300], unproven=True)
    assert ack.posted and ack.check == "wrapper"
    (message,) = game.sent
    flags = struct.unpack_from("<I", message, 20)[0]
    assert flags == cmdchannel.FLAG_FACTORY | cmdchannel.FLAG_CLASS_TESTS
    entries = _entries(message)
    assert entries[:4] == [(0x40, 4, 53), (0x44, 4, 15318), (0x48, 4, 0), (0x4C, 1, 1)]
    assert entries[4:] == [(0x28, cmdchannel.OP_APPEND8, 51), (0x28, cmdchannel.OP_HIGH, 300)]
    full = orderassign.placement(_save(extra=_more()), "HAI", 15318, [300, 301, 302, 303, 304])
    assert len(_entries(cmdchannel.recipe_for("COrderAssignCommand", allow_static=True,
                                              class_tests=True, **full).pack())) == 14
    for state in ("|check=raw|lax=1", "", None):         # raw path, a DLL from before #542, silence
        game = _Game(state=state)
        with pytest.raises(orderassign.OrderAssignError, match="does not validate through"):
            orderassign.post(_channel(game), _save(), "HAI", 15318, [300], unproven=True)
        assert game.sent == []
    game = _Game()
    with pytest.raises(orderassign.OrderAssignError, match="not confirmed in the rig"):
        orderassign.post(_channel(game), _save(), "HAI", 15318, [300])
    assert game.sent == []
    bare = copy.deepcopy(cmdchannel.load_layouts())
    del bare["commands"]["COrderAssignCommand"]["needs"]
    with pytest.raises(orderassign.OrderAssignError, match="does not ask for the class tests"):
        orderassign.post(_channel(game), _save(), "HAI", 15318, [300], unproven=True, layouts=bare)
    assert game.sent == []
    game = _Game(post="|check=raw|lax=1")
    with pytest.raises(orderassign.OrderAssignError, match="not checked through the engine's wrapper"):
        orderassign.post(_channel(game), _save(), "HAI", 15318, [300], unproven=True)


def _more():
    return ("\t\t\ttheatre={\n\t\t\t\tid={ id=3 type=67 }\n\t\t\t\torders_group={\n"
            "\t\t\t\t\tid={ id=15500 type=53 }\n\t\t\t\t\tname=\"Army 3\"\n"
            + "".join(f"\t\t\t\t\tmember={{ unit={{ id={i} type=51 }} }}\n" for i in range(301, 305))
            + "\t\t\t\t}\n\t\t\t}\n")
