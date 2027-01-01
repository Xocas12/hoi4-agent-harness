"""#639: a front intent whose steering is only queued waits for it to go live and then gives its
unit orders, and the controller names divisions from a fresh save it reads (and asks the game
for) itself. Fakes only: a recording mod route that queues, a command DLL that acks, saves
written by hand in a temporary folder."""

import json
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import cmdchannel, front_intent
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.baked import Delivered
from hoi4_harness.micro import own_units, tactical
from hoi4_harness.world import read_divisions
from test_530_front_intent import PAUSE_RVA, Layer, Transport, channel, decode, div, rows

MOVE = {"action": "move", "state": 1, "to_state": 3, "divisions": 3}


class Queue:
    """The mod route as the live queue answers during a planning turn's hold: every post is
    queued with an item id, and settles later when the test says so."""

    def __init__(self, live_now=False):
        self.posts: list[tuple] = []
        self.live_now = live_now
        self.n = 0

    def deliver(self, order):
        args = order["arguments"]
        self.n += 1
        self.posts.append((f"q{self.n}", args["state"], args["order"]))
        if self.live_now:
            return Delivered("live", True, text="ack")
        return Delivered("queued", True, text="set_front_order queued: game paused",
                         item=f"q{self.n}")

    def item(self, state, order):
        return next(i for i, s, o in reversed(self.posts) if (s, o) == (state, order))


def item(ident):
    return SimpleNamespace(id=ident)


def six():
    return [div(100 + n, 10 + n % 3, org=40 + n) for n in range(6)] + [div(200, 31)]


def desk_for(tmp_path, divisions, queue, transport, *, clock=None, hour=None, command=None):
    ch = channel(transport)
    route = command or tactical.command_route(lambda: ch, wait_s=0.0)
    hour = hour if hour is not None else {"h": 1000}
    desk = front_intent.FrontDesk(
        "GER", tmp_path, deliver=queue.deliver, command=route,
        divisions=(lambda: divisions) if not callable(divisions) else divisions,
        layer=Layer(), now=lambda: ("1941.6.22.4", hour["h"]))
    desk.clock = clock or (lambda: 0.0)          # the wall clock of the wait bound (#639)
    return desk, hour


def units(transport):
    return [decode(m)["unit_id"] for m in transport.sent]


# --- (a) deferred pairing --------------------------------------------------------------------------

def test_639_queued_steering_waits_then_gives_unit_orders_when_it_goes_live(tmp_path):
    q, t = Queue(), Transport()
    desk, hour = desk_for(tmp_path, six(), q, t)
    ok, text = desk.call(MOVE)
    assert ok and "wait for its steering to go live" in text and "No direct unit orders" not in text
    intent = desk.book.at(1)
    assert intent.route == "command" and intent.waiting == ["steering"]
    assert [p.get("item") for p in intent.posts] == ["q1", "q2"]
    assert "unit orders wait for its steering" in desk.listing()
    assert desk.tick() == [] and units(t) == []                   # still queued: nothing goes out
    # the queue's answers arrive on its own thread
    desk.on_settled(item(q.item(1, "thin")), Delivered("live", True, text="ack thin"))
    assert desk.tick() == [] and units(t) == []                   # the reinforce is still queued
    desk.on_settled(item(q.item(3, "reinforce")), Delivered("live", True, text="ack reinforce"))
    got = desk.tick()
    assert [r["what"] for r in got] == ["posted"] * 3 + ["done"] and units(t) == [105, 104, 103]
    changes = [r.get("change") for r in rows(tmp_path, "intent")]
    assert changes == ["given; waits for steering", "steering live: unit orders go out"]
    assert desk.book.at(1).waiting == [] and "3 of 3 ordered" in desk.listing()
    # kept across a restart: the book records the item ids and the waiting
    again = front_intent.Book(tmp_path)
    assert again.at(1).waiting == [] and again.at(1).posts[0]["channel"] == "live"


