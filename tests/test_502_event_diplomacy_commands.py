"""#502 goal 3: events and diplomacy as DLL commands. An event that is pending for the country is
answered by ``CSelectEventOptionCommand``, built by the DLL from the game's own record; a
diplomatic send is ``CDiplomaticActionCommand``, built in two stages. Both layouts are read from
the executable and ``static``: nothing here is posted into a game. The game is a fake that takes
each recipe as the DLL would, and the DLL's builders are compiled against a stand-in engine."""

import copy
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from hoi4_harness import cmdchannel, cmdmap, decisions, deskcmd
from hoi4_harness.baked import Delivered
from llmb_cc import require_cc

ROOT = Path(__file__).resolve().parents[1]
EXE = Path(os.environ.get("HOI4_EXE", "C:/Program Files (x86)/Steam/steamapps/common/"
                                      "Hearts of Iron IV/hoi4.exe"))
LAY = cmdchannel.load_layouts()
EVENT_CTOR = int(LAY["commands"]["CSelectEventOptionCommand"]["ctor_rva"], 16)
ACTION_CTOR = int(LAY["commands"]["CDiplomaticActionCommand"]["ctor_rva"], 16)
SAVE_FACTORY = int(LAY["commands"]["CAutosave"]["factory_rva"], 16)
GER, POL, LUX = 1, 4, 9
INDEXES = {"GER": GER, "POL": POL, "LUX": LUX}

#: ``pending_events`` as a 1.20 text save writes it (the shape of a real save's block: an event
#: for the human's country that has been waiting, and two fired this hour for countries the
#: game's AI runs, with a nested ``from`` scope).
PENDING = (
    "pending_events={\n"
    "\tevent={\n\t\tid=ace_promoted.1\n\t\tscope={\n\t\t\tcountry=\"GER\"\n"
    "\t\t\trandom={ 1 2 }\n\t\t\tfrom={\n\t\t\t\tace={ id=66546 type=4713 }\n\t\t\t}\n\t\t}\n"
    "\t\ttimeout=\"1941.5.3.22\"\n\t\tpending_id=11568\n\t}\n"
    "\tevent={\n\t\tid=lar_portugal_purchase_ships.2\n\t\tscope={\n\t\t\tcountry=\"POL\"\n"
    "\t\t\trandom={ 3956646724 3647096467 }\n\t\t\tfrom={\n\t\t\t\tcountry=\"GER\"\n"
    "\t\t\t\trandom={ 2365293672 611215305 }\n\t\t\t}\n\t\t}\n"
    "\t\ttimeout=\"1939.8.28.1\"\n\t\tpending_id=191\n\t}\n"
    "\tevent={\n\t\tid=news.270\n\t\tscope={\n\t\t\tcountry=\"LUX\"\n\t\t\trandom={ 1 2 }\n\t\t}\n"
    "\t\ttimeout=\"1939.8.28.1\"\n\t\tpending_id=192\n\t}\n"
    "\tevent={\n\t\tid=news.270\n\t\tscope={\n\t\t\tcountry=\"GER\"\n\t\t\trandom={ 5 6 }\n\t\t}\n"
    "\t\ttimeout=\"1939.8.28.1\"\n\t\tpending_id=193\n\t}\n"
    "}\npending_event_counter=193\n")


def _save(player="GER", pending=PENDING):
    head = f'player="{player}"\n' if player else ""          # "": a save that names no player
    return f'HOI4txt\n{head}date="1941.5.1.1"\n{pending}checksum="abc"'


class Game:
    """The DLL's side: takes a recipe as the DLL would, writes the save when asked."""

    def __init__(self, folder: Path, player="GER", attached=True):
        self.autosave = folder / "autosave.hoi4"
        self.player, self.attached = player, attached
        self.pending = PENDING
        self.posted: list[tuple] = []
        self.saves, self.tick, self.stamp = 0, 0.0, 1_700_000_000
        self.guard: set[int] = set()            # pending ids / targets the engine's check refuses
        self.broken: set[int] = set()           # pending ids whose post raises
        self.answer = "ack"

    def post_wait(self, recipe, timeout=5.0, **_kw):
        if self.answer == "gone":
            raise cmdchannel.NotReady("the game left")
        if self.answer is None:
            return None
        if recipe.ctor_rva == SAVE_FACTORY:
            self.saves += 1
            self.autosave.write_text(_save(self.player, self.pending), encoding="utf-8")
            self.stamp += 10
            os.utime(self.autosave, (self.stamp, self.stamp))
            return cmdchannel.Ack(1, posted=True)
        assert recipe.wire == 4, "an event or an action goes as recipe v4"
        if recipe.flags & cmdchannel.FLAG_EVENT:
            pending, country, option = recipe.args[:3]
            if pending in self.broken:
                raise RuntimeError("the post broke")
            self.posted.append(("event", pending, country, option))
            if pending == 999:
                return cmdchannel.Ack(1, refused="no such pending event")
            return cmdchannel.Ack(1, posted=pending not in self.guard, guard=pending in self.guard,
                                  check="wrapper")
        assert recipe.flags & cmdchannel.FLAG_ACTION
        ctor, size, actor, target = recipe.args[:4]
        self.posted.append(("action", ctor, size, actor, target))
        return cmdchannel.Ack(1, posted=target not in self.guard, guard=target in self.guard,
                              check="wrapper")

    def clock(self):
        self.tick += 0.25
        return self.tick


