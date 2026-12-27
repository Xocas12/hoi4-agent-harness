"""#540: play-ai's command route for the front intents, the mod steering beside every unit order,
and the evaluator that reads what became of a move from saves. Everything here runs against
fakes: a command DLL that acks, a recording mod route, divisions written by hand."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import baked, cmdchannel, decisions, front_intent, prodcmd
from hoi4_harness.baked import Delivered
from hoi4_harness.chat import ChatChannel
from hoi4_harness.chat_policy import Policy
from hoi4_harness.micro import move_eval, tactical
from test_530_front_intent import Layer, Transport, channel, decode, div, rows
from test_baked_chat import FakeChannel, FakeSession, World, quiet

MOVE = {"action": "move", "state": 1, "to_state": 3, "divisions": 3}


class Tape:
    """One list for both routes, so a test can say which went first."""

    def __init__(self, transport=None, refuse=()):
        self.events: list[tuple] = []
        self.transport = transport
        self.refuse = set(refuse)
        if transport is not None:
            send = transport.send

            def taped(message):
                self.events.append(("unit", decode(message)["unit_id"]))
                send(message)

            transport.send = taped

    def deliver(self, order):
        args = order["arguments"]
        self.events.append(("steer", args["state"], args["order"]))
        if args["order"] in self.refuse:
            return Delivered("plan", True, text="set_front_order goes into the plan: ack ok=0")
        return Delivered("live", True, text="ack")

    def steering(self):
        return [e[1:] for e in self.events if e[0] == "steer"]

    def units(self):
        return [e[1] for e in self.events if e[0] == "unit"]


def desk_for(tmp_path, divisions, tape, *, live=True, pair=True, why=None):
    """A FrontDesk as play-ai builds it: the command route over a link's ``channel()``."""
    t = tape.transport
    ch = channel(t) if t is not None else None
    route = tactical.command_route((lambda: ch) if live else (lambda: None), wait_s=0.0,
                                   why=why or (lambda: "no live game in the pid files"))
    return front_intent.FrontDesk(
        "GER", tmp_path, deliver=tape.deliver, command=route, divisions=lambda: divisions,
        layer=Layer(), now=lambda: ("1941.6.22.4", 1000), pair=pair)


def six():
    return [div(100 + n, 10 + n % 3, org=40 + n) for n in range(6)] + [div(200, 31)]


# --- the steering beside the unit orders ----------------------------------------------------------

def test_540_a_move_posts_thin_and_reinforce_before_its_first_unit_command(tmp_path):
    tape = Tape(Transport())
    desk = desk_for(tmp_path, six(), tape)
    ok, text = desk.call(MOVE)
    assert ok and "ordered directly" in text
    desk.tick()
    assert tape.events == [("steer", 1, "thin"), ("steer", 3, "reinforce"),
                           ("unit", 105), ("unit", 104), ("unit", 103)]
    intent = desk.book.at(1)
    assert intent.route == "command" and intent.paired is True
    row = rows(tmp_path, "intent")[0]
    assert row["paired"] is True and row["steering"] == [[1, "thin", True], [3, "reinforce", True]]


def test_540_a_pull_back_posts_withdraw_before_its_first_unit_command(tmp_path):
    tape = Tape(Transport())
    desk = desk_for(tmp_path, six(), tape)
    desk.call({"action": "pull_back", "state": 1, "to_state": 3, "divisions": 2})
    desk.tick()
    assert tape.events == [("steer", 1, "withdraw"), ("unit", 100), ("unit", 101)]


def test_540_control_unit_orders_alone_only_on_the_unpaired_arm(tmp_path):
    """The negative control: the same move with ``pair=False`` posts the unit commands and no
    steering, which is what every command-route move did before #540 at the source. The
    paired assertion above cannot pass against that."""
    tape = Tape(Transport())
    desk = desk_for(tmp_path, six(), tape, pair=False)
    desk.call(MOVE)
    desk.tick()
    assert tape.steering() == [] and tape.units() == [105, 104, 103]
    assert desk.book.at(1).paired is False and rows(tmp_path, "intent")[0]["paired"] is False
    # and the default is paired: nothing but the argument turns the steering off
    assert front_intent.FrontDesk("GER", None, deliver=tape.deliver).pair is True
    intent = front_intent.Intent("x", "move", 1, 3, 3)
    assert [o["arguments"]["order"] for o in front_intent.mod_orders(intent, {}, unit_orders=True)] == [
        "thin", "reinforce"]
    assert front_intent.mod_orders(intent, {}, unit_orders=True, pair=False) == []
    # the mod route alone always steers, paired or not: it is all that route has
    assert len(front_intent.mod_orders(intent, {}, unit_orders=False, pair=False)) == 2


