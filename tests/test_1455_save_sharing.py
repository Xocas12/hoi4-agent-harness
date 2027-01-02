"""#1455: with nobody playing, the harness's save requests share the saves the game writes.

Each save stops the game while it is written. Four countries' wing and fleet orders asked for two
each (one read before the order, one after) and took three quarters of the wall time of a game
nobody played. Now a request takes the newest save when it was asked for after the moment the
request needs, and one save is asked for at a time, so the write a request waits for is never an
earlier one. Three of these tests call only what was there before the change and fail without it:
the read after an order was given another request's earlier save and said the order did not show.

#1557 changed what these tests said of the spacing and of an order's read-back: a request that can
wait asks no sooner than one gap after the last save and never while a hold has the game paused,
an order is placed by the newest save when that is new enough, and it is read back by the
standing pass (tests/test_1557_save_gap.py has the rest)."""

import contextlib
import os
import re
import weakref
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cmdchannel, deskcmd
from hoi4_harness import clock as game_clock
from hoi4_harness import save_guard as G
from test_1084_airnavy_route import save


class Game:
    """A made-up game and its clocks. A save is the picture of the moment it was asked for; the
    game writes one save after the other, ``write_s`` seconds each. ``todo``: ``(at, fn)``, what
    happens while a request waits."""

    def __init__(self, tmp_path, write_s=3.0):
        self.folder = tmp_path / "save games"
        self.folder.mkdir()
        self.auto = self.folder / "autosave.hoi4"
        self.t, self.write_s = 50_000.0, write_s
        self.asked: list[float] = []
        self.queue: list[tuple[float, str]] = []
        self.todo: list[tuple[float, object]] = []
        self.free, self.writes = 0.0, 0

    def wall(self) -> float:
        return self.t

    def mono(self) -> float:
        return self.t - 40_000.0

    def picture(self) -> str:
        return "HOI4txt\n"

    def post(self):
        """The game takes a save request: written once the ones before it are."""
        self.t += 0.01
        self.asked.append(self.t)
        self.free = max(self.t, self.free) + self.write_s
        # the moment it was asked for, on the save's second line (a save ends with its last brace)
        self.queue.append((self.free, self.picture().replace("\n", f"\nasked={self.t:.6f}\n", 1)))
        return True

    def _write(self, text: str) -> None:
        self.writes += 1
        self.auto.write_text(text, encoding="utf-8")
        ns = 1_700_000_000_000_000_000 + self.writes * 1_000_000_000
        os.utime(self.auto, ns=(ns, ns))

    def sleep(self, seconds) -> None:
        end = self.t + max(float(seconds), 0.001)
        while True:
            due = [(at, 0, i) for i, (at, _) in enumerate(self.queue) if at <= end]
            due += [(at, 1, i) for i, (at, _) in enumerate(self.todo) if at <= end]
            if not due:
                break
            at, kind, i = min(due)
            self.t = max(self.t, at)
            if kind == 0:
                self._write(self.queue.pop(i)[1])
            else:
                self.todo.pop(i)[1]()
        self.t = max(self.t, end)


def _asked(text: str) -> float:
    return float(re.search(r"asked=([0-9.]+)", text).group(1))


def asked_of(saved) -> float:
    """When the save a request was given was asked for."""
    return _asked(saved.path.read_text(encoding="utf-8"))


def ask(game, post=None, **kw):
    kw.setdefault("wait_s", 60.0)
    return G.guarded(post or game.post, autosave=game.auto, person=False, clock=game.mono,
                     sleep=game.sleep, **kw)


@contextlib.contextmanager
def acting(process):
    """What happens inside is done by another harness process of the same game."""
    mine, G._ME = G._ME, process
    try:
        yield process
    finally:
        G._ME = mine


def _made_up(monkeypatch, game):
    monkeypatch.delenv("HOI4_SAVE_EVERY_S", raising=False)
    monkeypatch.setitem(G._CONFIG, "person", False)
    for key in ("log", "holds"):                # what a responder of another test configured
        monkeypatch.setitem(G._CONFIG, key, None)
    monkeypatch.setattr(G, "_WALL", game.wall, raising=False)
    monkeypatch.setattr(G, "_MONO", game.mono, raising=False)
    if hasattr(G, "_Process"):
        monkeypatch.setattr(G, "_ME", G._Process())
    return game


