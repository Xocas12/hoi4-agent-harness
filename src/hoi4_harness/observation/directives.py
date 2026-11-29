"""Did a directive change anything? Report the consequence, not the intent.

``set_ai_directive`` answers "Directive standing: protect FIN (150)" -- proof the
harness recorded it, and nothing about whether the game's AI did anything
differently. An ignored directive and an obeyed one look identical, so the agent
cannot learn to stop issuing the kind that does nothing, and a directive aimed
at the wrong country (#7) passes for one that works.

So the tracker measures, at the moment a directive is raised, the things an
observer could see change if the AI took it seriously, and every brief after
that reports them against that baseline:

* divisions on fronts facing the target, and how many such fronts exist;
* whether this country is at war with the target;
* whether the target is fighting on this country's side;
* whether this country guarantees the target, where a save reader is attached
  (``guarantees``): the one thing ``protect`` does in peacetime. Live 11-29 Sweden held
  ``protect FIN`` for four months and every brief read "not observable" while the save said
  plainly that no guarantee had been given.

These are crude and adapter-agnostic on purpose: they read only ``fronts`` and
``wars``, which every adapter either fills or marks unknown. "No observable
change after 21 days" is the line this exists to produce -- but only where the
reader can see those fields. The log-tail reader cannot see fronts or wars, and
there a baseline of zeros compared with a current state of zeros says nothing
about the AI; asserting "no change" would tell the agent its directives do
nothing when the truth is that nobody can tell. So each footprint carries what
was known when it was taken, and a part that is unknown at the baseline or now
is never compared: if nothing comparable is left, the line says the effect is
not observable with this reader.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass

from ..types import GameState


@dataclass(frozen=True)
class Footprint:
    """What an observer can see of this country's stance toward one target."""

    fronts: int
    divisions: int
    at_war: bool
    allied: bool
    #: Whether the reader could see ``state.fronts`` (fronts, divisions) and
    #: ``state.wars`` (at_war, allied) when this footprint was taken. An
    #: unknown field reads as empty, so its zeros are not a measurement.
    fronts_known: bool = True
    wars_known: bool = True
    #: Whether this country guarantees the target, from the newest save; unknown without one.
    guaranteed: bool = False
    guarantees_known: bool = False

    @classmethod
    def of(cls, state: GameState, target: str,
           guarantees: frozenset[str] | set[str] | None = None) -> Footprint:
        facing = [f for f in state.fronts if f.enemy == target]
        return cls(
            fronts=len(facing),
            divisions=sum(f.divisions_friendly for f in facing),
            at_war=any(w.against == target for w in state.wars),
            allied=any(target in w.allies for w in state.wars),
            fronts_known=state.known("fronts"),
            wars_known=state.known("wars"),
            guaranteed=guarantees is not None and target in guarantees,
            guarantees_known=guarantees is not None,
        )


@dataclass
class Standing:
    directive: str
    target: str
    weight: int
    raised_on: str
    before: Footprint