def test_540_steering_not_taken_means_no_unit_command(tmp_path):
    tape = Tape(Transport(), refuse={"thin"})
    desk = desk_for(tmp_path, six(), tape)
    ok, text = desk.call(MOVE)
    assert ok and "No direct unit orders" in text and "thin at state 1" in text
    assert "set_front_order state 1 thin: NOT in force" in text
    for hour in (1000, 1001, 1002):
        assert desk.tick(hour) == []
    assert tape.units() == []
    intent = desk.book.at(1)
    assert intent.route == "mod" and "the steering was not taken (thin at state 1)" in intent.route_why
    row = rows(tmp_path, "intent")[0]
    assert row["route"] == "mod" and "steering was not taken" in row["route_why"]
    assert row["steering"] == [[1, "thin", False], [3, "reinforce", True]]


def test_540_a_posture_at_the_destination_counts_as_its_steering(tmp_path):
    tape = Tape(Transport())
    desk = desk_for(tmp_path, six(), tape)
    desk.standing = lambda: {"3": "push"}
    desk.call(MOVE)
    desk.tick()
    assert tape.steering() == [(1, "thin")] and len(tape.units()) == 3


def test_540_the_dll_not_in_the_game_is_the_mod_route_with_the_same_steering(tmp_path):
    tape = Tape(Transport())
    desk = desk_for(tmp_path, six(), tape, live=False)
    ok, text = desk.call(MOVE)
    assert ok and "No direct unit orders (the command DLL is not in the game" in text
    assert "no live game in the pid files" in text
    assert desk.tick() == [] and tape.units() == []
    assert tape.steering() == [(1, "thin"), (3, "reinforce")]
    assert "not in the game" in rows(tmp_path, "intent")[0]["route_why"]
    # no save: the same fallback, the same steering
    tape2 = Tape(Transport())
    desk2 = desk_for(tmp_path / "b", None, tape2)
    desk2.call(MOVE)
    assert tape2.steering() == [(1, "thin"), (3, "reinforce")] and tape2.units() == []
    desk2.tick(1000 + front_intent.WAIT_HOURS + 1)       # #639: after the wait for a save
    assert tape2.units() == [] and "for a save" in desk2.book.at(1).route_why


def test_540_a_link_that_attaches_later_serves_the_next_intent(tmp_path):
    tape = Tape(Transport())
    live = {"ch": None}
    route = tactical.command_route(lambda: live["ch"], wait_s=0.0)
    desk = front_intent.FrontDesk("GER", tmp_path, deliver=tape.deliver, command=route,
                                  divisions=six, layer=Layer(), now=lambda: (None, 1000))
    desk.call(MOVE)
    assert desk.book.at(1).route == "mod"
    live["ch"] = channel(tape.transport)             # the game settled, the DLL attached
    desk.call({**MOVE, "divisions": 2})
    desk.tick()
    assert desk.book.at(1).route == "command" and tape.units() == [105, 104]
    got = route({"name": "unit_order", "arguments": {"division": "1:51", "province": 31,
                                                     "kind": "redeploy"}})
    assert got.channel == "live" and got.ok


# --- play-ai's wiring -----------------------------------------------------------------------------

def _args(tmp_path, **kw):
    base = dict(command_route=None, command_dll=None, pid_files=[], live_save=None,
                live_channel=True, game_dir=str(tmp_path / "game"))
    return SimpleNamespace(**{**base, **kw})


