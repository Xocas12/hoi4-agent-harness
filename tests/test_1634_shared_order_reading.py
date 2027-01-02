"""#1634: one reading of a save for a country's wing and fleet orders.

An order for a wing or a fleet is placed by a save, and what the route needs of the save is a
reading of it (airnavy_cmd.world: the country's wings, the air bases it may use, its task forces
and fleets, the ports), up to a second of computing on a real save. The orders of one answer are
placed by one save, and the standing pass and the command view read that save as well, yet each
of them made the reading again, some at the same moment. Now it is made once for a save's text
and a country (savegame.text_memo_once): who asks next takes it, and who asks while it is being
made waits for it.

What is shared is the reading of the save, never what the route knows beyond the save. An order
still reads the orders before it, a rebase and a task force's mission given since the save was
asked for, over a copy of the reading (airnavy_cmd.as_ordered, #1585 and #1588), and an order
that needs a save from after a rebase still asks for one and reads that. These tests say so on
the made-up game; tests/test_1634_real_saves.py compares the answers on real saves.
"""

from __future__ import annotations

import copy
import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import deskcmd, heavy
from hoi4_harness.adapters import savegame as sg
from test_1084_airnavy_route import save
from test_1455_save_sharing import MISSION, NIGHT, REGION, Rig, _made_up, route
from test_1582_order_saves import fleet, routed, theirs, wing
from test_1588_order_saves import ON_ITS_WAY, moving

SOON_S = 10.0
PARSE = "GER's parse of a save for an order"
PASS = "GER's parse of a save for a standing pass"


def _until(true, within: float = SOON_S) -> bool:
    end = time.monotonic() + within
    while not true():
        if time.monotonic() > end:
            return False
        time.sleep(0.01)
    return True


@pytest.fixture(autouse=True)
def own_memos(monkeypatch):
    """The memos of one save's text, as a person's session keeps them, and none of another
    test's."""
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    monkeypatch.setattr(sg, "_OLDER_MEMOS", [])
    monkeypatch.setattr(sg, "_MEMO_TEXTS", 1)
    monkeypatch.setattr(sg, "_MAKING", {})


@pytest.fixture
def rig(tmp_path, monkeypatch):
    return _made_up(monkeypatch, Rig(tmp_path))


@pytest.fixture
def made(monkeypatch):
    """Every reading that is made, in order: the save's ``text``, the country ``me``, the
    ``world`` handed out and a copy of it ``as_made``."""
    made: list[SimpleNamespace] = []
    read = anc._read_world                                            # noqa: SLF001

    def counted(text, me):
        world = read(text, me)
        made.append(SimpleNamespace(text=text, me=me, world=world, as_made=copy.deepcopy(world)))
        return world

    monkeypatch.setattr(anc, "_read_world", counted)
    return made


def unchanged(made) -> bool:
    """Nobody who took a reading changed it: each is as it was made."""
    return all(m.world == m.as_made for m in made)


class Spy(heavy.Turns):
    """The process's turns, which also write down what each was asked for."""

    def __init__(self):
        super().__init__()
        self.asked: list[str] = []

    def take(self, what, *, first=False, wait_s=None):
        self.asked.append(what)
        return super().take(what, first=first, wait_s=wait_s)


@pytest.fixture
def turns(monkeypatch):
    monkeypatch.delenv(heavy.ENV, raising=False)
    spy = Spy()
    monkeypatch.setattr(heavy, "TURNS", spy)
    return spy


# --- (1) one reading for the orders a save places, the standing pass and the view -----------------

def test_1634_the_orders_one_save_places_share_one_reading_of_it(rig, made):
    r = route(rig)
    one, two = r(MISSION), r(REGION)
    assert one.ok and two.ok and len(rig.asked) == 1            # one save placed both
    assert len(made) == 1, "the second order made the save's reading again"
    # the standing pass reads them back from the next save: one more reading, of that save
    lines = r.keep()
    assert len(rig.asked) == 2 and len(lines) == 2 and all("shows it" in line for line in lines)
    assert len(made) == 2 and made[1].text is not made[0].text
    assert [m.me for m in made] == ["GER", "GER"] and unchanged(made)


def test_1634_an_order_takes_the_reading_the_standing_pass_made_of_the_save(rig, made, turns):
    r = route(rig)
    assert r(MISSION).ok and len(r.keep()) == 1 and len(rig.asked) == 2
    assert len(made) == 2 and turns.asked.count(PASS) == 1
    got = r(NIGHT)                              # placed by the save the pass read it back from
    assert got.ok and len(rig.asked) == 2 and "placed by the save of" in got.text
    assert len(made) == 2, "the order made a reading the standing pass had made of that save"
    assert turns.asked.count(PARSE) == 1 and unchanged(made)    # the first order's, and no other