@pytest.fixture
def game(tmp_path, monkeypatch):
    return _made_up(monkeypatch, Game(tmp_path))


# --- which save a request is given ---------------------------------------------------------------

def test_1455_a_request_is_never_given_a_save_asked_for_before_the_moment_it_needs(game):
    ask(game, wait=False)                       # another request's save, on its way
    game.sleep(2.0)
    moment = game.t                             # an order is acknowledged now
    saved = ask(game)                           # its read-back
    assert asked_of(saved) > moment, "the read was given the save asked for before the order"
    assert len(game.asked) == 2


def test_1455_a_request_takes_a_save_another_process_asked_for_after_the_moment_it_needs(game):
    moment = G.now()
    game.sleep(0.1)
    with acting(G._Process()):
        ask(game, wait=False)
    saved = ask(game, need=moment)
    assert isinstance(saved.ack, G.Shared) and saved.ack.posted and not saved.ack.refused
    assert len(game.asked) == 1 and asked_of(saved) > moment.wall
    assert not (game.folder / G.LOCK_NAME).exists()


def test_1455_another_process_save_is_told_by_both_clocks_and_never_at_the_same_reading(game):
    moment = G.now()
    with acting(G._Process()):
        ask(game, wait=False)                   # the clocks read the same: not told apart
    saved = ask(game, need=moment)
    assert not isinstance(saved.ack, G.Shared) and len(game.asked) == 2
    # a wall clock set back makes an older save look newer; the monotonic clock does not agree
    with acting(G._Process()):
        ask(game, wait=False)
    game.sleep(1.0)
    moment = G.Need(G.now().tick, game.wall() - 5.0, game.mono())
    saved = ask(game, need=moment)
    assert not isinstance(saved.ack, G.Shared) and len(game.asked) == 4
    assert asked_of(saved) > game.asked[2]


def test_1455_a_process_own_save_is_told_by_its_own_count_of_posts_and_asks(game):
    moment = G.now()
    ask(game, wait=False)                       # the same clock reading, yet after: its own count
    saved = ask(game, need=moment)
    assert isinstance(saved.ack, G.Shared) and len(game.asked) == 1
    late = G.now()
    assert not isinstance(ask(game, need=late).ack, G.Shared) and len(game.asked) == 2


def test_1455_the_read_before_an_order_takes_no_save_older_than_the_process_last_post(game):
    ask(game)
    G.posted()                                  # another rule's order, a turn's, the standing pass's
    posted_at = game.t
    saved = ask(game, need=G.since_post())
    assert not isinstance(saved.ack, G.Shared) and asked_of(saved) > posted_at
    # nothing posted since: the next read before an order takes that save
    again = ask(game, need=G.since_post())
    assert isinstance(again.ack, G.Shared) and len(game.asked) == 2
    # until it is older than FRESH_S
    game.sleep(G.FRESH_S + 1.0)
    assert not isinstance(ask(game, need=G.since_post()).ack, G.Shared) and len(game.asked) == 3


def test_1455_the_read_before_an_order_takes_no_save_another_process_asked_for_before_the_post(game):
    other = G._Process()
    with acting(other):
        ask(game, wait=False)
    game.sleep(0.5)
    G.posted()
    posted_at = game.t
    game.sleep(0.5)
    saved = ask(game, need=G.since_post())
    assert asked_of(saved) > posted_at and len(game.asked) == 2
    game.sleep(0.5)
    with acting(other):
        ask(game, wait=False)                   # asked for after the post: that one serves
    saved = ask(game, need=G.since_post())
    assert isinstance(saved.ack, G.Shared) and len(game.asked) == 3 and asked_of(saved) > posted_at


def test_1455_a_waiting_request_takes_the_save_another_process_asks_for(game):
    ask(game)
    other = G._Process()

    def theirs():
        with acting(other):
            ask(game, wait=False)

    start = game.t
    game.todo.append((start + 3.0, theirs))
    saved = ask(game, spaced=True)              # it can wait; the other's save comes first
    assert isinstance(saved.ack, G.Shared) and len(game.asked) == 2
    assert start + 3.0 < asked_of(saved) < start + 5.0


