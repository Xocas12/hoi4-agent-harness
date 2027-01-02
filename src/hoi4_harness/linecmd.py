"""The production screen's own line commands (#1348): set how many factories a line asks for,
move a line up or down the list, close a line.

A production_target only adds factories to a family's first line; a line the lines above starve
stays starved (#1342). A person fixes that with the screen's +/-, arrows and close button, which
post these commands (``cmd_layouts.json``, confirmed in the rig: #546):

* ``CAddProductionLineFactoriesCommand`` {line, delta};
* ``CChangeProductionLinePriorityCommand`` {line, priority}: 0 is the top of the whole list;
* ``CRemoveProductionLineCommand`` {line}.

The orders themselves have not been seen live, so they are offered only with ``unproven=production``
(``--command-route production-unproven``) until they are (:data:`SEEN_LIVE`).

The game's AI runs the country's production as well. It took a line edit back within two game
days in the rig, and in V1-B's saves it changed what lines ask for and reordered them. Nothing
here holds a line: what was set is remembered, and the briefing says when a later save differs.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import hooks
from . import industry_save as save
from .deskcmd import SAVE, SAVE_WAIT_S, EventRoute, Refused, _Route, parsing, save_for, shared_save
from .prodcmd import NotNow, _day

FACTORIES = "CAddProductionLineFactoriesCommand"
MOVE = "CChangeProductionLinePriorityCommand"
REMOVE = "CRemoveProductionLineCommand"
#: order -> the command it posts
ORDERS = {"set_line_factories": FACTORIES, "move_line": MOVE, "close_line": REMOVE}
#: Set once the three orders have been read back from a live game: then no opt-in is needed.
SEEN_LIVE = False
#: common/defines/00_defines.lua, NProduction: *_MAX_*_FACTORIES_PER_LINE
MAX_MILITARY, MAX_NAVAL, MAX_CONVOY, MAX_CAPITAL = 150, 10, 15, 5
_KINDS = {"military_lines": "military", "naval_lines": "naval"}
_BUILDING = {"military": ("arms_factory", "military factories"), "naval": ("dockyard", "dockyards")}
FILE = "line_orders.json"
#: tag -> its route, for the briefing and the production view
ROUTES: dict[str, LineRoute] = {}


@dataclass(frozen=True)
class Line:
    id: int
    type: int
    kind: str           # military | naval
    equipment: str      # the design's equipment as the save names it
    asked: int
    held: int
    priority: int
    place: int = 0      # 1-based, among the lines of its kind, as the screen lists them


def lines(industry) -> list[Line]:
    """The country's military and naval lines, each kind in screen order with its place."""
    out: list[Line] = []
    for key, body in industry.production or []:
        if key not in _KINDS or not isinstance(body, list):
            continue
        ident = save.get(body, "id")
        ref = save.ref(save.get(body, "equipment_variant_index"))
        try:
            out.append(Line(int(save.get(ident, "id")), int(save.get(ident, "type")), _KINDS[key],
                            industry.designs.get(ref, ("?",))[0],
                            int(save.num(save.get(body, "requested_factories"))),
                            int(save.num(save.get(body, "active_factories"))),
                            int(save.num(save.get(body, "priority")))))
        except (TypeError, ValueError):
            continue
    placed: list[Line] = []
    for kind in _BUILDING:
        mine = sorted((r for r in out if r.kind == kind), key=lambda r: r.priority)
        placed += [Line(**{**r.__dict__, "place": n}) for n, r in enumerate(mine, 1)]
    return placed


def owned(industry, tag: str, kind: str, have: list[Line]) -> int:
    """The country's military factories or dockyards: those of the states it controls, and never
    fewer than are at work (licences and the like are in no state)."""
    building = _BUILDING[kind][0]
    total = 0
    for state in industry.states.values():
        owner = str(save.get(state, "owner", ""))
        if str(save.get(state, "controller", "") or owner) == tag:
            buildings = save.get(state, "buildings")
            if isinstance(buildings, list):
                total += sum(int(save.num(save.get(v, "level"))) for k, v in buildings
                             if k == building and isinstance(v, list))
    return max(total, sum(r.held for r in have if r.kind == kind))


def line_cap(row: Line, index) -> int:
    if row.kind == "military":
        return MAX_MILITARY
    if row.equipment.startswith("convoy"):
        return MAX_CONVOY
    if row.equipment.startswith(("ship_hull_heavy", "ship_hull_carrier")):
        return MAX_CAPITAL
    return MAX_NAVAL


def _named(row: Line) -> str:
    return f"{row.equipment} (line {row.id}, {row.kind} place {row.place})"