def test_1634_the_command_view_takes_the_reading_made_of_its_text(rig, made):
    """(In a live game a look's text is the save watch's own copy of the save, which keeps the
    line ends the game wrote: the view's looks at one save share a reading of that copy.)"""
    r = route(rig)
    assert r(MISSION).ok and len(made) == 1
    text = made[0].text
    anc.ROUTED.add("GER")
    anc.BOOKS["GER"] = r
    try:
        out = anc.command_view(SimpleNamespace(tag="GER", index=None, text=lambda: text), None)
    finally:
        anc.ROUTED.discard("GER")
        anc.BOOKS.pop("GER", None)
    assert out["wings"][0].startswith("wing 28 'JG 54': 100 fighter, base 4")
    assert out["standing_orders"] == ["wing(s) [28] on interception: not shown yet"]
    assert len(made) == 1 and unchanged(made)


def test_1634_another_save_and_another_country_are_read_for_themselves(made):
    a, b = save(), save(mission=4)
    first = anc.world(a, "GER")
    assert anc.world(a, "ger") is first and anc.held_world(a, "Ger") is first and len(made) == 1
    french = anc.world(a, "FRA")
    assert french is not first and 28 in first.wings and 28 not in french.wings
    assert len(made) == 2 and anc.world(a, "FRA") is french
    later = anc.world(b, "GER")
    assert later is not first and (later.wings[28].mission, first.wings[28].mission) == (4, 1)
    assert len(made) == 3 and anc.held_world(b, "GER") is later and unchanged(made)
    # one save's memos are kept here, so the reading of the save before is let go with them:
    # asked for again, it is made again, and is the same reading field for field
    assert anc.held_world(a, "GER") is None
    again = anc.world(a, "GER")
    assert again is not first and again == first and len(made) == 4


def test_1634_with_the_last_few_saves_kept_an_older_ones_reading_is_still_taken(made, monkeypatch):
    monkeypatch.setattr(sg, "_MEMO_TEXTS", sg.SEVERAL_MEMOS)        # as keep_several leaves it
    texts = [save(mission=n) for n in (1, 2, 4, 8)]
    readings = [anc.world(text, "GER") for text in texts]
    assert len(made) == 4
    for text, reading in zip(texts, readings, strict=True):
        assert anc.held_world(text, "GER") is reading and anc.world(text, "GER") is reading
    assert len(made) == 4 and unchanged(made)
    # what is kept has the memos' bound: a fifth save, and the least used one's reading goes
    anc.world(save(mission=16), "GER")
    assert sum(1 for text in texts if anc.held_world(text, "GER") is not None) == 3


# --- what the route posted since the save is put over the reading, never into it ------------------

def test_1634_the_second_order_reads_the_first_over_the_reading_they_share(rig, made):
    r = route(rig)
    assert r(MISSION).ok
    two = r(REGION)
    assert two.ok and len(rig.asked) == 1 and len(made) == 1
    # it was planned with the first one's mission over the save both were placed by (#1455) ...
    assert "the mission was set again after the region" in two.text
    assert rig.mod[-1] == {"name": "air_mission", "arguments": {
        "region": "9", "mission": "interception", "level": "more"}}
    assert (rig.mission, rig.region) == (4, 9)
    # ... and the reading they shared says what the save says
    shared = anc.held_world(made[0].text, "GER")
    assert shared is made[0].world and (shared.wings[28].mission, shared.wings[28].region) == (1, 7)
    assert unchanged(made)


def test_1634_a_rebase_made_since_the_save_is_read_over_the_shared_reading(tmp_path, monkeypatch,
                                                                           made):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok and len(rig.asked) == 1
    got = r(wing("mission", 28, mission="interception"))
    assert got.ok and len(rig.asked) == 1 and len(made) == 1
    # #1588: the save in hand has the wing at base 4; the move is put over it for this order
    assert ON_ITS_WAY.format(9) in got.text and "posted again when it has arrived" in got.text
    claim = r.book.claims["wing", 28, "mission"]
    assert claim.waiting == 9 and claim.base == 4
    for order in (wing("period", 28, period="night"),
                  wing("aggressiveness", 28, level=next(iter(anc.AGGRESSION)))):
        assert r(order).ok and len(rig.asked) == 1, order
    assert len(made) == 1, "four orders placed by one save made more than one reading of it"
    # the reading itself has no move in it, for whoever takes it next
    shared = anc.held_world(made[0].text, "GER")
    assert shared is made[0].world and shared.wings[28].transferring is None
    assert (shared.wings[28].base, shared.wings[28].mission) == (4, 1) and unchanged(made)