def test_1455_a_save_that_is_never_written_is_asked_for_again(game):
    moment = G.now()
    game.sleep(0.1)
    with acting(G._Process()):
        ask(game, post=lambda: True, wait=False)            # the game never writes this one
    start = game.t
    saved = ask(game, need=moment, wait_s=90.0)
    assert saved.path == game.auto and len(game.asked) == 1
    assert G.FLIGHT_S <= game.t - start < G.FLIGHT_S + 2 * game.write_s
    # the one that asked for it keeps waiting for it to the end of its own limit, as before
    mine = ask(game, post=lambda: True, wait_s=40.0)
    assert mine.ack is True and mine.path is None


def test_1455_a_save_whose_file_is_gone_is_asked_for_again_and_not_waited_for_twice(game, monkeypatch):
    ask(game)
    moment = G.now()
    game.sleep(0.1)
    with acting(G._Process()):
        ask(game, post=lambda: True, wait=False)            # the game never writes this one
    game.auto.unlink()                                      # and the file it was to replace is gone
    reads, real = [0], G._asked

    def counted(record, sleep):
        reads[0] += 1
        assert reads[0] < 500, "the request spins on a save that will not come"
        return real(record, sleep)

    monkeypatch.setattr(G, "_asked", counted)
    start = game.t
    saved = ask(game, need=moment, wait_s=90.0)
    assert saved.path == game.auto and len(game.asked) == 2
    assert G.FLIGHT_S <= game.t - start < G.FLIGHT_S + 3 * game.write_s


def test_1455_a_request_that_does_not_wait_posts_nothing_while_a_save_is_on_its_way(game):
    first = ask(game, wait=False)
    assert first.ack is True and first.path is None
    second = ask(game, wait=False)
    assert isinstance(second.ack, G.Shared) and second.ack.posted and len(game.asked) == 1
    game.sleep(game.write_s + 1.0)
    assert ask(game, wait=False).ack is True and len(game.asked) == 2


def test_1455_a_request_the_game_did_not_take_is_not_written_down(game):
    refused = SimpleNamespace(posted=False, refused="no game yet")
    saved = ask(game, post=lambda: refused)
    assert saved.ack is refused and saved.path is None and "did not take" in saved.why

    def not_sent():
        raise RuntimeError("CAutosave: NotReady") from cmdchannel.NotReady("held back")

    with pytest.raises(RuntimeError):
        ask(game, post=not_sent)
    assert sorted(p.name for p in game.folder.iterdir()) == []
    # an ack that did not come in time: the save may be on its way, and the next request waits
    # for that one instead of asking for a second

    def late():
        game.post()
        raise RuntimeError("CAutosave: sent, not answered yet")

    moment = G.now()
    with pytest.raises(RuntimeError):
        ask(game, post=late)
    saved = ask(game, need=moment)
    assert isinstance(saved.ack, G.Shared) and len(game.asked) == 1
    assert not (game.folder / G.LOCK_NAME).exists()


# --- the spacing ---------------------------------------------------------------------------------

def test_1455_requests_that_can_wait_ask_for_one_save_each_gap(game):
    start = game.t
    for _ in range(4):
        assert ask(game, spaced=True, wait_s=90.0).path == game.auto    # each needs a save of now
    asks = [round(t - start, 1) for t in game.asked]
    assert asks[0] < 1.0                        # nothing before it: the first is asked for at once
    gaps = [b - a for a, b in zip(asks, asks[1:], strict=False)]
    assert len(gaps) == 3 and all(G.EVERY_S - 0.1 <= gap <= G.EVERY_S + 1.0 for gap in gaps), asks


def test_1455_every_harness_save_counts_but_only_a_spaced_request_waits(game):
    start = game.t
    for _ in range(6):
        ask(game)                               # an event read, a production read: not spaced
    assert game.t - start < 6 * (game.write_s + 1.5)
    last = game.asked[-1]
    ask(game, spaced=True)
    # one interval after the last of them, and no more however many there were
    assert G.EVERY_S - 0.1 <= game.asked[-1] - last <= G.EVERY_S + 1.0