def find(have: list[Line], wanted) -> Line:
    """The line ``wanted`` names: its id in the production view, or its equipment when one line
    alone builds it."""
    text = str(wanted or "").strip()
    found = [r for r in have if str(r.id) == text] or [r for r in have if r.equipment == text]
    if len(found) == 1:
        return found[0]
    listed = "; ".join(f"{_named(r)} {r.held}/{r.asked}" for r in have) or "you have no line"
    why = "several lines build it, name one by id" if found else "there is no such line"
    raise Refused(f"{text!r}: {why} (lines: {listed})")


def plan(name: str, args: dict, industry, tag: str, index) -> tuple[dict, str, dict]:
    """``(the command's arguments, what it does in words, what to remember)`` for an order against
    a save's industry; :class:`Refused`, naming the condition, when the screen would not do it."""
    have = lines(industry)
    row = find(have, args.get("line"))
    values = {"line_type": row.type, "line_id": row.id}
    noun = _BUILDING[row.kind][1]
    if name == "close_line":
        return values, (f"{_named(row)} is closed; its efficiency and the progress on its current "
                        "unit are lost"), {"closed": True, "equipment": row.equipment}
    mine = [r for r in have if r.kind == row.kind]
    if name == "move_line":
        place = args.get("place")
        if isinstance(place, bool) or not isinstance(place, int) or not 1 <= place <= len(mine):
            raise Refused(f"place is 1 (the top) to {len(mine)}, your {row.kind} lines; got {place!r}")
        if place == row.place:
            raise Refused(f"{_named(row)} is at place {place} already")
        values["priority"] = mine[place - 1].priority
        words = (f"{_named(row)} moves to place {place}; factories are filled from the top, and each "
                 "that changes line starts again at low efficiency")
        return values, words, {"place": place, "equipment": row.equipment}
    want = args.get("factories")
    total = owned(industry, tag, row.kind, have)
    cap = line_cap(row, index)
    if isinstance(want, bool) or not isinstance(want, int) or want < 0:
        raise Refused(f"factories is a whole number from 0, got {want!r}")
    if want == row.asked:
        raise Refused(f"{_named(row)} asks for {want} already")
    if want > cap:
        raise Refused(f"a line of {row.equipment} takes at most {cap} {noun}")
    if want > total:
        raise Refused(f"you have {total} {noun}; a line cannot use more")
    values["delta"] = want - row.asked
    words = f"{_named(row)} asks for {want} {noun} instead of {row.asked}"
    above = sum(r.asked for r in mine if r.place < row.place)
    room = max(0, total - above)
    if want > room:
        words += (f"; the lines above ask for {above} of your {total}, so it can hold only {room}: "
                  "move it up (move_line) or take factories off a line above")
    words += ("; each factory added starts at low efficiency and builds it up over time"
              if want > row.asked else
              "; the efficiency of a factory taken off decays while it is not used")
    return values, words, {"factories": want, "equipment": row.equipment}


class LineRoute(_Route):
    """``route(order, rule) -> Delivered`` for the three line orders (Delivery.command_routes).
    No mod route stands behind them: what cannot be posted is refused with the reason."""

    kind = "production"
    needed = (*ORDERS.values(), SAVE)

    def __init__(self, tag: str, channel: Callable, autosave: Path,
                 indexes: Callable[[], dict[str, int]], index=None, run_dir: Path | None = None, *,
                 save_wait_s: float = SAVE_WAIT_S, **kw):
        super().__init__(tag, lambda order, rule=None: None, channel, indexes, **kw)
        self.autosave, self.index, self.save_wait_s = Path(autosave), index, save_wait_s
        self.file = Path(run_dir) / f"{self.tag.lower()}_{FILE}" if run_dir else None
        try:
            self.book: dict = json.loads(self.file.read_text(encoding="utf-8"))
        except (AttributeError, OSError, ValueError):
            self.book = {}

    _stamp = EventRoute._stamp
    _save = EventRoute._save

    def usable(self) -> bool:
        return (SEEN_LIVE or self.unproven) and all(self._usable(n) for n in self.needed)

    def __call__(self, order: dict, rule: str | None = None):
        from .baked import Delivered

        name = str((order or {}).get("name"))
        args = dict((order or {}).get("arguments") or {})
        try:
            channel = self._ready()
            for again in (False, True):
                text = save_for(self, channel, fresh=again)
                with parsing(self.tag):
                    industry = save.read(text, self.tag)
                try:
                    if industry.production is None:
                        raise NotNow(f"the save has no production for {self.tag}")
                    values, words, keep = plan(name, args, industry, self.tag, self.index)
                    break
                except (Refused, NotNow):
                    # #1572: placed by a save another read had asked for, and not allowed as
                    # that one shows the lines: once more, by a save asked for now
                    if again or not shared_save(self):
                        raise
            ack = self._post(channel, ORDERS[name], **values)
        except Refused as exc:
            self._log(f"lines {self.tag}: {name}: {exc}; nothing posted")
            return Delivered("live", False, guard=True, text=f"{name} refused: {exc}")
        except NotNow as exc:
            self._log(f"lines {self.tag}: {name}: {exc}")
            return Delivered("live", False, guard=exc.later, text=f"{name} not carried: {exc}")
        except Exception as exc:  # noqa: BLE001 - said, and nothing else carries it
            self._log(f"lines {self.tag}: {name} failed: {type(exc).__name__}: {exc}")
            return Delivered("live", False, text=f"{name} not carried: {type(exc).__name__}: {exc}")
        if ack.refused or not ack.posted:
            why = ack.refused or "refused by the game's own check"
            self._log(f"lines {self.tag}: {name} not posted: {why}")
            return Delivered("live", False, guard=not ack.refused, text=f"{name}: {why}")
        self._remember(str(values["line_id"]), keep, industry.date)
        self._log(f"lines {self.tag}: {words}")
        return Delivered("live", True, text=f"{name}: {words}. Posted as the production screen's own "
                                             "command. The game's AI also runs these lines and may "
                                             "change them back; the briefing says if it does")

    def _remember(self, ident: str, keep: dict, date: str) -> None:
        entry = {} if keep.get("closed") else self.book.get(ident, {})
        self.book[ident] = {**entry, **keep, "date": date}
        if self.file is not None:
            try:
                self.file.write_text(json.dumps(self.book), encoding="utf-8")
            except OSError:
                pass