def test_540_command_route_fronts_reaches_the_front_desk_only_with_a_dll_and_the_live_channel(
        tmp_path, monkeypatch):
    from hoi4_harness import cli

    monkeypatch.delenv(cmdchannel.ENV, raising=False)
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    said: list[str] = []

    def front(**kw):
        return cli._front_command(_args(tmp_path, **kw), "GER", tmp_path, tmp_path, said.append)

    assert front(command_dll=str(dll)) == (None, True)                 # not asked
    assert front(command_route="production", command_dll=str(dll)) == (None, True)
    assert said == []
    assert front(command_route="fronts") == (None, True)               # asked, no DLL
    assert "no command DLL" in said[-1] and "mod route" in said[-1]
    assert front(command_route="fronts", command_dll=str(dll), live_channel=False) == (None, True)
    assert "needs the live channel" in said[-1]
    route, pair = front(command_route="production,fronts", command_dll=str(dll))
    assert callable(route) and callable(route.why_not) and pair is True
    assert "beside the mod steering" in said[-1]
    # no game in the pid files: the route says why, and a desk given it stays on the mod route
    assert "not in the game" in route.why_not()
    assert route(tactical.as_order(tactical.UnitOrder("1:51", 31, tactical.REDEPLOY))).channel == "plan"
    # the control arm is its own word, and it is loud; both words together is the paired one
    route, pair = front(command_route="fronts-unpaired", command_dll=str(dll))
    assert callable(route) and pair is False and "WITHOUT the mod steering" in said[-1]
    assert front(command_route="fronts,fronts-unpaired", command_dll=str(dll))[1] is True


def test_540_production_still_builds_its_route_beside_fronts(tmp_path, monkeypatch):
    from hoi4_harness import cli

    monkeypatch.delenv(cmdchannel.ENV, raising=False)
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    delivery = SimpleNamespace(deliver=lambda order: Delivered("live", True))
    said: list[str] = []
    args = _args(tmp_path, command_route="production,fronts", command_dll=str(dll))
    got = cli._command_routes(args, "GER", delivery, None, tmp_path, tmp_path, said.append)
    assert isinstance(got["production"], prodcmd.ProductionRoute)
    assert got[decisions.FRONTS] is delivery.deliver        # the front desk's, not the decision desk's
    assert not any("fronts has no command route" in line for line in said)
    # one link for both: the clock, production and the fronts share the session's DLL
    route, _pair = cli._front_command(args, "GER", tmp_path, tmp_path, said.append)
    assert callable(route) and args._command_link.dll == dll
    only = _args(tmp_path, command_route="fronts", command_dll=str(dll))
    assert set(cli._command_routes(only, "GER", delivery, None, tmp_path, tmp_path,
                                   said.append).values()) == {delivery.deliver}


def test_540_the_parsers_and_the_session_carry_the_word(tmp_path):
    from hoi4_harness import cli

    parser = cli.build_parser()
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--command-route", "fronts"])
    assert args.command_route == "fronts"
    child = parser.parse_args(["baked", "--tag", "GER", "--game-dir", str(tmp_path),
                               "--command-route", "production,fronts-unpaired"])
    assert cli._asked_routes(child) == ["production", "fronts-unpaired"]     # the responder's flag
    assert set(cli.FRONT_ROUTES) == {"fronts", "fronts-unpaired", "fronts-nohold",   # #798
                                     "fronts-conc"}                                   # #923
    assert cli.FRONT_ROUTES["fronts"] is True and cli.FRONT_ROUTES["fronts-unpaired"] is False


def _live_responder(tmp_path, monkeypatch, tape, divisions, *, pair=True):
    """A real Responder with the live channel on and a front command route, as ``baked --chat``
    builds one for ``--command-route fronts``."""
    from hoi4_harness.responder import Responder

    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))
    sessions = {}

    def factory(role, system_file, cwd, schema, mcp_config):
        sessions[role] = FakeSession(role, quiet)
        return sessions[role]

    run_dir = tmp_path / "runs" / "ger"
    delivery = baked.Delivery("GER", None, enabled=False, run_dir=run_dir)
    delivery.deliver = tape.deliver
    ch = channel(tape.transport)
    r = Responder("GER", chat=ChatChannel(w.log, "GER", seen_path=run_dir / "seen.json"),
                  policy=Policy(run_dir, w.log), run_dir=run_dir, tree_dir=tmp_path / "world" / "GER",
                  plan={"rules": [], "summary": "hold"}, channel=FakeChannel(), mod_dir=None,
                  person="ENG", llm_tags=["GER"], delivery=delivery, session_factory=factory,
                  typing=w.typing, feed=w.feed, factions=w.factions, mcp=False, threaded=False,
                  live=True, front_command=tactical.command_route(lambda: ch, wait_s=0.0),
                  front_pair=pair)
    r.fronts.controller.divisions = lambda: divisions
    r.fronts.controller._layer = Layer()
    r.fronts.now = lambda: ("1941.6.22.4", 1000)
    return r