class DirectiveTracker:
    """Baselines for standing directives, and the status lines diffed against them."""

    def __init__(self, max_lines: int = 4,
                 guarantees: Callable[[GameState], set[str] | None] | None = None):
        self.max_lines = max_lines
        self.standing: dict[tuple[str, str], Standing] = {}
        #: The countries this one guarantees, read from the newest save (WorldObserver.
        #: guarantees), or None when no save can be read. Unset: guarantees are unknown.
        self.guarantees = guarantees
        #: Whether a country still exists (WorldObserver.exists); None: unknown.
        self.exists = None

    def _guarantees(self, state: GameState) -> set[str] | None:
        if self.guarantees is None:
            return None
        try:
            return self.guarantees(state)
        except Exception:  # noqa: BLE001 - an extra; the other parts still report
            return None

    def raised(self, directive: str, target: str, weight: int, state: GameState) -> None:
        key = (directive, target)
        if key in self.standing:
            # Re-weighting is not a new directive: keep the original baseline,
            # or re-issuing a directive that does nothing would reset its clock
            # and hide that it has been doing nothing for a month.
            self.standing[key].weight = weight
            return
        self.standing[key] = Standing(
            directive=directive, target=target, weight=weight,
            raised_on=state.date, before=Footprint.of(state, target, self._guarantees(state)),
        )

    def clear(self) -> None:
        self.standing.clear()

    #: A directive with nothing observable this long is folded into one line, not repeated.
    QUIET_DAYS = 180

    def render(self, state: GameState) -> list[str]:
        if not self.standing:
            return []
        lines = ["Directive effect (observed, not intended):"]
        gone, quiet, shown = [], [], []
        for item in self.standing.values():
            alive = self._exists(state, item.target)
            if alive is False:
                gone.append(f"{item.directive} {item.target}")
                continue
            line = self._line(item, state)
            days = _days(item.raised_on, state.date)
            if "not observable" in line and days is not None and days >= self.QUIET_DAYS:
                # Live 11-29: "avoid_war SOV, raised 1587d ago: effect not observable" and
                # "+ 9 more" every wake, about a quarter of a late-war brief.
                quiet.append(f"{item.directive} {item.target}")
                continue
            shown.append(line)
        for line in shown[: self.max_lines]:
            lines.append("  " + line)
        if len(shown) > self.max_lines:
            lines.append(f"  + {len(shown) - self.max_lines} more")
        if quiet:
            lines.append(f"  standing {self.QUIET_DAYS}+ days, nothing observable: " + ", ".join(quiet))
        if gone:
            lines.append("  aimed at countries that no longer exist (clear_ai_directives removes "
                         "them): " + ", ".join(gone))
        return lines if len(lines) > 1 else []

    def _exists(self, state: GameState, tag: str) -> bool | None:
        if self.exists is None:
            return None
        try:
            return self.exists(state, tag)
        except Exception:  # noqa: BLE001 - unknown is not gone
            return None

    def _line(self, item: Standing, state: GameState) -> str:
        now = Footprint.of(state, item.target, self._guarantees(state))
        was = item.before
        age = _days_between(item.raised_on, state.date)
        head = f"{item.directive} {item.target}, raised {age}"
        # A part is compared only if it was known both then and now: an
        # unknown side is an empty list, not a zero worth diffing against.
        fronts_seen = was.fronts_known and now.fronts_known
        wars_seen = was.wars_known and now.wars_known
        guarantees_seen = now.guarantees_known
        unseen = [name for name, seen in (("fronts", fronts_seen), ("wars", wars_seen))
                  if not seen]
        changes = []
        if fronts_seen and (was.fronts, was.divisions) != (now.fronts, now.divisions):
            changes.append(
                f"divisions facing {item.target} {was.divisions} -> {now.divisions}"
                f" on {now.fronts} front(s)"
            )
        if wars_seen and was.at_war != now.at_war:
            changes.append("now at war" if now.at_war else "war ended")
        if wars_seen and was.allied != now.allied:
            changes.append("now fighting on our side" if now.allied else "no longer allied")
        if guarantees_seen and was.guarantees_known and was.guaranteed != now.guaranteed:
            changes.append(f"now guarantees {item.target}" if now.guaranteed
                           else f"guarantee of {item.target} ended")
        caveat = f"{' and '.join(unseen)} unknown" if unseen else ""
        if not changes and wars_seen and item.directive == "declare_war" and not now.at_war:
            # The overnight campaign (2026-11-22) held declare_war CZE for 222 days and read
            # "effect not observable": the AI declares only with a war goal to declare on.
            return (f"{head}: not at war yet. The AI declares only with a war goal: raise "
                    f"prepare_war {item.target} too (it justifies one), or take the focus or "
                    f"decision that gives it")
        if not changes and guarantees_seen and item.directive == "protect":
            # In peacetime a guarantee is what protect produces; the save says whether it came.
            said = (f"guarantees {item.target} (already did when raised)" if now.guaranteed
                    else f"no guarantee of {item.target} yet (the newest save)")
            return f"{head}: {said}"
        if not changes:
            if unseen:
                return f"{head}: effect not observable with this reader ({caveat})"
            return f"{head}: NO OBSERVABLE CHANGE"
        line = f"{head}: " + "; ".join(changes)
        return f"{line} ({caveat})" if caveat else line


def _days(start: str, end: str) -> int | None:
    try:
        return (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
    except (TypeError, ValueError):
        return None


def _days_between(start: str, end: str) -> str:
    try:
        days = (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days
    except ValueError:
        return f"on {start}"
    return "today" if days <= 0 else f"{days}d ago"