def test_1455_a_request_that_can_wait_asks_for_nothing_while_this_process_holds_the_clock(
        game, monkeypatch):
    held: list[int] = [1]
    monkeypatch.setattr(game_clock, "holding_here", lambda: bool(held))
    start = game.t
    game.todo.append((start + 4.0, held.clear))                  # the decision is made
    saved = ask(game, spaced=True)
    assert saved.path == game.auto and 4.0 <= game.asked[-1] - start < 5.0
    held.append(1)
    game.sleep(G.EVERY_S)                       # the gap is over, the hold is not
    waiting = ask(game, spaced=True, wait_s=10.0)
    assert waiting.waiting and waiting.path is None and "a hold has the game paused" in waiting.why
    assert len(game.asked) == 1
    # one that cannot wait is asked for at once, hold or not (the game is waiting for it)
    assert ask(game).path == game.auto and len(game.asked) == 2


def test_1455_a_request_that_can_wait_never_asks_before_the_gap_is_over(game):
    ask(game)
    start = game.t
    saved = ask(game, spaced=True, wait_s=10.0)
    assert saved.waiting and saved.ack is None and saved.path is None and len(game.asked) == 1
    assert saved.why.startswith("no save was asked for yet") and 10.0 <= game.t - start < 11.0


def test_1455_a_hold_of_this_process_says_it_holds_the_clock(tmp_path, monkeypatch):
    monkeypatch.setattr(game_clock, "_HOLDS", weakref.WeakSet())
    monkeypatch.setitem(G._CONFIG, "holds", None)
    assert not game_clock.holding_here() and not G._paused()
    hold = game_clock.ClockHold(SimpleNamespace(), "ger-plan", tmp_path)
    peek = game_clock.ClockPeek(SimpleNamespace(), "ger-peek", tmp_path)
    assert not game_clock.holding_here()
    hold.holding = True                         # what begin() sets, until end()
    assert game_clock.holding_here() and G._paused()
    hold.holding, peek.holding = False, True
    assert game_clock.holding_here()
    peek.holding = False
    assert not game_clock.holding_here() and not G._paused()


# --- off, and with a person ----------------------------------------------------------------------

def test_1455_with_the_setting_at_0_every_request_is_posted_as_before(game, monkeypatch):
    monkeypatch.setenv("HOI4_SAVE_EVERY_S", "0")
    assert G.every() == 0.0
    moment = G.now()
    game.sleep(0.1)
    with acting(G._Process()):
        assert ask(game, wait=False).ack is True
    start = game.t
    for _ in range(5):
        saved = ask(game, need=moment, spaced=True)
        assert saved.ack is True and saved.path == game.auto
    assert len(game.asked) == 6 and game.t - start < 5 * (game.write_s + 1.5)
    assert sorted(p.name for p in game.folder.iterdir()) == ["autosave.hoi4"]
    monkeypatch.setenv("HOI4_SAVE_EVERY_S", "soon")
    assert G.every() == G.EVERY_S


def test_1455_with_a_person_playing_nothing_is_shared_or_spaced(game):
    game.auto.write_text("HOI4txt\nthe person's own autosave\n", encoding="utf-8")
    moment = G.now()
    start = game.t
    for n in range(5):
        saved = G.guarded(game.post, autosave=game.auto, person=True, clock=game.mono,
                          sleep=game.sleep, wait_s=60.0, need=moment, spaced=True)
        assert saved.ack is True and saved.path == game.folder / G.KEEP_NAME
        assert len(game.asked) == n + 1
    assert game.t - start < 5 * (game.write_s + 1.5)
    assert not (game.folder / G.ASKED_NAME).exists()
    assert "the person's own autosave" in game.auto.read_text(encoding="utf-8")


# --- what tells the guard of a post --------------------------------------------------------------

class Transport:
    def __init__(self):
        self.sent: list[bytes] = []

    def signatures_matched(self):
        return True

    def recipe_version(self):
        return 5

    def send(self, message: bytes) -> None:
        self.sent.append(message)

    def acks(self):
        return []


def test_1455_a_command_through_the_dll_is_a_post_and_a_save_or_a_read_is_not(game):
    channel = cmdchannel.CommandChannel(Transport(), Path("llmb_cmd.dll"), _injected=True)
    quiet = [cmdchannel.STATE, cmdchannel.recipe_for("CAutosave", flag=1),
             cmdchannel.recipe_for("CPauseGame", pause_only=1, flags=cmdchannel.FLAG_IF_RUNNING),
             cmdchannel.Recipe(0, 0x28, (5, 180, 1), b"", cmdchannel.FLAG_AI_FILTER, name="ai filter list"),
             cmdchannel.Recipe(0, 0x28, (5, 60, 1), b"", cmdchannel.FLAG_HOLD, name="hold intelligence")]
    before = G.since_post().tick
    for recipe in quiet:
        assert not cmdchannel.changes(recipe)
        channel.post(recipe)
    assert G.since_post().tick == before
    order = cmdchannel.recipe_for("CStratAirDayNightCommand", allow_static=True, class_tests=True,
                                  wing_id=28, period=1)
    assert cmdchannel.changes(order)
    channel.post(order)
    assert G.since_post().tick > before and len(channel.transport.sent) == len(quiet) + 1


