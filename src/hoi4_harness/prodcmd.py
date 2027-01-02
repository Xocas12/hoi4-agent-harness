"""The production command route (#502): a production_target carried out on the production lines
themselves, through the command DLL, at the engine's own checks.

The mod route (production.py) tells the country's AI to keep at least N factories on an equipment
family; rehearsal 8 saw those minimums not held. This route makes the minimum true at once, with
what the production screen posts: more factories on the family's first line
(``CAddProductionLineFactoriesCommand``), or a new line when the family has none
(``CAddProductionLineCommand``). A target is a floor, as the model is told: lines that already ask
for N or more are left alone, and a dropped target (``clear``) closes nothing; the AI keeps what
is above the floor. The mod's order is delivered as well, first: the AI runs the country's
production and took a line edit back within two game days in the rig, so the standing minimum
is what keeps the edit.

What the lines are comes from a save the route asks the game for (``CAutosave``, which also
writes while paused), not from an older one: the AI moves factories every day.

The route leaves the lines alone, and says so in the order's text, when the mod's order is not in
the game (refused, or only in the plan), the DLL is not in the game, a layout it needs is not
confirmed for this build, the save cannot be read, or the target is a ship (dockyard lines are not
proven). A new line is not opened when the country's number is not known (country_index.py: a
playset with its own country tags) or the country has no design of its own. Causes that pass (no
game loaded yet, the mod's order still queued, no save written) keep the target for the next
month's review.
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
ADD, FACTORIES, SAVE = "CAddProductionLineCommand", "CAddProductionLineFactoriesCommand", "CAutosave"
NEEDED = (ADD, FACTORIES, SAVE)
#: Seconds a read of the lines is used again (a production answer is several orders in a row).
FRESH_S = 30.0
#: Seconds to wait for the save the route asked for.
SAVE_WAIT_S = 90.0
#: Designs tried for a new line, newest first, when the engine refuses one.
DESIGN_TRIES = 3
#: The last line of a 1.20 text save, written after every block has closed (#544).
_CHECKSUM = re.compile(r'(?:\A|\n)checksum="[0-9A-Fa-f]+"\Z')


def whole(text: str) -> bool:
    """A save written to its end: every brace closed, and the text ends where a save ends. A 1.20
    text save ends with ``checksum="..."`` (after ``statistics_collection_enabled=no``), not with
    a brace (#544); a save that ends with its last block's ``}`` is taken as well. One cut off
    mid-write ends anywhere else, or with braces still open."""
    if text.count("{") != text.count("}"):
        return False
    # Where the text ends without its trailing white space: found from its end, where
    # ``text.rstrip()`` made a copy of the whole text to drop a line break (150 MB for a 1941
    # save, #973).
    end = len(text)
    while end and text[end - 1].isspace():
        end -= 1
    if text.endswith("}", 0, end):
        return True
    # The checksum line is the save's last line, so it starts at the last line break (or the
    # text is that line alone). Looked for from there: from the text's first character the
    # pattern was tried at each of a 75 MB save's four million lines, 2 to 2.8 s for every
    # save read by the production ledger, the production route and the desk (#637).
    return _CHECKSUM.search(text, max(text.rfind("\n", 0, end), 0), end) is not None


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
                       int(save.get(design, "id")), "", int(save.get(body, "requested_factories")),
                       int(save.num(save.get(body, "priority"))))
        except (TypeError, ValueError):
            continue                        # the caller sees fewer rows than military_lines
        kind = industry.designs.get(str(row.design), ("", "", ""))[0]
        out.append(replace(row, kind=kind))
    return sorted(out, key=lambda r: r.priority)


_TAG = re.compile(r"\s*([A-Z][A-Z0-9]{2})\s*=")


def tag_indexes(game_dir: Path, mods=()) -> dict[str, int]:
    """Tag -> the index the engine knows a country by: its 1-based place in the install's
    common/country_tags files, read in name order. NotNow when a mod of the playset has
    country tags of its own: country_index.py then takes the numbers from the running game's save."""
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


def _day(date: str) -> tuple:
    """``1945.2.7.17`` as numbers, so that dates compare."""
    return tuple(int(p) for p in date.split(".") if p.isdigit())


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
    """What to post so the lines in ``have`` (one family's, in list order) ask for at least
    ``want`` factories in all: ``("factories", line id, delta)`` on the first line, or
    ``("add", want)`` when there is no line (a new one opens with one factory). Nothing when they
    already ask for that many: a target is a floor, and nothing is ever taken off a line."""
    total = sum(row.factories for row in have)
    if want <= total:
        return []
    if not have:
        return [("add", want)]
    return [("factories", have[0].id, want - total)]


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
        self._day: tuple = ()
        self._unsure = False
        self._wait_until, self._wait_why = float("-inf"), ""
        #: target -> factories asked for while the game could not take a command (it was at the
        #: menu, loading, or the DLL was not in it yet): carried by :meth:`retry`.
        self.pending: dict[str, int] = {}
        #: what the last :meth:`retry` could not carry: ``(what, text)``
        self.unsettled: list[tuple[str, str]] = []

    # --- the game ---------------------------------------------------------------------------------

    def _ready(self):
        missing = [n for n in NEEDED if not cmdchannel.confirmed(n, layouts=self.layouts)]
        if missing:
            raise NotNow(cmdchannel.not_posted(missing[0], "production", layouts=self.layouts,
                                               can_opt_in=False))
        channel = self.channel()
        if channel is None:
            raise NotNow("the command DLL is not in the game", later=True)
        return channel

    def _post(self, channel, name: str, **values):
        from . import save_guard

        recipe = cmdchannel.recipe_for(name, layouts=self.layouts, **values)
        with save_guard.posting("production"):      # #1572: a production post, for the reads
            ack = channel.post_wait(recipe, self.ack_s)
        if not ack:
            # cmdchannel.Pending (#681): sent and still queued; posting the same command again
            # asks for its late ack first, so it never runs twice
            raise NotNow(f"{name}: {ack.text}" if isinstance(ack, cmdchannel.Pending)
                         else f"{name}: no answer from the command DLL", later=True)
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
        this route posts, so a production answer of several orders costs one save. The save must
        be whole (every brace closed) and no older than the last one read: another responder's
        save, or one still being written, is not taken for the game's state."""
        now = self._clock()
        if not force and self._read_at is not None and now - self._read_at < self.fresh_s:
            return
        self._read_at = None
        from . import save_guard

        # one path for every harness save: a person's own autosave is put back (#1090). #1572,
        # with nobody playing: the newest save when it was asked for after this country's last
        # production post and is a few game days old at the most; one of now for a read-back
        saved = save_guard.guarded(lambda: self._post(channel, SAVE, flag=1), autosave=self.autosave,
                                   wait_s=self.save_wait_s, clock=self._clock, sleep=self._sleep,
                                   need=save_guard.now() if force else save_guard.recent("production"),
                                   why=f"{self.tag}'s read of the production lines")
        if saved.ack is None or not saved.ack.posted:
            raise NotNow(saved.why or "the game did not take the save request", later=True)
        if saved.path is None:
            raise NotNow("the game did not write the save that was asked for", later=True)
        from . import heavy
        from .adapters import savegame as sg

        # #1553: the read and its parse are one heavy job with one turn, at the front of the
        # line (this is an order's read). The text is the one every reader of this save in the
        # process shares, read through a shared handle (#1554).
        with heavy.turn(f"{self.tag}'s read of a save for an order", first=True):
            text = sg.opened_text(saved.path)
            if not text.startswith("HOI4txt"):          # a binary save is never whole text: given up
                raise NotNow(f"the save has no production for {self.tag} (a binary save cannot be "
                             "read)")
            if not whole(text):
                raise NotNow("the save was not whole when it was read", later=True)
            industry = save.read(text, self.tag)
        if industry.production is None:
            raise NotNow(f"the save has no production for {self.tag} (a binary save cannot be read)")
        day = _day(industry.date)
        if day < self._day:
            raise NotNow(f"the save is of {industry.date}, older than the last one read", later=True)
        rows = lines(industry)
        asked = sum(1 for key, _body in industry.production if key == "military_lines")
        #: a line that could not be read, or whose design is not in the save: the family's lines
        #: may be undercounted, so no new line is opened on this read
        self._unsure = asked != len(rows) or any(not row.kind for row in rows)
        self._industry, self._lines, self._day, self._read_at = industry, rows, day, self._clock()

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
        """Post what brings ``target``'s lines to at least ``want`` factories. ``(what was done,
        refused)``: refused when the engine's own check turned a command down. Any failure
        forgets what the lines were (a command may have been taken without its answer), and a
        passing one (NotNow.later) is not tried again for ``fresh_s`` seconds: the other orders of
        the same answer wait with it instead of each paying the same wait."""
        if self._clock() < self._wait_until:
            raise NotNow(self._wait_why, later=True)
        try:
            done, refused = self._edit(target, want)
            if refused:
                self._read_at = None        # what the lines are is no longer known
            return done, refused
        except (cmdchannel.NotReady, OSError) as exc:   # the game left, the pipe or the save is busy
            self._read_at = None
            self._wait_until, self._wait_why = self._clock() + self.fresh_s, f"{type(exc).__name__}: {exc}"
            raise NotNow(self._wait_why, later=True) from exc
        except NotNow as exc:
            self._read_at = None
            if exc.later:
                self._wait_until, self._wait_why = self._clock() + self.fresh_s, str(exc)
            raise
        except Exception:
            self._read_at = None
            raise

    def _edit(self, target: str, want: int) -> tuple[list[str], bool]:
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
        for _what, ident, delta in todo:
            ack = self._post(channel, FACTORIES, line_type=LINE_TYPE, line_id=ident, delta=delta)
            if not ack.posted:
                return [*done, f"the game refused {delta:+d} factories on line {ident}"], True
            self._lines = [replace(r, factories=r.factories + delta) if r.id == ident else r
                           for r in self._lines]
            done.append(f"line {ident} {delta:+d} factories")
        return done, False

    def _open(self, channel, target: str) -> Line | None:
        if self._unsure:
            raise NotNow("a production line in the save could not be read, so no line is opened")
        country = self.indexes().get(self.tag)
        if not country:
            raise NotNow(f"{self.tag} is not in the install's country tags")
        known = {row.id for row in self._lines}
        designs = designs_for(self._industry, target, self.index)[:DESIGN_TRIES]
        if not designs:
            raise NotNow(f"{self.tag} has no design of its own for {target}")
        for design in designs:
            ack = self._post(channel, ADD, country=country, design_type=DESIGN_TYPE, design_id=design)
            if not ack.posted:
                continue
            for _look in range(2):                 # the new line's id is only in the game
                self._read(channel, force=True)
                new = [r for r in self._lines if r.id not in known and r.design == design]
                if new:
                    return new[-1]
            raise NotNow(f"a line for design {design} was posted and is not in {self.tag}'s save; "
                         "nothing more is posted for it")
        return None

    def retry(self) -> list[str]:
        """Carry the targets that had to wait (``pending``), from a save written now. What was
        done, per target; a target that still cannot be carried stays, one that never can be (or
        that the engine refuses) is dropped. What did not happen is logged with its reason, once
        per target, and kept in ``unsettled`` as ``(what, text)`` rows ("waits", "given up",
        "failed") for the desk's record (#544): a wait that never ends is seen, not silent."""
        out: list[str] = []
        self.unsettled = []
        self._read_at = None                # the game has run since: the lines are read again
        self._wait_until = float("-inf")
        waiting = list(self.pending.items())
        for n, (target, want) in enumerate(waiting):
            try:
                done, refused = self._carry(target, want)
            except NotNow as exc:
                if exc.later:
                    for left, still in waiting[n:]:         # the same cause holds for the rest
                        self._unsettled("waits", f"{left} -> {still} waits: {exc}")
                    break
                del self.pending[target]
                self._unsettled("given up", f"{target} -> {want} given up: {exc}")
                continue
            except Exception as exc:  # noqa: BLE001
                del self.pending[target]
                self._unsettled("failed", f"{target} -> {want} failed: {type(exc).__name__}: {exc}")
                continue
            del self.pending[target]
            what = "; ".join(done) if done else f"the lines already ask for {want} or more"
            out.append(f"{target} -> {want}: {what}")
            self._log(f"production {self.tag}: {out[-1]} (carried late)")
        return out

    def _unsettled(self, what: str, text: str) -> None:
        # logged once, by the desk's record of it (Desk.month): the route and the desk share a log
        self.unsettled.append((what, text))

    def __call__(self, order: dict):
        got = self.mod(order)
        args = order.get("arguments") or {}
        if order.get("name") != "production_target":
            return got
        try:
            target, kind = production.target_id(args.get("equipment"), self.index)
        except Exception as exc:  # noqa: BLE001 - not an equipment of this playset
            self._log(f"production {self.tag}: command route not used: {exc}")
            return got
        if args.get("clear"):
            self.pending.pop(target, None)  # dropped: nothing waits for it, and no line is closed
        channel = getattr(got, "channel", None)
        if not getattr(got, "ok", False) or channel not in ("live", "queued"):
            return got                      # refused, or only in the plan: no minimum stands behind an edit
        if args.get("clear"):
            return replace(got, text=f"{got.text}; the lines are left as they are")
        try:
            if kind == production.HULL or target in production.SHIP_TYPES or target == "convoy":
                raise NotNow("ship and convoy lines are not carried by the command route")
            want = int(args.get("factories"))
            self.pending.pop(target, None)
            if channel == "queued":
                # the minimum is not in the game yet: an edit now would have nothing behind it
                self.pending[target] = want
                raise NotNow("the mod's order is still waiting for the game", later=True)
            try:
                done, refused = self._carry(target, want)
            except NotNow as exc:
                if exc.later:
                    self.pending[target] = want
                raise
        except NotNow as exc:
            self._log(f"production {self.tag}: command route not used: {exc}")
            later = "; they are edited at the next month's review" if exc.later else ""
            return replace(got, text=f"{got.text} (the lines were not edited: {exc}{later})")
        except Exception as exc:  # noqa: BLE001 - the mod route's delivery stands
            self._log(f"production {self.tag}: command route failed: {type(exc).__name__}: {exc}")
            return replace(got, text=f"{got.text} (the lines were not edited: {type(exc).__name__}: {exc})")
        what = "; ".join(done) if done else f"the lines already ask for {want} or more"
        self._log(f"production {self.tag}: {target} -> {want}: {what}")
        # the mod's result with the edit's: its channel and item are kept
        return replace(got, ok=not refused, guard=refused, text=f"{got.text}; on the lines: {what}")
