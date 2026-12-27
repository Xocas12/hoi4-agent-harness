"""Front intent (#530): the tool, its mod-route expansion, and the rate-limited tactical controller
posting unit commands through a fake command DLL."""

import copy
import json
import struct
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cmdchannel, decisions, front_intent, front_orders, tools
from hoi4_harness.baked import Delivered
from hoi4_harness.mapdata import Province, State
from hoi4_harness.micro import tactical
from hoi4_harness.world import Division

LAYOUTS = cmdchannel.load_layouts()
REDEPLOY_RVA = int(LAYOUTS["commands"]["CStrategicRedeploymentCommand"]["ctor_rva"], 16)
MOVE_RVA = int(LAYOUTS["commands"]["CMoveCommand"]["ctor_rva"], 16)
PAUSE_RVA = int(LAYOUTS["commands"]["CPauseGame"]["ctor_rva"], 16)


class Layer:
    """Four states in a row, three provinces each: 1 (10-12), 2 (20-22), 3 (30-32), 4 (40-42).
    State n touches n+1 only (province x2 borders (x+1)0)."""

    def __init__(self):
        self.states = {n: State(n, f"STATE_{n}", [n * 10, n * 10 + 1, n * 10 + 2]) for n in (1, 2, 3, 4)}
        self.provinces = {p: Province(p, "land", "plains", False, p)
                          for s in self.states.values() for p in s.provinces}
        self.provinces[40] = Province(40, "sea", "ocean", False, 40)

    def neighbours(self, province, straits=True):
        out = [p for p in (province - 1, province + 1) if p in self.provinces
               and p // 10 == province // 10]
        if province % 10 == 2 and province + 8 in self.provinces:
            out.append(province + 8)
        if province % 10 == 0 and province - 8 in self.provinces:
            out.append(province - 8)
        return out

    def state_of(self, province):
        return province // 10 if province in self.provinces else None


def div(ident, province, org=50.0, kind=51):
    return Division(id=str(ident), country="GER", template="Infanterie", province=province,
                    state=province // 10, organisation=org, key=f"{ident}:{kind}")


class Transport:
    """A command DLL that acks everything; ``guard`` names unit ids its validity check refuses."""

    def __init__(self, version=3, matched=True):
        self.version, self.matched = version, matched
        self.sent: list[bytes] = []
        self.guard: set[int] = set()
        self._acks: list[str] = []

    def inject(self, dll):
        pass

    def signatures_matched(self):
        return self.matched

    def recipe_version(self):
        return self.version

    def send(self, message):
        self.sent.append(message)
        got = decode(message)
        refused = got["unit_id"] in self.guard
        self._acks.append(f"LLMB|v5|dll|ack|seq={got['seq']}|ctor=0x{got['ctor']:x}|"
                          f"posted={0 if refused else 1}|guard={1 if refused else 0}|us=40")

    def acks(self):
        out, self._acks = self._acks, []
        return out


def decode(message: bytes) -> dict:
    """What one recipe message asks the DLL to build: the constructor, the division handle in the
    blob and the province argument."""
    magic, seq, ctor, size, argc, flags = struct.unpack_from("<6I", message)
    v3 = magic == cmdchannel.RECIPE3_MAGIC
    assert v3 or magic == cmdchannel.RECIPE_MAGIC
    nargs = 12 if v3 else 4
    kinds = message[24:24 + nargs]
    args = struct.unpack_from(f"<{nargs}Q", message, 24 + nargs + 4)
    blob = message[24 + nargs + 4 + 8 * nargs:]
    assert kinds[0] == cmdchannel.ARG_BLOB
    unit_type, unit_id = struct.unpack_from("<24xII", blob, args[0])
    return {"seq": seq, "ctor": ctor, "argc": argc, "unit_type": unit_type, "unit_id": unit_id,
            "province": args[1], "wire": 3 if v3 else 2, "flags": flags}


def channel(transport):
    return cmdchannel.CommandChannel(transport, Path("llmb_cmd.dll"), _injected=True)


def route(transport, allow_static=True, layouts=None):
    return tactical.command_route(channel(transport), allow_static=allow_static, wait_s=0.0,
                                  layouts=layouts)


def make_desk(tmp_path, divisions, *, transport=None, allow_static=True, standing=None, hour=1000,
              per_hour=tactical.PER_HOUR, layer=None, layouts=None):
    """A FrontDesk over a recording mod route; with ``transport`` the command route too."""
    posted: list[dict] = []
    clock = {"hour": hour}

    def deliver(order):
        posted.append(order)
        return Delivered("live", True, text="ack")

    command = route(transport, allow_static, layouts) if transport is not None else None
    routes = decisions.routes_for(deliver, command, use_command=["fronts"] if command else [])
    desk = front_intent.FrontDesk.from_routes(
        "GER", tmp_path, routes, deliver,
        divisions=(lambda: divisions) if divisions is not None else (lambda: None),
        layer=layer or Layer(), per_hour=per_hour, standing=lambda: dict(standing or {}),
        now=lambda: ("1941.6.22.4", clock["hour"]))
    return desk, posted, clock


def rows(tmp_path, what=None):
    path = tmp_path / tactical.DECISIONS_FILE
    if not path.is_file():
        return []
    out = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r for r in out if what is None or r["what"] == what]


def flags(posted):
    return [(o["arguments"]["state"], o["arguments"]["order"]) for o in posted]


# --- the tool -------------------------------------------------------------------------------------

def test_530_every_action_is_accepted_and_expands_to_its_front_orders(tmp_path):
    desk, posted, _ = make_desk(tmp_path, None)
    for args, want in [
        ({"action": "hold", "state": 1}, [(1, "hold")]),
        ({"action": "attack", "state": 2}, [(2, "attack")]),
        ({"action": "attack", "state": 2, "pace": "exploit"}, [(2, "exploit")]),
        ({"action": "pull_back", "state": 3}, [(3, "withdraw")]),
        ({"action": "reserve", "state": 4}, [(4, "reserve")]),
        ({"action": "move", "state": 1, "to_state": 3, "divisions": 5}, [(1, "thin"), (3, "reinforce")]),
        ({"action": "clear", "state": 2}, [(2, "clear")]),
    ]:
        del posted[:]
        ok, text = desk.call(args)
        assert ok, text
        assert flags(posted) == want, args
    ok, text = desk.call({"action": "list"})
    assert ok and "move 5 division(s) from state 1 to state 3" in text
    assert "state 2" not in text                    # cleared
    assert "by steering the game's AI (the command DLL is not attached)" in text


def test_530_a_malformed_call_is_refused_and_changes_nothing(tmp_path):
    desk, posted, _ = make_desk(tmp_path, None)
    for args, word in [
        ({"action": "charge", "state": 1}, "action must be one of"),
        ({"action": "hold"}, "needs state"),
        ({"action": "move", "state": 1, "divisions": 3}, "to_state"),
        ({"action": "move", "state": 1, "to_state": 2}, "divisions"),
        ({"action": "move", "state": 1, "to_state": 1, "divisions": 3}, "already stand"),
        ({"action": "move", "state": 1, "to_state": 2, "divisions": 0}, "1 to 200"),
        ({"action": "hold", "state": 1, "divisions": 3}, "state only"),
        ({"action": "hold", "state": 1, "pace": "push"}, "pace is for"),
        ({"action": "hold", "state": True}, "needs state"),
    ]:
        ok, text = desk.call(args)
        assert not ok and word in text, (args, text)
    assert posted == [] and desk.book.intents == []
    assert not (tmp_path / front_intent.FILE).exists()


def test_530_intents_survive_a_restart_and_one_stands_per_state(tmp_path):
    desk, _, _ = make_desk(tmp_path, None)
    desk.call({"action": "hold", "state": 1})
    desk.call({"action": "move", "state": 2, "to_state": 3, "divisions": 4})
    desk.call({"action": "attack", "state": 1, "pace": "push"})      # replaces the hold on 1
    again, _, _ = make_desk(tmp_path, None)
    assert [(i.id, i.action, i.state, i.to_state, i.divisions, i.pace) for i in again.book.intents] == [
        ("i2", "move", 2, 3, 4, None), ("i3", "attack", 1, None, None, "push")]
    again.call({"action": "reserve", "state": 4})
    assert again.book.intents[-1].id == "i4"        # the serial is kept, ids are not reused


def test_530_a_move_leaves_a_posture_standing_at_the_destination(tmp_path):
    desk, posted, _ = make_desk(tmp_path, None, standing={"3": "push"})
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 5})
    assert flags(posted) == [(1, "thin")]           # push asks for divisions itself
    intent = front_intent.Intent("x", "move", 1, 3, 5)
    assert front_intent.mod_orders(intent, {"3": "withdraw"})[-1]["arguments"] == {
        "state": 3, "order": "reinforce"}
    # with unit commands going out the steering is the same (#540): alone, the commands are undone
    assert [o["arguments"]["order"] for o in front_intent.mod_orders(intent, {}, unit_orders=True)] == [
        "thin", "reinforce"]