def test_540_the_responder_hands_the_route_and_the_pairing_to_its_desk(tmp_path, monkeypatch):
    from hoi4_harness import responder as R

    tape = Tape(Transport())
    r = _live_responder(tmp_path, monkeypatch, tape, six())
    assert r.fronts.controller.available() and r.fronts.pair is True
    assert r.plan_host.fronts is r.fronts
    # the rig states a move through the probe file: the desk's own call, steering first
    probe = r.run_dir / R.FRONT_PROBE_FILE
    probe.write_text(json.dumps({"id": "a1", "front_intent": MOVE}) + "\n"
                     + json.dumps({"id": "a2", "op": "set_speed"}) + "\n", encoding="utf-8")
    answers = r.front_probe()
    assert [a["ok"] for a in answers] == [True, False] and "not a front_intent row" in answers[1]["text"]
    thread = r.fronts_tick()
    thread.join(10)
    assert tape.events == [("steer", 1, "thin"), ("steer", 3, "reinforce"),
                           ("unit", 105), ("unit", 104), ("unit", 103)]
    out = [json.loads(x) for x in (r.run_dir / R.FRONT_PROBE_OUT).read_text().splitlines()]
    assert [o["id"] for o in out] == ["a1", "a2"] and "intent i1" in out[0]["text"]
    # nothing new: nothing stated; and a restart does not state the old rows again
    assert r.front_probe() == []
    again = _live_responder(tmp_path, monkeypatch, Tape(Transport()), six())
    assert again.front_probe() == [] and len(again.fronts.book.intents) == 1
    unpaired = _live_responder(tmp_path / "u", monkeypatch, Tape(Transport()), six(), pair=False)
    assert unpaired.fronts.pair is False


def test_540_the_probe_file_is_not_read_without_the_front_desk(tmp_path):
    from hoi4_harness import responder as R

    r = R.Responder.__new__(R.Responder)
    r.tag, r.run_dir, r.fronts = "GER", tmp_path, None
    (tmp_path / R.FRONT_PROBE_FILE).write_text(json.dumps({"front_intent": MOVE}) + "\n")
    assert r.front_probe() == [] and not (tmp_path / R.FRONT_PROBE_SEEN).exists()


# --- the evaluator --------------------------------------------------------------------------------

def _intent(**kw):
    base = dict(id="i1", action="move", state=1, to_state=3, divisions=4,
                ordered=["1:51", "2:51", "3:51", "4:51"], source=["1:51", "2:51", "3:51", "4:51", "5:51"],
                route="command", date="1941.6.22.4", hour=None,
                posts=[{"state": 1, "order": "thin", "ok": True},
                       {"state": 3, "order": "reinforce", "ok": True}])
    return front_intent.Intent(**{**base, **kw})


def _saves(day1, day14):
    start = [div(n, 10) for n in range(1, 6)] + [div(9, 31)]
    return [move_eval.Save("start.hoi4", "1941-06-22", start),
            move_eval.Save("day1.hoi4", "1941-06-23", day1),
            move_eval.Save("day14.hoi4", "1941-07-06", day14)]


