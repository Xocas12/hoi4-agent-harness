"""#1496: an LLM country asks to join a faction with the diplomacy screen's own command. Nothing here
touches a game."""

import struct

import pytest

from hoi4_harness import cmdchannel, deskcmd, likely_answer, send_request, sent_requests
from test_1401_send_request import INDEXES, Game, _ask, _route
from test_1475_likely_answer import EXE
from test_1475_sent_requests import _save


def test_1496_the_request_is_posted_as_the_screens_command(tmp_path):
    game = Game()
    got = _ask(_route(tmp_path, game), "join_faction")
    assert got.ok and game.sent == [("join_faction", INDEXES["SWE"], INDEXES["GER"])]
    assert "not sent: refused by the game's own check" in _ask(
        _route(tmp_path, Game(guard=True)), "join_faction").text


def test_1496_it_is_offered_only_with_unproven_until_it_was_seen(tmp_path):
    withheld = _route(tmp_path, Game(), unproven=False).withheld("send_request")["request"]
    assert "not been sent in a running game" in withheld["join_faction"]


def test_1496_the_likely_answer_and_the_outcome_cover_it():
    assert "join_faction" in likely_answer.KINDS
    recipe = cmdchannel.likely_answer("join_faction", 5, 7, allow_static=True)
    assert recipe.args[:4] == (0x16A1290, 128, 5, 7)
    one = sent_requests.Sent("GER", "join_faction", "1942-09-09", 0.0)
    assert "was accepted: you are in one faction" in sent_requests.outcome(
        _save("1942.9.12.2", factions=[("GER", "POR")]), "POR", one)


def test_1496_the_constructor_is_the_invitations_with_its_own_id():
    lay = cmdchannel.load_layouts()
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    data = EXE.read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if struct.unpack_from("<I", data, pe + 8)[0] != lay["image"]["pe_timestamp"]:
        pytest.skip("another game build")
    first = pe + 24 + struct.unpack_from("<H", data, pe + 20)[0]
    va, raw = struct.unpack_from("<I", data, first + 12)[0], struct.unpack_from("<I", data, first + 20)[0]
    made = lay["commands"][deskcmd.ACTION]["actions"]
    join, offer = (data[int(made[k]["ctor_rva"], 16) - va + raw:][:0x90]
                   for k in ("join_faction", "offer_join_faction"))
    assert join[:0x22] == offer[:0x22] and join[0x3A:0x54] == offer[0x3A:0x54]     # the same arguments
    assert b"\xba\xd3\x2f\x00\x00" in join                      # mov edx, 0x2fd3


def test_1496_the_order_names_it():
    assert "join their faction" in send_request.KINDS["join_faction"]