def test_530_the_mod_file_carries_the_allocation_orders_with_their_signs():
    root = Path(__file__).resolve().parents[1]
    text = (root / "mod" / "llm_bridge" / front_orders.FILE).read_text(encoding="utf-8")
    assert text.replace("\r\n", "\n") == front_orders.strategies()

    def block(order):
        start = text.index(f"llmb_front_{order} = {{")
        return text[start:text.index("\n}", start)]

    def request(order):
        line = next(x for x in block(order).splitlines() if "front_unit_request" in x)
        return int(line.rsplit("value = ", 1)[1].split()[0])

    assert request("withdraw") == -100 and request("thin") == -50 and request("reinforce") == 150
    assert "execute_order = no manual_attack = no" in block("withdraw")
    assert "front_control" not in block("thin") and "front_control" not in block("reinforce")
    assert request("hold") > 0                      # what withdraw is not: hold asks for more
    for order in ("withdraw", "thin", "reinforce"):
        assert order in front_orders.ALL_ORDERS
        assert f"set_state_flag = llmb_front_{order} " in front_orders.effect(7, order)
        assert f"clr_state_flag = llmb_front_{order} " in front_orders.effect(7, "clear")


# --- the command route ----------------------------------------------------------------------------

def test_530_a_move_posts_exactly_n_commands_for_divisions_at_the_source(tmp_path):
    divisions = [div(100 + n, 10 + n % 3, org=40 + n) for n in range(6)]
    divisions += [div(200, 20), div(201, 31), div(202, 31), div(203, 30)]
    t = Transport()
    desk, posted, _ = make_desk(tmp_path, divisions, transport=t)
    ok, text = desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 3})
    assert ok and "ordered directly, at most 10 per game hour" in text
    # the AI is told to want fewer at the source and more at the destination (#540)
    assert flags(posted) == [(1, "thin"), (3, "reinforce")]
    out = desk.tick()
    sent = [decode(m) for m in t.sent]
    assert len(sent) == 3
    # the three with the most organisation, handles as the save writes them (type 51)
    assert [(s["unit_type"], s["unit_id"]) for s in sent] == [(51, 105), (51, 104), (51, 103)]
    # states 1 and 3 do not touch: the rail move, to the province most own divisions stand in
    assert {s["ctor"] for s in sent} == {REDEPLOY_RVA} and {s["province"] for s in sent} == {31}
    assert {s["wire"] for s in sent} == {2}
    intent = desk.book.at(1)
    assert intent.ordered == ["105:51", "104:51", "103:51"] and intent.status == "done"
    assert [r["what"] for r in out] == ["posted"] * 3 + ["done"]
    assert desk.tick(1001) == [] and len(t.sent) == 3          # done: nothing more, ever
    assert json.loads((tmp_path / front_intent.FILE).read_text())["intents"][0]["ordered"] == intent.ordered