def test_540_the_evaluator_reads_saves_and_reports_source_destination_and_outcomes():
    layer = Layer()
    on_the_way = [div(1, 21), div(2, 21), div(3, 21), div(4, 21), div(5, 10), div(9, 31)]
    held = [div(1, 31), div(2, 31), div(3, 30), div(4, 11), div(5, 10), div(9, 31)]
    # given out of order: the report sorts by the saves' dates
    saves = _saves(on_the_way, held)
    rep = move_eval.report([_intent(), _intent(id="i2", action="hold", state=2, to_state=None,
                                               ordered=[], posts=[])],
                           [saves[2], saves[0], saves[1]], layer, label="paired")
    assert [s["save"] for s in rep["saves"]] == ["start.hoi4", "day1.hoi4", "day14.hoi4"]
    assert [i["intent"] for i in rep["intents"]] == ["i1"]            # a posture moves nobody
    it = rep["intents"][0]
    assert it["paired"] and it["steering"] == ["thin@1", "reinforce@3"] and it["ordered"] == 4
    assert it["counted_from"] == "the intent"
    start, day1, day14 = it["readings"]
    assert (start["days"], day1["days"], day14["days"]) == (-0.2, 0.8, 13.8)
    assert (start["at_source"], start["at_destination"]) == (5, 1)
    assert (day1["at_source"], day1["at_destination"], day1["on_the_way"], day1["arrived"]) == (1, 1, 4, 0)
    assert (day14["at_source"], day14["at_destination"]) == (2, 4)
    assert {k: day14[k] for k in ("ordered", "arrived", "sent_back", "on_the_way", "gone")} == {
        "ordered": 4, "arrived": 3, "sent_back": 1, "on_the_way": 0, "gone": 0}
    assert (day14["at_source_change"], day14["at_destination_change"]) == (-3, 3)
    text = move_eval.render(rep)
    assert "| day14.hoi4 | 1941-07-06 | 13.8 | 2 (-3) | 4 (+3) | 3 | 0 | 1 | 0 |" in text
    assert "steering in force: thin@1, reinforce@3" in text


def test_540_the_evaluator_counts_a_mod_route_intent_and_an_intent_with_no_date():
    layer = Layer()
    later = [div(1, 10), div(2, 10), div(3, 31), div(9, 31)]
    intent = _intent(ordered=[], source=None, route="mod", route_why="no fresh save", date=None)
    rep = move_eval.report([intent], _saves(later, later)[:2], layer)
    it = rep["intents"][0]
    assert it["counted_from"] == "the first save" and [r["days"] for r in it["readings"]] == [0.0, 1.0]
    assert "arrived" not in it["readings"][1]                 # nothing was ordered: counts only
    assert (it["readings"][1]["at_source_change"], it["readings"][1]["at_destination_change"]) == (-3, 1)
    assert "mod route (no fresh save)" in move_eval.render(rep)


def test_540_compare_puts_the_paired_run_beside_the_unpaired_one():
    layer = Layer()
    moving = [div(1, 21), div(2, 21), div(3, 21), div(4, 21), div(5, 10), div(9, 31)]
    held = [div(1, 31), div(2, 31), div(3, 31), div(4, 31), div(5, 10), div(9, 31)]
    undone = [div(1, 10), div(2, 10), div(3, 11), div(4, 31), div(5, 10), div(9, 31)]
    on = move_eval.report([_intent()], _saves(moving, held), layer, label="paired")
    off = move_eval.report([_intent(id="i7", paired=False, posts=[])], _saves(moving, undone), layer,
                           label="unpaired")
    cmp = move_eval.compare(on, off)
    assert (cmp["a"], cmp["b"]) == ("paired", "unpaired") and cmp["unmatched"] == []
    last = cmp["intents"][0]["moments"][-1]
    assert (last["a"]["arrived"], last["a"]["sent_back"]) == (4, 0)
    assert (last["b"]["arrived"], last["b"]["sent_back"]) == (1, 3)
    assert cmp["intents"][0]["b"]["paired"] is False and cmp["intents"][0]["b"]["steering"] == []
    text = move_eval.render_compare(cmp)
    assert "| 13.8 | 4 / 4 | 0 | -4, +4 | 1 / 4 | 3 | -1, +1 |" in text
    assert "unpaired: 4 unit order(s), steering none (unpaired)" in text
    # a different move is not matched, and a reading two weeks apart is not paired with day 1
    other = move_eval.report([_intent(divisions=9)], _saves(moving, held)[:2], layer, label="other")
    cmp2 = move_eval.compare(on, other)
    assert cmp2["intents"] == [] and {u["run"] for u in cmp2["unmatched"]} == {"paired", "other"}
    short = move_eval.report([_intent()], _saves(moving, held)[:2], layer, label="short")
    assert move_eval.compare(on, short)["intents"][0]["moments"][-1]["b"] is None