def test_1455_an_order_through_the_mod_is_a_post(game):
    before = G.since_post().tick
    baked.Delivery("GER").deliver_mod({"name": "air_mission", "arguments": {}})
    assert G.since_post().tick > before


# --- the wing and fleet orders -------------------------------------------------------------------

class Rig(Game):
    """The game with Germany's wing 28, and the command channel into it."""

    def __init__(self, tmp_path, **kw):
        super().__init__(tmp_path, **kw)
        self.mission, self.region, self.period = 1, 7, 2
        self.commands: list[tuple[float, str]] = []
        self.mod: list[dict] = []
        self.reads: list[float] = []

    def picture(self) -> str:
        return save(mission=self.mission, region=self.region, period=self.period)

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, seconds):
        if recipe.name == "CAutosave":
            self.post()
        else:
            self.t += 0.01
            getattr(G, "posted", lambda: None)()        # as cmdchannel.CommandChannel.post does
        return SimpleNamespace(posted=True, refused=None)

    def apply(self, command: str, values: dict) -> None:
        self.commands.append((self.t, command))
        if command == "CStratAirSetMissionCommand":
            self.mission = values["mission"]
        elif command == "CStratAirEnableMissionCommand":
            self.region, self.mission = values["region"], 0     # #1058 P1b: it resets the mission
        elif command == "CStratAirDayNightCommand":
            self.period = values["period"]

    def other(self, command: str, values: dict) -> None:
        """Another rule or turn of the same country posts through the same channel."""
        self.post_wait(SimpleNamespace(name=command), 0)
        self.apply(command, values)


def route(rig, **kw):
    def mod(order, rule=None):
        rig.mod.append(order)
        getattr(G, "posted", lambda: None)()            # as baked.Delivery.deliver_mod does
        return SimpleNamespace(ok=True)

    r = deskcmd.AirNavyRoute("GER", mod, lambda: rig, rig.auto, lambda: {"GER": 5}, None,
                             unproven=("air", "navy"), clock=rig.mono, sleep=rig.sleep, **kw)
    send, read = r._send, r._save

    def sent(channel, plan):
        ack = send(channel, plan)
        rig.apply(plan.command, plan.values)
        return ack

    def logged(channel):
        text = read(channel)
        rig.reads.append(_asked(text))
        return text

    r._send, r._save = sent, logged
    return r


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _made_up(monkeypatch, Rig(tmp_path))


MISSION = {"name": "wing_order", "arguments": {"action": "mission", "wing": 28,
                                               "mission": "interception"}}
REGION = {"name": "wing_order", "arguments": {"action": "region", "wing": 28, "region": 9}}
NIGHT = {"name": "wing_order", "arguments": {"action": "period", "wing": 28, "period": "night"}}
STAY = {"name": "wing_order", "arguments": {"action": "rebase", "wing": 28, "base": 4}}


WAITS = "waiting for the next save is not a failure"


def test_1455_two_orders_on_one_wing_are_placed_by_one_save_and_each_reads_true(rig):
    r, start = route(rig), rig.t
    one = r(MISSION)
    two = r(REGION)
    assert rig.t - start < 20.0
    assert one.ok and WAITS in one.text and two.ok and WAITS in two.text
    assert "the mission was set again after the region" in two.text
    # the second order was planned on the save from before the first, with the first put over
    # it: it steers the AI to the mission the first one set, in the new region
    assert rig.mod[-1] == {"name": "air_mission", "arguments": {
        "region": "9", "mission": "interception", "level": "more"}}
    assert (rig.mission, rig.region) == (4, 9)
    assert len(rig.asked) == 1 and 'placed by the save of 1941.6.1.12 (asked for' in two.text
    # both are read back from the next save, by the standing pass
    lines = r.keep()
    orders = [at for at, command in rig.commands]
    assert len(rig.asked) == 2 and rig.reads[-1] > orders[-1]
    assert len(lines) == 2 and all("shows it" in line for line in lines) and r.take_news() == []