def _mod(log):
    def mod(order):
        log.append(order)
        return Delivered("live", True, text="steered")
    return mod


def events(game, unproven=True, mod=None, **kw):
    said, sent = [], []
    r = deskcmd.EventRoute("GER", mod or _mod(sent), lambda: game if game.attached else None,
                           game.autosave, lambda: dict(INDEXES), unproven=unproven, log=said.append,
                           clock=game.clock, sleep=lambda s: None, **kw)
    r.said, r.sent = said, sent
    return r


def diplomacy(game, unproven=True, mod=None, **kw):
    said, sent = [], []
    r = deskcmd.DiplomacyRoute("GER", mod or _mod(sent), lambda: game if game.attached else None,
                               lambda: dict(INDEXES), unproven=unproven, log=said.append,
                               clock=game.clock, sleep=lambda s: None, **kw)
    r.said, r.sent = said, sent
    return r


def answer(**chosen):
    return {"name": "answer_events", "arguments": {"events": {k.replace("__", "."): v
                                                               for k, v in chosen.items()}}}


def steer(target, action, said):
    return {"name": "diplomacy_steer", "arguments": {"target": target, "action": action,
                                                     "answer": said}}


def _static():
    """The layouts with the diplomacy one only read from the executable, as a new build has it."""
    lay = json.loads(json.dumps(LAY))
    lay["commands"]["CDiplomaticActionCommand"]["status"] = "static"
    return lay


# --- the layouts and their recipes ------------------------------------------------------------

def test_502_the_event_layout_is_static_and_the_diplomacy_one_confirmed():
    event, action = (LAY["commands"][n] for n in ("CSelectEventOptionCommand",
                                                  "CDiplomaticActionCommand"))
    assert event["status"] == "static" and event["mode"] == "pending_event"
    assert "not posted" in event["evidence"] and event["effect"].startswith("as read from the executable")
    assert not cmdchannel.confirmed("CSelectEventOptionCommand")
    assert action["mode"] == "action" and cmdchannel.confirmed("CDiplomaticActionCommand")
    with pytest.raises(ValueError, match="not confirmed"):
        cmdchannel.recipe_for("CSelectEventOptionCommand", pending_id=1, country=1, option=0)
    cmdchannel.recipe_for("CDiplomaticActionCommand", action="non_aggression_pact", actor=1, target=2)
    # the fields the issue named wrongly: +0x28 is the pending id, +0xe8 the option
    notes = {a["name"]: a["note"] for a in LAY["commands"]["CSelectEventOptionCommand"]["args"]}
    assert "+0x28" in notes["pending_id"] and "+0xe8" in notes["option"] and "+0x34" in notes["country"]


def test_502_an_event_recipe_names_the_pending_record_and_never_the_empty_id():
    r = cmdchannel.recipe_for("CSelectEventOptionCommand", allow_static=True, pending_id=191,
                              country=5, option=1)
    assert (r.ctor_rva, r.size, r.flags, r.wire) == (0x15DCEC0, 0xF0, cmdchannel.FLAG_EVENT, 4)
    assert r.args == (191, 5, 1, 0x1F1420, 0x8, 0x10, 0x8, 0x8) and r.blob == b""
    assert struct.unpack_from("<I", r.pack(3), 0)[0] == cmdchannel.RECIPE4_MAGIC
    for bad, why in (({"pending_id": 0}, "pending_id 0 is out of range"),       # the empty id
                     ({"pending_id": -1}, "out of range"), ({"country": 0}, "country 0 is out of range"),
                     ({"option": -1}, "option -1 is out of range"), ({"option": "first"}, "not a number")):
        with pytest.raises(ValueError, match=why):
            cmdchannel.recipe_for("CSelectEventOptionCommand", allow_static=True,
                                  **{"pending_id": 191, "country": 5, "option": 1, **bad})
    with pytest.raises(ValueError, match="needs pending_id"):
        cmdchannel.recipe_for("CSelectEventOptionCommand", allow_static=True, country=5, option=1)


