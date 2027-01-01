"""What a newer save shows of the team's orders, and what changed without one (docs/team-play.md).

Two questions, both answered from the save alone:

* did an order the game took come to stand? ``posted`` becomes ``shown`` or, when a save made well
  after it still does not have it, ``not_shown``. Kinds a save cannot answer for stay ``posted``.
* in a person's country: which wing, fleet, line, research slot, law or template of a model's area
  changed although no order of the model asked for it? Those are the person's for a while
  (``state.held``), and the gate refuses orders on them. The save cannot tell a person's click from
  something the game did, so the words are "changed, not by you".
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field

from . import ledger as L
from .roster import PERSON
from .state import date_text, hours

#: A save this many game hours after an order that still does not show it: it did not hold.
LATE_HOURS = 24 * 14
#: An order this close before a save may not be in it yet.
SOON_HOURS = 2
_DATE = re.compile(r'(?m)^date="?([\d.]+)')
#: Which objects each area has in a picture.
AREAS = {"air": ("wing",), "navy": ("fleet",), "production": ("line",), "research": ("tech",),
         "politics": ("law",), "templates": ("template",), "fronts": ("army",)}


@dataclass
class Picture:
    """One save, cut down to what is compared."""

    hour: int | None = None
    #: object id (gate.objects_of's) -> its value, comparable.
    things: dict[str, object] = field(default_factory=dict)
    #: airnavy_cmd.World, for the exact check of wing and fleet orders.
    world: object = None
    read: set[str] = field(default_factory=set)
    #: another name an order may use for a thing (a line by its equipment, an army by its name) ->
    #: the things it means.
    same: dict[str, set[str]] = field(default_factory=dict)
    #: plancmd.Army of each, for the exact check of army plan orders.
    armies: list = field(default_factory=list)

    def real(self, thing: str) -> set[str]:
        return self.same.get(thing) or {thing}


def _air_navy(text: str, tag: str, out: Picture, areas: set[str]) -> None:
    from .. import airnavy_cmd

    w = out.world = airnavy_cmd.world(text, tag)
    if "air" in areas:
        for x in w.wings.values():
            out.things[f"wing:{x.id}"] = (x.mission, x.region, x.period)
        out.read.add("wing")
    if "navy" in areas:
        for x in w.task_forces.values():
            out.things[f"fleet:{x.id}"] = (x.mission, tuple(sorted(x.regions)), x.engagement)
        out.read.add("fleet")


def _lines(text: str, tag: str, out: Picture) -> None:
    from .. import industry_save, linecmd

    industry = industry_save.read(text, tag)
    if industry.production is None:
        return
    for row in linecmd.lines(industry):
        out.things[f"line:{row.id}"] = row.asked
        out.same.setdefault(f"line:{row.equipment.lower()}", set()).add(f"line:{row.id}")
    out.read.add("line")


def _armies(text: str, tag: str, out: Picture) -> None:
    from ..plancmd import armies

    out.armies = armies(text, tag)
    for a in out.armies:
        out.things[f"army:{a.id}"] = (a.pace, {p.id: p.on for p in a.plans})
        out.same.setdefault(f"army:{a.name.lower()}", set()).add(f"army:{a.id}")
    out.read.add("army")


def _alike(kind: str, before, now) -> bool:
    """Nobody touched it. An army's plan that is finished or newly drawn says nothing of its card:
    only its pace, and the switch of a plan both saves have, do."""
    if kind != "army" or None in (before, now):
        return before == now
    return before[0] == now[0] and all(now[1][i] == on for i, on in before[1].items() if i in now[1])


def _country(text: str, tag: str, areas: set[str], out: Picture) -> None:
    from .. import savescan as S

    scan = S.SaveScan(text)
    if "research" in areas:
        block = scan.country(tag, "technology")
        if block:
            for name in (block.get("slots") or {}) if isinstance(block.get("slots"), dict) else ():
                out.things[f"tech:{str(name).lower()}"] = True
            out.read.add("tech")
    if "politics" in areas:
        politics = scan.country(tag, "politics")
        if politics:
            for ident in S.items(politics.get("ideas")):
                if isinstance(ident, str):
                    out.things[f"law:{ident.lower()}"] = True
            out.read.add("law")


def _templates(text: str, tag: str, out: Picture) -> None:
    from ..template_designer import read_templates

    for t in read_templates(text, tag):
        out.things[f"template:{t.name.lower()}"] = (tuple(t.regiments), tuple(t.support),
                                                    tuple(t.regimental))
    out.read.add("template")


def picture(text: str, tag: str, areas: set[str], log: Callable[[str], None] | None = None) -> Picture:
    """What ``text`` says of ``tag``'s objects in ``areas``. A part that cannot be read is left
    out: nothing is concluded from it."""
    date = _DATE.search(text[:4000])
    out = Picture(hours(date.group(1)) if date else None)       # not airnavy_cmd's: another epoch
    steps = [({"air", "navy"}, lambda: _air_navy(text, tag, out, areas)),
             ({"production"}, lambda: _lines(text, tag, out)),
             ({"research", "politics"}, lambda: _country(text, tag, areas, out)),
             ({"templates"}, lambda: _templates(text, tag, out)),
             ({"fronts"}, lambda: _armies(text, tag, out))]
    for wanted, step in steps:
        if wanted & areas:
            try:
                step()
            except Exception as exc:  # noqa: BLE001 - an unread part proves nothing
                if log is not None:
                    log(f"team {tag}: save: {', '.join(sorted(wanted))}: {type(exc).__name__}: {exc}")
    return out


def stands(order: dict, pic: Picture) -> bool | None:
    """Whether the save has what ``order`` asked for; None: a save cannot say."""
    name = str(order.get("name") or "")
    args = order.get("arguments") or {}
    if name in ("wing_order", "fleet_order") and pic.world is not None:
        from .. import airnavy_cmd as A

        try:
            plan = (A.plan_wing if name == "wing_order" else A.plan_fleet)(args, pic.world)
        except Exception:  # noqa: BLE001 - the unit is gone, or the screen would not offer it now
            return None
        if plan.check is None or not plan.ids:
            return None
        found = [A.shows(pic.world, plan.kind, i, plan.check) for i in plan.ids]
        return None if any(f is None for f in found) else all(found)
    if name == "change_law" and "law" in pic.read:
        return f"law:{str(args.get('law') or '').lower()}" in pic.things
    if name == "set_research" and "tech" in pic.read:
        # in a slot, or already researched: only the first is in the picture
        return True if f"tech:{str(args.get('technology') or '').lower()}" in pic.things else None
    if name in ("set_line_factories", "close_line") and "line" in pic.read:
        mine = pic.real(f"line:{str(args.get('line') or '').lower()}") & set(pic.things)
        if name == "close_line":
            return not mine
        return pic.things[next(iter(mine))] == args.get("factories") if len(mine) == 1 else None
    if name == "army_plan" and "army" in pic.read:
        from ..plancmd import shown

        return shown(args, pic.armies)
    return None


class Hands:
    """``crew.save_listeners`` entry: ``hands(text, hour)`` after each new save."""

    def __init__(self, crew, *, days: int = 60,
                 laws: Callable[[], dict[str, list[str]]] | None = None,
                 read: Callable[..., Picture] = picture):
        self.crew, self.days, self._read = crew, days, read
        #: law id -> every law of its group (they replace each other). An idea of the country that
        #: is in no group is a spirit or an advisor, not a law the person chose.
        self._laws, self._groups = laws, None
        self.last: Picture | None = None
        self._timeline: int | None = None

    def _areas(self) -> set[str]:
        """The areas worth reading: a model's, and in a model's own country only those with an
        order to look for."""
        s = self.crew.state
        mine = {a for a, who in s.owners().items() if who != PERSON and a in AREAS}
        if self.crew.roster.seat == PERSON:
            return mine
        waiting = {a for r in self.crew.ledger.rows(L.POSTED, L.UNKNOWN, timeline=s.timeline)
                   for a in r.get("areas") or []}
        return mine & waiting

    def __call__(self, text: str, hour: int | None = None) -> None:
        areas = self._areas()
        if not areas:
            self.last = None
            return
        pic = self._read(text, self.crew.tag, areas, self.crew.r._log)
        if pic.hour is None:
            pic.hour = hour
        self._outcomes(pic)
        if self.crew.roster.seat == PERSON:
            self._changes(pic)
        self.last, self._timeline = pic, self.crew.state.timeline

    # --- did our orders come to stand ---------------------------------------------------------

    def _outcomes(self, pic: Picture) -> None:
        crew = self.crew
        if pic.hour is None:
            return
        newest: dict[str, str] = {}
        rows = crew.ledger.rows(L.POSTED, L.UNKNOWN, timeline=crew.state.timeline)
        for row in rows:
            for thing in row.get("objects") or [row["id"]]:
                newest[thing] = row["id"]
        for row in rows:
            at = row.get("posted_hour") or row.get("hour")
            if at is None or pic.hour < at + SOON_HOURS:
                continue
            found = stands(row.get("order") or {}, pic)
            if found is None:
                continue
            if found:
                crew.gate._mark(row["id"], L.SHOWN, shown_hour=pic.hour)
            elif row["id"] not in newest.values():
                crew.gate._mark(row["id"], L.SUPERSEDED, why="a later order changed it")
            elif row["state"] == L.UNKNOWN:
                crew.gate._mark(row["id"], L.FAILED, why="it never reached the game: the save of "
                                f"{date_text(pic.hour)} does not have it")
            elif pic.hour >= at + LATE_HOURS:
                crew.gate._mark(row["id"], L.NOT_SHOWN, why=f"the save of {date_text(pic.hour)} does "
                                "not have it")

    # --- what changed without an order ----------------------------------------------------------

    def _changes(self, pic: Picture) -> None:
        crew, was = self.crew, self.last
        if was is None or was.hour is None or pic.hour is None or pic.hour <= was.hour \
                or self._timeline != crew.state.timeline:
            return
        ours = self._ours(was.hour)
        found: dict[str, list[str]] = {}
        for thing in sorted({*was.things, *pic.things}):
            kind = thing.split(":", 1)[0]
            if kind not in was.read or kind not in pic.read or thing in ours:
                continue
            before, now = was.things.get(thing), pic.things.get(thing)
            if _alike(kind, before, now) or (kind in ("wing", "fleet", "army") and None in (before, now)):
                continue                       # a unit that came or went is not an order of anyone
            if kind == "law" and (now is None or not self._group(thing)):
                continue                       # the law that took its place says it; or no law
            if kind == "tech" and now is None:
                continue                       # researched, or replaced: the new one says it
            area = next(a for a, kinds in AREAS.items() if kind in kinds)
            owner = crew.state.owner(area)
            if owner != PERSON:
                found.setdefault(owner, []).append(thing)
        if not found:
            return
        until = pic.hour + self.days * 24
        with crew.state.change() as s:
            for owner, things in found.items():
                every = dict.fromkeys(t for thing in things for t in (*self._with_group(thing), *(
                    name for name, real in pic.same.items() if thing in real)))
                for thing in every:
                    s.data["held"][thing] = {"hour": pic.hour, "until": until}
                names = ", ".join(t.replace(":", " ") for t in things[:12])
                crew._note(owner, f"changed, not by you, before {date_text(pic.hour)}: {names}"
                           + (f" and {len(things) - 12} more" if len(things) > 12 else "")
                           + f". They stay as they are until {date_text(until)} or until the person "
                             "says otherwise")
                s.journal("changed_by_hand", member=owner, things=things[:60],
                          until=until, hour=pic.hour)

    def _group(self, thing: str) -> list[str]:
        """The laws that replace each other, for one of them; [] for what is no law."""
        if self._groups is None:
            try:
                self._groups = {str(k).lower(): [str(x).lower() for x in v]
                                for k, v in (self._laws() if self._laws is not None else {}).items()}
            except Exception as exc:  # noqa: BLE001 - without the table laws are not compared
                self.crew.r._log(f"team {self.crew.tag}: laws: {type(exc).__name__}: {exc}")
                self._groups = {}
        return [f"law:{x}" for x in self._groups.get(thing.partition(":")[2], ())]

    def _with_group(self, thing: str) -> list[str]:
        return (self._group(thing) if thing.startswith("law:") else []) or [thing]

    def _ours(self, since: int) -> set[str]:
        """Objects an order of ours may have changed since the last picture."""
        out: set[str] = set()
        for row in self.crew.ledger.rows(L.POSTING, L.POSTED, L.UNKNOWN, L.SHOWN, L.NOT_SHOWN,
                                         timeline=self.crew.state.timeline):
            at = row.get("posted_hour") or row.get("hour") or 0
            if at >= since - 24 * 7:           # some orders take days to stand
                out |= {str(t).lower() for t in row.get("objects") or []}
        for thing in list(out):
            if thing.startswith("law:"):
                out |= set(self._with_group(thing))
            elif self.last is not None:
                out |= self.last.real(thing)
        return out


def release(crew, areas) -> int:
    """The person leaves what they changed in ``areas`` to the model again."""
    kinds = {k for a in areas for k in AREAS.get(a, ())}
    with crew.state.change() as s:
        gone = [t for t in s.data["held"] if t.split(":", 1)[0] in kinds]
        for thing in gone:
            del s.data["held"][thing]
    return len(gone)


__all__ = ["Hands", "Picture", "picture", "release", "stands"]