def _script():
    path = Path(__file__).resolve().parents[1] / "scripts" / "front_move_eval.py"
    spec = importlib.util.spec_from_file_location("front_move_eval", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_540_the_script_reports_from_a_run_folder_and_compares_two(tmp_path):
    script = _script()
    layer = Layer()
    moving = [div(1, 21), div(2, 21), div(3, 21), div(4, 21), div(5, 10), div(9, 31)]
    held = [div(1, 31), div(2, 31), div(3, 31), div(4, 31), div(5, 10), div(9, 31)]
    by_name = {s.name: s for s in _saves(moving, held)}
    printed: list[str] = []
    for label in ("paired", "unpaired"):
        book = front_intent.Book(tmp_path / label)
        book.intents = [_intent(paired=label == "paired")]
        book.save()
        code = script.main(
            ["report", "--tag", "ger", "--game-dir", str(tmp_path), "--run-dir", str(tmp_path / label),
             "--save", "start.hoi4", "--save", "day14.hoi4", "--label", label,
             "--json", str(tmp_path / f"{label}.json")],
            out=printed.append, read=lambda path, tag, lay: by_name[path.name], layer_for=lambda d: layer)
        assert code == 0
    assert "| day14.hoi4 | 1941-07-06 | 13.8 | 1 (-4) | 5 (+4) | 4 | 0 | 0 | 0 |" in printed[0]
    code = script.main(["compare", str(tmp_path / "paired.json"), str(tmp_path / "unpaired.json"),
                        "--out", str(tmp_path / "cmp.md")], out=printed.append)
    assert code == 0 and "## Front moves: paired against unpaired" in (tmp_path / "cmp.md").read_text()
    # a run folder with no intents is said, not reported as an empty table
    assert script.main(["report", "--tag", "GER", "--game-dir", str(tmp_path), "--run-dir",
                        str(tmp_path / "none"), "--save", "a", "--save", "b"], out=printed.append) == 1
    assert "stated no front intent" in printed[-1]


def test_540_the_script_states_an_intent_through_the_probe_file(tmp_path):
    from hoi4_harness import responder as R

    script = _script()
    printed: list[str] = []

    def answer(_s):                                   # the responder's tick, between two polls
        row = json.loads((tmp_path / R.FRONT_PROBE_FILE).read_text().splitlines()[-1])
        assert row["front_intent"] == MOVE
        (tmp_path / R.FRONT_PROBE_OUT).write_text(
            json.dumps({"id": row["id"], "ok": True, "text": "intent i1: move"}) + "\n")

    assert script.state(tmp_path, dict(MOVE), 5.0, out=printed.append, sleep=answer) == 0
    assert printed == ["intent i1: move"]
    ticks = iter([0.0, 10.0])
    assert script.state(tmp_path, dict(MOVE), 5.0, out=printed.append, sleep=lambda s: None,
                        clock=lambda: next(ticks)) == 2
    assert "no answer within 5s" in printed[-1]
    assert script.main(["state", "--run-dir", str(tmp_path), "move", "state=1"], out=printed.append) == 1
    assert "move needs to_state" in printed[-1]
    assert len((tmp_path / R.FRONT_PROBE_FILE).read_text().splitlines()) == 2      # the bad one: not written


# --- found in review ------------------------------------------------------------------------------

def test_540_a_book_from_before_the_pairing_gets_its_steering_before_any_more_orders(tmp_path):
    # what the older code left: a command-route move with reinforce posted, no thin, no ``paired``
    book = front_intent.Book(tmp_path)
    old = front_intent.Intent("i1", "move", 1, 3, 3, route="command",
                              source=[d.key for d in six() if d.state == 1],
                              posts=[{"state": 3, "order": "reinforce", "channel": "live", "ok": True,
                                      "text": "ack"}])
    book.intents, book.serial = [old], 1
    book.save()
    raw = json.loads((tmp_path / front_intent.FILE).read_text())
    del raw["intents"][0]["paired"]
    (tmp_path / front_intent.FILE).write_text(json.dumps(raw))
    tape = Tape(Transport())
    desk = desk_for(tmp_path, six(), tape)
    desk.tick()
    assert tape.events == [("steer", 1, "thin"), ("unit", 105), ("unit", 104), ("unit", 103)]
    # the control arm's book, reopened by a session that pairs: the steering first, then the rest
    tape2 = Tape(Transport())
    unpaired = desk_for(tmp_path / "u", six(), tape2, pair=False)
    unpaired.controller.budget.per_hour = 1
    unpaired.call(MOVE)
    unpaired.tick()
    assert tape2.events == [("unit", 105)]
    tape3 = Tape(Transport())
    paired = desk_for(tmp_path / "u", six(), tape3)
    paired.tick(1001)
    assert tape3.events[:2] == [("steer", 1, "thin"), ("steer", 3, "reinforce")]
    assert tape3.units() == [104, 103] and paired.book.at(1).paired is True
    # and with the steering refused at that point, no more unit orders
    tape4 = Tape(Transport(), refuse={"thin"})
    (tmp_path / front_intent.FILE).write_text(json.dumps(raw))
    refused = desk_for(tmp_path, six(), tape4)
    assert refused.tick() == [] and tape4.units() == []
    assert refused.book.at(1).route == "mod" and rows(tmp_path, "intent")[-1]["route"] == "mod"


def test_540_steering_that_is_only_queued_holds_the_unit_orders_back(tmp_path):
    tape = Tape(Transport())
    tape.deliver = lambda order: Delivered("queued", True, text="waiting for the live channel")
    desk = desk_for(tmp_path, six(), tape)
    ok, text = desk.call(MOVE)
    # #639: it waits for the queued steering to go live instead of going to the mod route
    assert ok and "wait for its steering to go live" in text and "queued" in text
    assert desk.tick() == [] and tape.units() == []


def test_540_steering_replaced_under_a_standing_move_stops_its_unit_orders(tmp_path):
    divisions = [div(n, 10, org=n) for n in range(1, 7)] + [div(20, 20), div(30, 31)]
    tape = Tape(Transport())
    desk = desk_for(tmp_path, divisions, tape)
    desk.controller.budget.per_hour = 2
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 6})
    desk.call({"action": "move", "state": 2, "to_state": 3, "divisions": 1})
    desk.tick(1000)
    # the second move is replaced by a hold: the first move's reinforce at 3 is not cleared with it
    desk.call({"action": "hold", "state": 2})
    assert (3, "clear") not in tape.steering()
    desk.tick(1001)
    assert len(desk.book.at(1).ordered) == 4 and desk.book.at(1).route == "command"
    # the model clears the destination itself: its order stands, and the move gives no more
    ok, text = desk.call({"action": "clear", "state": 3})
    assert "gives no more unit orders" in text and tape.steering()[-1] == (3, "clear")
    before = len(tape.units())
    assert desk.tick(1002) == [] and len(tape.units()) == before
    intent = desk.book.at(1)
    assert intent.route == "mod" and "reinforce at state 3" in intent.route_why
    assert rows(tmp_path, "intent")[-1]["steering"][-1] == [3, "reinforce", False]