def test_502_an_action_recipe_is_two_stages_for_the_actions_the_layout_knows():
    assert cmdchannel.actions()[:3] == ("non_aggression_pact", "offer_military_access",
                                         "offer_join_faction")       # #1028 adds more
    want = {"non_aggression_pact": (0x1188110, 120), "offer_military_access": (0x1188290, 120),
            "offer_join_faction": (0x16A1620, 136)}
    for action, (ctor, size) in want.items():
        r = cmdchannel.recipe_for("CDiplomaticActionCommand", allow_static=True, action=action,
                                  actor=5, target=7)
        assert (r.ctor_rva, r.size, r.flags, r.wire) == (0x1187440, 0x30, cmdchannel.FLAG_ACTION, 4)
        assert r.args == (ctor, size, 5, 7, 0x27A1440, 0x27A1470, 0x468), action
    for bad, why in (({"action": "declare_war"}, "no layout for the action 'declare_war'"),
                     ({"target": 5}, "does not send an action to itself"),
                     ({"target": 0}, "target 0 is out of range"), ({"actor": 0}, "out of range")):
        with pytest.raises(ValueError, match=why):
            cmdchannel.recipe_for("CDiplomaticActionCommand", allow_static=True,
                                  **{"action": "non_aggression_pact", "actor": 5, "target": 7, **bad})


def test_502_the_layouts_match_the_installed_executable():
    """The lookup the event command's check calls, the record size it steps by, each action's
    constructor, class and size, and the ``when`` the screen passes, read off the image.
    Negative: a wrong value of each kind is named."""
    if not EXE.is_file():
        pytest.skip("no hoi4.exe here")
    data = EXE.read_bytes()
    if cmdmap.read_image(data).timestamp != LAY["image"]["pe_timestamp"]:
        pytest.skip("the layouts are for another build of the game")
    assert cmdmap.check_layouts(data, LAY) == []
    got = cmdmap.pending_event(data, cmdmap.class_vtable(data, ".?AVCSelectEventOptionCommand@@"))
    assert got == {"lookup_rva": 0x1F1420, "game_global_rva": 0x33EE030, "array_offset": 0x560,
                   "count_offset": 0x56C, "stride": 0x38}
    bad = copy.deepcopy(LAY)
    ev, ac = bad["commands"]["CSelectEventOptionCommand"], bad["commands"]["CDiplomaticActionCommand"]
    ev["lookup_rva"], ev["record"]["stride"] = "0x1f1450", "0x30"
    ac["actions"]["non_aggression_pact"]["ctor_rva"] = "0x1188290"
    ac["actions"]["offer_military_access"]["size"] = 136
    ac["actions"]["offer_join_faction"]["class"] = "CNope"
    said = "\n".join(cmdmap.check_layouts(data, bad))
    for want in ("lookup_rva 0x1f1450 is not the lookup its check calls (0x1f1420)",
                 "a pending record is 0x38 bytes, not 0x30",
                 "ctor_rva 0x1188290 does not build a CNonAggressionPactAction",
                 "size 136 is not what a call site allocates (120)", "no class CNope in the image"):
        assert want in said, want
    bad = copy.deepcopy(LAY)
    bad["commands"]["CDiplomaticActionCommand"]["date_offset"] = "0x46c"
    actions = LAY["commands"]["CDiplomaticActionCommand"]["actions"]
    assert len(cmdmap.check_layouts(data, bad)) == len(actions)  # no site reads the date there


# --- the save ---------------------------------------------------------------------------------

def test_502_pending_events_are_read_from_the_save_with_their_own_country():
    got = deskcmd.pending_events(_save())
    assert got == [deskcmd.Pending(11568, "ace_promoted.1", "GER"),
                   deskcmd.Pending(191, "lar_portugal_purchase_ships.2", "POL"),   # not its from's GER
                   deskcmd.Pending(192, "news.270", "LUX"), deskcmd.Pending(193, "news.270", "GER")]
    assert deskcmd.player(_save("HAI")) == "HAI"
    assert deskcmd.pending_events("HOI4txt\nplayer=\"GER\"\n") == []
    # a record that cannot be answered by id is left out: no id, id 0, no country scope
    odd = ("pending_events={\n\tevent={\n\t\tid=a.1\n\t\tscope={\n\t\t\tcountry=\"GER\"\n\t\t}\n\t}\n"
           "\tevent={\n\t\tid=a.2\n\t\tscope={\n\t\t\tcountry=\"GER\"\n\t\t}\n\t\tpending_id=0\n\t}\n"
           "\tevent={\n\t\tid=a.3\n\t\tscope={\n\t\t\tstate=64\n\t\t}\n\t\tpending_id=7\n\t}\n}\n")
    assert deskcmd.pending_events(_save(pending=odd)) == []