def test_1455_an_order_is_never_read_back_from_a_save_asked_for_before_its_ack(rig):
    r = route(rig)
    other = G._Process()
    send = r._send

    def sent(channel, plan):            # another country's save, asked for just before the ack
        with acting(other):
            ask(rig, wait=False)
        return send(channel, plan)

    r._send = sent
    got = r(MISSION)
    acked = rig.commands[0][0]
    assert got.ok and len(rig.asked) == 2 and rig.asked[1] < acked       # on its way at the ack
    lines = r.keep()
    assert len(rig.asked) == 3 and rig.reads[-1] > acked, \
        "the order was read back from a save asked for before its ack"
    assert len(lines) == 1 and "shows it" in lines[0] and r.take_news() == []


def test_1455_an_order_is_not_planned_on_a_save_from_before_the_route_s_own_rebase(rig):
    r = route(rig)
    r(MISSION)
    assert r({"name": "wing_order", "arguments": {"action": "rebase", "wing": 28, "base": 9}}).ok
    posted_at = rig.t
    got = r(REGION)                     # where the wing is now, only a save from after it says
    assert got.ok and rig.reads[-1] > posted_at and len(rig.asked) == 2
    assert "placed by the save" not in got.text


def test_1455_another_kind_of_order_of_the_process_does_not_make_the_save_too_old(rig):
    r = route(rig)
    r(MISSION)
    G.posted()                          # an order through the mod: production, a focus, a front
    got = r(REGION)
    assert got.ok and len(rig.asked) == 1 and "placed by the save of" in got.text


def test_1455_the_standing_pass_reviews_by_a_save_asked_for_after_the_last_order(rig):
    r = route(rig, keep_every_s=0)
    r(MISSION)
    assert len(r.keep()) == 1 and len(rig.asked) == 2            # the read-back, and the review
    rig.other("CStratAirSetMissionCommand", {"mission": 1})      # the game's AI, say
    posted_at = rig.t
    claim = r.book.claims[("wing", 28, "mission")]
    claim.posted_hour -= 200
    lines = r.keep()
    assert rig.reads[-1] > posted_at and lines and "posted again" in lines[0]
    assert len(rig.asked) == 3 and rig.mission == 4


def test_1455_with_the_setting_at_0_every_read_asks_for_its_own_save_and_says_the_same(
        tmp_path, monkeypatch):
    def answers(folder, setting):
        rig = _made_up(monkeypatch, Rig(folder))
        if setting is not None:
            monkeypatch.setenv("HOI4_SAVE_EVERY_S", setting)
        r = route(rig)
        said = [r(order).text for order in (MISSION, STAY, REGION, NIGHT, MISSION)]
        posts = len(rig.commands)
        while r._backs():               # the pass comes round until every order is read back
            r.keep()
        return said + [r(MISSION).text], len(rig.asked), posts

    (tmp_path / "before").mkdir()
    (tmp_path / "now").mkdir()
    before, saves_before, posts_before = answers(tmp_path / "before", "0")
    now, saves_now, posts_now = answers(tmp_path / "now", None)
    plain = [re.sub(r", placed by the save of \S+ \(asked for \d+ s ago\)", "", text) for text in now]
    assert [plain[0], plain[2], plain[3]] == [before[0], before[2], before[3]]
    assert not any("placed by" in text for text in before)
    # the second is refused by what the save shows. By the first order's save it is tried once
    # more, by a save of now, and says so; with the setting at 0 its save is its own
    assert "already at air base 4" in before[1] and "before that" not in before[1]
    assert now[1].startswith(before[1] + " (by a save asked for just now; before that, the save of ")
    # #1459: the fifth repeats the first. A save of its own (the setting at 0) shows it in force
    # and nothing is sent; the save from before the first order cannot say so, and it is sent
    assert "already in force" in before[4] and WAITS in now[4] and posts_now == posts_before + 1
    # and after a save that shows it, the repeat is answered from that save in both
    assert "already in force" in before[5] and "already in force" in now[5]
    assert (saves_before, saves_now) == (7, 3)