def test_530_neighbouring_states_get_a_move_and_an_old_dll_a_redeployment(tmp_path):
    divisions = [div(1, 12), div(2, 12)]
    t = Transport(version=3)
    desk, _, _ = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "pull_back", "state": 1, "to_state": 2})
    desk.tick()
    sent = [decode(m) for m in t.sent]
    assert [s["ctor"] for s in sent] == [MOVE_RVA, MOVE_RVA] and {s["wire"] for s in sent} == {3}
    assert {s["province"] for s in sent} == {20}    # nobody stands in 2: its first land province
    old = Transport(version=2)
    desk2, _, _ = make_desk(tmp_path / "old", divisions, transport=old)
    desk2.call({"action": "pull_back", "state": 1, "to_state": 2})
    desk2.tick()
    sent = [decode(m) for m in old.sent]
    assert [s["ctor"] for s in sent] == [REDEPLOY_RVA] * 2 and {s["wire"] for s in sent} == {2}
    assert "recipe v2" in rows(tmp_path / "old", "posted")[0]["text"]


def test_530_ten_an_hour_and_the_rest_in_later_hours(tmp_path):
    divisions = [div(n, 10 + n % 3, org=n) for n in range(1, 26)]
    t = Transport()
    desk, _, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 25})
    desk.tick()
    assert len(t.sent) == 10
    desk.tick()
    desk.tick()                                     # the same hour again: nothing more
    assert len(t.sent) == 10
    deferred = rows(tmp_path, "deferred")
    assert len(deferred) == 1 and deferred[0]["waiting"] == 15 and deferred[0]["hour"] == 1000
    clock["hour"] = 1001
    desk.tick()
    assert len(t.sent) == 20
    clock["hour"] = 1002
    desk.tick()
    assert len(t.sent) == 25 and desk.book.at(1).status == "done"
    by_hour: dict[int, list[str]] = {}
    for r in rows(tmp_path, "posted"):
        by_hour.setdefault(r["hour"], []).append(r["division"])
    assert {h: len(v) for h, v in by_hour.items()} == {1000: 10, 1001: 10, 1002: 5}
    everyone = [d for v in by_hour.values() for d in v]
    assert len(everyone) == len(set(everyone)) == 25           # each division ordered once
    assert [r["hour"] for r in rows(tmp_path, "deferred")] == [1000, 1001]