# --- the event route --------------------------------------------------------------------------

def test_502_a_pending_event_of_the_country_is_answered_by_command(tmp_path):
    game = Game(tmp_path)
    r = events(game)
    got = r(answer(ace_promoted__1=2, news__270=1))
    assert r.sent == [answer(ace_promoted__1=2, news__270=1)]              # the mod's order went first
    # this country's two pending events, by their pending ids, options 0-based; LUX's news.270
    # (pending 192) and POL's event are not touched
    assert game.posted == [("event", 11568, GER, 1), ("event", 193, GER, 0)]
    assert got.ok and got.channel == "live"
    assert "ace_promoted.1 (pending 11568): option 2 posted" in got.text
    assert "news.270 (pending 193): option 1 posted" in got.text and got.text.startswith("steered")
    assert r.standing == {} and game.saves == 1
    assert any("option 2 posted" in line for line in r.said)


def test_502_a_country_the_ai_runs_stays_on_the_mod_route_with_the_reason_logged_once(tmp_path):
    game = Game(tmp_path, player="HAI")           # GER is not in the human's slot
    r = events(game)
    got = r(answer(ace_promoted__1=2))
    assert got == Delivered("live", True, text="steered") and game.posted == []
    assert game.saves == 1 and r.player == "HAI"
    r(answer(news__270=1))
    r.retry()
    assert game.saves == 1 and game.posted == []                           # not asked again
    why = [line for line in r.said if "command route not used" in line]
    assert len(why) == 1 and "run by the game's AI (the save's player is HAI)" in why[0]
    assert len(r.sent) == 2 and r.unsettled == []


def test_502_the_event_route_posts_nothing_while_its_layout_is_only_read(tmp_path):
    game = Game(tmp_path)
    r = events(game, unproven=False)
    assert r(answer(ace_promoted__1=2)) == Delivered("live", True, text="steered")
    assert game.posted == [] and game.saves == 0                           # not even the save
    assert any("switched off in this setup: CSelectEventOptionCommand" in line for line in r.said)
    # negative: the same order with the layout confirmed is posted
    lay = copy.deepcopy(LAY)
    lay["commands"]["CSelectEventOptionCommand"]["status"] = "confirmed"
    r = events(game, unproven=False, layouts=lay)
    r(answer(ace_promoted__1=2))
    assert game.posted == [("event", 11568, GER, 1)]


@pytest.mark.parametrize("case", ["no dll", "mod refused", "mod plan", "gone", "silent", "binary"])
def test_502_the_event_route_falls_back_to_the_mod_route(tmp_path, case):
    game = Game(tmp_path, attached=case != "no dll")
    mod = None
    if case == "mod refused":
        mod = lambda order: Delivered("live", False, text="refused")       # noqa: E731
    elif case == "mod plan":
        mod = lambda order: Delivered("plan", True, text="in the plan")    # noqa: E731
    elif case == "gone":
        game.answer = "gone"
    elif case == "silent":
        game.answer = None
    r = events(game, mod=mod)
    if case == "binary":
        r._save = lambda channel: (_ for _ in ()).throw(deskcmd.NotNow("the save is not text"))
    got = r(answer(ace_promoted__1=2))
    assert game.posted == []
    assert got.text in ("steered", "refused", "in the plan")
    if case in ("no dll", "gone", "silent", "binary"):
        assert any("command route not used" in line for line in r.said), r.said


def test_502_a_standing_answer_is_posted_when_its_event_is_pending_later(tmp_path):
    game = Game(tmp_path)
    game.pending = "pending_events={\n}\n"
    r = events(game)
    got = r(answer(ace_promoted__1=2))
    assert got.text == "steered" and game.posted == [] and r.standing == {"ace_promoted.1": 2}
    assert r.retry() == [] and r.unsettled == []           # nothing pending yet: it waits, silently
    game.pending = PENDING
    assert r.retry() == ["ace_promoted.1 (pending 11568): option 2 posted"]
    assert game.posted == [("event", 11568, GER, 1)] and r.standing == {}
    assert r.retry() == [] and game.saves == 3             # nothing standing: no save is asked for


def test_502_what_the_game_refuses_is_said_and_not_asked_again(tmp_path):
    game = Game(tmp_path)
    game.guard = {11568}
    r = events(game)
    got = r(answer(ace_promoted__1=9))
    assert not got.ok and got.guard and "the game refused option 9" in got.text
    assert r.standing == {}
    # an option by name is the mod route's to translate: nothing stands for the command
    r(answer(news__270="a"))
    assert r.standing == {} and len(game.posted) == 1


