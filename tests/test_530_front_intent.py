"""Front intent (#530): the tool, its mod-route expansion, and the rate-limited tactical controller
posting unit commands through a fake command DLL."""

import json
import struct
from pathlib import Path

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


def route(transport, allow_static=True):
    return tactical.command_route(channel(transport), allow_static=allow_static, wait_s=0.0)


def make_desk(tmp_path, divisions, *, transport=None, allow_static=True, standing=None, hour=1000,
              per_hour=tactical.PER_HOUR, layer=None):
    """A FrontDesk over a recording mod route; with ``transport`` the command route too."""
    posted: list[dict] = []
    clock = {"hour": hour}

    def deliver(order):
        posted.append(order)
        return Delivered("live", True, text="ack")

    command = route(transport, allow_static) if transport is not None else None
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
    # with unit commands going out the source is not thinned by flag: the commands take exactly N
    assert [o["arguments"]["order"] for o in front_intent.mod_orders(intent, {}, unit_orders=True)] == [
        "reinforce"]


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
    assert flags(posted) == [(3, "reinforce")]      # the AI is told to want them there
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
    assert budget.refusal(4, "99:51") is None       # the clock went back (a reload): a new hour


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
    divisions = [div(1, 10, org=90), div(2, 10, org=80)]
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
    assert flags(posted) == [(1, "thin"), (3, "reinforce")] and "no save read yet" in text
    assert desk.tick() == [] and t.sent == []
    # the layouts are only read off the executable (status static): refused unless the rig says so
    assert LAYOUTS["commands"]["CStrategicRedeploymentCommand"]["status"] == "static"
    t = Transport()
    desk, posted, _ = make_desk(tmp_path / "c", divisions, transport=t, allow_static=False)
    ok, text = desk.call(move)
    assert flags(posted) == [(3, "reinforce")] and "ordered directly" in text
    out = desk.tick()
    assert t.sent == []
    assert [r["what"] for r in out] == ["skipped"] and "not confirmed in the rig" in out[0]["reason"]
    assert flags(posted) == [(3, "reinforce"), (1, "thin"), (3, "reinforce")]     # the fallback
    intent = desk.book.at(1)
    assert intent.route == "mod" and "not confirmed in the rig" in intent.route_why
    assert desk.tick(2000) == []                    # it stays on the mod route
    # a DLL whose signatures did not match: the same fallback
    t = Transport(matched=False)
    desk, posted, _ = make_desk(tmp_path / "d", divisions, transport=t)
    desk.call(move)
    assert "signatures did not match" in desk.tick()[0]["reason"] and t.sent == []


def test_530_outcomes_count_arrived_on_the_way_and_sent_back():
    layer = Layer()
    intent = front_intent.Intent("i1", "move", 1, 3, 4, ordered=["1:51", "2:51", "3:51", "4:51"])
    later = [div(1, 31), div(2, 21), div(3, 11), div(9, 10)]          # 4 is gone
    assert tactical.outcomes(intent, later, layer) == {
        "ordered": 4, "arrived": 1, "on_the_way": 1, "sent_back": 1, "gone": 1}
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
