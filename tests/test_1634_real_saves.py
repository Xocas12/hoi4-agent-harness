"""#1634 (4): on real saves, orders placed by the shared reading say what they said by their own.

The reading of a save that a wing or fleet order is placed by (airnavy_cmd.world) is made once
for a save's text and a country now, and shared. Three things are compared here on whole real
saves (59 to 91 MB each), which CI does not have:

* the reading handed out against one made anew from the same text, field for field, for each
  of the four countries of the war runs;
* the answers. A run of orders for the country's own wings and task forces (a mission, a region,
  the period, the aggressiveness, a rebase and the orders after it, a fleet's mission and area,
  releases), then the standing pass twice and the command view, once with the shared reading
  and once with a reading made anew for every ask, as it was before #1634. What each order
  answered, what was posted to the game and to the mod, how many saves were asked for, the
  standing orders kept, what the pass said and what the view shows are compared as plain data;
* that nobody changed the shared reading: after all of that each one is as it was made.

Skipped unless a folder of saves is named:

    HOI4_REAL_SAVES     a folder with copies of at least six real saves (*.hoi4, as text)
    HOI4_REAL_COUNTRY   (optional) the country whose orders are run, instead of one of the
                        four in turn (the readings are compared for all four either way)

and then run as ``python -m pytest tests/test_1634_real_saves.py -q``: about a minute a save.
"""

from __future__ import annotations

import copy
import dataclasses
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import deskcmd
from hoi4_harness import save_guard as G
from hoi4_harness.adapters import savegame as sg
from test_637_real_saves import _first_difference
from test_1455_save_sharing import Rig, _made_up
from test_1553_real_saves import _data
from test_1582_order_saves import fleet, wing

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
SEATS = ("GER", "SOV", "ENG", "FRA")
ONE = os.environ.get("HOI4_REAL_COUNTRY", "").upper()


def _saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(not _saves(), reason="needs HOI4_REAL_SAVES (see the module's docstring)")

each_save = pytest.mark.parametrize("path", _saves(), ids=lambda p: p.stem)
#: the country whose orders are run on each save: the four seats in turn
each_seat = pytest.mark.parametrize(
    "path, tag", [(path, ONE or SEATS[at % len(SEATS)]) for at, path in enumerate(_saves())],
    ids=lambda value: value.stem if isinstance(value, Path) else str(value))

#: ``{save: what was compared}``, for the run's last lines
SAID: dict[str, str] = {}


class Real(Rig):
    """The made-up game with a real save for its picture. What is ordered is posted and written
    down; the save stays as it is, so both arms read the same game."""

    def __init__(self, tmp_path, text: str):
        super().__init__(tmp_path)
        self.text = text
        self.posted: list[tuple[str, str]] = []

    def picture(self) -> str:
        return self.text

    def apply(self, command: str, values: dict) -> None:
        self.posted.append((command, repr(sorted(values.items()))))


def _route(rig, tag: str, texts: list):
    """tests/test_1455_save_sharing.py's route, for ``tag``; ``texts``: each save's text read."""
    def mod(order, rule=None):
        rig.mod.append(order)
        G.posted()                              # as baked.Delivery.deliver_mod does
        return SimpleNamespace(ok=True)

    r = deskcmd.AirNavyRoute(tag, mod, lambda: rig, rig.auto, lambda: {tag: 5}, None,
                             unproven=("air", "navy"), clock=rig.mono, sleep=rig.sleep)
    send, read = r._send, r._save                                     # noqa: SLF001

    def sent(channel, plan):
        ack = send(channel, plan)
        rig.apply(plan.command, plan.values)
        return ack

    def logged(channel):
        text = read(channel)
        texts.append(text)
        return text

    r._send, r._save = sent, logged                                   # noqa: SLF001
    return r


def _can_fly(x) -> str:
    """A mission the wing's planes can fly, by the save."""
    return next((name for name, bit in anc.AIR_BITS.items() if x.allowed & bit), "interception")


def _orders(w) -> list[dict]:
    """A run of orders for the country's first wings and task forces as one answer gives them:
    several for one unit, so that all but the first read what the ones before them left."""
    out: list[dict] = []
    wings = [w.wings[i] for i in sorted(w.wings)]
    steady = [x for x in wings if x.transferring is None]
    if steady:
        a = steady[0]
        out += [wing("mission", a.id, mission=_can_fly(a)),
                wing("region", a.id, region=a.region or 1), wing("period", a.id, period="night"),
                wing("aggressiveness", a.id, level=next(iter(anc.AGGRESSION)))]
        other = next((b for b in sorted(w.usable_bases) if b != a.base and b in w.bases), None)
        if other is not None:
            out += [wing("rebase", a.id, base=other), wing("mission", a.id, mission=_can_fly(a)),
                    wing("period", a.id, period="day"), wing("region", a.id, region=a.region or 1),
                    wing("cancel_rebase", a.id)]
    if len(steady) > 1:
        b = steady[1]
        out += [wing("mission", b.id, mission=_can_fly(b)),
                wing("mission", b.id, mission=_can_fly(b)), wing("release", b.id)]
    moving = [x for x in wings if x.transferring is not None]
    if moving:
        out += [wing("mission", moving[0].id, mission=_can_fly(moving[0])),
                wing("region", moving[0].id, region=moving[0].region or 1)]
    forces = [w.task_forces[i] for i in sorted(w.task_forces)]
    if forces:
        t = forces[0]
        region = t.regions[0] if t.regions else 1
        out += [fleet("mission", t.id, mission="patrol"), fleet("set_regions", t.id, region=region),
                fleet("engagement", t.id, rule=1), fleet("repair", t.id, mode=2),
                fleet("add_region", t.id, region=region), fleet("mission", t.id, mission="patrol")]
    if len(forces) > 1:
        u = forces[-1]
        out += [fleet("mission", u.id, mission="strike_force"), fleet("release", u.id)]
    return out