def test_502_the_country_must_be_in_the_install_tags(tmp_path):
    game = Game(tmp_path)
    r = events(game)
    r.indexes = lambda: {"POL": POL}
    assert r(answer(ace_promoted__1=2)).text == "steered" and game.posted == []
    assert any("GER is not in the install's country tags" in line for line in r.said)


# --- the diplomacy route ----------------------------------------------------------------------

def test_502_a_send_is_posted_as_the_screens_command(tmp_path):
    game = Game(tmp_path)
    r = diplomacy(game)
    assert r.sendable[:3] == ("non_aggression_pact", "offer_military_access", "offer_join_faction")
    got = r(steer("POL", "non_aggression_pact", "send"))
    assert r.sent == [steer("POL", "non_aggression_pact", "send")]
    assert game.posted == [("action", 0x1188110, 120, GER, POL)]
    assert got.ok and got.text == "steered; sent to POL now"
    r(steer("LUX", "offer_join_faction", "send"))
    assert game.posted[-1] == ("action", 0x16A1620, 136, GER, LUX)


def test_502_an_answer_to_a_request_stays_with_the_mod_route(tmp_path):
    game = Game(tmp_path)
    r = diplomacy(game)
    for said in ("accept", "refuse", "clear"):
        assert r(steer("POL", "non_aggression_pact", said)) == Delivered("live", True, text="steered")
    assert game.posted == [] and len(r.sent) == 3
    why = [line for line in r.said if "command route not used" in line]
    assert len(why) == 3 and all("no command to post ahead" in line for line in why)
    r(steer("POL", "non_aggression_pact", "accept"))
    assert len([line for line in r.said if "command route not used" in line]) == 3    # said once each


def test_502_the_diplomacy_route_falls_back_with_a_reason(tmp_path):
    game = Game(tmp_path)
    r = diplomacy(game, unproven=False, layouts=_static())     # another build: only read
    assert r.sendable == ()
    assert r(steer("POL", "non_aggression_pact", "send")).text == "steered" and game.posted == []
    assert any("switched off in this setup: CDiplomaticActionCommand" in line for line in r.said)
    r = diplomacy(game)
    # a send that could be asked for and was not made is not ok, and says why (review of #603)
    got = r(steer("POL", "request_licensed_production", "send"))
    assert not got.ok and got.text == ("steered; not sent by command (no command layout for "
                                       "request_licensed_production)")
    assert any("no command layout for request_licensed_production" in line for line in r.said)
    got = r(steer("FRA", "non_aggression_pact", "send"))
    assert not got.ok and "FRA is not in the install's country tags" in got.text
    assert any("FRA is not in the install's country tags" in line for line in r.said)
    assert game.posted == []
    game.guard = {POL}                                     # the engine's own check says no
    got = r(steer("POL", "non_aggression_pact", "send"))
    assert got.guard and not got.ok and "refused by the game's own check" in got.text
    game.attached = False
    assert not diplomacy(game)(steer("POL", "non_aggression_pact", "send")).ok
    game.attached, game.answer = True, None
    r = diplomacy(game)
    got = r(steer("POL", "non_aggression_pact", "send"))
    assert not got.ok and "no answer from the command DLL" in got.text
    assert any("no answer from the command DLL" in line for line in r.said)


@pytest.mark.parametrize("case", ["refused", "plan"])
def test_502_nothing_is_sent_when_the_mod_route_did_not_take_the_order(tmp_path, case):
    game = Game(tmp_path)
    mod = Delivered("live", False, text="refused") if case == "refused" \
        else Delivered("plan", True, text="in the plan")
    r = diplomacy(game, mod=lambda order: mod)
    assert r(steer("POL", "non_aggression_pact", "send")) == mod
    assert game.posted == []
    # positive control: the same order through a mod route that took it is posted
    assert diplomacy(game)(steer("POL", "non_aggression_pact", "send")).ok and len(game.posted) == 1