def test_530_the_country_cap_is_shared_by_every_intent(tmp_path):
    divisions = [div(n, 10) for n in range(1, 9)] + [div(n, 20) for n in range(11, 19)]
    t = Transport()
    desk, _, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 8})
    desk.call({"action": "move", "state": 2, "to_state": 4, "divisions": 8})
    desk.tick()
    assert len(t.sent) == 10                        # 8 for the first, 2 for the second
    clock["hour"] += 1
    desk.tick()
    assert len(t.sent) == 16


def test_530_one_order_per_division_per_hour():
    budget = tactical.HourBudget(10)
    assert budget.refusal(5, "1:51") is None
    budget.spend(5, "1:51")
    assert "already has an order this hour" in budget.refusal(5, "1:51")
    assert budget.refusal(5, "2:51") is None and budget.left(5) == 9
    assert budget.refusal(6, "1:51") is None        # the next hour
    for n in range(10):
        budget.spend(6, f"{n}:51")
    assert "10 unit orders already given this hour" in budget.refusal(6, "99:51")
    # a reading a little behind (a stale log tail, a date without its hour) is the same hour still
    assert "10 unit orders already given this hour" in budget.refusal(4, "99:51")
    assert "already has an order this hour" in budget.refusal(6 - 23, "3:51")
    assert budget.at(5) == 6
    assert budget.refusal(6 - 49, "99:51") is None  # far behind: a reload, a new hour
    assert budget.hour == 6 - 49 and budget.left(6 - 49) == 10


def test_530_the_controller_cannot_build_a_pause_or_speed_command(tmp_path):
    assert set(tactical.COMMANDS.values()) == {"CStrategicRedeploymentCommand", "CMoveCommand"}
    assert set(tactical.COMMANDS.values()) == set(decisions.FRONT_COMMAND_CLASSES)
    t = Transport()
    send = route(t)
    for bad in ({"name": "CPauseGame", "arguments": {}},
                {"name": "unit_order", "arguments": {"division": "1:51", "province": 3, "kind": "pause"}},
                {"name": "unit_order", "arguments": {"division": "1", "province": 3, "kind": "move"}},
                {"name": "set_game_speed", "arguments": {"speed": 0}}):
        got = send(bad)
        assert got.channel == "plan" and not got.ok
    assert t.sent == []
    with pytest.raises(ValueError):
        tactical.recipe(tactical.UnitOrder("1:51", 3, "pause"), allow_static=True)
    # and a whole busy run posts only the two unit commands
    divisions = [div(n, 10 + n % 3) for n in range(1, 31)]
    desk, _, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 30})
    desk.call({"action": "pull_back", "state": 2, "to_state": 1})
    for _ in range(5):
        desk.tick()
        clock["hour"] += 1
    ctors = {decode(m)["ctor"] for m in t.sent}
    # 30, not 40: the pull back leaves alone the ten at the border the move already ordered
    assert len(t.sent) == 30 and ctors <= {REDEPLOY_RVA, MOVE_RVA} and PAUSE_RVA not in ctors
    assert len({decode(m)["unit_id"] for m in t.sent}) == 30


def test_530_the_engines_refusal_is_recorded_as_the_engines_and_not_retried_that_hour(tmp_path):
    divisions = [div(1, 10, org=90)]
    t = Transport()
    t.guard = {1}
    desk, _, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    desk.tick()
    assert [decode(m)["unit_id"] for m in t.sent] == [1]
    refused = rows(tmp_path, "refused by the game")
    assert len(refused) == 1 and refused[0]["division"] == "1:51"
    assert "the game's own check refused it" in refused[0]["text"]
    assert desk.book.at(1).ordered == []            # a refused order is not counted as given
    desk.tick()
    assert len(t.sent) == 1                         # not asked again in the same hour
    clock["hour"] += 1
    t.guard = set()
    desk.tick()
    assert [decode(m)["unit_id"] for m in t.sent] == [1, 1]
    assert desk.book.at(1).ordered == ["1:51"]