def changed_back(book: dict, industry) -> list[str]:
    """What a later save shows differently from what was set (``book``: line id -> the order)."""
    have = lines(industry)
    by_id = {str(r.id): r for r in have}
    out = []
    for ident, entry in book.items():
        if _day(industry.date) <= _day(entry["date"]):
            continue
        name = f"{entry['equipment']} (line {ident})"
        row = by_id.get(ident)
        if entry.get("closed"):
            again = [r for r in have if r.equipment == entry["equipment"]]
            if row is not None:
                out.append(f"{name}: closed by you, open again")
            elif again:
                out.append(f"{name}: closed by you; a line for it is open again (line {again[0].id})")
            continue
        if row is None:
            out.append(f"{name}: the line is gone")
            continue
        if "factories" in entry and row.asked != entry["factories"]:
            out.append(f"{name}: you set {entry['factories']} factories, it now asks for {row.asked}")
        if "place" in entry and row.place != entry["place"]:
            out.append(f"{name}: you put it at place {entry['place']}, it is at {row.place}")
    return out


@hooks.government
def lines_changed(ctx):
    route = ROUTES.get(ctx.tag.upper())
    if route is None or not route.book:
        return []
    industry = save.from_context(ctx)
    if industry is None or industry.production is None:
        return []
    found = changed_back(route.book, industry)
    if not found:
        return []
    return [f"- production lines no longer as you set them, in the {industry.date} save (the game's "
            "AI runs them too): " + "; ".join(found[:8])]


_LINE = {"type": "string", "description": "The line: its id in the production view (or its "
                                          "equipment, when one line alone builds it)."}
_ONLY = ("goes only through the production screen's own command (the command DLL, "
         "production=command and unproven=production until seen live), and this game has no such "
         "route")
_AI = ("The game's AI also runs your production: it has changed a line back within days, and the "
       "briefing says when it does.")


@hooks.order(
    "set_line_factories",
    "Set how many factories (dockyards on a naval line) one production line asks for, as the +/- on "
    "the production screen does (DLL). Lines are filled from the top of the list, so a line can "
    "hold only what the lines above leave. Factories added start at low efficiency; those taken "
    f"off lose theirs while unused. Refused with the condition when the screen would not do it. {_AI}",
    {"type": "object", "properties": {"line": _LINE, "factories": {"type": "integer", "minimum": 0}},
     "required": ["line", "factories"]})
def set_line_factories(args: dict, tag: str, index) -> list[str]:
    raise hooks.OrderError(f"set_line_factories {_ONLY}")


@hooks.order(
    "move_line",
    "Move a production line up or down its list, as the arrows on the production screen do (DLL). "
    "place: 1 is the top; military and naval lines are listed apart. Factories are filled from "
    "the top, so moving a starved line up takes them from the lines below; each that changes line "
    f"starts again at low efficiency. {_AI}",
    {"type": "object", "properties": {"line": _LINE, "place": {"type": "integer", "minimum": 1}},
     "required": ["line", "place"]})
def move_line(args: dict, tag: str, index) -> list[str]:
    raise hooks.OrderError(f"move_line {_ONLY}")


@hooks.order(
    "close_line",
    "Close a production line, as the production screen's close button does (DLL): its efficiency "
    f"and the progress on its current unit are lost, and its factories are free. {_AI}",
    {"type": "object", "properties": {"line": _LINE}, "required": ["line"]})
def close_line(args: dict, tag: str, index) -> list[str]:
    raise hooks.OrderError(f"close_line {_ONLY}")