def test_502_an_event_pending_twice_is_answered_twice_and_one_failure_hides_nothing(tmp_path):
    game = Game(tmp_path)
    game.pending = PENDING.replace('country="LUX"', 'country="GER"')     # news.270: 192 and 193
    r = events(game)
    got = r(answer(news__270=1))
    assert game.posted == [("event", 192, GER, 0), ("event", 193, GER, 0)]
    assert got.text.count("option 1 posted") == 2 and r.standing == {}
    # the first post breaks: it is said, the second is still made and said
    (tmp_path / "second").mkdir()
    game2 = Game(tmp_path / "second")
    game2.pending, game2.broken = game.pending, {192}
    r2 = events(game2)
    got = r2(answer(news__270=1))
    assert game2.posted == [("event", 193, GER, 0)]
    assert "news.270 (pending 192): not posted (RuntimeError: the post broke)" in got.text
    assert "news.270 (pending 193): option 1 posted" in got.text and not got.ok
    assert any("pending 193): option 1 posted" in line for line in r2.said)
    assert any("pending 192): not posted" in line for line in r2.said)


def test_502_another_timeline_and_a_save_with_no_player_leave_nothing_standing(tmp_path):
    game = Game(tmp_path)
    game.pending = "pending_events={\n}\n"
    r = events(game)
    r(answer(ace_promoted__1=2, news__270=0))               # option 0 is no option: not kept
    assert r.standing == {"ace_promoted.1": 2}
    desk = decisions.Desk("GER", decisions.parse("all=game_ai"), ask=lambda p: None, deliver=r.mod,
                          run_dir=tmp_path, routes=decisions.routes_for(r.mod, {"events": r}, ["events"]))
    desk._new_timeline()                                     # an earlier save was loaded
    assert r.standing == {} and r.player is None
    game.pending = PENDING
    assert r.retry() == [] and game.posted == [] and game.saves == 1      # nothing asked again
    # a save that names no player: read once, then the country counts as the AI's
    (tmp_path / "third").mkdir()
    game3 = Game(tmp_path / "third", player="")
    r3 = events(game3)
    r3(answer(ace_promoted__1=2))
    r3.retry()
    r3.retry()
    assert game3.saves == 1 and game3.posted == []


def test_502_the_desk_does_not_count_a_send_that_was_not_made(tmp_path):
    game = Game(tmp_path)
    game.answer = None                                       # the DLL does not answer
    reply = {"answers": {}, "send": {"POL": ["non_aggression_pact"]}, "why": "x"}
    route = diplomacy(game)
    desk, _asked = _desk(tmp_path, route, reply)
    desk._ask_diplomacy()
    assert desk.step()
    assert ("POL", "non_aggression_pact") not in desk.diplo and game.posted == []
    # positive control: the same answer with a DLL that takes it is standing as sent
    game2 = Game(tmp_path)
    desk2, _ = _desk(tmp_path, diplomacy(game2), reply)
    desk2._ask_diplomacy()
    assert desk2.step()
    assert desk2.diplo == {("POL", "non_aggression_pact"): "send"} and len(game2.posted) == 1


# --- the desk ---------------------------------------------------------------------------------

def test_502_routes_for_takes_one_route_per_kind():
    mod, ev, dp = (lambda o: "mod"), (lambda o: "events"), (lambda o: "diplomacy")
    routes = decisions.routes_for(mod, {"events": ev, "diplomacy": dp}, ["events", "diplomacy"])
    assert routes["events"] is ev and routes["diplomacy"] is dp
    assert all(routes[k] is mod for k in decisions.ROUTED if k not in ("events", "diplomacy"))
    with pytest.raises(decisions.DecisionError, match="no command route was given for diplomacy"):
        decisions.routes_for(mod, {"events": ev}, ["events", "diplomacy"])
    one = decisions.routes_for(mod, ev, ["events", "production"])          # one route for all named
    assert one["events"] is ev and one["production"] is ev and one["focus"] is mod


def _desk(tmp_path, route, answers):
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return answers

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,diplomacy=llm"), ask=ask,
                          deliver=route.mod, run_dir=tmp_path, others=["POL"],
                          routes=decisions.routes_for(route.mod, {"diplomacy": route}, ["diplomacy"]))
    desk._diplo_countries = lambda: ["POL", "LUX"]
    return desk, asked


def test_1028_the_desk_says_why_a_request_cannot_be_sent(tmp_path):
    reply = {"answers": {}, "send": {"POL": ["offer_join_faction"]}, "why": "x"}
    game = Game(tmp_path)
    lay = copy.deepcopy(LAY)
    lay["commands"]["CDiplomaticActionCommand"]["actions"]["offer_join_faction"].update(
        status="static", off="the two tried were refused by the game's own check")
    route = diplomacy(game, unproven=False)
    route.layouts = lay
    desk, asked = _desk(tmp_path, route, reply)
    _orders(desk, asked, reply)
    assert ("offer_join_faction cannot be sent: the two tried were refused by the game's own check"
            ) in asked[0]
    assert game.posted == []