def test_530_without_a_dll_a_confirmed_layout_or_a_save_the_mod_route_carries_it(tmp_path):
    divisions = [div(n, 10) for n in range(1, 5)]
    move = {"action": "move", "state": 1, "to_state": 3, "divisions": 2}
    # no DLL
    desk, posted, _ = make_desk(tmp_path / "a", divisions)
    ok, text = desk.call(move)
    assert flags(posted) == [(1, "thin"), (3, "reinforce")]
    assert "No direct unit orders (the command DLL is not attached)" in text
    assert desk.tick() == []
    assert rows(tmp_path / "a", "intent")[0]["route"] == "mod"
    # no save read yet
    t = Transport()
    desk, posted, _ = make_desk(tmp_path / "b", None, transport=t)
    ok, text = desk.call(move)
    # #639: it waits for a save (bounded), then the mod route carries it with the reason logged
    assert flags(posted) == [(1, "thin"), (3, "reinforce")] and "wait for a save" in text
    assert desk.tick() == [] and t.sent == []
    assert desk.tick(1000 + front_intent.WAIT_HOURS + 1) == [] and t.sent == []
    assert desk.book.at(1).route == "mod" and "for a save" in rows(tmp_path / "b", "intent")[-1]["route_why"]
    # a layout only read off the executable (status static): refused unless the rig says so
    unproven = copy.deepcopy(LAYOUTS)
    for name in tactical.COMMANDS.values():
        unproven["commands"][name]["status"] = "static"
    t = Transport()
    desk, posted, _ = make_desk(tmp_path / "c", divisions, transport=t, allow_static=False,
                                layouts=unproven)
    ok, text = desk.call(move)
    # the route says so when the intent is given (#540): the mod route from the start
    assert flags(posted) == [(1, "thin"), (3, "reinforce")] and "No direct unit orders" in text
    assert desk.tick() == [] and t.sent == []
    intent = desk.book.at(1)
    assert intent.route == "mod" and "not confirmed in the rig" in intent.route_why
    assert "not confirmed in the rig" in rows(tmp_path / "c", "intent")[0]["route_why"]
    assert desk.tick(2000) == []                    # it stays on the mod route
    # the rig has confirmed both unit commands (2026-12-25): the shipped layouts post with no flag
    t = Transport()
    desk, posted, _ = make_desk(tmp_path / "e", divisions, transport=t, allow_static=False)
    desk.call(move)
    assert [r["what"] for r in desk.tick()].count("posted") == 2 and len(t.sent) == 2
    assert desk.book.at(1).route == "command"
    # a DLL whose signatures did not match: the same fallback
    t = Transport(matched=False)
    desk, posted, _ = make_desk(tmp_path / "d", divisions, transport=t)
    desk.call(move)
    assert desk.tick() == [] and t.sent == []
    assert desk.book.at(1).route == "mod" and "not ready" in desk.book.at(1).route_why


def test_530_outcomes_count_arrived_on_the_way_and_sent_back():
    layer = Layer()
    intent = front_intent.Intent("i1", "move", 1, 3, 4, ordered=["1:51", "2:51", "3:51", "4:51"],
                                 source=["1:51", "2:51", "3:51", "4:51"])
    later = [div(1, 31), div(2, 21), div(3, 11), div(9, 10)]          # 4 is gone
    assert tactical.outcomes(intent, later, layer) == {
        "ordered": 4, "arrived": 1, "on_the_way": 1, "sent_back": 1, "gone": 1,
        "within_2": 2}                      # #923: the arrived one and one within 2 provinces
    desk_text = front_intent.FrontDesk("GER", None, deliver=lambda o: None)
    desk_text.book.intents = [intent]
    intent.route = "command"
    assert "4 of 4 ordered (1 arrived, 1 on the way, 1 back at the source)" in desk_text.listing(later, layer)


def test_530_the_front_named_by_the_enemy_state_takes_the_divisions_facing_it():
    layer = Layer()
    divisions = [div(1, 12), div(2, 11), div(3, 30)]
    # nobody of ours stands in state 2: the divisions in the provinces next to it are its front
    assert [d.key for d in tactical.standing_at(divisions, 2, layer)] == ["1:51", "3:51"]
    assert [d.key for d in tactical.standing_at(divisions, 1, layer)] == ["1:51", "2:51"]
    assert tactical.touching(layer, 1, 2) and not tactical.touching(layer, 1, 3)
    assert tactical.destination(divisions, 4, layer) == 41         # 40 is sea


# --- wiring ---------------------------------------------------------------------------------------

def test_530_routes_for_carries_the_fronts_kind():
    def mod(order):
        return order

    def command(order):
        return order

    assert decisions.routes_for(mod)["fronts"] is mod
    routes = decisions.routes_for(mod, command, use_command=["fronts"])
    assert routes["fronts"] is command and routes["focus"] is mod
    with pytest.raises(decisions.DecisionError):
        decisions.routes_for(mod, None, use_command=["fronts"])
    assert front_intent.FrontDesk.from_routes("GER", None, routes, mod).controller.available()
    assert not front_intent.FrontDesk.from_routes(
        "GER", None, decisions.routes_for(mod), mod).controller.available()