def test_1634_an_order_that_reads_the_move_still_asks_for_a_save_from_after_the_rebase(
        tmp_path, monkeypatch, made):
    rig = moving(tmp_path, monkeypatch)
    r = routed(rig)
    assert r(wing("rebase", 28, base=9)).ok
    assert r(wing("mission", 28, mission="interception")).ok
    assert len(rig.asked) == 1 and len(made) == 1
    # a region reads whether the wing is still on its way, which only a save from after the
    # rebase says: the reading held of the save from before it is not what places this order
    got = r(wing("region", 28, region=9))
    assert not got.ok and len(rig.asked) == 2, got.text
    assert "wing(s) [28] are on their way to a new base" in got.text
    assert len(made) == 2 and made[1].text is not made[0].text
    assert made[1].world.wings[28].transferring == 9 and made[0].world.wings[28].transferring is None
    assert unchanged(made)


def test_1634_a_task_forces_mission_is_read_over_the_shared_reading_by_the_area_after_it(
        tmp_path, monkeypatch, made):
    rig = moving(tmp_path, monkeypatch)
    rig.tf_mission[7156] = anc.RESERVE
    r = routed(rig)
    theirs(rig)
    rig.sleep(5.0)
    assert r(fleet("mission", 7156, mission="patrol")).ok and rig.tf_mission[7156] == 1
    got = r(fleet("set_regions", 7156, region=30))
    # #1585 gives a fleet in reserve no area: the order read the mission over the save
    assert got.ok and len(rig.asked) == 1, got.text
    assert "fleet 7157's area (task force 7156) set to region 30" in got.text
    assert len(made) == 1 and made[0].world.task_forces[7156].mission == anc.RESERVE
    assert unchanged(made)


def test_1634_nobody_who_takes_the_reading_changes_it(tmp_path, monkeypatch, made):
    rig = moving(tmp_path, monkeypatch, fleets={7157: {"regions": [], "tfs": [7156, 7160]}})
    r = routed(rig)
    orders = (wing("rebase", 28, base=9), wing("mission", 28, mission="interception"),
              wing("period", 28, period="night"),
              wing("aggressiveness", 28, level=next(iter(anc.AGGRESSION))),
              wing("mission", 31, mission="interception"), wing("region", 31, region=9),
              fleet("set_regions", 7156, region=30), fleet("mission", 7156, mission="patrol"),
              fleet("engagement", 7156, rule=1), fleet("repair", 7156, mode=2),
              fleet("add_region", 7156, region=44), fleet("home_base", 7160, province=241),
              wing("region", 28, region=9), wing("cancel_rebase", 28), wing("release", 31),
              fleet("release", 7156))
    said = [r(order) for order in orders]       # taken or refused: each was placed by a reading
    # all but one are taken: the region for the wing that is still on its way (#1585)
    assert [at for at, got in enumerate(said) if not got.ok] == [12], [got.text for got in said]
    assert "are on their way to a new base" in said[12].text
    anc.BOOKS["GER"] = r
    try:
        for _pass in range(3):
            r.keep()
            text = made[-1].text
            view = anc.command_view(SimpleNamespace(tag="GER", index=None, text=lambda t=text: t),
                                    None)
            assert view["wings"] and view["task_forces"]
    finally:
        anc.BOOKS.pop("GER", None)
    assert 2 <= len(made) < len(orders), "every order made a reading of its own"
    assert unchanged(made)


# --- (2) who asks while the reading is being made waits for it -----------------------------------

def slow_reading(monkeypatch):
    """The reading stands still until ``go``: ``(calls, began, go)``."""
    read, calls = anc._read_world, []                                 # noqa: SLF001
    began, go = threading.Event(), threading.Event()

    def slow(text, me):
        calls.append(threading.current_thread().name)
        began.set()
        assert go.wait(SOON_S)
        return read(text, me)

    monkeypatch.setattr(anc, "_read_world", slow)
    return calls, began, go