def test_502_the_desk_offers_a_send_only_on_the_command_route(tmp_path):
    game = Game(tmp_path)
    reply = {"answers": {"POL": {"offer_military_access": "refuse"}},
             "send": {"POL": ["non_aggression_pact", "declare_war"], "FRA": ["non_aggression_pact"]},
             "why": "x"}
    route = diplomacy(game)
    desk, asked = _desk(tmp_path, route, reply)
    orders = _orders(desk, asked, reply)
    assert "You can also send one of these to a country now" in asked[0] and '"send"' in asked[0]
    assert orders == [steer("POL", "offer_military_access", "refuse"),
                      steer("POL", "non_aggression_pact", "send")]
    assert game.posted == [("action", 0x1188110, 120, GER, POL)]
    # negative: with the layout only read, the question is the one it always was and nothing is sent
    game2 = Game(tmp_path)
    route2 = diplomacy(game2, unproven=False, layouts=_static())
    desk2, asked2 = _desk(tmp_path, route2, reply)
    orders2 = _orders(desk2, asked2, reply)
    assert "You can also send" not in asked2[0] and '"send"' not in asked2[0]
    assert orders2 == [steer("POL", "offer_military_access", "refuse")]
    assert game2.posted == []


def _orders(desk, asked, reply):
    """Ask the diplomacy question and carry out the answer; the orders the route was given."""
    seen = []
    put = desk._put

    def catch(kind, key, prompt, handle, failed=None):
        asked.append(prompt)
        for kind_, order, note, _value in handle(reply):
            desk._deliver(kind_, order, note)
            seen.append(order)
    desk._put = catch
    desk._ask_diplomacy()
    desk._put = put
    return seen


def test_502_the_desk_records_a_route_retry_under_the_routes_own_kind(tmp_path):
    game = Game(tmp_path)
    game.pending = "pending_events={\n}\n"
    r = events(game)
    rows = []
    desk = decisions.Desk("GER", decisions.parse("all=game_ai"), ask=lambda p: None, deliver=r.mod,
                          run_dir=tmp_path, routes=decisions.routes_for(r.mod, {"events": r}, ["events"]))
    desk.record = lambda kind, what, **kw: rows.append((kind, what, kw.get("text")))
    r(answer(ace_promoted__1=2))
    game.pending = PENDING
    desk.month()
    assert ("events", "carried late", "ace_promoted.1 (pending 11568): option 2 posted") in rows
    assert not [row for row in rows if row[0] == "production"]


# --- play-ai / baked --command-route ----------------------------------------------------------

def test_502_command_route_words_wire_the_two_routes(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from hoi4_harness import cli

    said = []
    delivery = SimpleNamespace(deliver=lambda order: Delivered("live", True, text="steered"))
    link = SimpleNamespace(channel=lambda: None, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)

    def routes(words):
        args = SimpleNamespace(command_route=words, game_dir=str(tmp_path))
        return cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)

    got = routes("events-unproven,diplomacy")
    assert isinstance(got["events"], deskcmd.EventRoute) and got["events"].unproven is True
    assert isinstance(got["diplomacy"], deskcmd.DiplomacyRoute) and got["diplomacy"].unproven is False
    assert got["events"].autosave == tmp_path / "save games" / "autosave.hoi4"
    assert got["production"] is delivery.deliver and got["focus"] is delivery.deliver
    assert not any("diplomacy-unproven" in line for line in said)         # confirmed: no switch to name
    routes("events")
    assert any("events-unproven" in line for line in said)                # how to post the unread layout
    got = routes("events,events-unproven,prototypes")
    assert got["events"].unproven is True and got["diplomacy"] is delivery.deliver
    assert any("prototypes has no command route" in line for line in said)
    # no DLL in the session: every kind stays on the mod route, and it is said
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: None)
    said.clear()
    got = routes("events,diplomacy")
    assert got["events"] is delivery.deliver and got["diplomacy"] is delivery.deliver
    assert any("no command DLL in this session" in line and "events, diplomacy stay on the mod route"
               in line for line in said)


# --- the DLL's builders, compiled --------------------------------------------------------------

