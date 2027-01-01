"""An idle special project facility is the LLM's to fill first (#1416).

The game's AI fills an idle facility within a day, and its two calls that do so can only be held for a
whole country (projectcmd, #1293). With ``aifilter=projects`` they stay held, and this module keeps
the account: which facility is idle, since when, whether the LLM was told, and when the AI gets it.

* A facility that is new, finished its project or lost its lead is told to the LLM once, with what can
  start there. One where nothing can start is not: the AI can start nothing there either.
* The LLM starts a project, assigns a lead, or passes (``leave_facility``). After :data:`LIMIT_DAYS`
  from the day the facility became idle the AI gets it anyway.
* That day is only known to lie between two saves, and the earlier one counts. So that a facility seen
  late is not taken back at once, the LLM has :data:`ANSWER_DAYS` from being told.
* Nobody can be told of what no save shows: a save is asked for when the last one is
  :data:`SAVE_DAYS` old, and with none for :data:`LIMIT_DAYS` the AI has the facilities until one comes.
* A release opens every idle facility of the country for :data:`RELEASE_DAYS`, which is said.
"""

from __future__ import annotations

from dataclasses import dataclass

LIMIT_DAYS, ANSWER_DAYS, SAVE_DAYS, RELEASE_DAYS = 7, 3, 5, 2
#: the order that passes
LEAVE = "leave_facility"


@dataclass
class Idle:
    """A facility that waits for the LLM."""
    province: int
    building: str
    since: int
    told: int
    #: the project that runs there without a lead; None when none runs
    project: str | None = None

    @property
    def due(self) -> int:
        return max(self.since + LIMIT_DAYS, self.told + ANSWER_DAYS)


class FirstChoice:
    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.idle: dict[int, Idle] = {}
        #: facilities whose turn is over, until a save shows them busy
        self.passed: set[int] = set()
        #: the day of the last save, and the facilities it showed with work (or nothing to start)
        self.seen: int | None = None
        self._busy: dict[int, int] = {}
        #: the AI has the facilities before this day; a release that waits for a change to end
        self.open_until: int | None = None
        self._release = False

    def holds(self, now: int | None) -> bool:
        """Whether the game's AI is kept off the country's facilities today."""
        if now is None or self.seen is None or now - self.seen >= LIMIT_DAYS:
            return False                                    # nobody knows what stands idle
        return self.open_until is None or now >= self.open_until

    def wants_save(self, now: int | None) -> bool:
        return now is not None and (self.seen is None or now - self.seen >= SAVE_DAYS)

    def look(self, state, day: int, changing, startable) -> list[str]:
        """Take in a save's facilities. ``changing``: provinces an order of the LLM is changing;
        ``startable(specialization) -> (projects, who can lead)``."""
        if self.seen is not None and day < self.seen:
            self.reset()                                    # an earlier save was loaded
        before, self.seen = self.seen, day
        out = []
        here = {p.province: p for p in state.programs}
        for gone in [p for p in (*self.idle, *self.passed, *self._busy) if p not in here]:
            self.idle.pop(gone, None)
            self.passed.discard(gone)
            self._busy.pop(gone, None)
        for p in state.programs:
            lost = p.project is not None and p.lead is None
            waits = p.dismantling is None and p.province not in changing and (lost or p.project is None)
            can, leads = startable(p.specialization) if waits else ([], "")
            if not waits or not (lost or can):
                self._busy[p.province] = day
                self.idle.pop(p.province, None)
                self.passed.discard(p.province)
                continue
            known = self.idle.get(p.province)
            if known is not None and known.project != (p.project if lost else None):
                known = None                                # another reason: told again
                self.idle.pop(p.province)
            if known is not None or p.province in self.passed:
                continue
            since = self._busy.pop(p.province, None)
            new = since is None and before is not None
            if since is None:
                since = day if before is None else before
            one = self.idle[p.province] = Idle(p.province, p.building, since, day,
                                               p.project if lost else None)
            out.append(self._told(one, new=new, can=can, leads=leads))
        return out

    def _told(self, one: Idle, new: bool, can, leads: str) -> str:
        from .projectcmd import _shown

        where = f"special projects: your {one.building} in province {one.province}"
        if one.project:
            what = (f"{where} has no lead any more, and {one.project} stands still: give "
                    f"assign_scientist facility {one.province}")
        else:
            what = (f"{where} is {'new and ' if new else ''}idle: give start_special_project. It can "
                    f"start {', '.join(can)}")
        return (f"{what}. Lead: {leads}. The game's AI is held off it until {_shown(one.due)}; after "
                f"that, or at once with {LEAVE}, it fills every idle facility of yours")

    def leave(self, province: int) -> str:
        """The LLM passes; why it cannot ('' when it did)."""
        if self.idle.pop(province, None) is None:
            return (f"no facility in province {province} waits for you; waiting: "
                    + (", ".join(map(str, self.idle)) or "none"))
        self.passed.add(province)
        self._release = True
        return ""

    def tick(self, now: int | None, changing) -> list[str]:
        """Hand over what is due. A release waits while the LLM changes a facility: the AI would
        fill that one too."""
        out = []
        for one in [o for o in self.idle.values() if now is not None and now >= o.due]:
            del self.idle[one.province]
            self.passed.add(one.province)
            self._release = True
            out.append(f"special projects: the {one.building} in province {one.province} waited for you "
                       f"{now - one.told} days: the game's AI gets it now")
        if self._release and now is not None and not changing:
            self._release, self.open_until = False, now + RELEASE_DAYS
        return out