def test_1634_who_asks_while_the_reading_is_made_waits_for_it_and_makes_none(monkeypatch):
    text, got = save(), {}
    calls, began, go = slow_reading(monkeypatch)
    threads = [threading.Thread(target=lambda name=name: got.update({name: anc.world(text, "GER")}),
                                name=name, daemon=True) for name in ("one", "two", "three")]
    threads[0].start()
    try:
        assert began.wait(SOON_S)
        for thread in threads[1:]:
            thread.start()
        time.sleep(0.3)                         # the others are at it by now
        assert calls == ["one"] and not got, "a second reading of the save was made beside the first"
    finally:
        go.set()
        for thread in threads:
            thread.join(SOON_S)
    assert calls == ["one"] and len(got) == 3 and got["two"] is got["one"] is got["three"]
    assert not sg._MAKING                                             # noqa: SLF001


def test_1634_an_order_that_asks_while_another_ones_reading_is_made_takes_that_one(
        rig, turns, monkeypatch):
    monkeypatch.setattr(heavy, "FIRST_WAIT_S", 0.2)
    r, text, got = route(rig), save(), {}
    calls, began, go = slow_reading(monkeypatch)
    one = threading.Thread(target=lambda: got.update(one=r._world_of(text)),  # noqa: SLF001
                           name="one", daemon=True)
    two = threading.Thread(target=lambda: got.update(two=r._world_of(text)),  # noqa: SLF001
                           name="two", daemon=True)
    one.start()
    try:
        assert began.wait(SOON_S)
        two.start()
        # the second asks for its turn as before, goes ahead after 0.2 s, and waits for the
        # reading
        assert _until(lambda: turns.asked.count(PARSE) == 2)
        time.sleep(0.6)
        assert calls == ["one"] and not got, "the second order made a reading of its own"
    finally:
        go.set()
        one.join(SOON_S)
        two.join(SOON_S)
    assert calls == ["one"] and got["two"] is got["one"]


# --- (3) a reading that is there costs no heavy turn ----------------------------------------------

def test_1634_an_order_that_finds_the_reading_made_asks_for_no_turn(rig, made, turns):
    r = route(rig)
    assert r(MISSION).ok and turns.asked.count(PARSE) == 1
    assert r(REGION).ok and len(rig.asked) == 1 and len(made) == 1
    assert turns.asked.count(PARSE) == 1, "a turn was asked for to make a reading that was there"
    # the standing pass's reading of the next save is a job of its own, under its own turn
    r.keep()
    assert turns.asked.count(PASS) == 1 and turns.asked.count(PARSE) == 1 and len(made) == 2


def test_1634_an_order_does_not_wait_behind_a_standing_pass_that_waits_for_its_turn(
        rig, made, turns, monkeypatch):
    """The standing pass waits for its turn like any other job, 20 s at the most, and an order
    two. So the turn is asked for first and the reading after it: a pass that stood in line
    with the reading already its own to make would keep the country's orders waiting with it."""
    monkeypatch.setattr(heavy, "FIRST_WAIT_S", 0.2)
    monkeypatch.setattr(heavy, "WAIT_S", 8.0)       # (the pass's 20 s, shorter for the test)
    r, text, got = route(rig), save(), {}
    has, let_go = threading.Event(), threading.Event()

    def build():
        with heavy.turn("a long build"):
            has.set()
            let_go.wait(60)

    builder = threading.Thread(target=build, daemon=True)
    builder.start()
    assert has.wait(SOON_S)
    keeper = threading.Thread(target=lambda: got.update(keeper=r._world_of(text, first=False)),  # noqa: SLF001
                              daemon=True)
    keeper.start()
    try:
        assert _until(lambda: PASS in turns.asked)      # the pass stands in line behind the build
        time.sleep(0.2)
        began = time.monotonic()
        world = r._world_of(text)                                     # noqa: SLF001 - an order's
        took = time.monotonic() - began
        assert took < 5.0, f"the order waited {took:.1f} s for the standing pass's reading"
        assert [m.world for m in made] == [world] and keeper.is_alive() and not got
    finally:
        let_go.set()
        builder.join(SOON_S)
        keeper.join(SOON_S)
    # the pass takes the order's reading once it has its turn, and makes none
    assert got["keeper"] is world and len(made) == 1


# --- the log says how much was shared --------------------------------------------------------------

