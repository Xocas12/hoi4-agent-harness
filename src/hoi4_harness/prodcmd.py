"""The production command route (#502): a production_target carried out on the production lines
themselves, through the command DLL, at the engine's own checks.

The mod route (production.py) tells the country's AI to keep at least N factories on an equipment
family; rehearsal 8 saw those minimums not held. This route posts what the production screen
posts: more or fewer factories on the family's lines (``CAddProductionLineFactoriesCommand``), a
new line when the family has none (``CAddProductionLineCommand``), a line closed when the family
is dropped (``CRemoveProductionLineCommand``). The mod's order is delivered as well, first: the
AI runs the country's production and took a line edit back within two game days in the rig, so
the standing minimum is what keeps the edit.

What the lines are comes from a save the route asks the game for (``CAutosave``, which also
writes while paused), not from an older one: the AI moves factories every day.

The route falls back to the mod route alone, and says so in the order's text, when the DLL is not
in the game, a layout it needs is not confirmed for this build, the playset replaces the country
tags (the tag index is the place in common/country_tags), the save cannot be read, or the target
is a ship (dockyard lines are not proven).
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from . import cmdchannel, production
from . import industry_save as save

#: The {type, id} type of a military production line and of an equipment design in 1.20.2.1.
LINE_TYPE, DESIGN_TYPE = 56, 70
ADD, FACTORIES, REMOVE, SAVE = ("CAddProductionLineCommand", "CAddProductionLineFactoriesCommand",
                                "CRemoveProductionLineCommand", "CAutosave")
NEEDED = (ADD, FACTORIES, REMOVE, SAVE)
#: Seconds a read of the lines is used again (a production answer is several orders in a row).
FRESH_S = 30.0
#: Seconds to wait for the save the route asked for.
SAVE_WAIT_S = 90.0
#: Designs tried for a new line, newest first, when the engine refuses one.
DESIGN_TRIES = 3


class NotNow(RuntimeError):
    """The command route cannot carry this order now; the mod route's delivery stands alone.
    ``later``: the cause passes (no game loaded yet, no frame drawn), so the route keeps the
    target and carries it at its next chance (:meth:`ProductionRoute.retry`)."""

    def __init__(self, why: str, later: bool = False):
        super().__init__(why)
        self.later = later


@dataclass(frozen=True)
class Line:
    id: int
    type: int
    design: int
    #: The design's equipment type as the save names it (infantry_equipment_1).
    kind: str
    #: requested_factories: what the line asks for (active_factories is what it has).
    factories: int
    priority: int


def lines(industry) -> list[Line]:
    """The country's military lines in list order. Dockyard lines are left out (not proven)."""
    out = []
    for key, body in industry.production or []:
        if key != "military_lines" or not isinstance(body, list):
            continue
        ident, design = save.get(body, "id"), save.get(body, "equipment_variant_index")
        try:
            row = Line(int(save.get(ident, "id")), int(save.get(ident, "type")),
                       int(save.get(design, "id")), "", int(save.num(save.get(body, "requested_factories"))),
                       int(save.num(save.get(body, "priority"))))
        except (TypeError, ValueError):
            continue
        kind = industry.designs.get(str(row.design), ("", "", ""))[0]
        out.append(replace(row, kind=kind))
    return sorted(out, key=lambda r: r.priority)


_TAG = re.compile(r"\s*([A-Z][A-Z0-9]{2})\s*=")


def tag_indexes(game_dir: Path, mods=()) -> dict[str, int]:
    """Tag -> the index the engine knows a country by: its 1-based place in the install's
    common/country_tags files, read in name order. NotNow when a mod of the playset has
    country tags of its own: the order is then the merged one, which is not worked out here."""
    for mod in mods:
        if any((Path(mod) / "common" / "country_tags").glob("*.txt")):
            raise NotNow(f"the playset's {Path(mod).name} changes the country tags")
    out: dict[str, int] = {}
    for path in sorted((Path(game_dir) / "common" / "country_tags").glob("*.txt")):
        for row in path.read_text(encoding="utf-8", errors="replace").splitlines():
            m = _TAG.match(row.split("#")[0])
            if m and m.group(1) not in out:
                out[m.group(1)] = len(out) + 1
    return out


def _newest(kind: str, ident: str) -> tuple[int, int]:
    m = re.search(r"_(\d+)$", kind)
    return (int(m.group(1)) if m else -1, int(ident))


def designs_for(industry, target: str, index) -> list[int]:
    """The country's own designs of a target (family or role), newest first: the highest numbered
    equipment, then the design made last."""
    found = []
    for ident, (kind, _name, creator) in industry.designs.items():
        if creator != industry.tag or not ident.isdigit():
            continue
        try:
            if production.target_id(kind, index)[0] == target:
                found.append((_newest(kind, ident), int(ident)))
        except Exception:  # noqa: BLE001 - an equipment the playset's files do not know
            continue
    return [ident for _key, ident in sorted(found, reverse=True)]