def test_639_a_waiting_intent_survives_a_restart_and_still_takes_the_queues_answer(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = desk_for(tmp_path, six(), q, t)
    desk.call(MOVE)
    desk2, _ = desk_for(tmp_path, six(), Queue(), t)              # a new process, the same book
    assert desk2.book.at(1).waiting == ["steering"]
    for ident in ("q1", "q2"):
        desk2.on_settled(item(ident), Delivered("live", True, text="ack"))
    desk2.tick()
    assert units(t) == [105, 104, 103]


def test_639_answers_the_listener_missed_are_read_from_the_delivery_log(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = desk_for(tmp_path, six(), q, t)
    desk.call(MOVE)
    # a restart: the queue settled both posts before the new desk's listener was registered
    lines = [{"ts": 1, "tag": "GER", "channel": "queued", "item": "q1", "ok": True},
             {"ts": 2, "tag": "GER", "channel": "dequeued", "item": "q1", "ok": True, "why": ""},
             {"ts": 3, "tag": "GER", "channel": "dequeued", "item": "q2", "ok": True, "why": ""}]
    (tmp_path / "deliver.jsonl").write_text("".join(json.dumps(r) + "\n" for r in lines))
    desk2, _ = desk_for(tmp_path, six(), Queue(), t)
    desk2.tick()
    assert units(t) == [105, 104, 103]
    # and a refusal found there sends it to the mod route
    q3, t3 = Queue(), Transport()
    desk3, _ = desk_for(tmp_path / "b", six(), q3, t3)
    desk3.call(MOVE)
    refused = {"channel": "dequeued", "item": "q1", "ok": False, "why": "the game's guard said no"}
    (tmp_path / "b" / "deliver.jsonl").write_text(json.dumps(refused) + "\n")
    desk3.tick()
    assert units(t3) == [] and "guard said no" in desk3.book.at(1).route_why


def test_639_steering_refused_in_the_queue_goes_to_the_mod_route(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = desk_for(tmp_path, six(), q, t)
    desk.call(MOVE)
    desk.on_settled(item("q1"), Delivered("plan", False, guard=True, text="the game's guard said no"))
    desk.on_settled(item("q2"), Delivered("live", True, text="ack"))
    assert desk.tick() == [] and units(t) == []
    intent = desk.book.at(1)
    assert intent.route == "mod" and intent.waiting == []
    assert "the steering was not taken (thin at state 1)" in intent.route_why
    assert "refused (the game's guard said no)" in intent.route_why
    row = rows(tmp_path, "intent")[-1]
    assert row["change"] == "to the mod route" and row["route"] == "mod"
    for hour in (1001, 1002):
        desk.tick(hour)
    assert units(t) == []


def test_639_steering_dropped_from_the_queue_goes_to_the_mod_route(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = desk_for(tmp_path, six(), q, t)
    desk.call(MOVE)
    desk.on_settled(item("q2"), Delivered("superseded", True, text="a newer order for state 3"))
    desk.tick()
    intent = desk.book.at(1)
    assert intent.route == "mod" and "reinforce at state 3" in intent.route_why
    assert "dropped from the live queue" in intent.route_why and units(t) == []


def test_639_steering_replaced_while_it_waits_goes_to_the_mod_route(tmp_path):
    q, t = Queue(), Transport()
    desk, _ = desk_for(tmp_path, six(), q, t)
    desk.call(MOVE)
    ok, text = desk.call({"action": "clear", "state": 3})
    assert "gives no more unit orders" in text
    intent = desk.book.at(1)
    assert intent.route == "mod" and intent.waiting == []
    desk.on_settled(item("q1"), Delivered("live", True, text="ack"))
    desk.on_settled(item("q2"), Delivered("live", True, text="ack"))
    desk.tick()
    assert units(t) == [] and desk.book.at(1).route == "mod"


def test_639_waiting_is_bounded_in_game_hours_and_in_wall_seconds(tmp_path):
    q, t = Queue(), Transport()
    desk, hour = desk_for(tmp_path / "h", six(), q, t)
    desk.call(MOVE)
    hour["h"] += front_intent.WAIT_HOURS
    desk.tick()
    assert desk.book.at(1).route == "command"                     # at the bound, still waiting
    hour["h"] += 1
    desk.tick()
    intent = desk.book.at(1)
    assert intent.route == "mod" and f"waited {front_intent.WAIT_HOURS + 1} game hour(s)" in intent.route_why
    assert "its steering to go live" in intent.route_why and units(t) == []
    # the game paused under a hold: the game hour does not move, the wall bound ends the wait
    wall = {"s": 0.0}
    desk2, _ = desk_for(tmp_path / "s", six(), Queue(), t, clock=lambda: wall["s"])
    desk2.call(MOVE)
    wall["s"] = front_intent.WAIT_S + 1
    desk2.tick()
    assert desk2.book.at(1).route == "mod" and "game hour(s) and" in desk2.book.at(1).route_why
    assert rows(tmp_path / "s", "intent")[-1]["change"] == "to the mod route"


def test_639_steering_that_goes_live_at_once_needs_no_wait(tmp_path):
    t = Transport()
    desk, _ = desk_for(tmp_path, six(), Queue(live_now=True), t)
    ok, text = desk.call(MOVE)
    assert "ordered directly" in text and desk.book.at(1).waiting == []
    desk.tick()
    assert units(t) == [105, 104, 103]


# --- (b) the division source -----------------------------------------------------------------------

def _division(ident, kind, province, org, nl="\n"):
    return (f"\t\t\tdivision={{{nl}\t\t\t\tid={{ id={ident} type={kind} }}{nl}"
            f"\t\t\t\tlocation={province}{nl}\t\t\t\tseed=7{nl}"
            f"\t\t\t\tid={{ id={ident} type={kind} }}{nl}"
            f"\t\t\t\tofficer={{{nl}\t\t\t\t\tlocation=999{nl}\t\t\t\t}}{nl}"
            f"\t\t\t\torganisation={org}{nl}\t\t\t}}{nl}")


def save_text(date, units_by_tag, head_nl="\r\n"):
    """A text save with the shape the game writes: a CRLF header (with the player's block), then
    LF lines, the countries indented by tabs."""
    head = (f"HOI4txt{head_nl}player=\"GER\"{head_nl}ideology=fascism{head_nl}"
            f"date=\"{date}\"{head_nl}player_countries={{{head_nl}\tGER={{{head_nl}"
            f"\t\tuser=\"someone\"{head_nl}\t\tcountry_leader=yes{head_nl}\t}}{head_nl}}}{head_nl}")
    body = "states={\n\t1={\n\t\towner=\"GER\"\n\t}\n}\ncountries={\n"
    for tag, divs in units_by_tag.items():
        body += f"\t{tag}={{\n\t\tcapital=1\n\t\tunits={{\n"
        body += "".join(_division(*d) for d in divs)
        body += "\t\t\tnavy={\n\t\t\t\tid={ id=9 type=51 }\n\t\t\t\tlocation=40\n\t\t\t}\n"
        body += "\t\t}\n\t\tpolitics={\n\t\t\tx=1\n\t\t}\n\t}\n"
    body += "}\nfaction={\n}\n"
    return head + body


GER_UNITS = [(100, 51, 10, 40.0), (101, 51, 11, 41.5), (105, 51, 10, 45.25), (200, 51, 31, 50.0)]
SOV_UNITS = [(300, 51, 20, 60.0)]


def write_save(folder: Path, name: str, date: str, *, age_s=30.0, units=None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(save_text(date, {"GER": units or GER_UNITS, "SOV": SOV_UNITS}).encode())
    when = time.time() - age_s
    os.utime(path, (when, when))
    return path


def test_639_the_units_read_finds_the_same_divisions_as_the_full_parse(tmp_path):
    path = write_save(tmp_path, "a.hoi4", "1941.6.22.4")
    date, got = own_units.read_units(path, "GER")
    assert date == "1941.6.22.4"
    assert [(u.key, u.province, u.organisation) for u in got] == [
        ("100:51", 10, 40.0), ("101:51", 11, 41.5), ("105:51", 10, 45.25), ("200:51", 31, 50.0)]
    full = read_divisions(sg.country_block(sg.read_text(path), "GER"), "GER", {}, None)
    assert {(d.key, d.province, d.organisation) for d in full} == {
        (u.key, u.province, u.organisation) for u in got}
    assert [u.key for u in own_units.read_units(path, "SOV")[1]] == ["300:51"]
    assert own_units.read_units(path, "ENG") is None              # no such country
    assert own_units.save_date(path) == "1941.6.22.4"
    # cut short inside the units block (still being written): not read
    data = path.read_bytes()
    cut = tmp_path / "cut.hoi4"
    cut.write_bytes(data[:data.index(b"\t\t\t\tid={ id=105")])
    assert own_units.read_units(cut, "GER") is None
    binary = tmp_path / "bin.hoi4"
    binary.write_bytes(b"HOI4bin" + bytes(64))
    assert own_units.read_units(binary, "GER") is None and own_units.save_date(binary) is None
    layer = Layer()
    assert [d.state for d in own_units.divisions(got, "GER", layer)] == [1, 1, 1, 3]


class Asks:
    def __init__(self, folder=None, date=None):
        self.n, self.folder, self.date = 0, folder, date

    def __call__(self):
        self.n += 1
        if self.folder is not None:            # the game writes autosave.hoi4 when asked
            write_save(self.folder, "autosave.hoi4", self.date, age_s=10.0)
        return self.n


def test_639_a_stale_save_on_disk_asks_the_game_for_one_and_the_next_call_reads_it(tmp_path):
    saves = tmp_path / "save games"
    write_save(saves, "old.hoi4", "1941.5.1.0", age_s=600)
    hour = {"h": None}
    from hoi4_harness.watch import game_hour

    hour["h"] = game_hour("1941.6.22.4")
    asks = Asks(saves, "1941.6.22.2")
    wall = {"t": 0.0}
    src = own_units.Source(saves, "GER", now=lambda: hour["h"], layer=Layer(), ask=asks,
                           clock=lambda: wall["t"], bound_s=5.0)
    assert src() is None and asks.n == 1 and "asked the game for an autosave" in src.why
    got = src()
    assert [d.key for d in got] == ["100:51", "101:51", "105:51", "200:51"]
    assert src.date == "1941.6.22.2" and "autosave.hoi4" in src.why and asks.n == 1
    # 240 game hours on, it is stale again: asked for again, at most once every ASK_EVERY_S
    hour["h"] += own_units.FRESH_HOURS + 1
    asks.folder = None
    assert src() is None and asks.n == 1 and "asked for 0 s ago" in src.why
    wall["t"] += own_units.ASK_EVERY_S + 1
    assert src() is None and src() is None and asks.n == 2


def test_639_a_save_still_being_written_or_of_another_game_is_not_taken(tmp_path):
    from hoi4_harness.watch import game_hour

    saves = tmp_path / "s"
    write_save(saves, "new.hoi4", "1941.6.22.0", age_s=0.0)        # written just now
    now = game_hour("1941.6.22.4")
    src = own_units.Source(saves, "GER", now=lambda: now, layer=Layer(), ask=None, bound_s=1.0)
    assert src() is None and "cannot ask the game" in src.why
    write_save(saves, "later.hoi4", "1944.1.1.0", age_s=60.0)      # another, later game
    write_save(saves, "new.hoi4", "1941.6.22.0", age_s=0.0)
    assert src() is None


def test_639_a_call_never_waits_longer_than_the_bound_and_a_later_one_takes_the_read(tmp_path):
    from hoi4_harness.watch import game_hour

    saves = tmp_path / "s"
    write_save(saves, "a.hoi4", "1941.6.22.0")
    gate = threading.Event()

    def slow(path, tag):
        gate.wait(5.0)
        return own_units.read_units(path, tag)

    now = game_hour("1941.6.22.4")
    src = own_units.Source(saves, "GER", now=lambda: now, layer=Layer(), ask=None, bound_s=0.05,
                           read=slow)
    started = time.monotonic()
    assert src() is None
    assert time.monotonic() - started < 1.0 and "still reading a.hoi4" in src.why
    gate.set()
    got = None
    for _ in range(100):
        got = src()
        if got is not None:
            break
    assert got is not None and len(got) == 4 and src.read_s is not None


def test_639_an_intent_with_no_fresh_save_waits_and_orders_once_the_asked_save_lands(tmp_path):
    from hoi4_harness.watch import game_hour

    saves = tmp_path / "save games"
    write_save(saves, "autosave.hoi4", "1941.3.1.0", age_s=900)
    t = Transport()
    ch = channel(t)
    asked = []
    route = tactical.command_route(lambda: ch, wait_s=0.0, saves=saves)
    route.save_now = lambda: asked.append(1)                      # the game's autosave, faked below
    hour = {"h": game_hour("1941.6.22.4")}
    desk, _ = desk_for(tmp_path / "run", None, Queue(live_now=True), t, hour=hour, command=route)
    assert isinstance(desk.source, own_units.Source)
    ok, text = desk.call(MOVE)
    intent = desk.book.at(1)
    assert intent.route == "command" and intent.waiting == ["save"] and asked == [1]
    assert "wait for a save at most 240 game hours old" in text and "asked the game" in text
    assert desk.tick() == [] and units(t) == []
    write_save(saves, "autosave.hoi4", "1941.6.22.3", age_s=5.0)  # the game wrote it
    got = desk.tick()
    assert [r["what"] for r in got].count("posted") == 3 and units(t) == [105, 101, 100]
    changes = [r.get("change") for r in rows(tmp_path / "run", "intent")]
    assert changes == ["given; waits for save",
                       "save read (3 division(s) at the source): unit orders go out"]
    assert rows(tmp_path / "run", "intent")[0]["waiting"] == ["save"]


def test_639_a_save_that_names_no_division_at_the_source_is_the_mod_route(tmp_path):
    from hoi4_harness.watch import game_hour

    saves = tmp_path / "save games"
    write_save(saves, "autosave.hoi4", "1941.6.22.0", units=[(200, 51, 31, 50.0)])
    t = Transport()
    route = tactical.command_route(lambda: channel(t), wait_s=0.0, saves=saves)
    route.save_now = lambda: None
    hour = {"h": game_hour("1941.6.22.4")}
    desk, _ = desk_for(tmp_path / "run", None, Queue(live_now=True), t, hour=hour, command=route)
    desk.call(MOVE)
    intent = desk.book.at(1)
    assert intent.route == "mod" and "the save of 1941.6.22.0" in intent.route_why


def test_639_save_now_posts_the_autosave_and_nothing_else(tmp_path, monkeypatch):
    from hoi4_harness import save_guard

    # what is posted, nobody playing (the put-back of a person's autosave: test_1090)
    monkeypatch.setitem(save_guard._CONFIG, "person", False)
    sent = []

    class Live:
        transport = None

        def post(self, recipe):
            sent.append(recipe.name)
            return 7

    route = tactical.command_route(lambda: Live(), wait_s=0.0, saves=tmp_path)
    assert route.saves == tmp_path and route.save_now() == 7
    assert sent == ["CAutosave"] and "CPauseGame" not in sent
    assert tactical.command_route(lambda: Live()).saves is None
    # #1455: with nobody playing, a save on its way is this request's too and nothing is posted
    assert route.save_now() == 0 and sent == ["CAutosave"]
    (tmp_path / "idle").mkdir()                  # a game with no save on its way and no DLL
    nothing = tactical.command_route(lambda: None, saves=tmp_path / "idle")
    try:
        nothing.save_now()
        raise AssertionError("posted with no DLL in the game")
    except cmdchannel.NotReady:
        pass


def test_639_the_session_gives_the_route_its_saves_folder_and_the_desk_its_queue_answers(
        tmp_path, monkeypatch):
    from hoi4_harness import cli
    from test_540_fronts_command_route import Tape, _args, _live_responder

    monkeypatch.delenv(cmdchannel.ENV, raising=False)
    dll = tmp_path / "llmb_cmd.dll"
    dll.write_bytes(b"MZ")
    route, _pair = cli._front_command(_args(tmp_path, command_route="fronts", command_dll=str(dll)),
                                      "GER", tmp_path, tmp_path, lambda line: None)
    assert route.saves == tmp_path / "save games" and callable(route.save_now)
    live_save = tmp_path / "x" / "game.hoi4"
    route, _pair = cli._front_command(_args(tmp_path / "b", command_route="fronts",
                                            command_dll=str(dll), live_save=str(live_save)),
                                      "GER", tmp_path, tmp_path, lambda line: None)
    assert route.saves == live_save.parent
    r = _live_responder(tmp_path / "r", monkeypatch, Tape(Transport()), six())
    assert r.fronts.on_settled in r.delivery.listeners


# --- (c) the caps hold after a wait -----------------------------------------------------------------

def test_639_after_the_wait_the_caps_hold_and_no_pause_is_ever_posted(tmp_path):
    divisions = [div(n, 10, org=n) for n in range(1, 26)] + [div(99, 31)]
    q, t = Queue(), Transport()
    desk, hour = desk_for(tmp_path, divisions, q, t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 25})
    for ident in ("q1", "q2"):
        desk.on_settled(item(ident), Delivered("live", True, text="ack"))
    per_hour = []
    for h in range(1000, 1004):
        hour["h"] = h
        before = len(t.sent)
        desk.tick()
        desk.tick()                                   # a second pass in the same hour adds nothing
        per_hour.append(len(t.sent) - before)
    assert per_hour == [10, 10, 5, 0]
    by_hour = {}
    for r in rows(tmp_path, "posted"):
        by_hour.setdefault(r["hour"], []).append(r["division"])
    assert all(len(v) == len(set(v)) <= tactical.PER_HOUR for v in by_hour.values())
    assert PAUSE_RVA not in {decode(m)["ctor"] for m in t.sent}
    assert len({decode(m)["unit_id"] for m in t.sent}) == 25
    assert json.loads((tmp_path / tactical.HourBudget.FILE).read_text())["count"] <= tactical.PER_HOUR