def test_530_the_tool_host_offers_front_intent_with_the_live_channel(tmp_path):
    names = [s.name for s in tools.order_specs("GER", live=True)]
    assert "front_intent" in names
    assert "front_intent" not in [s.name for s in tools.order_specs("GER", live=False)]
    host = tools.ToolHost("GER", lambda tag, order: {"accepted": True, "pp_cost": 0, "lines": []})
    out = host.call("front_intent", {"action": "hold", "state": 1})
    assert out.is_error and "needs the live channel" in out.text
    desk, posted, _ = make_desk(tmp_path, None)
    host.fronts = desk
    out = host.call("front_intent", {"action": "pull_back", "state": 205})
    assert not out.is_error and "pull the divisions back from state 205" in out.text
    assert flags(posted) == [(205, "withdraw")]
    out = host.call("front_intent", {"action": "move", "state": 1})
    assert out.is_error and "front_intent refused" in out.text
    out = host.call("front_intent", {"action": "hold", "state": "one"})
    assert out.is_error and "Expected: front_intent" in out.text      # the schema's shape
    assert host.staged == {}                        # an intent is not a plan rule


# --- found in review ------------------------------------------------------------------------------

def test_530_an_hour_reading_that_flaps_does_not_open_a_second_budget(tmp_path):
    divisions = [div(n, 10 + n % 3) for n in range(1, 41)]
    t = Transport()
    desk, _, _ = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 40})
    # game.log's tail without a stamp once read as the day's midnight: 1000, 984, 1000, ...
    for hour in (1000, 984, 1000, 984, 1000):
        desk.tick(hour)
    assert len(t.sent) == 10
    assert {r["hour"] for r in rows(tmp_path, "posted")} == {1000}
    for _ in range(5):                              # an unknown hour posts nothing, and says so once
        desk.controller.tick(None, desk.book.intents)
    assert len(t.sent) == 10 and len(rows(tmp_path, "skipped")) == 1
    desk.tick(1001)
    assert len(t.sent) == 20


def test_530_a_restart_inside_the_hour_keeps_the_budget_and_the_orders_given(tmp_path):
    divisions = [div(n, 10 + n % 3) for n in range(1, 31)]
    t = Transport()
    desk, _, _ = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 30})
    desk.tick()
    first = [decode(m)["unit_id"] for m in t.sent]
    again, _, _ = make_desk(tmp_path, divisions, transport=t)       # the process restarted
    assert again.controller.budget.left(1000) == 0
    again.tick()
    assert len(t.sent) == 10                        # the same hour: nothing more
    again.tick(1001)
    second = [decode(m)["unit_id"] for m in t.sent[10:]]
    assert len(second) == 10 and not set(first) & set(second)
    # the book is saved after every post, not after the pass: a crash mid-pass forgets none
    saves = []
    desk3, _, _ = make_desk(tmp_path / "x", divisions[:3], transport=Transport())
    desk3.call({"action": "move", "state": 1, "to_state": 3, "divisions": 3})
    desk3.controller.saved = lambda: saves.append(len(desk3.book.at(1).ordered))
    desk3.tick()
    assert saves[:3] == [1, 2, 3]


def test_530_only_the_divisions_at_the_source_when_the_intent_was_given_are_ordered(tmp_path):
    here = [div(1, 20), div(2, 21)]
    neighbours = [div(7, 12), div(8, 12), div(5, 30), div(6, 30)]
    live = list(here + neighbours)
    t = Transport()
    t.guard = {2}                                   # the game refuses one of the two
    desk, _, clock = make_desk(tmp_path, None, transport=t)
    desk.controller.divisions = lambda: live
    ok, text = desk.call({"action": "move", "state": 2, "to_state": 4, "divisions": 5})
    assert "2 division(s) of yours stand there; 2 are ordered" in text
    desk.tick()
    assert sorted(decode(m)["unit_id"] for m in t.sent) == [1, 2]
    # a later save: state 2 is empty and one order is still owed. The neighbours' divisions are
    # not taken in its place
    live[:] = [div(1, 41), div(2, 41), *neighbours]
    for _ in range(5):
        clock["hour"] += 1
        desk.tick()
    assert {decode(m)["unit_id"] for m in t.sent} == {1, 2}
    intent = desk.book.at(2)
    assert intent.status == "done" and intent.ordered == ["1:51"]
    # an intent on a state nobody stands in or next to has nothing to order: the mod route
    desk2, posted, _ = make_desk(tmp_path / "b", [div(1, 10)], transport=Transport())
    ok, text = desk2.call({"action": "move", "state": 4, "to_state": 1, "divisions": 2})
    assert "no division of yours stands at state 4" in text and flags(posted)[0] == (4, "thin")