def test_540_an_ack_another_thread_read_first_is_still_this_orders_ack(tmp_path):
    t = Transport()
    t.guard = {7}
    ch = channel(t)
    post = ch.post

    def post_then_steal(recipe):                   # the clock's post_wait polls the same channel
        seq = post(recipe)
        assert ch.deliver()                        # ... and took the line before our ack() looked
        return seq

    ch.post = post_then_steal
    route = tactical.command_route(lambda: ch, wait_s=0.0)
    got = route(tactical.as_order(tactical.UnitOrder("7:51", 31, tactical.REDEPLOY)))
    assert got.guard and not got.pending and not got.ok
    got = route(tactical.as_order(tactical.UnitOrder("8:51", 31, tactical.REDEPLOY)))
    assert got.ok and not got.pending


def test_540_an_emptied_source_reads_zero_and_the_divisions_that_left_are_not_back():
    layer = Layer()
    intent = _intent(divisions=3, ordered=["1:51", "2:51", "3:51"], source=["1:51", "2:51", "3:51"])
    start = [div(1, 12), div(2, 12), div(3, 12), div(8, 21)]
    left = [div(1, 20), div(2, 20), div(3, 31), div(8, 21)]          # 20 borders state 1
    rep = move_eval.report([intent], [move_eval.Save("a", "1941-06-22", start),
                                      move_eval.Save("b", "1941-07-06", left)], layer)
    last = rep["intents"][0]["readings"][-1]
    assert (last["at_source"], last["at_destination"]) == (0, 1)
    assert (last["arrived"], last["sent_back"], last["on_the_way"]) == (1, 0, 2)
    # the reading the controller names a front by would have called the two in transit back
    assert tactical.outcomes(intent, left, layer)["sent_back"] == 2