_SIGNATURES = (
    "#define LLMB_PE_TIMESTAMP 1u\nextern char __ImageBase;\n"
    "#define T_RVA(s) ((uintptr_t)&(s) - (uintptr_t)&__ImageBase)\n"
    "unsigned char t_wrapper(void *, void *);\nunsigned char t_is_main(void);\n"
    "unsigned char t_post(void *, void *, unsigned char);\nextern unsigned char t_class_byte;\n"
    "void *t_opnew(unsigned long long);\nextern void *t_game, *t_idler;\n"
    "extern void *t_idler_vtable[];\n"
    "#define LLMB_SESSION_POST_RVA T_RVA(t_post)\n"
    "static const unsigned char LLMB_SESSION_POST_SIG[] = {0};\n"
    "#define LLMB_OPERATOR_NEW_RVA T_RVA(t_opnew)\n"
    "static const unsigned char LLMB_OPERATOR_NEW_SIG[] = {0};\n"
    "#define LLMB_LOCAL_USER_RVA T_RVA(t_opnew)\n"
    "static const unsigned char LLMB_LOCAL_USER_SIG[] = {0};\n"
    "#define LLMB_GAME_GLOBAL_RVA T_RVA(t_game)\n#define LLMB_SINK_SINGLETON_RVA T_RVA(t_idler)\n"
    "#define LLMB_SINK_VTABLE_OFFSET 0x88u\n#define LLMB_VALID_VTABLE_OFFSET 0x48u\n"
    "#define LLMB_INGAME_IDLER_VTABLE_RVA T_RVA(t_idler_vtable)\n"
    "#define LLMB_HAVE_WRAPPER 1\n#define LLMB_VALIDATE_RVA T_RVA(t_wrapper)\n"
    "static const unsigned char LLMB_VALIDATE_SIG[] = {0};\n"
    "#define LLMB_MAIN_THREAD_RVA T_RVA(t_is_main)\n"
    "static const unsigned char LLMB_MAIN_THREAD_SIG[] = {0};\n"
    "#define LLMB_CLASS_BYTE_RVA T_RVA(t_class_byte)\n")


@pytest.mark.skipif(sys.platform != "win32", reason="the DLL is a Windows build")
def test_502_the_dll_builds_both_commands_from_the_messages_cmdchannel_packs(tmp_path):
    """post_command, build_event and build_action compiled against a stand-in engine, fed the
    bytes ``recipe_for`` packs from the layouts. The event command is built from the game's own
    record and only for the country asked for; the action in two stages. Negatives, in the same
    program: no record, another country's, the empty id, no scope, a country to itself; each is
    refused by name with nothing built. Skipped without the toolchain (LLMB_CC or clang)."""
    cc = require_cc()
    (tmp_path / "signatures.h").write_text(_SIGNATURES, encoding="utf-8")
    (tmp_path / "event.bin").write_bytes(cmdchannel.recipe_for(
        "CSelectEventOptionCommand", allow_static=True, pending_id=191, country=5, option=1).pack(1))
    (tmp_path / "action.bin").write_bytes(cmdchannel.recipe_for(
        "CDiplomaticActionCommand", allow_static=True, action="non_aggression_pact", actor=5,
        target=7).pack(1))
    (tmp_path / "handover.bin").write_bytes(cmdchannel.recipe_for(
        "CDiplomaticActionCommand", allow_static=True, action="transfert_spymaster", actor=5,
        target=7).pack(1))
    exe = tmp_path / "t.exe"
    made = subprocess.run(
        [cc, "--target=x86_64-w64-windows-gnu", "-O1", "-w", "-I", str(tmp_path),
         str(ROOT / "tests" / "data" / "llmb_cmd_desk.c"), "-o", str(exe),
         "-I", str(ROOT / "mod" / "command_dll"), "-static-libgcc", "-lkernel32", "-luser32",
         "-ld3d11", "-ldxgi"], capture_output=True, text=True)
    assert made.returncode == 0, made.stderr
    run = subprocess.run([str(exe), str(tmp_path), str(tmp_path / "acks.log")], capture_output=True,
                         text=True, timeout=60)
    assert run.returncode == 0 and run.stdout.strip() == "ok 12", run.stdout + run.stderr
    lines = (tmp_path / "acks.log").read_text().splitlines()
    acks = {a.seq: a for a in (cmdchannel.parse_ack(line) for line in lines) if a is not None}
    assert (acks[1].posted, acks[1].check) == (True, "wrapper")
    assert [acks[n].refused for n in (2, 3, 4, 5, 6, 7)] == [
        "no such pending event", "the pending event is another country's",
        "the pending event's event has no handle", "the pending event has no event or no scope",
        "bad event recipe", "one of event, action, named or raid, and not a factory"]
    assert "malformed recipe" in acks[8].refused
    assert (acks[9].posted, acks[9].guard) == (False, True)
    assert (acks[10].posted, acks[10].check) == (True, "wrapper")
    assert [acks[n].refused for n in (11, 12, 13)] == ["bad action recipe"] * 3
    assert (acks[14].posted, acks[14].guard) == (False, True)
    assert (acks[15].posted, acks[15].check) == (True, "wrapper")                      # #1246
    assert acks[16].refused == "bad action recipe"
    assert acks[17].refused == "an action recipe has seven or eight arguments"
