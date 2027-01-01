"""A faction's joint research: share a facility, lend a scientist, call them home (#1328).

The faction screen posts four commands (``cmd_layouts.json``, 1.20.2.1), and leaves several of its
own conditions out of them, so each order is checked against a fresh save first:

* a facility goes in for 1 faction initiative, when it is yours, stays (no dismantling), is not
  shared yet and the faction shares fewer than MAX_PROJECT_COUNT (3);
* a scientist of yours who is free goes to an ally's shared facility for 25 political power, never
  to your own, one per country and facility, at most AMOUNT_OF_SUPPORTIVE_SCIENTISTS (3) in one;
* they come home when the facility leaves the faction. Called back, the game counts 10 days and
  then looks the scientist up through a pointer in the facility's list that is right only for the
  last entry: joining copies the earlier entries and leaves their pointers behind (1.20.2.1, append
  0x14e5700, daily count 0x14e80a0), and leaving moves the last entry the same way (0x14e7640). So
  only the newest supporter goes home, and only if nobody joins or leaves in those days; any other is kept and the political power is gone, for a person's click too
  (#1403).

The save keeps the shared facilities in ``faction.faction_programs``, the initiative of each member
in ``faction_system`` and the scientists lent in the facility's ``supportive_scientist``.
``projectcmd.ProjectRoute`` carries the orders.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from . import industry_save as save

SHARE, UNSHARE = "CAddFactionProgramCommand", "CRemoveFactionProgramCommand"
LEND, RECALL = "CFactionAttachScientistCommand", "CFactionUnattachScientistCommand"
ORDERS = {"share_facility": (SHARE, UNSHARE), "lend_scientist": (LEND,),
          "recall_scientist": (RECALL,)}
#: the define of each price and cap (playset_text.DEFINES)
INITIATIVE, SHARED_MAX = "ASSIGN_FACILITY_TO_FACTION_INITIATIVE_COST", "MAX_PROJECT_COUNT"
POWER, SUPPORT_MAX = "FACTION_ASSIGN_SCIENTIST_COST", "AMOUNT_OF_SUPPORTIVE_SCIENTISTS"

_PROGRAM = re.compile(r"\tprogram=\{\s*id=\{\s*id=(\d+)\s+type=(\d+)")


@dataclass(frozen=True)
class Shared:
    """One facility the faction shares, whoever owns it."""
    owner: str
    #: a ``projectcmd.Program``
    program: object


@dataclass(frozen=True)
class Faction:
    members: tuple[str, ...]
    shared: tuple[Shared, ...]
    #: how many facilities the save lists as shared, those that could not be read included
    count: int
    #: this country's own faction initiative; None when the save does not say
    initiative: float | None


def read(scan, tag: str) -> Faction | None:
    """The faction of ``tag`` in the save ``scan`` (savescan.SaveScan), None without one."""
    from . import savescan as S
    from .faction_detail import _faction_of
    from .projectcmd import _program

    block = _faction_of(scan, tag)
    if block is None:
        return None
    listed = block.get("faction_programs")
    listed = listed.get("faction_programs") if isinstance(listed, dict) else None
    wanted = [(str(e.get("id")), str(e.get("type"))) for e in S.items(listed) if isinstance(e, dict)]
    found = {}
    if wanted:
        for m in _PROGRAM.finditer(scan.text):
            if m.groups() in wanted and m.groups() not in found:
                start = scan.text.index("{", m.start())
                body = save.parse(scan.text, start + 1, save.close(scan.text, start))
                program = _program(body)
                if program is not None:
                    found[m.groups()] = Shared(str(save.get(body, "country") or "").strip('"'), program)
    initiative = None
    for entry in S.items((scan.top("faction_system") or {}).get("countries")):
        if isinstance(entry, dict) and scan.tag_of(entry.get("index")) == tag:
            data = entry.get("data")
            if isinstance(data, dict) and data.get("initiative") is not None:
                initiative = S.num(data["initiative"])
    return Faction(tuple(block["_members"]), tuple(found[w] for w in wanted if w in found),
                   len(wanted), initiative)


def _define(name: str) -> float:
    from .playset_text import define

    return define(name)


def _faction(state) -> Faction:
    from .projectcmd import Refused

    if state.faction is None:
        raise Refused("you are in no faction")
    return state.faction


def _mine(state, program) -> object | None:
    """The scientist of this country that supports ``program``, or None."""
    return next((h for h in program.supporting if h in state.scientists), None)


def share_blockers(state, program) -> list[str]:
    """Why this country cannot share ``program``, a facility of its own; [] when it can."""
    f = state.faction
    if f is None:
        return ["you are in no faction"]
    if any(s.program.handle == program.handle for s in f.shared):
        return ["your faction has this facility already"]
    out = []
    if program.dismantling is not None:
        out.append(f"it is being dismantled ({program.dismantling} days left)")
    most, price = int(_define(SHARED_MAX)), _define(INITIATIVE)
    if f.count >= most:
        out.append(f"your faction shares {f.count} facilities, the most it can")
    if f.initiative is None:
        out.append("your faction initiative could not be read")
    elif f.initiative < price:
        out.append(f"costs {price:g} faction initiative, you have {f.initiative:.2f}")
    return out


def lend_blockers(state, shared: Shared, tag: str) -> list[str]:
    """Why this country cannot lend a scientist to ``shared`` now; [] when it can."""
    p, out = shared.program, []
    if shared.owner == tag or any(p.handle == own.handle for own in state.programs):
        return ["it is your own facility: only allies support it"]
    if _mine(state, p) is not None:
        return [f"scientist {_mine(state, p).id} of yours is there already, and a country lends one "
                "to a facility"]
    if p.dismantling is not None:
        out.append(f"it is being dismantled ({p.dismantling} days left)")
    most, price = int(_define(SUPPORT_MAX)), _define(POWER)
    if len(p.supporting) >= most:
        out.append(f"it has {len(p.supporting)} supporting scientists, the most it can")
    if state.power is None:
        out.append("your political power could not be read")
    elif state.power < price:
        out.append(f"costs {price:g} political power, you have {state.power:.0f}")
    return out


def _at(program) -> dict:
    return {"program_type": program.handle.type, "program_id": program.handle.id}


def plan(name: str, args: dict, state, tag: str, country: int) -> list[tuple[str, dict]]:
    """The one command of the order, or Refused with the reason."""
    from .projectcmd import Refused, _facility, _int, _who

    faction = _faction(state)
    if name == "share_facility":
        program = _facility(state, args.get("facility"))
        if str(args.get("stop")).lower() in ("yes", "true", "1"):
            if not any(s.program.handle == program.handle for s in faction.shared):
                raise Refused(f"the facility in province {program.province} is not shared with your faction")
            return [(UNSHARE, _at(program))]
        why = share_blockers(state, program)
        if why:
            raise Refused("; ".join(why))
        return [(SHARE, {**_at(program), "country": country})]
    if name == "recall_scientist":
        ident = _int(args.get("scientist"))
        for s in faction.shared:
            pick = next((h for h in s.program.supporting if h.id == ident), None)
            if pick is None:
                continue
            if pick not in state.scientists:
                raise Refused(f"scientist {ident} is not one of yours")
            if ident in s.program.supporting_leaving:
                raise Refused(f"scientist {ident} is on the way home already")
            if pick != s.program.supporting[-1]:
                raise Refused(f"the game would take the political power and keep scientist {ident}: it "
                              "only lets the last one that joined a facility go, and others joined "
                              f"after them. Only {s.owner}, the owner, can send them home "
                              f"({OWNER_STOPS}): ask them for it")
            return [(RECALL, {**_who(pick), **_at(s.program)})]
        raise Refused(f"scientist {ident} supports no facility of your faction")
    province = _int(args.get("facility"))
    there = next((s for s in faction.shared if s.program.province == province), None)
    if there is None:
        raise Refused(f"your faction shares no facility in province {province}; shared: "
                      + (", ".join(f"{s.program.province} ({s.owner} {s.program.building})"
                                   for s in faction.shared) or "none"))
    why = lend_blockers(state, there, tag)
    if why:
        raise Refused("; ".join(why))
    pick = next((s for s in state.scientists if s.id == _int(args.get("scientist"))), None)
    if pick is None:
        raise Refused(f"scientist {args.get('scientist')} is not one of your scientists")
    if pick in state.busy():
        raise Refused(f"scientist {pick.id} works in another facility")
    return [(LEND, {**_at(there.program), **_who(pick)})]


#: what sends a lent scientist home for certain (seen live 2027-01-01, where a recall did not, #1403)
OWNER_STOPS = "share_facility with stop: true"


def said(name: str, args: dict) -> str:
    """What the order did, once the game took its command."""
    if name == "share_facility":
        if str(args.get("stop")).lower() in ("yes", "true", "1"):
            return "no longer shared: the allies' scientists there go home"
        return (f"shared with your faction for {_define(INITIATIVE):g} faction initiative; each ally can "
                "lend it one scientist")
    if name == "lend_scientist":
        return (f"lent for {_define(POWER):g} political power, and works there until the facility's owner "
                f"stops sharing it ({OWNER_STOPS})")
    return ("called back: the game counts 10 days and then lets them go if no other scientist joined "
            "or left the facility meanwhile; if one did, it may keep them, and then only the facility's "
            f"owner can send them home ({OWNER_STOPS})")


def view(state, tag: str, places: dict, names) -> dict:
    """The faction's joint research for the special_projects view: ``places`` province -> state
    name, ``names`` how a project or building is written."""
    f = state.faction
    if f is None:
        return {}
    rows = []
    for s in f.shared:
        p = s.program
        row = {"province": str(p.province), "owner": s.owner, "facility": names(p.building),
               "project": names(p.project) if p.project else None,
               "supporting_scientists": [h.id for h in p.supporting]}
        if places.get(str(p.province)):
            row["state"] = places[str(p.province)]
        stuck = [h.id for h in p.supporting if h.id in p.supporting_kept and h in state.scientists]
        if stuck:
            row["your_scientist_called_home_but_kept"] = (
                f"{stuck[0]}: the 10 days are over and the game kept them; only {s.owner} can send them "
                f"home ({OWNER_STOPS})")
        if s.owner != tag:
            why = lend_blockers(state, s, tag)
            row["you_can_lend_a_scientist"] = "; ".join(why) or "yes"
        rows.append(row)
    share = {}
    for p in state.programs:
        if not any(s.program.handle == p.handle for s in f.shared):
            share[str(p.province)] = "; ".join(share_blockers(state, p)) or "yes"
    out = {"shared_facilities": rows, "at_most": int(_define(SHARED_MAX)),
           "supporting_scientists_at_most": int(_define(SUPPORT_MAX)),
           "costs": {"share_facility": f"{_define(INITIATIVE):g} faction initiative",
                     "lend_scientist": f"{_define(POWER):g} political power"}}
    if f.initiative is not None:
        out["your_faction_initiative"] = round(f.initiative, 2)
    if share:
        out["you_can_share"] = share
    return {"faction_research": out}