def test_540_compare_never_pairs_the_baseline_with_a_later_reading_nor_uses_one_twice():
    def run(label, days):
        return {"label": label, "intents": [{
            "intent": "i1", "words": "w", "action": "move", "state": 1, "to_state": 3, "asked": 4,
            "ordered": 4, "route": "command", "paired": True, "steering": [],
            "readings": [{"save": f"d{d}", "date": None, "days": d, "at_source": 0,
                          "at_destination": 0, "at_source_change": 0, "at_destination_change": 0}
                         for d in days]}]}

    cmp = move_eval.compare(run("a", [0.0, 1.0, 14.0]), run("b", [1.9, 14.0, 15.5]))
    got = [(m["a"] and m["a"]["save"], m["b"] and m["b"]["save"]) for m in cmp["intents"][0]["moments"]]
    assert got == [("d0.0", None), ("d1.0", "d1.9"), ("d14.0", "d14.0"), (None, "d15.5")]
    assert "no reading" in move_eval.render_compare(cmp)


def test_540_a_probe_file_made_again_is_read_from_its_start(tmp_path, monkeypatch):
    from hoi4_harness import responder as R

    r = _live_responder(tmp_path, monkeypatch, Tape(Transport()), six())
    probe = r.run_dir / R.FRONT_PROBE_FILE
    probe.write_text(json.dumps({"id": "a", "front_intent": {"action": "hold", "state": 4}}) + "\n"
                     + json.dumps({"id": "b", "front_intent": {"action": "list"}}) + "\n")
    assert len(r.front_probe()) == 2
    probe.write_text(json.dumps({"id": "c", "front_intent": {"action": "list"}}) + "\n")
    assert [a["id"] for a in r.front_probe()] == ["c"]


def test_540_a_posture_put_at_the_destination_later_keeps_the_move_going(tmp_path):
    divisions = [div(n, 10, org=n) for n in range(1, 7)] + [div(30, 31)]
    tape = Tape(Transport())
    desk = desk_for(tmp_path, divisions, tape)
    desk.controller.budget.per_hour = 2
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 6})
    desk.tick(1000)
    ok, text = desk.call({"action": "attack", "state": 3})
    assert ok and "gives no more unit orders" not in text
    desk.tick(1001)
    assert desk.book.at(1).route == "command" and len(tape.units()) == 4
    # a thin on the destination does take the steering away
    desk.call({"action": "move", "state": 3, "to_state": 4, "divisions": 1})
    assert desk.book.at(1).route == "mod"


def test_540_a_source_named_by_the_enemy_state_is_read_the_same_way_later(tmp_path):
    layer = Layer()
    divisions = [div(1, 12), div(2, 12), div(9, 31)]       # nobody of ours in state 2: its front
    tape = Tape(Transport())
    desk = desk_for(tmp_path, divisions, tape)
    desk.call({"action": "move", "state": 2, "to_state": 3, "divisions": 2})
    desk.tick()
    intent = desk.book.at(2)
    assert intent.source_inside is False and len(intent.ordered) == 2
    # the same save read back: they have not moved, and the model is not told they are on the way
    assert "0 arrived, 0 on the way, 2 back at the source" in desk.listing(divisions, layer)
    rep = move_eval.report([intent], [move_eval.Save("a", "1941-06-22", divisions),
                                      move_eval.Save("b", "1941-06-23", divisions)], layer)
    assert [r["at_source"] for r in rep["intents"][0]["readings"]] == [2, 2]
    assert front_intent.Book(tmp_path).at(2).source_inside is False