def test_530_a_pull_back_of_everything_finishes(tmp_path):
    live = [div(1, 20, org=30), div(2, 21, org=80), div(9, 30)]
    t = Transport()
    desk, _, clock = make_desk(tmp_path, None, transport=t)
    desk.controller.divisions = lambda: live
    desk.call({"action": "pull_back", "state": 2, "to_state": 3})
    out = desk.tick()
    assert [decode(m)["unit_id"] for m in t.sent] == [1, 2]         # the weakest first
    assert [r["what"] for r in out] == ["posted", "posted", "done"]
    live[:] = [div(1, 30), div(2, 30), div(9, 30)]                  # they arrived next door
    clock["hour"] += 1
    assert desk.tick() == [] and len(t.sent) == 2
    assert "2 of 2 ordered, no more to give (2 arrived" in desk.listing(live, Layer())


def test_530_a_division_the_game_keeps_refusing_is_given_up_and_starves_nobody(tmp_path):
    divisions = [div(n, 10, org=n) for n in range(1, 14)]
    t = Transport()
    t.guard = {11, 12, 13}                          # the three strongest
    desk, _, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 3})
    for _ in range(6):
        desk.tick()
        clock["hour"] += 1
    asked = [decode(m)["unit_id"] for m in t.sent]
    # refused once, they go behind the ones not tried: the next three are ordered in hour two
    assert asked == [13, 12, 11, 10, 9, 8]
    intent = desk.book.at(1)
    assert intent.ordered == ["10:51", "9:51", "8:51"] and intent.status == "done"
    # when nothing else is left a refused division is asked MAX_TRIES times, then given up
    t2 = Transport()
    t2.guard = {1}
    desk2, _, clock2 = make_desk(tmp_path / "b", [div(1, 10)], transport=t2)
    desk2.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    for _ in range(8):
        desk2.tick()
        clock2["hour"] += 1
    assert len(t2.sent) == tactical.MAX_TRIES
    done = rows(tmp_path / "b", "done")
    assert len(done) == 1 and done[0]["short"] == 1 and desk2.book.at(1).status == "done"


def test_530_a_post_with_no_ack_is_not_sent_twice(tmp_path):
    class Silent(Transport):
        def acks(self):
            return []

    t = Silent()
    desk, _, clock = make_desk(tmp_path, [div(1, 10), div(2, 10)], transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 2})
    for _ in range(3):
        desk.tick()
        clock["hour"] += 1
    assert [decode(m)["unit_id"] for m in t.sent] == [1, 2]         # the game may have run them
    assert [r["what"] for r in rows(tmp_path) if "division" in r] == ["posted, no ack"] * 2


def test_530_the_same_intent_again_changes_nothing(tmp_path):
    divisions = [div(n, 10, org=n) for n in range(1, 13)]
    t = Transport()
    desk, posted, clock = make_desk(tmp_path, divisions, transport=t)
    move = {"action": "move", "state": 1, "to_state": 3, "divisions": 3}
    for _ in range(3):
        ok, text = desk.call(move)
        desk.tick()
        clock["hour"] += 1
    assert "already stands (i1); nothing changed" in text
    assert [decode(m)["unit_id"] for m in t.sent] == [12, 11, 10]
    assert flags(posted) == [(1, "thin"), (3, "reinforce")]
    assert [i.id for i in desk.book.intents] == ["i1"]
    desk.call({**move, "divisions": 4})             # a different count is a new intent
    assert [i.id for i in desk.book.intents] == ["i2"]


def test_530_clearing_or_replacing_an_intent_clears_the_flags_it_left_elsewhere(tmp_path):
    desk, posted, _ = make_desk(tmp_path, None)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 2})
    desk.call({"action": "clear", "state": 1})
    assert flags(posted) == [(1, "thin"), (3, "reinforce"), (1, "clear"), (3, "clear")]
    # replaced by a hold: the reinforce at 3 goes, the hold takes state 1
    del posted[:]
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 2})
    desk.call({"action": "hold", "state": 1})
    assert flags(posted) == [(1, "thin"), (3, "reinforce"), (1, "hold"), (3, "clear")]
    # a posture the plan or another intent has put at 3 since is not cleared with it
    desk2, posted2, _ = make_desk(tmp_path / "b", None)
    desk2.call({"action": "move", "state": 1, "to_state": 3, "divisions": 2})
    desk2.call({"action": "attack", "state": 3})
    desk2.call({"action": "clear", "state": 1})
    assert flags(posted2) == [(1, "thin"), (3, "reinforce"), (3, "attack"), (1, "clear")]
    # a pull back replaced by a command-route move: the move's thin takes the withdraw's place
    t = Transport()
    desk3, posted3, _ = make_desk(tmp_path / "c", [div(1, 10)], transport=t)
    desk3.call({"action": "pull_back", "state": 1})
    desk3.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    assert flags(posted3) == [(1, "withdraw"), (1, "thin"), (3, "reinforce")]