def steps(have: list[Line], want: int) -> list[tuple]:
    """What to post so the lines in ``have`` (one family's, in list order) ask for ``want``
    factories in all: ``("factories", line id, delta)`` and ``("remove", line id)``. More goes on
    the first line; less comes off the last ones, and a line left with none is closed. An empty
    ``have`` with ``want`` above zero is ``("add", want)``: a new line, which opens with one."""
    total = sum(row.factories for row in have)
    if want == total:
        return []
    if not have:
        return [("add", want)]
    if want > total:
        return [("factories", have[0].id, want - total)]
    out, over = [], total - want
    for row in reversed(have):
        if over <= 0:
            break
        if row.factories <= over:
            out.append(("remove", row.id))
            over -= row.factories
        else:
            out.append(("factories", row.id, -over))
            over = 0
    return out


class ProductionRoute:
    """``route(order) -> Delivered`` for the decision desk's production kind (decisions.routes_for).

    ``mod`` is the mod route (delivered first, always). ``channel()`` returns a ready
    CommandChannel or None (cmdchannel.Link.channel). ``autosave`` is the file the game's autosave
    command writes. ``indexes()`` is tag -> country index (:func:`tag_indexes`)."""

    def __init__(self, tag: str, mod: Callable, channel: Callable, autosave: Path, index,
                 indexes: Callable[[], dict[str, int]], *, layouts: dict | None = None, log=None,
                 clock=time.monotonic, sleep=time.sleep, save_wait_s: float = SAVE_WAIT_S,
                 fresh_s: float = FRESH_S, ack_s: float = 10.0):
        self.tag = tag.upper()
        self.mod, self.channel, self.autosave = mod, channel, Path(autosave)
        self.index, self.indexes, self.layouts = index, indexes, layouts
        self._log = log or (lambda message: None)
        self._clock, self._sleep = clock, sleep
        self.save_wait_s, self.fresh_s, self.ack_s = save_wait_s, fresh_s, ack_s
        self._industry = None
        self._lines: list[Line] = []
        self._read_at: float | None = None
        #: target -> factories asked for while the game could not take a command (it was at the
        #: menu, loading, or the DLL was not in it yet): carried by :meth:`retry`.
        self.pending: dict[str, int] = {}

    # --- the game ---------------------------------------------------------------------------------

    def _ready(self):
        missing = [n for n in NEEDED if not cmdchannel.confirmed(n, layouts=self.layouts)]
        if missing:
            raise NotNow(f"{missing[0]}'s layout is not confirmed for this game build")
        channel = self.channel()
        if channel is None:
            raise NotNow("the command DLL is not in the game", later=True)
        return channel

    def _post(self, channel, name: str, **values):
        recipe = cmdchannel.recipe_for(name, layouts=self.layouts, **values)
        ack = channel.post_wait(recipe, self.ack_s)
        if ack is None:
            raise NotNow(f"{name}: no answer from the command DLL", later=True)
        if ack.refused:                                 # "no game yet": the menu or a loading screen
            raise NotNow(f"{name}: the command DLL refused it ({ack.refused})", later=True)
        return ack

    def _stamp(self):
        try:
            st = self.autosave.stat()
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size

    def _read(self, channel, force: bool = False) -> None:
        """The lines from a save written now. Kept ``fresh_s`` seconds, and kept in step with what
        this route posts, so a production answer of several orders costs one save."""
        now = self._clock()
        if not force and self._read_at is not None and now - self._read_at < self.fresh_s:
            return
        before = self._stamp()
        self._post(channel, SAVE, flag=1)
        end = now + self.save_wait_s
        last = None
        while self._clock() < end:
            self._sleep(0.5)
            stamp = self._stamp()
            # written and no longer growing: the same stamp on two looks, half a second apart
            if stamp is not None and stamp != before and stamp == last:
                break
            last = stamp
        else:
            raise NotNow("the game did not write the save that was asked for", later=True)
        text = self.autosave.read_text(encoding="utf-8", errors="replace")
        industry = save.read(text, self.tag)
        if industry.production is None:
            raise NotNow(f"the save has no production for {self.tag} (a binary save cannot be read)")
        self._industry, self._lines, self._read_at = industry, lines(industry), self._clock()

    def _of(self, target: str) -> list[Line]:
        out = []
        for row in self._lines:
            try:
                if row.kind and production.target_id(row.kind, self.index)[0] == target:
                    out.append(row)
            except Exception:  # noqa: BLE001 - an equipment the playset's files do not know
                continue
        return out

    # --- one order --------------------------------------------------------------------------------

    def _carry(self, target: str, want: int) -> tuple[list[str], bool]:
        """Post what brings ``target``'s lines to ``want`` factories. ``(what was done, refused)``:
        refused when the engine's own check turned a command down."""
        channel = self._ready()
        self._read(channel)
        todo = steps(self._of(target), want)
        done: list[str] = []
        if todo and todo[0][0] == "add":
            line = self._open(channel, target)
            if line is None:
                return [f"no line opened for {target}: the game refused each design tried"], True
            done.append(f"opened line {line.id} ({line.kind})")
            todo = steps([line], want)
        for step in todo:
            if step[0] == "remove":
                ack = self._post(channel, REMOVE, line_type=LINE_TYPE, line_id=step[1])
                if not ack.posted:
                    return [*done, f"the game refused closing line {step[1]}"], True
                self._lines = [r for r in self._lines if r.id != step[1]]
                done.append(f"closed line {step[1]}")
            else:
                _what, ident, delta = step
                ack = self._post(channel, FACTORIES, line_type=LINE_TYPE, line_id=ident, delta=delta)
                if not ack.posted:
                    return [*done, f"the game refused {delta:+d} factories on line {ident}"], True
                self._lines = [replace(r, factories=r.factories + delta) if r.id == ident else r
                               for r in self._lines]
                done.append(f"line {ident} {delta:+d} factories")
        return done, False

    def _open(self, channel, target: str) -> Line | None:
        country = self.indexes().get(self.tag)
        if not country:
            raise NotNow(f"{self.tag} is not in the install's country tags")
        known = {row.id for row in self._lines}
        for design in designs_for(self._industry, target, self.index)[:DESIGN_TRIES]:
            ack = self._post(channel, ADD, country=country, design_type=DESIGN_TYPE, design_id=design)
            if not ack.posted:
                continue
            self._read(channel, force=True)        # the new line's id is only in the game
            new = [r for r in self._lines if r.id not in known and r.design == design]
            if not new:
                raise NotNow(f"a line for design {design} was posted and is not in {self.tag}'s save")
            return new[-1]
        return None

    def retry(self) -> list[str]:
        """Carry the targets that had to wait (``pending``). What was done, per target; a target
        that still cannot be carried stays, one the engine refuses is dropped."""
        out = []
        for target, want in list(self.pending.items()):
            try:
                done, refused = self._carry(target, want)
            except NotNow as exc:
                if not exc.later:
                    del self.pending[target]
                    self._log(f"production {self.tag}: {target} -> {want} given up: {exc}")
                break                                   # the same cause holds for the rest
            except Exception as exc:  # noqa: BLE001
                del self.pending[target]
                self._read_at = None
                self._log(f"production {self.tag}: {target} -> {want} failed: {type(exc).__name__}: {exc}")
                continue
            del self.pending[target]
            if refused:
                self._read_at = None
            what = "; ".join(done) if done else f"the lines already ask for {want}"
            out.append(f"{target} -> {want}: {what}")
            self._log(f"production {self.tag}: {out[-1]} (carried late)")
        return out

    def __call__(self, order: dict):
        from .baked import Delivered

        got = self.mod(order)
        args = order.get("arguments") or {}
        if order.get("name") != "production_target" or not getattr(got, "ok", False):
            return got                      # the mod route refused it (no such equipment, a bad number)
        try:
            target, kind = production.target_id(args.get("equipment"), self.index)
            if kind == production.HULL or target in production.SHIP_TYPES or target == "convoy":
                raise NotNow("ship and convoy lines are not carried by the command route")
            want = 0 if args.get("clear") else int(args.get("factories"))
            self.pending.pop(target, None)
            try:
                done, refused = self._carry(target, want)
            except NotNow as exc:
                if exc.later:
                    self.pending[target] = want
                raise
        except NotNow as exc:
            self._log(f"production {self.tag}: command route not used: {exc}")
            later = "; they are edited once the game takes commands" if exc.later else ""
            return replace(got, text=f"{got.text} (the lines were not edited: {exc}{later})")
        except Exception as exc:  # noqa: BLE001 - the mod route's delivery stands
            self._read_at = None
            self._log(f"production {self.tag}: command route failed: {type(exc).__name__}: {exc}")
            return replace(got, text=f"{got.text} (the lines were not edited: {type(exc).__name__}: {exc})")
        if refused:
            self._read_at = None            # what the lines are is no longer known
        what = "; ".join(done) if done else f"the lines already ask for {want}"
        self._log(f"production {self.tag}: {target} -> {want}: {what}")
        return Delivered("live", not refused, text=f"{got.text}; on the lines: {what}", guard=refused)