def test_1634_the_log_says_how_many_readings_were_made_and_how_many_taken(rig, made, monkeypatch):
    monkeypatch.setattr(anc, "READINGS", [0, 0])
    lines: list[str] = []
    r = route(rig)
    r._log = lines.append                                             # noqa: SLF001

    def said() -> list[str]:
        return [line for line in lines if "readings of a save" in line]

    assert r(MISSION).ok and r(REGION).ok and anc.READINGS == [2, 1] and said() == []
    r.keep()                                    # the standing pass: its reading of the next save
    assert anc.READINGS == [3, 2] and len(made) == 2
    assert said() == ["airnavy GER: readings of a save since the start: 3 asked for, 2 made, "
                      "1 taken from one made before"]
    # once a minute at the most, and not again while nothing was read
    assert anc.world(made[-1].text, "GER") is made[-1].world
    r._say_readings()                                                 # noqa: SLF001
    assert len(said()) == 1
    rig.sleep(deskcmd.READINGS_SAID_S + 1)
    r._say_readings()                                                 # noqa: SLF001
    assert len(said()) == 2 and said()[-1].endswith(
        ": 4 asked for, 2 made, 2 taken from one made before")
    rig.sleep(deskcmd.READINGS_SAID_S + 1)
    r._say_readings()                                                 # noqa: SLF001
    assert len(said()) == 2


# --- (5) a failed reading, and a stand-in ---------------------------------------------------------

def test_1634_a_reading_that_failed_is_not_kept_and_the_next_to_ask_makes_it(monkeypatch):
    text, read, calls = save(), anc._read_world, []                   # noqa: SLF001

    def failing(text_, me):
        calls.append(me)
        if len(calls) == 1:
            raise ValueError("the save could not be read")
        return read(text_, me)

    monkeypatch.setattr(anc, "_read_world", failing)
    with pytest.raises(ValueError, match="the save could not be read"):
        anc.world(text, "GER")
    assert anc.held_world(text, "GER") is None and not sg._MAKING     # noqa: SLF001
    world = anc.world(text, "GER")
    assert isinstance(world, anc.World) and 28 in world.wings
    assert anc.world(text, "GER") is world and calls == ["GER", "GER"]
    assert not sg._MAKING                                             # noqa: SLF001


def test_1634_a_stand_in_for_the_reading_is_asked_each_time(rig, monkeypatch):
    """Some tests put their own function in the reading's place. It is asked for every order,
    as before, also where a reading of that text is held."""
    r, text = route(rig), save()
    held = anc.world(text, "GER")
    asked, other = [], anc.World()
    monkeypatch.setattr(anc, "world", lambda text, tag: asked.append(tag) or other)
    assert r._world_of(text) is other and r._world_of(text) is other  # noqa: SLF001
    assert asked == ["GER", "GER"] and held is not other


# --- savegame.text_memo_once and memo_held --------------------------------------------------------

def test_1634_a_value_asked_for_by_several_at_once_is_made_once():
    text, made, got, go = save(), [], [], threading.Event()

    def make():
        made.append(threading.current_thread().name)
        assert go.wait(SOON_S)
        return object()

    threads = [threading.Thread(target=lambda: got.append(sg.text_memo_once(text, "a key", make)),
                                daemon=True) for _ in range(4)]
    for thread in threads:
        thread.start()
    try:
        assert _until(lambda: made)
        time.sleep(0.3)
        assert len(made) == 1 and not got
    finally:
        go.set()
        for thread in threads:
            thread.join(SOON_S)
    assert len(made) == 1 and len(got) == 4 and all(value is got[0] for value in got)
    assert not sg._MAKING                                             # noqa: SLF001
    # another key of the same text is another value, made for itself
    assert sg.text_memo_once(text, "another key", lambda: "other") == "other"
    assert sg.text_memo_once(text, "a key", lambda: "never made") is got[0]


def test_1634_what_is_held_is_told_without_making_or_moving_anything(monkeypatch):
    text, other = save(), save(mission=4)
    assert sg.memo_held(text, "a key") is None and sg.memo_held(text, "a key", "none") == "none"
    value = sg.text_memo(text, "a key", lambda: ["made"])
    assert sg.memo_held(text, "a key") is value and sg.memo_held(text, "another key") is None
    assert sg.memo_held(other, "a key") is None
    assert sg._TEXT_MEMO[0] is text                                   # noqa: SLF001 - as it was
    # among the texts asked about before the last one, where several are kept
    monkeypatch.setattr(sg, "_MEMO_TEXTS", sg.SEVERAL_MEMOS)
    sg.text_memo(other, "a key", lambda: "newer")
    assert sg.memo_held(text, "a key") is value
    assert sg._TEXT_MEMO[0] is other                                  # noqa: SLF001 - not moved
    assert [entry[0] is text for entry in sg._OLDER_MEMOS] == [True]  # noqa: SLF001
    assert sg.memo_held(other, "a key") == "newer" and sg.memo_held(text, "a key") is value