def test_530_an_order_the_delivery_sends_to_the_plan_is_reported_as_not_in_force(tmp_path):
    def deliver(order):
        return Delivered("plan", True, text="set_front_order goes into the plan: ack ok=0")

    desk = front_intent.FrontDesk("GER", tmp_path, deliver=deliver)
    ok, text = desk.call({"action": "pull_back", "state": 205})
    assert ok and "set_front_order state 205 withdraw: NOT in force" in text
    assert "in a rule" in text
    assert desk.book.at(205).posts[0]["ok"] is False


def test_530_a_route_that_goes_down_mid_intent_is_logged_once_and_falls_back(tmp_path):
    divisions = [div(n, 10) for n in range(1, 21)]
    t = Transport()
    desk, posted, clock = make_desk(tmp_path, divisions, transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 20})
    desk.tick()
    assert len(t.sent) == 10
    t.matched = False                               # the game was relaunched without the DLL
    clock["hour"] += 1
    for _ in range(50):
        desk.tick()
    assert len(rows(tmp_path, "skipped")) == 1 and len(t.sent) == 10
    intent = desk.book.at(1)
    assert intent.route == "mod" and len(intent.ordered) == 10
    assert flags(posted) == [(1, "thin"), (3, "reinforce")]         # posted once, not again
    assert "10 of 20 ordered" in desk.listing() and "by steering the game's AI" in desk.listing()


def _bare_responder(tmp_path, plan=None, log_text=None):
    """A Responder with only what the front wiring reads (as test_349_review builds them)."""
    from hoi4_harness.responder import Responder

    r = Responder.__new__(Responder)
    r.tag, r.run_dir, r.plan = "GER", tmp_path, plan or {"rules": []}
    r.sight = None
    log = None
    if log_text is not None:
        log = tmp_path / "game.log"
        log.write_text(log_text, encoding="utf-8")
    r.news = SimpleNamespace(path=log, date="1941-06-22")
    r._log = lambda text: None
    return r


def test_530_the_responder_reads_the_hour_the_plan_and_a_fresh_save_only(tmp_path):
    from hoi4_harness import watch

    plan = {"rules": [{"id": "a", "do": [
        {"name": "set_front_order", "arguments": {"state": "64", "order": "push"}},
        {"name": "set_front_order", "arguments": {"state": 65, "order": "clear"}},
        {"name": "set_front_order", "arguments": {"state": "Moselland", "order": "hold"}},
        {"name": "steer_production", "arguments": {"id": "infantry"}}]}]}
    r = _bare_responder(tmp_path, plan, "[12:00:01][1941.6.22.14] LLMB|v5|tick\n")
    assert r._front_standing() == {"64": "push"}
    assert r._front_now()[1] == watch.game_hour("1941.6.22.14")
    # a log whose tail has no stamp: the hour is unknown, not the day's midnight
    (tmp_path / "game.log").write_text("no stamp here\n" * 10, encoding="utf-8")
    assert r._front_now()[1] is None
    assert r._own_divisions() is None and r._map_layer() is None    # no sight
    (tmp_path / "game.log").write_text("[12:00:01][1941.6.22.14] x\n", encoding="utf-8")
    pic = SimpleNamespace(date="1941-06-20", own=[div(1, 10)])
    own = SimpleNamespace(observer=SimpleNamespace(picture=lambda state: pic), _state=lambda: None,
                          layer="LAYER")
    r.sight = SimpleNamespace(own=own)
    assert [d.key for d in r._own_divisions()] == ["1:51"] and r._map_layer() == "LAYER"
    pic.date = "1941-06-01"                         # three weeks behind the game: not acted on
    assert r._own_divisions() is None


def test_530_the_responder_ticks_the_controller_only_while_orders_are_owed(tmp_path):
    r = _bare_responder(tmp_path, log_text="[12:00:01][1941.6.22.14] x\n")
    assert r.fronts_tick() is None                  # built without the desk: no error, no thread
    t = Transport()
    divisions = [div(1, 10), div(2, 10)]
    r.fronts = front_intent.FrontDesk(
        "GER", tmp_path, deliver=lambda order: Delivered("live", True), command=route(t),
        divisions=lambda: divisions, layer=Layer(), standing=r._front_standing, now=r._front_now)
    assert r.fronts_tick() is None                  # no intent yet
    r.fronts.call({"action": "move", "state": 1, "to_state": 3, "divisions": 2})
    thread = r.fronts_tick()
    thread.join(10)
    assert len(t.sent) == 2 and r.fronts.book.at(1).status == "done"
    # #733: a finished move stays in its hold, so the desk still ticks; nothing more is posted
    hold = r.fronts_tick()
    hold.join(10)
    assert hold is not None and len(t.sent) == 2
    mod_only = _bare_responder(tmp_path / "m")
    mod_only.fronts = front_intent.FrontDesk("GER", tmp_path / "m", deliver=lambda o: None)
    assert mod_only.fronts_tick() is None           # no command route: never ticks