def _claims(book) -> dict:
    """The standing orders kept, as plain data (a claim's moment is an object of one run)."""
    with book.lock:
        claims = sorted(book.claims.items(), key=repr)
        moves = {ident: base for ident, (base, _mark) in book.moves.items()}
    return {"claims": {repr(key): {**_data(dataclasses.replace(c, after=None)),
                                   "after": c.after is not None} for key, c in claims},
            "moves": moves}


def _run(folder: Path, monkeypatch, text: str, tag: str, orders: list[dict], *, shared: bool) -> dict:
    """The orders, the standing pass and the view in a game of its own, and what came of them."""
    folder.mkdir()
    made: list[SimpleNamespace] = []
    texts: list[str] = []
    read = anc._read_world                                            # noqa: SLF001

    def counted(text_, me):
        began = time.perf_counter()
        world = read(text_, me)
        spent = time.perf_counter() - began
        made.append(SimpleNamespace(world=world, as_made=copy.deepcopy(world), spent=spent))
        return world

    with monkeypatch.context() as patch:
        rig = _made_up(patch, Real(folder, text))
        for env in ("HOI4_SAVE_ORDER_DAYS", "HOI4_SAVE_PLAIN_DAYS", "HOI4_SAVE_EVERY_S"):
            patch.delenv(env, raising=False)
        patch.setattr(anc, "_read_world", counted)
        if not shared:
            # as before #1634: whoever asks makes a reading of its own
            patch.setattr(anc, "world", lambda text_, me: anc._read_world(text_, me.upper()))  # noqa: SLF001
        r = _route(rig, tag, texts)
        said = [r(order) for order in orders]
        passes = [r.keep() for _pass in range(2)]
        anc.ROUTED.add(tag)
        anc.BOOKS[tag] = r
        try:
            last = texts[-1]
            view = anc.command_view(SimpleNamespace(tag=tag, index=None, text=lambda: last), None)
        finally:
            anc.ROUTED.discard(tag)
            anc.BOOKS.pop(tag, None)
        return {"answers": [(got.ok, got.text) for got in said], "posted": rig.posted,
                "mod": _data(rig.mod), "saves": len(rig.asked), "passes": passes,
                "kept": _claims(r.book), "view": _data(view),
                "readings": (len(made), sum(m.spent for m in made)),
                "unchanged": all(m.world == m.as_made for m in made)}


def test_1634_at_least_six_real_saves_are_compared():
    assert len(_saves()) >= 6, "name a folder with six real saves or more"


@each_save
def test_1634_the_reading_handed_out_is_one_made_anew_field_for_field(path):
    sg.forget()
    text = sg.opened_text(path)                 # the text an order's read is given
    found = []
    for tag in SEATS:
        own = anc._read_world(text, tag)                              # noqa: SLF001
        shared = anc.world(text, tag)
        assert anc.world(text, tag) is shared and anc.held_world(text, tag) is shared, tag
        assert shared is not own and shared == own, (
            f"{path.name} {tag}: {_first_difference(_data(shared), _data(own)) or 'differs'}")
        found.append(f"{tag} {len(own.wings)} wings, {len(own.task_forces)} task forces")
    assert any(" 0 wings, 0 task forces" not in row for row in found), f"{path.name}: {found}"
    SAID[f"{path.stem} (readings)"] = "; ".join(found)
    sg.forget()


@each_seat
def test_1634_the_orders_say_with_the_shared_reading_what_they_said_with_their_own(
        path, tag, tmp_path, monkeypatch):
    sg.forget()
    text = sg.opened_text(path)
    orders = _orders(anc._read_world(text, tag))                      # noqa: SLF001
    assert len(orders) >= 6, f"{path.name}: {tag} has too few wings and task forces to order"
    now = _run(tmp_path / "shared", monkeypatch, text, tag, orders, shared=True)
    sg.forget()
    before = _run(tmp_path / "own", monkeypatch, text, tag, orders, shared=False)
    sg.forget()
    (shared, shared_s), (own, own_s) = now.pop("readings"), before.pop("readings")
    assert now == before, f"{path.name} {tag}: {_first_difference(now, before) or 'differs'}"
    assert now["unchanged"], f"{path.name} {tag}: a reading was changed by one who took it"
    assert shared < own, f"{path.name} {tag}: {shared} and {own} readings, none was shared"
    taken = sum(1 for ok, _text in now["answers"] if ok)
    SAID[f"{path.stem} (orders)"] = (
        f"{tag}: {len(orders)} orders, {taken} taken, {len(now['posted'])} commands posted, "
        f"{now['saves']} saves asked for; readings made: {own} each for itself ({own_s:.1f} s), "
        f"{shared} shared ({shared_s:.1f} s)")


def test_1634_zz_what_was_compared_is_said(capsys):
    """Not a comparison: what the run looked at, for the one who runs this."""
    with capsys.disabled():
        for name, row in SAID.items():
            print(f"\n{name}: {row}")
