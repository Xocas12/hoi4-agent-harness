"""Air wings and task forces ordered directly, as the air and navy screens do (#1084), through the
command DLL's layouts of #1058 (docs/air-navy-commands.md).

Two orders: ``wing_order`` (mission, region, rebase, cancel_rebase, period, aggressiveness,
split, disband, release) and ``fleet_order`` (mission, add_region, remove_region, set_regions,
engagement, repair, home_base, move, release). Each is placed by a save (the newest one when
that is new enough, else one asked for at once, #1557) and is refused there, with the reason,
when the screen would not offer it (a wing or task force that is not yours, a mission the plane
cannot fly, a land region for a sea mission, an unknown base); the engine's own check decides
the rest. After a post the unit is claimed, and the standing pass reads the order back from the
next save: the LLM is told when that save does not show it.

The game's AI runs the LLM's country, and its air and navy planners re-plan every few days
(NAI DAYS_BETWEEN_AIR_PRIORITIES_UPDATE = 4, AI_OBJECTIVE_DEFAULT_TARGET_RECALC_DAYS = 5). Two
things keep an order standing without a fight:

* agreeing steering: a mission on a region is paired with the mod's ``air_mission`` (the
  region's ``strategic_air_importance``) or ``naval_mission_priority`` for the same mission, so
  the AI wants what was ordered;
* standing orders (:class:`Standing`): what the LLM ordered for a wing or task force it claimed
  is checked against later saves; when the AI moved it back, it is posted again at most once
  per AI planning cycle, each undo is counted, and after ``MAX_UNDONE`` undos the claim is
  dropped and the LLM is told the order does not hold.

The player seat (no game AI for the country) is not built: it takes the AI away from every
domain and is the owner's decision (#880).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field, replace

from . import air_navy as an
from . import hooks
from .adapters import savegame as sg

WING_TYPE, BASE_TYPE, TF_TYPE = 69, 65, 61

#: Air missions as the LLM names them -> bit (NAir MISSION_COMMAND_POWER_COSTS order).
AIR_BITS = {name.replace(" ", "_"): i for i, name in enumerate(an.AIR_MISSIONS)}
AIR_BITS.update({"cas": 1, "close_air_support": 1, "strategic_bombing": 3, "naval_strike": 4,
                 "naval_bombing": 4, "mines_laying": 12, "mines_sweeping": 13})
#: Missions a wing flies over the sea / over land (air_navy.AIR_ORDER_MISSIONS' reading).
SEA_ONLY = {4, 7, 8, 12, 13, 15}
LAND_ONLY = {1, 3, 6, 9, 10, 16}
#: The air mission the mod's ``air_mission`` steering takes for a bit (None: no steering).
AIR_STEER = {0: "air_superiority", 1: "cas", 2: "interception", 3: "strategic_bombing",
             4: "naval_strike", 8: "port_strike", 9: "logistics_strike", 12: "mines_laying",
             13: "mines_sweeping", 14: "recon", 15: "naval_patrol"}
NAVAL = {name.replace(" ", "_"): i for i, name in enumerate(an.NAVAL_MISSIONS)}
NAVAL.update({"mines_planting": 5, "invasion_support": 9})
#: naval index -> air_navy.NAVAL_THRESHOLD_IDS key (naval_mission_priority steering)
NAVAL_STEER = {1: "patrol", 2: "strike_force", 3: "convoy_raiding", 4: "convoy_escort",
               5: "mines_planting", 6: "mines_sweeping", 9: "naval_invasion_support"}
PERIODS = {"day": 0, "night": 1, "both": 2, "day_and_night": 2}
AGGRESSION = {"no_retreat": 0, "high": 0, "normal": 1, "low": 2, "low_intensity": 2}

WING_ACTIONS = ("mission", "region", "rebase", "cancel_rebase", "period", "aggressiveness",
                "split", "disband", "release", "deploy")
FLEET_ACTIONS = ("mission", "add_region", "remove_region", "set_regions", "engagement", "repair",
                 "home_base", "move", "release")
ORDERS = ("wing_order", "fleet_order")
#: The command each action posts (plan_wing, plan_fleet; "" for release, which posts nothing):
#: an action is offered only while its layout may be posted (#1248, deskcmd.AirNavyRoute.offers).
ACTION_COMMANDS: dict[tuple[str, str], str] = {
    ("wing_order", "mission"): "CStratAirSetMissionCommand",
    ("wing_order", "region"): "CStratAirEnableMissionCommand",
    ("wing_order", "rebase"): "CStratAirTransferCommand",
    ("wing_order", "cancel_rebase"): "CStratAirCancelTransferCommand",
    ("wing_order", "period"): "CStratAirDayNightCommand",
    ("wing_order", "aggressiveness"): "CStratAirChangeAggressivnessCommand",
    ("wing_order", "split"): "CStratAirSplitCommand",
    ("wing_order", "disband"): "CDeleteAirWingCommand",
    ("wing_order", "release"): "",
    ("wing_order", "deploy"): "CDeployAirWingCommand",
    ("fleet_order", "mission"): "CNavalMissionSetTypeCommand",
    ("fleet_order", "add_region"): "CNavalMissionAddRegionCommand",
    ("fleet_order", "remove_region"): "CNavalMissionRemoveRegionCommand",
    ("fleet_order", "set_regions"): "CNavalMissionSetRegionsCommand",
    ("fleet_order", "engagement"): "CSetNavyEngagementCommand",
    ("fleet_order", "repair"): "CNavyRepairModeCommand",
    ("fleet_order", "home_base"): "CSetFleetHomeBaseCommand",
    ("fleet_order", "move"): "CNavalMissionMoveCommand",
    ("fleet_order", "release"): "",
}

#: What the LLM can do instead while an action's command is withheld (not proven live in this
#: game build): the reason it is told names the command, this names the alternative.
_AIR = "tell the game's AI where the air force fights (set_region_order air_superiority)"
_NAVY = "tell the game's AI where the navy fights (set_region_order, steer_navy)"
INSTEAD: dict[tuple[str, str], str] = {
    ("wing_order", "mission"): _AIR,
    ("wing_order", "region"): f"give the wing a mission (wing_order mission) or {_AIR}",
    ("wing_order", "rebase"): _AIR,
    ("wing_order", "cancel_rebase"): "rebase the wing back to the base it left (wing_order rebase)",
    ("wing_order", "period"): _AIR,
    ("wing_order", "aggressiveness"): _AIR,
    ("wing_order", "split"): "give the wing a mission as it is (wing_order mission)",
    ("wing_order", "disband"): ("release the wing to the game's AI (wing_order release), "
                                "or leave it without a mission"),
    ("wing_order", "deploy"): ("leave the planes in stock for the game's AI to deploy (it did not "
                               "deploy nuclear missiles in a month of testing, #1447)"),
    ("fleet_order", "mission"): _NAVY,
    ("fleet_order", "add_region"): _NAVY,
    ("fleet_order", "remove_region"): _NAVY,
    ("fleet_order", "set_regions"): _NAVY,
    ("fleet_order", "engagement"): _NAVY,
    ("fleet_order", "repair"): f"send the fleet home (fleet_order home_base) or {_NAVY}",
    ("fleet_order", "home_base"): _NAVY,
    ("fleet_order", "move"): ("give the task force a mission and sea regions (fleet_order mission, "
                              f"set_regions) and the game moves it there, or {_NAVY}"),
}

#: In-game hours of one AI planning cycle: a standing order is posted again at most this often.
CYCLE_HOURS = {"wing": 4 * 24, "task_force": 5 * 24}
#: Undos after which a standing order is dropped and the LLM told it does not hold.
MAX_UNDONE = 3
#: #1568: the naval mission index of a fleet in reserve (air_navy.NAVAL_MISSIONS): the game keeps
#: no mission area for it. U1459T: SOV's 571 and 564 were in reserve, their area orders were
#: taken by the game and no save ever showed them, and each was told as undone by the AI
RESERVE = 8
#: #1568: how long an order no save has ever shown in force waits before it ends as not taken
#: (U1459T: FRA wing 79's mission was counted as undone by the AI before any save had shown it)
NOT_SEEN_HOURS = {"wing": 8 * 24, "task_force": 10 * 24}

#: Tags whose air and navy orders go through the command DLL in this process
#: (cli._command_routes puts a tag here when it builds deskcmd.AirNavyRoute).
ROUTED: set[str] = set()
#: tag -> its route (deskcmd.AirNavyRoute: ``.book`` is the Standing book; the responder's tick
#: runs :func:`keep`).
BOOKS: dict[str, object] = {}


class Refused(ValueError):
    """The screen would not offer this order; nothing is posted."""


class Fixed(Refused):
    """#1568: a refusal of the order's own words (a mission name that is none, an order that is
    another screen's), which no newer save can change: the order is not placed again by one.
    U1459T asked for 26 saves to place a refused order again and none of them posted it; SOV's
    'strategic_bomber' asked for one at every pass. #1582: every refusal that reads nothing
    from the save is one (an id that is no number, no unit named, a region or a province the
    map does not have or of the wrong kind, a missing argument, an unknown unit type, period or
    level); a refusal by what the save shows stays a Refused."""


# --- what the save shows ------------------------------------------------------------------------

@dataclass
class Wing:
    id: int
    name: str
    kind: str
    planes: int
    base: int
    mission: int
    region: int
    period: int
    allowed: int
    #: the air base a transfer under way goes to (the save's transferring_to), else None (#1235)
    transferring: int | None = None


@dataclass
class TaskForce:
    id: int
    fleet: int
    name: str
    fleet_name: str
    mission: int
    regions: list[int]
    location: int
    home: int
    engagement: int | None
    repair: int | None
    #: the provinces of a move under way, in order (the save's path), empty when it lies still
    path: tuple[int, ...] = ()
    #: the fleet's regions this task force cannot reach from the fleet's home base: the save's
    #: accessible_regions_in_fleet says yes/no for each of the fleet's strategic_region in turn,
    #: what the map shows a player as a region out of range (#1235 P10R4: fleet 5950, home 1130)
    out_of_reach: tuple[int, ...] = ()


@dataclass
class World:
    wings: dict[int, Wing] = field(default_factory=dict)
    bases: dict[int, dict] = field(default_factory=dict)
    usable_bases: set[int] = field(default_factory=set)
    task_forces: dict[int, TaskForce] = field(default_factory=dict)
    fleets: dict[int, str] = field(default_factory=dict)
    hour: int | None = None
    #: province -> naval base level; state -> (owner, controller); province -> its controller
    #: where it differs; me and my faction (#1235: a home base must be a port you may use)
    naval_bases: dict[int, int] = field(default_factory=dict)
    states: dict[int, tuple[str, str]] = field(default_factory=dict)
    prov_ctl: dict[int, str] = field(default_factory=dict)
    friends: set[str] = field(default_factory=set)
    #: the highest wing id of any country in the save. Wing ids only grow (29 wings new between
    #: five saves of one game, all countries: none below the highest there was), so a wing made
    #: after a save has an id above this (#1503)
    top_wing: int = 0


_WING_REF = f" type={WING_TYPE} }}"


def _top_wing(body: str) -> int:
    """The highest wing id in strategic_air (``id={ id=N type=69 }``), 0 without one. By find,
    not a pattern: 14 ms on a 4 MB block where a pattern took 50 to 900."""
    top, pos = 0, body.find(_WING_REF)
    while pos >= 0:
        digits = body[body.rfind("=", 0, pos) + 1:pos]
        if digits.isdigit() and int(digits) > top:
            top = int(digits)
        pos = body.find(_WING_REF, pos + len(_WING_REF))
    return top


def _hour(text: str) -> int | None:
    m = re.search(r'(?m)^date="?(\d+)\.(\d+)\.(\d+)\.(\d+)"?', text[:4000])
    return an.date_hours(".".join(m.groups())) if m else None


def _root(text: str, key: str) -> str:
    """The root block ``key={...}`` (braces included), '' without one. Not air_navy._block_at:
    its memo is keyed by id() and length, which two saves of one size can share once the first
    is freed (a standing order compares saves that differ in one digit)."""
    head = f"{key}={{"
    at = 0 if text.startswith(head) else text.find("\n" + head)
    if at < 0:
        return ""
    open_at = text.index("{", at)
    return text[open_at:sg.matching_brace(text, open_at)]


def _transfer_base(w: World, x: dict) -> int | None:
    """The air base a transfer under way goes to. The save's transferring_to is the STATE of that
    base, not the base (P10R3: wing 6 rebased to base 199 showed transferring_to=171, base 199's
    state), so it is turned back into the base by the bases read; a state with no base we know
    stays as the state number."""
    if "transferring_to" not in x or str(x.get("transfer_cancelled") or "no") == "yes":
        return None
    state = an._int(x["transferring_to"])                        # noqa: SLF001
    by_state = {b.get("state"): base for base, b in w.bases.items() if isinstance(b, dict)}
    return by_state.get(state, state)


def world(text: str, me: str) -> World:
    """``me``'s wings, the air bases it may use, its task forces and fleets, from a save.

    One reading for a save's text and a country, shared by whoever asks (#1634). The orders of
    one answer are placed by one save, and the standing pass reads that save too; each made the
    reading again, up to a second of computing, some of them at the same moment (in the live
    run U1599A about half of a seat's readings were of the save it had just read). The second
    to ask now takes the first one's, and waits for it while it is still being made
    (savegame.text_memo_once). A save with another text is read anew; so is the save watch's
    own copy of a save, which the command view is given in a look.

    The World handed out is the shared one, so nobody changes it: what the route posted since
    the save was asked for is put over a copy (``as_ordered``), never into it."""
    me = me.upper()

    def make() -> World:
        _count(1)
        return _read_world(text, me)

    got = sg.text_memo_once(text, (_READING, me), make)
    _count(0)
    return got


#: The memo's name for a country's reading of a save (savegame.text_memo).
_READING = "airnavy_world"
#: #1634: ``[the readings handed out in this process since its start, how many of them were
#: made]``. The others were taken from one made before, by another order, the standing pass
#: or the view. The standing pass says both in the log (deskcmd.AirNavyRoute), so a run shows
#: how much of the readings' computing the sharing took away.
READINGS = [0, 0]
_COUNTING = threading.Lock()


def _count(at: int) -> None:
    with _COUNTING:
        READINGS[at] += 1


def held_world(text: str, me: str) -> World | None:
    """The reading of ``text`` for ``me`` when it has been made, else None. For a caller that
    takes a heavy turn to make the reading (deskcmd.AirNavyRoute), which it then need not."""
    got = sg.memo_held(text, (_READING, me.upper()))
    if got is not None:
        _count(0)
    return got


#: How ``world`` is asked whether it holds a reading. A stand-in for ``world`` (a test's) has
#: no such thing, and is then asked for the reading itself.
world.held = held_world


def _read_world(text: str, me: str) -> World:
    """The reading itself, made anew: ``world`` without the sharing. It waits for nothing (no
    heavy turn, no lock), which text_memo_once needs of it."""
    w = World(hour=_hour(text))
    w.bases = an.read_air_bases(text)
    body = _root(text, "strategic_air")
    w.top_wing = _top_wing(body)
    for match in re.finditer(r"(?m)^\tair_base=\{", body):
        open_at = match.end() - 1
        chunk = body[open_at:sg.matching_brace(body, open_at)]
        ident = re.search(r"\bid=\{ id=(\d+)", chunk)
        if ident and f'country="{me}"' in chunk:
            w.usable_bases.add(int(ident.group(1)))
    for owner, block in an._country_blocks(body):               # noqa: SLF001
        if owner != me:
            continue
        for m in re.finditer(r"\n\t\tair_wing_pool=\{", block):
            open_at = block.index("{", m.start())
            pool = sg.parse_clausewitz(block[open_at + 1:sg.matching_brace(block, open_at) - 1])
            base = an._ref(pool.get("air_base"))               # noqa: SLF001
            if base:
                w.usable_bases.add(base)
            for x in sg._as_list(pool.get("air_wings")):       # noqa: SLF001
                if not isinstance(x, dict):
                    continue
                mission = x.get("mission") if isinstance(x.get("mission"), dict) else {}
                wid = an._ref(x.get("id"))                     # noqa: SLF001
                w.wings[wid] = Wing(
                    wid, str(x.get("name") or "?"), str(pool.get("definition") or "?"),
                    an._int(x.get("count")), base, an._int(mission.get("type")),  # noqa: SLF001
                    an._int(mission.get("strategic_region")),  # noqa: SLF001
                    an._int(mission.get("period"), 2), an._int(x.get("allow_mission_type")),  # noqa: SLF001
                    _transfer_base(w, x))
    pos = 0
    for after in an._starts(text, "fleet={"):                   # noqa: SLF001
        if after <= pos:
            continue
        open_at = after - 1
        end = sg.matching_brace(text, open_at)
        pos = end
        chunk = text[open_at:end]
        if "task_force=" not in chunk or f'logical_country="{me}"' not in chunk:
            continue
        fleet = sg.parse_clausewitz(chunk[1:-1])
        fid = an._ref(fleet.get("id"))                          # noqa: SLF001
        w.fleets[fid] = str(fleet.get("name") or "?")
        own = fleet.get("strategic_region") if isinstance(fleet.get("strategic_region"), dict) \
            else None
        for tf in sg._as_list(fleet.get("task_force")):         # noqa: SLF001
            if not isinstance(tf, dict) or str(tf.get("logical_country") or "") != me:
                continue
            mission = tf.get("mission") if isinstance(tf.get("mission"), dict) else {}
            # #1235 P10R4: the mission area is the FLEET's strategic_region list. A task force's
            # accessible_regions holds only the regions in reach of the fleet's home: fleet 5950,
            # rebased to 1130, had strategic_region={ 174 206 } and accessible_regions none
            regions = own if own is not None else mission.get("accessible_regions")
            regions = [an._int(r) for r in (regions.get("_items", []) if isinstance(regions, dict)  # noqa: SLF001
                                             else [])]
            tid = an._ref(tf.get("id"))                         # noqa: SLF001
            reach = mission.get("accessible_regions_in_fleet")
            reach = [str(f) for f in (reach.get("_items", []) if isinstance(reach, dict) else [])]
            far = tuple(r for r, f in zip(regions, reach, strict=True) if r and f == "no") \
                if own is not None and len(reach) == len(regions) else ()
            w.task_forces[tid] = TaskForce(
                tid, fid, str(tf.get("name") or "?"), w.fleets[fid],
                an._int(mission.get("mission")), [r for r in regions if r],  # noqa: SLF001
                an._int(tf.get("location")), an._int(fleet.get("home_base")),  # noqa: SLF001
                an._int(mission["navy_engagement_rule"]) if "navy_engagement_rule" in mission else None,  # noqa: SLF001
                an._int(tf["repair_mode"]) if "repair_mode" in tf else None,  # noqa: SLF001
                tuple(an._int(p) for p in (tf["path"].get("_items", [])  # noqa: SLF001
                                           if isinstance(tf.get("path"), dict) else [])), far)
    _ports(text, w, me)
    return w


def _ports(text: str, w: World, me: str) -> None:
    """The naval bases and who holds them, as raid_plan reads them for a raid's source."""
    from . import mapmodes, raid_plan

    rw = raid_plan.World(me)
    try:
        raid_plan._states(text, rw)                             # noqa: SLF001
        raid_plan._provinces(text, rw)                          # noqa: SLF001
    except Exception:  # noqa: BLE001 - a save without them: no port is known
        return
    w.naval_bases, w.states = rw.naval_bases, rw.states
    w.friends = {me}
    try:
        facts = mapmodes.read_save(text)
    except Exception:  # noqa: BLE001 - controllers as the states say
        facts = None
    if facts is not None:
        w.prov_ctl = dict(facts.prov_ctl)
        found = facts.faction_of(me)
        w.friends |= set(found.members) if found else set()


def _move_target(w: World, prov: int, index) -> None:
    """A fleet is moved to a sea province or to a port it may use, as the map lets a player
    (#1460 P11: 408, picked as "sea" because region 206 lists it, is the Swedish port of Visby
    on Gotland, and the game refused it). Unknown kinds (no map files) are left to the game."""
    kind = an.province_kinds(index).get(prov)
    if kind in (None, "sea"):
        return
    if kind != "land":
        raise Fixed(f"province {prov} is a {kind}: a fleet moves to a sea province or a port")
    held = port_holder(w, prov, index) if w.naval_bases else "?"
    if not held:
        raise Refused(f"province {prov} is land with no naval base: a fleet moves to a sea "
                      "province or a port you may use")
    if held != "?" and w.friends and held not in w.friends:
        raise Refused(f"the naval base at province {prov} is held by {held}, not by you or your "
                      "faction: a fleet moves to a sea province or a port you may use")


def ports_you_may_use(w: World, index) -> list[int]:
    """The naval base provinces held by you or your faction in the last save, as the map shows
    a player the ports a fleet can sail into."""
    return sorted(p for p in w.naval_bases if port_holder(w, p, index) in w.friends)


def port_holder(w: World, province: int, index) -> str:
    """Who holds the naval base at ``province``: '' when there is none there."""
    from . import raid_plan

    if not w.naval_bases.get(province):
        return ""
    owner, ctl = w.states.get(raid_plan.province_state(index).get(province, -1), ("", ""))
    return w.prov_ctl.get(province, ctl or owner) or "?"


# --- the orders as the screens would take them --------------------------------------------------

@dataclass
class Plan:
    """One command to post: the layout, its values, what it says, the claim it makes (unit kind,
    ids, the field and value a later save must show) and the steering order that agrees."""
    command: str
    values: dict
    what: str
    kind: str = ""
    ids: tuple[int, ...] = ()
    check: tuple[str, object] | None = None
    steer: dict | None = None
    release: bool = False
    #: said with the order before it is posted: it is posted all the same
    warn: str = ""


def _ids(args: dict, key: str, single: str) -> list[int]:
    raw = args.get(key, args.get(single))
    items = raw if isinstance(raw, list) else [raw] if raw not in (None, "") else []
    out = []
    for item in items:
        if not re.fullmatch(r"[0-9]+", str(item).strip()):
            raise Fixed(f"{single} {item!r} is not an id (the air_navy_command view lists them)")
        out.append(int(str(item).strip()))
    if not out:
        raise Fixed(f"name the {key} by id (the air_navy_command view lists them)")
    return out


def _region(args: dict, index, sea: set[int], *, want_sea: bool | None) -> int:
    rid = str(args.get("region") if args.get("region") is not None else "").strip()
    if not re.fullmatch(r"[0-9]+", rid):
        from .mb_ops import region_id

        found = region_id(index, rid) if rid and index is not None else None
        if found is None:
            raise Fixed(f"region {args.get('region')!r} is not a strategic region id or name")
        rid = str(found)
    n = int(rid)
    if sea and want_sea is True and n not in sea:
        raise Fixed(f"region {n} is land; this is flown or sailed over a sea region")
    if sea and want_sea is False and n in sea:
        raise Fixed(f"region {n} is a sea region; this is flown over land")
    return n


def _mission_bit(args: dict) -> int:
    name = str(args.get("mission") or "").lower().replace(" ", "_")
    if name not in AIR_BITS:
        raise Fixed(f"mission is one of {', '.join(sorted(AIR_BITS))}, not {name!r}")
    return AIR_BITS[name]


# --- deploying from stock (#1447) -----------------------------------------------------------------

#: The unit types (common/units/air.txt ``type``) a rocket site or a gun emplacement takes; every
#: other one goes to an air base. sam_missile is not deployed here: which base takes it is not read.
ROCKET_TYPES = {"missile", "ballistic_missile", "nuclear_missile"}
EMPLACEMENT_TYPES = {"emplacement_gun_ammo"}
NOT_DEPLOYED = {"sam_missile"}
#: strategic_air's base blocks, by the kind of base
BASE_KINDS = ("air_base", "rocket_site", "gun_emplacement")
_STOCK = re.compile(r"equipment=\{\s*id=\{\s*id=(\d+)\s+type=(\d+)\s*\}\s*amount=(-?[\d.]+)", re.S)


@dataclass
class AirUnit:
    """One air unit type of common/units (``sub_units`` with a wing size)."""
    id: str
    type: str
    need: dict[str, int]
    size: int


@dataclass
class Base:
    """One base of strategic_air: its kind, state, capacity, the countries that may use it, and
    the planes of every country's wings there."""
    id: int
    kind: str
    state: int | None
    capacity: int
    countries: set[str]
    planes: int = 0
    carrier: bool = False


_AIR_UNITS: dict[int, dict[str, AirUnit]] = {}


def air_units(index) -> dict[str, AirUnit]:
    """The playset's air unit types: those of ``common/units`` with a ``land_air_wing_size``."""
    if index is None:
        return {}
    key = id(index)
    if key in _AIR_UNITS:
        return _AIR_UNITS[key]
    if not hasattr(index, "playset"):
        return {}
    found: dict[str, AirUnit] = {}
    for path in index.playset.layered("common/units"):
        if "/equipment/" in path.as_posix():
            continue
        parsed = sg.parse_clausewitz(path.read_text(encoding="utf-8-sig", errors="replace"))
        for block in sg._as_list(parsed.get("sub_units")):     # noqa: SLF001
            for uid, body in (block.items() if isinstance(block, dict) else []):
                if not isinstance(body, dict) or "land_air_wing_size" not in body:
                    continue
                need = body.get("need") if isinstance(body.get("need"), dict) else {}
                found[uid] = AirUnit(uid, str(body.get("type") or ""),
                                     {k: an._int(v) for k, v in need.items()},  # noqa: SLF001
                                     an._int(body.get("land_air_wing_size")))   # noqa: SLF001
    _AIR_UNITS[key] = found
    return found


def read_bases(text: str) -> dict[int, Base]:
    """Every base of strategic_air (air bases, carriers, rocket sites, gun emplacements) with the
    planes of all countries' wings on it."""
    body = _root(text, "strategic_air")
    out: dict[int, Base] = {}
    for match in re.finditer(r"(?m)^\t(" + "|".join(BASE_KINDS) + r")=\{", body):
        open_at = match.end() - 1
        chunk = body[open_at:sg.matching_brace(body, open_at)]
        ident = re.search(r"\bid=\{ id=(\d+)", chunk)
        if not ident:
            continue
        state = re.search(r"(?m)^\t\tstate=(\d+)", chunk)
        cap = re.search(r"(?m)^\t\tcapacity=(\d+)", chunk)
        out[int(ident.group(1))] = Base(
            int(ident.group(1)), match.group(1), int(state.group(1)) if state else None,
            int(cap.group(1)) if cap else 0, set(re.findall(r'country="([A-Z0-9]{3})"', chunk)),
            carrier=bool(re.search(r"(?m)^\t\tcarrier=", chunk)))
    for _owner, block in an._country_blocks(body):              # noqa: SLF001
        for m in re.finditer(r"\n\t\tair_wing_pool=\{", block):
            open_at = block.index("{", m.start())
            pool = sg.parse_clausewitz(block[open_at + 1:sg.matching_brace(block, open_at) - 1])
            base = an._ref(pool.get("air_base"))                # noqa: SLF001
            if base in out:
                out[base].planes += sum(an._int(x.get("count"))    # noqa: SLF001
                                        for x in sg._as_list(pool.get("air_wings"))  # noqa: SLF001
                                        if isinstance(x, dict))
    return out


def stock(text: str, me: str) -> dict[str, int]:
    """Equipment name -> amount in ``me``'s stockpile (production.equipments), above zero only."""
    from . import industry_save as save
    from .air_idle_alert import equipment_names

    countries = save.find(text, "countries", 0)
    mine = save.find(text, me.upper(), 1, countries[0], countries[1]) if countries else None
    prod = save.find(text, "production", 2, mine[0], mine[1]) if mine else None
    eqs = save.find(text, "equipments", 3, prod[0], prod[1]) if prod else None
    if eqs is None:
        return {}
    names = equipment_names(text)
    out: dict[str, int] = {}
    for m in _STOCK.finditer(text, eqs[0], eqs[1] + 1):
        name, amount = names.get((m.group(1), m.group(2))), int(float(m.group(3)))
        if name and amount > 0:
            out[name] = out.get(name, 0) + amount
    return out


def _archetype(index, equipment: str) -> str:
    """The equipment's archetype from the playset, else its name without a trailing _<n>."""
    found = index.equipment_archetype(equipment) if hasattr(index, "equipment_archetype") else None
    return found or re.sub(r"_\d+$", "", equipment)


def _a(kind: str) -> str:
    words = kind.replace("_", " ")
    return ("an " if words[0] in "aeiou" else "a ") + words


def plan_deploy(args: dict, text: str, me: str, w: World, index) -> Plan:
    """#1447: ``wing_order`` action ``deploy``: one wing of an air unit type from ``me``'s stock
    onto a base, as the air screen deploys one. Refused with the reason for an unknown unit type,
    no stock, no such base, a base of the wrong kind, one the country may not use and a full one.
    The game's own check decides the rest; the deploy takes AIR_DEPLOYMENT_DAYS (2)."""
    units = air_units(index)
    name = str(args.get("unit") or "").strip()
    unit = units.get(name)
    if unit is None:
        raise Fixed(f"unit {name!r} is not an air unit type (common/units: "
                    f"{', '.join(sorted(units)[:30]) or 'none read'})")
    why = cannot_deploy(unit)
    if why:
        raise Fixed(f"{name} is not deployed by this order: {why}")
    have = stock(text, me)
    for archetype, per in unit.need.items():
        got = sum(n for eq, n in have.items() if _archetype(index, eq) == archetype)
        if got < per * unit.size:
            raise Refused(f"deploying {name} takes {per * unit.size} {archetype} and you have {got} "
                          "in stock")
    base = args.get("base")
    if not re.fullmatch(r"[0-9]+", str(base or "")):
        raise Fixed("deploy needs base, a base id (the air_navy_command view lists yours)")
    bases = read_bases(text)
    b = bases.get(int(base))
    if b is None:
        raise Refused(f"there is no base {base} in the last save")
    want = ("rocket_site" if unit.type in ROCKET_TYPES else
            "gun_emplacement" if unit.type in EMPLACEMENT_TYPES else "air_base")
    if b.kind != want or b.carrier:
        raise Refused(f"{name} deploys onto {_a(want)}; base {b.id} is "
                      f"{'a carrier' if b.carrier else _a(b.kind)}")
    if me.upper() not in b.countries and int(base) not in w.usable_bases:
        raise Refused(f"base {b.id} is not one you may use (yours or granted to you)")
    if b.capacity and b.planes + unit.size > b.capacity:
        raise Refused(f"base {b.id} is full: {b.planes} of {b.capacity} in use, and a {name} wing "
                      f"is {unit.size}")
    # #1503: no wing to name yet. The claim waits for a save that shows the one this makes
    return Plan("CDeployAirWingCommand", {"base_id": b.id, "sub_unit": name},
                f"a {name} wing of {unit.size} deployed onto {b.kind.replace('_', ' ')} {b.id} "
                f"(state {b.state}); it takes 2 days to arrive",
                "wing", (), ("deploy", (name, b.id, unit.size)))


def cannot_deploy(unit: AirUnit) -> str:
    """Why ``wing_order`` deploy does not take this unit type ('' when it does). Every other air
    unit goes through CDeployAirWingCommand, the one command the air screen deploys with: proven
    live for nuclear_missile (EDIT-B3/B4) and tac_bomber (EDIT-B5), the rest by the same
    command with another sub_unit (#1473)."""
    if unit.type in NOT_DEPLOYED:
        return "which base takes it is not read yet"
    if unit.size <= 0:
        return "it has no land wing size (it flies from carriers only)"
    return ""


# --- planes in stock that no wing holds, and who deploys them (#1473) -----------------------------

#: tag -> what the last save showed: ``date``, ``stock`` (Stocked rows) and ``blockers`` (why the
#: game's AI has to keep deploying: something in stock, or a carrier, wing_order deploy cannot fill)
DEPLOY_STATE: dict[str, dict] = {}
#: (tag, archetype) -> the first save date it was read in stock, for as long as it stays there
_SINCE: dict[tuple[str, str], str] = {}


@dataclass
class Stocked:
    """One airframe or missile archetype in a country's stock, with the unit types it forms."""
    archetype: str
    amount: int
    units: list[AirUnit]
    since: str = ""

    @property
    def deployable(self) -> list[AirUnit]:
        return [u for u in self.units if not cannot_deploy(u)]


def own_carriers(air_top: dict | None, me: str) -> list[int]:
    """The base ids of ``me``'s carriers (strategic_air air_base blocks with a ``carrier``)."""
    out = []
    for b in sg._as_list(air_top.get("air_base") if isinstance(air_top, dict) else None):  # noqa: SLF001
        if not isinstance(b, dict) or "carrier" not in b:
            continue
        tags = {str(c.get("country", "")).strip('"').upper()
                for c in sg._as_list(b.get("countries")) if isinstance(c, dict)}  # noqa: SLF001
        if me.upper() in tags:
            out.append(an._int(sg._ident(b.get("id"))))          # noqa: SLF001
    return out


def undeployed(stockpile: dict[str, int], index) -> list[Stocked]:
    """What ``stockpile`` (equipment name -> amount) holds that forms an air unit type, by
    archetype, the largest first."""
    by_arch: dict[str, list[AirUnit]] = {}
    for u in air_units(index).values():
        for arch in u.need:
            by_arch.setdefault(arch, []).append(u)
    amounts: dict[str, int] = {}
    for eq, n in (stockpile or {}).items():
        arch = _archetype(index, eq)
        if arch in by_arch and int(n or 0) > 0:
            amounts[arch] = amounts.get(arch, 0) + int(n)
    return [Stocked(a, n, by_arch[a]) for a, n in sorted(amounts.items(), key=lambda kv: -kv[1])]


def deploy_blockers(stocked: list[Stocked], carriers: list[int]) -> list[str]:
    """Why the game's AI must keep deploying from the stock: the AI filter holds every deploy of
    the country or none (it reads the command's country only), so it holds them only when
    wing_order deploy can place everything the stock holds (#1473: never neither)."""
    out = []
    if carriers:
        out.append(f"you have {len(carriers)} carrier(s), and wing_order deploy does not put "
                   "planes on a carrier")
    for s in stocked:
        if not s.deployable:
            out.append(f"{s.amount} {s.archetype} form only "
                       + ", ".join(f"{u.id} ({cannot_deploy(u)})" for u in s.units))
    return out


def _days(since: str, now: str) -> int | None:
    import datetime as dt

    def parse(d: str):
        parts = re.split(r"[.\-]", d or "")[:3]
        try:
            return dt.date(*(int(p) for p in parts))
        except (TypeError, ValueError):
            return None
    a, b = parse(since), parse(now)
    return (b - a).days if a and b else None


def read_stock(me: str, date: str, stockpile: dict[str, int], air_top, index) -> dict:
    """Read the stock of one save into DEPLOY_STATE (and the first-seen dates); returns it."""
    me = me.upper()
    stocked = undeployed(stockpile, index)
    for s in stocked:
        s.since = _SINCE.setdefault((me, s.archetype), date)
    have = {s.archetype for s in stocked}
    for key in [k for k in _SINCE if k[0] == me and k[1] not in have]:
        del _SINCE[key]
    state = {"date": date, "stock": stocked,
             "blockers": deploy_blockers(stocked, own_carriers(air_top, me))}
    DEPLOY_STATE[me] = state
    return state


def stock_lines(me: str, date: str, stockpile: dict[str, int], air_top, index,
                limit: int = 8) -> list[str]:
    """The brief's lines (#1473): the planes and missiles in stock that no wing holds, by type and
    number, since when, whether the game's AI will deploy them, and the order that does."""
    state = read_stock(me, date, stockpile, air_top, index)
    if not state["stock"]:
        return []
    lines = [f"  Planes and missiles in stock, in no wing (save of {date or '?'}):"]
    for s in state["stock"][:limit]:
        days = _days(s.since, date)
        took = ", ".join(f"{u.id} {u.size * u.need.get(s.archetype, 1)}" for u in s.units)
        lines.append(f"    {s.amount} {s.archetype} (a wing takes: {took}); in stock since "
                     f"{s.since}" + (f" ({days} days)" if days else ""))
        ai_only = [u for u in s.units if cannot_deploy(u)]
        if ai_only and s.deployable:
            lines.append("      wing_order deploy does not take "
                         + ", ".join(f"{u.id} ({cannot_deploy(u)})" for u in ai_only))
    route = BOOKS.get(me.upper())
    held = getattr(route, "deploys_held", None)
    held = bool(held()) if callable(held) else False
    if held:
        lines.append("    the game's AI does not deploy any of it: you command the air, so only "
                     "wing_order action deploy does (unit, base: an id under deploy_onto in "
                     "air_navy_command; one wing, 2 days to arrive)")
    else:
        why = "; ".join(state["blockers"])
        lines.append("    the game's AI deploys it as it chooses" + (f" ({why})" if why else "")
                     + ("; wing_order action deploy (unit, base from air_navy_command "
                        "deploy_onto) also deploys one wing, 2 days to arrive"
                        if me.upper() in ROUTED else ""))
    return lines


def plan_wing(args: dict, w: World, index=None, text: str = "", me: str = "") -> Plan:
    """The command for one ``wing_order`` (Refused when the air screen would not offer it)."""
    action = str(args.get("action") or "").lower()
    if action not in WING_ACTIONS:
        raise Fixed(f"action is one of {', '.join(WING_ACTIONS)}, not {action!r}")
    if action == "deploy":
        return plan_deploy(args, text, me, w, index)
    ids = _ids(args, "wings", "wing")
    wings = []
    for i in ids:
        if i not in w.wings:
            raise Refused(f"wing {i} is not one of yours in the last save")
        wings.append(w.wings[i])
    _p, _n, sea = an.region_map(index)
    one = len(ids) == 1
    many = {"wing_type": [WING_TYPE] * len(ids), "wing_id": ids}
    if action == "release":
        return Plan("", {}, f"wing(s) {ids} handed back to the game's AI", "wing", tuple(ids),
                    release=True)
    if action == "mission":
        bit = _mission_bit(args)
        cannot = [x.id for x in wings if x.allowed and not x.allowed & (1 << bit)]
        if cannot:
            raise Refused(f"wing(s) {cannot} cannot fly {an.AIR_MISSIONS[bit]} with their planes")
        if bit in (5, 6, 10):
            raise Fixed(f"{an.AIR_MISSIONS[bit]} is not ordered here: nukes and paradrops are "
                          "raids (plan_raid), air supply is the supply screen's")
        regions = {x.region for x in wings}
        if sea and len(regions) == 1 and next(iter(regions)):
            rid = next(iter(regions))
            if bit in SEA_ONLY and rid not in sea:
                raise Refused(f"{an.AIR_MISSIONS[bit]} is flown over the sea; region {rid} is land "
                              "(move the wings with action region first)")
            if bit in LAND_ONLY and rid in sea:
                raise Refused(f"{an.AIR_MISSIONS[bit]} is flown over land; region {rid} is a sea "
                              "region")
        steer = None
        if AIR_STEER.get(bit) and len(regions) == 1 and next(iter(regions)):
            steer = {"name": "air_mission", "arguments": {
                "region": str(next(iter(regions))), "mission": AIR_STEER[bit], "level": "more"}}
        return Plan("CStratAirSetMissionCommand", {**many, "mission": 1 << bit},
                    f"wing(s) {ids} on {an.AIR_MISSIONS[bit]}", "wing", tuple(ids),
                    ("mission", 1 << bit), steer)
    if action == "region":
        rid = _region(args, index, sea, want_sea=None)
        moving = [x.id for x in wings if x.transferring is not None]
        if moving:
            # #1585: the game refuses a region for a wing still on its way to a base (U1573B:
            # the half of a 9-wing order holding wing 540 in transfer came back guard=1)
            rest = [i for i in ids if i not in moving]
            raise Refused(f"wing(s) {moving} are on their way to a new base, and a wing in transfer "
                          "takes no region: give the region to "
                          + (f"wing(s) {rest} now and to these " if rest else "them ")
                          + "once they have arrived")
        bits = {x.mission for x in wings}
        for x in wings:
            for bit in range(len(an.AIR_MISSIONS)):
                if x.mission & (1 << bit) and sea and (
                        (bit in SEA_ONLY and rid not in sea) or (bit in LAND_ONLY and rid in sea)):
                    raise Refused(f"wing {x.id} flies {an.AIR_MISSIONS[bit]}, which region {rid} "
                                  "does not take: change its mission first")
        steer = None
        if len(bits) == 1 and next(iter(bits)):
            low = (next(iter(bits)) & -next(iter(bits))).bit_length() - 1
            if AIR_STEER.get(low):
                steer = {"name": "air_mission", "arguments": {
                    "region": str(rid), "mission": AIR_STEER[low], "level": "more"}}
        return Plan("CStratAirEnableMissionCommand", {**many, "region": rid},
                    f"wing(s) {ids} to region {rid}", "wing", tuple(ids), ("region", rid), steer)
    if not one:
        raise Fixed(f"{action} takes one wing")
    x = wings[0]
    single = {"wing_id": x.id}
    if action == "rebase":
        base = args.get("base")
        if not re.fullmatch(r"[0-9]+", str(base or "")):
            raise Fixed("rebase needs base, an air base id (the air_navy_command view lists yours)")
        base = int(base)
        if base not in w.bases:
            raise Refused(f"there is no air base {base} in the last save")
        if base not in w.usable_bases:
            raise Refused(f"air base {base} is not one you may use (yours or granted to you)")
        if base == x.base:
            raise Refused(f"wing {x.id} is already at air base {base}")
        return Plan("CStratAirTransferCommand", {**single, "base_id": base},
                    f"wing {x.id} rebased to air base {base}", "wing", (x.id,), ("base", base))
    if action == "cancel_rebase":
        if x.transferring is None:
            raise Refused(f"wing {x.id} is not being transferred in the last save (a transfer "
                          "within reach can finish within hours): nothing to cancel")
        # #1235 P10R4: after the cancel the game's AI sent wing 6 on its own transfer (to base 229)
        # within two days; a player's cancel means "stay", so the wing is held from the AI
        return Plan("CStratAirCancelTransferCommand", single, f"wing {x.id}'s rebase cancelled",
                    "wing", (x.id,), ("held", x.base))
    if action == "period":
        p = str(args.get("period") or "").lower()
        if p not in PERIODS:
            raise Fixed(f"period is one of {', '.join(PERIODS)}, not {p!r}")
        return Plan("CStratAirDayNightCommand", {**single, "period": PERIODS[p]},
                    f"wing {x.id} flies {p}", "wing", (x.id,), ("period", PERIODS[p]))
    if action == "aggressiveness":
        a = str(args.get("level") or "").lower()
        if a not in AGGRESSION:
            raise Fixed(f"level is one of {', '.join(AGGRESSION)}, not {a!r}")
        return Plan("CStratAirChangeAggressivnessCommand", {**single, "level": AGGRESSION[a]},
                    f"wing {x.id} at {a}")
    if action == "split":
        n = args.get("planes")
        if not re.fullmatch(r"[0-9]+", str(n or "")) or not 0 < int(n) < x.planes:
            raise Refused(f"split needs planes, between 1 and {x.planes - 1} (wing {x.id} has "
                          f"{x.planes})")
        return Plan("CStratAirSplitCommand", {**single, "split_amount": int(n)},
                    f"{n} planes split off wing {x.id}", "wing", (x.id,),
                    ("split", (int(n), x.base)))
    # disband
    return Plan("CDeleteAirWingCommand", {"wing_type": [WING_TYPE], "wing_id": [x.id]},
                f"wing {x.id} disbanded")


def plan_fleet(args: dict, w: World, index=None) -> Plan:
    """The command for one ``fleet_order`` (Refused when the navy screen would not offer it)."""
    action = str(args.get("action") or "").lower()
    if action not in FLEET_ACTIONS:
        raise Fixed(f"action is one of {', '.join(FLEET_ACTIONS)}, not {action!r}")
    ids = _ids(args, "task_forces", "task_force")
    tfs = []
    for i in ids:
        if i not in w.task_forces:
            raise Refused(f"task force {i} is not one of yours in the last save")
        tfs.append(w.task_forces[i])
    _p, _n, sea = an.region_map(index)
    many = {"tf_type": [TF_TYPE] * len(ids), "tf_id": ids}
    if action == "release":
        return Plan("", {}, f"task force(s) {ids} handed back to the game's AI", "task_force",
                    tuple(ids), release=True)
    if action == "mission":
        name = str(args.get("mission") or "").lower().replace(" ", "_")
        if name not in NAVAL:
            raise Fixed(f"mission is one of {', '.join(sorted(NAVAL))}, not {name!r}")
        m = NAVAL[name]
        steer = ({"name": "naval_mission_priority", "arguments": {
            "mission": NAVAL_STEER[m], "level": "more"}} if m in NAVAL_STEER else None)
        return Plan("CNavalMissionSetTypeCommand", {**many, "mission": m},
                    f"task force(s) {ids} on {an.NAVAL_MISSIONS[m]}", "task_force", tuple(ids),
                    ("mission", m), steer)
    if action == "engagement":
        rule = args.get("rule")
        if not re.fullmatch(r"[0-9]", str(rule if rule is not None else "")):
            raise Fixed("engagement needs rule, a number 0 to 9 (the task_forces view shows "
                        "each task force's current one)")
        return Plan("CSetNavyEngagementCommand", {**many, "rule": int(rule)},
                    f"task force(s) {ids} engagement rule {rule}", "task_force", tuple(ids),
                    ("engagement", int(rule)))
    if action == "repair":
        mode = args.get("mode")
        if not re.fullmatch(r"[0-9]", str(mode if mode is not None else "")):
            raise Fixed("repair needs mode, a number 0 to 9")
        return Plan("CNavyRepairModeCommand", {**many, "mode": int(mode)},
                    f"task force(s) {ids} repair mode {mode}")
    if action == "move":
        prov = args.get("province")
        if not re.fullmatch(r"[0-9]+", str(prov or "")):
            raise Fixed("move needs province, a sea or port province id")
        _move_target(w, int(prov), index)
        # #1235: the next save is read for it (a route that ends there, or there already); a
        # move is a voyage, not a standing state, so it is not posted again (Standing.claim)
        return Plan("CNavalMissionMoveCommand",
                    {**many, "province": int(prov), "safe": 1 if args.get("safe") else 0},
                    f"task force(s) {ids} moving to province {prov}", "task_force",
                    tuple(t.id for t in tfs), ("moving_to", int(prov)))
    if len(ids) != 1:
        raise Fixed(f"{action} takes one task force")
    t = tfs[0]
    if action == "home_base":
        prov = args.get("province")
        if not re.fullmatch(r"[0-9]+", str(prov or "")):
            raise Fixed("home_base needs province, the naval base's province")
        held = port_holder(w, int(prov), index) if w.naval_bases else "?"
        if not held:
            raise Refused(f"province {prov} has no naval base in the last save; a fleet is based "
                          "only at a naval base")
        if held != "?" and w.friends and held not in w.friends:
            raise Refused(f"the naval base at province {prov} is held by {held}, not by you or "
                          "your faction")
        return Plan("CSetFleetHomeBaseCommand", {"tf_id": t.fleet, "naval_base": int(prov),
                                                 "move": 1 if args.get("move") else 0},
                    f"fleet {t.fleet} based at province {prov}")
    rid = _region(args, index, sea, want_sea=True)
    # #1235 P10R3: the three region commands name the FLEET, not the task force. Their check
    # (0xc77610) casts the handle to CFleet, so a task force's handle was refused every time, with
    # no reason; the regions are the fleet's, shared by its task forces (every save read agrees).
    if t.mission == RESERVE and action in ("add_region", "set_regions"):
        # #1585: U1573B's SOV 564 (fleet 1836, then 9266) was in reserve for both its area
        # orders; each was posted and never took. The navy screen keeps no area for a fleet in
        # reserve, so the order is refused now, with what to do instead
        raise Refused(f"task force {t.id} is in reserve, and a fleet in reserve keeps no mission "
                      "area: give it a mission that uses one first (fleet_order action mission: "
                      "patrol, strike_force, convoy_raiding or convoy_escort), then its area")
    if action == "add_region":
        if rid in t.regions:
            raise Refused(f"region {rid} is already in task force {t.id}'s mission area")
        return Plan("CNavalMissionAddRegionCommand", {"tf_id": t.fleet, "region": rid},
                    f"region {rid} added to fleet {t.fleet}'s area (task force {t.id})",
                    "task_force", (t.id,), ("has_region", rid),
                    warn=out_of_reach_warning(w, t, (rid,), keep=True))
    if action == "remove_region":
        if rid not in t.regions:
            raise Refused(f"region {rid} is not in task force {t.id}'s mission area")
        return Plan("CNavalMissionRemoveRegionCommand", {"tf_id": t.fleet, "region": [rid]},
                    f"region {rid} taken out of fleet {t.fleet}'s area (task force {t.id})")
    warn = out_of_reach_warning(w, t, (rid,))
    return Plan("CNavalMissionSetRegionsCommand", {"tf_id": t.fleet, "region": [rid]},
                f"fleet {t.fleet}'s area (task force {t.id}) set to region {rid}", "task_force",
                (t.id,), ("has_region", rid), warn=warn)


def out_of_reach_warning(w: World, t: TaskForce, regions: tuple[int, ...], keep: bool = False) -> str:
    """The warning for a fleet whose mission area holds regions out of reach of its home base:
    of ``regions`` (the ones ordered) those the last save shows out of reach for one of the
    fleet's task forces, and with ``keep`` those already in the area and out of reach. Empty when
    none is. The order is posted all the same: the LLM may mean it (a new home base may follow)."""
    far = {r for x in w.task_forces.values() if x.fleet == t.fleet for r in x.out_of_reach}
    named = [r for r in regions if r in far] + ([r for r in t.regions if r in far
                                                 and r not in regions] if keep else [])
    if not named:
        return ""
    return (f"warning: region(s) {', '.join(map(str, named))} are out of reach of fleet "
            f"{t.fleet}'s home base (province {t.home}) in the last save, so its ships cannot "
            "patrol them from there; posted all the same (a home base nearer them fixes it)")


def shows(w: World, kind: str, ident: int, check: tuple[str, object]) -> bool | None:
    """Whether the save shows the claimed field (None: the unit is gone)."""
    key, want = check
    if kind == "wing":
        x = w.wings.get(ident)
        if x is None:
            return None
        if key in ("held", "split"):
            return True                 # a hold only: the wing is there, nothing to post again
        if key == "mission":
            return bool(x.mission & int(want))
        return {"region": x.region, "base": x.base, "period": x.period}.get(key) == want
    t = w.task_forces.get(ident)
    if t is None:
        return None
    if key == "has_region":
        return want in t.regions
    if key == "moving_to":
        return t.location == want or bool(t.path and t.path[-1] == want)
    return {"mission": t.mission, "engagement": t.engagement}.get(key) == want


#: The claimed fields a save shows whole, so an order that repeats one can be answered from a
#: save (#1459). A rebase is a transfer under way and a split or a hold has no value to compare.
STANDS = ("mission", "region", "period", "has_region", "engagement")
#: The unit lists a claim narrows to its own unit: left out when two orders are compared.
_UNIT_LISTS = ("wing_type", "wing_id", "tf_type", "tf_id")


def _setting(values: dict) -> dict:
    return {k: v for k, v in values.items() if not (k in _UNIT_LISTS and isinstance(v, list))}


def in_force(w: World, plan: Plan, ident: int) -> bool:
    """Whether the save shows all of ``plan``'s setting on unit ``ident``, not only the field its
    claim watches: a fleet's area set to one region is in force when that is its whole area."""
    if shows(w, plan.kind, ident, plan.check) is not True:
        return False
    if plan.command == "CNavalMissionSetRegionsCommand":
        return list(w.task_forces[ident].regions) == list(plan.values.get("region") or [])
    return True


# --- several orders by one save (#1557) ----------------------------------------------------------

#: The commands that leave a save good enough to place the next order by: what they change is
#: either carried by the claim they make (a wing's mission, region and period and, since #1588,
#: a task force's mission, which a later order's own checks read, :func:`as_ordered`) or read
#: by no later order (a wing's aggressiveness, a task force's engagement rule and repair
#: mode). After any other command (a deploy, a split, a rebase's cancel, a disband, a fleet's
#: area, home base or move) the next order on its units is placed by a save asked for after
#: it. A rebase is between the two since #1588: ``READS_TRANSFER``.
CARRIED = ("CStratAirSetMissionCommand", "CStratAirEnableMissionCommand", "CStratAirDayNightCommand",
           "CStratAirChangeAggressivnessCommand", "CNavalMissionSetTypeCommand",
           "CSetNavyEngagementCommand", "CNavyRepairModeCommand")
REBASE = "CStratAirTransferCommand"
#: #1588: the wing_order actions that read from the save whether a transfer is under way: a
#: region is refused for a wing on its way (#1585), and a cancel needs a transfer to cancel.
#: After a rebase of its own the route cannot say which it is. In the war runs U1573A and
#: U1573B the game took a region 14 to 37 game hours after the wing's rebase, so the transfer
#: had ended by then, and refused others that were given days after it. These two are placed
#: by a save asked for after the rebase. Every other order on the wing is placed by the save
#: in hand with the rebase put over it (:func:`as_ordered`), and a mission so ordered waits
#: for the wing's arrival (:attr:`Claim.waiting`).
READS_TRANSFER = ("region", "cancel_rebase")


def carried(plan: Plan) -> bool:
    """Whether a save asked for before ``plan`` was posted still places the next order."""
    return plan.command in CARRIED


#: #1582: the commands that name a fleet, which the order's task force is looked up in the save
#: for (an area and a home base are the whole fleet's). It is the one value a wing or fleet
#: order posts that is read from the save and not given by the LLM.
FLEET_NAMED = ("CSetFleetHomeBaseCommand", "CNavalMissionAddRegionCommand",
               "CNavalMissionRemoveRegionCommand", "CNavalMissionSetRegionsCommand")
#: The fleet_order actions that post one of them.
FLEET_WIDE = ("add_region", "remove_region", "set_regions", "home_base")


def from_save(plan: Plan) -> bool:
    """#1582: whether ``plan`` posts a value read from the save it was placed by (the fleet a
    task force is in). Every other command posts the ids and the values the LLM gave and
    nothing else, so a newer save posts the same command: one the game's own check refused is
    not placed a second time. U1573A placed 15 orders a second time. 14 of them posted the
    same command for the same units, and the 11 whose outcome the log kept were refused again;
    the fifteenth was a fleet's area, whose fleet had changed since the save in hand."""
    return plan.command in FLEET_NAMED


def named(args: dict, domain: str) -> list[int]:
    """The unit ids an order's arguments name, read as :func:`_ids` reads them but refusing
    nothing: what is no id is left out (the planner refuses the order for it)."""
    key, single = ("wings", "wing") if domain == "air" else ("task_forces", "task_force")
    raw = (args or {}).get(key, (args or {}).get(single))
    items = raw if isinstance(raw, list) else [raw] if raw not in (None, "") else []
    return [int(str(i).strip()) for i in items if re.fullmatch(r"[0-9]+", str(i).strip())]


def _listed(value) -> list[int]:
    items = value if isinstance(value, list) else [value] if value is not None else []
    return [int(i) for i in items if re.fullmatch(r"[0-9]+", str(i))]


def touches(plan: Plan, answered: bool = True) -> tuple[tuple[str, int], ...]:
    """#1582: the units, ``(kind, id)`` with kind wing, task_force, fleet or transfer, that a
    save asked for before ``plan`` was posted no longer shows as they are, with no claim to
    carry the change: the wing a rebase's cancel, a split or a disband names, the task forces
    of a move, the fleet of an area or a home base. None for a command of ``CARRIED`` and for a
    deploy, which changes no wing there was. A release: its units, whose claims are gone. An
    order that names one of them is placed by a later save; every other order is placed by the
    save in hand (#1557 had one mark for the whole route: U1573A's ENG rebased six wings 7 to
    14 s apart and each asked for a save of its own).

    #1588. A rebase touches the wing's transfer and not the wing: the book carries the move
    over the save for every order but the two that read whether a transfer is under way
    (``READS_TRANSFER``, which name the transfer). An area or a home base touches the fleet
    and not the task force the order named: the orders that read a fleet's area or home are
    the fleet's own, and each names the fleet. ``answered`` False: the command was sent and the
    game's answer did not come, so nothing is claimed or carried for it, and it may be in
    force all the same: every wing or task force it names, whatever the command (but a deploy,
    and an area or a home base, which is its fleet's either way)."""
    ids = tuple(int(i) for i in plan.ids)
    if plan.release:
        return tuple((plan.kind or "wing", i) for i in ids)
    if plan.command == "CDeployAirWingCommand":
        return ()
    if plan.command in FLEET_NAMED:
        return tuple(("fleet", f) for f in _listed(plan.values.get("tf_id")))
    wing = "wing_id" in plan.values or plan.kind == "wing"
    if answered:
        if carried(plan):
            return ()
        if plan.command == REBASE:
            return tuple(("transfer", i) for i in ids or _listed(plan.values.get("wing_id")))
    if wing:
        return tuple(("wing", i) for i in ids or _listed(plan.values.get("wing_id")))
    return tuple(("task_force", i) for i in ids or _listed(plan.values.get("tf_id")))


def as_ordered(w: World, book: Standing, shown=None) -> World:
    """``w`` with the LLM's standing orders put over what the save shows of a wing's mission,
    region and period. The orders of one answer are placed by one save, which is older than the
    first of them: the second reads the wing as the first left it. (A claim the game's AI moved
    back reads as claimed too: the standing pass posts it again, and it is what the LLM wants
    to hold.) A copy when anything differs; ``w`` itself is never changed.

    ``shown(mark)`` (#1588): whether the save ``w`` was read from was asked for after the
    moment ``mark``. With it, two more things the route posted after the save was asked for
    are put over it. A rebase: the wing is on its way to the ordered base, with no mission and
    no region, in the pool of the base the save has it at (where a real save keeps a wing in
    transfer: 27 of 27 in a 1943 save). And a task force's ordered mission, which an area order
    reads (#1585: no area for a fleet in reserve), so a mission and then an area given in one
    answer are placed by one save. A save asked for after either is read as it is."""
    with book.lock:
        claims = [c for c in book.claims.values()
                  if c.kind == "wing" and c.check[0] in ("mission", "region", "period")]
        moves = dict(book.moves) if shown is not None else {}
        missions = [c for c in book.claims.values() if c.kind == "task_force"
                    and c.check[0] == "mission" and c.after is not None] if shown is not None else []
    wings = None
    for ident, (base, mark) in moves.items():
        x = w.wings.get(ident)
        if x is None or shown(mark):
            continue                            # gone, or the save was asked for after the rebase
        wings = dict(w.wings) if wings is None else wings
        wings[ident] = replace(x, transferring=base, mission=0, region=0)
    forces = None
    for c in missions:
        t = w.task_forces.get(c.id)
        if t is None or t.mission == c.check[1] or shown(c.after):
            continue
        forces = dict(w.task_forces) if forces is None else forces
        forces[c.id] = replace(t, mission=int(c.check[1]))
    if forces is not None:
        w = replace(w, task_forces=forces)
    for c in claims:
        x = (wings or w.wings).get(c.id)
        if x is None:
            continue
        key, want = c.check
        if key == "mission":
            if x.mission & int(want):
                continue
        elif getattr(x, key) == want:
            continue
        wings = dict(w.wings) if wings is None else wings
        wings[c.id] = replace(x, **{key: int(want)})
    return w if wings is None else replace(w, wings=wings)


# --- standing orders ----------------------------------------------------------------------------

@dataclass
class Claim:
    kind: str
    id: int
    command: str
    values: dict
    check: tuple[str, object]
    what: str
    posted_hour: int | None
    undone: int = 0
    held: bool | None = None
    by: str = ""
    #: #1557: the moment after its last post (whatever the route marks it with, a
    #: save_guard.Need): a save asked for before it says nothing of this claim. None: not known
    after: object = None
    #: U1459T: the wing's base when it was claimed or last seen holding (None: not known), so a
    #: move off a base the country lost is told apart from the AI's undo
    base: int | None = None
    #: what the save showed instead when it was last undone ('' when never)
    now: str = ""
    #: #1568: the hour the order was first given (posted_hour moves with each post again); an
    #: order no save has shown in force by NOT_SEEN_HOURS after it did not take. #1588: the
    #: game's hour at the post when the session knows it, else the hour of the save the order
    #: was placed by, which can be five game days older
    since: int | None = None
    #: #1568: the base the wing was on its way to when the order was given ('' when none): the
    #: game clears a wing's mission and region when it arrives, so the order waits for that
    waiting: int | None = None
    #: why the pass gives it again when that is not an undo ('' for an undo)
    again_why: str = ""
    #: #1568: the hour of the last save that showed it in force (an undo happened after it)
    seen_hour: int | None = None


def undone_by(w: World, c: Claim, together: int) -> str:
    """Who most likely moved a claim back (#1235). Nothing the harness posts changes it, so it is
    the game: the military minister's AI (CAIMilitaryMinister, hourly and daily) resets a task
    force's mission, engagement and repair together; a task force in port with only its mission
    changed may also have been sent there by the engine to repair or refuel, as a person's is."""
    if c.kind == "wing":
        return "the game's air AI"
    t = w.task_forces.get(c.id)
    if together > 1:
        return "the game's naval AI (several of its settings changed at once)"
    if t is not None and t.location in (t.home, None):
        return "the game's naval AI, or the engine sending it to port to repair or refuel"
    return "the game's naval AI"


def lost_base(w: World, base: int | None) -> bool:
    """U1459T: whether the save proves the country may no longer use air base ``base``: the
    game's list of the countries that may use it does not name this one (world(): the bases
    of strategic_air whose ``countries`` name it, and the bases its wings sit on). A base the
    save does not list at all proves nothing."""
    if base is None or base not in w.bases:
        return False
    return base not in w.usable_bases


def seen_as(w: World, c: Claim) -> str:
    """What the save shows for the field ``c`` claims, in words, for an undo the LLM is told of
    and the log keeps (U1459T: an undo with no explanation names the old and the new value)."""
    key = c.check[0]
    if c.kind == "wing":
        x = w.wings.get(c.id)
        if x is None:
            return "the wing is gone"
        if key == "mission":
            return f"mission {an.air_mission(x.mission) if x.mission else 'none'}" + (
                f" over region {x.region}" if x.region else "") + f" at base {x.base}"
        if key == "region":
            return f"region {x.region or 'none'} at base {x.base}"
        return f"{key} {getattr(x, key, None)} at base {x.base}"
    t = w.task_forces.get(c.id)
    if t is None:
        return "the task force is gone"
    if key == "has_region":
        return f"regions {sorted(t.regions) or 'none'}"
    return f"{key} {getattr(t, key, None)}"


#: U1459T: the ends a claimed order can come to, counted apart so that none hides another: the
#: country lost the base (the game's forced move, a person's too), a later order of the LLM
#: replaced it, the game never applied it for a reason the save shows (a fleet in reserve keeps
#: no area), and the AI changed it back with no explanation (each also kept whole)
ENDS = ("base_lost", "superseded", "not_taken", "undone_by_ai")


def not_ordered(w: World, ids, book: Standing, parent: int | None = None) -> str:
    """#1519: what the save already shows new wings ``ids`` doing that the LLM did not order
    ('' for nothing): the game's AI can give a wing a mission or another base before the wing is
    held. ``parent``: the wing they were split off, whose own ordered mission they may fly."""
    given = {c.check[1] for i in (*ids, parent)
             if (c := book.claims.get(("wing", i, "mission"))) is not None}
    out = []
    for i in ids:
        x = w.wings[i]
        does = []
        if x.mission and not any(x.mission & int(m) for m in given):
            does.append(f"on {an.air_mission(x.mission)}"
                        + (f" in region {x.region}" if x.region else ""))
        if x.transferring is not None:
            does.append(f"on its way to base {x.transferring}")
        if does:
            out.append(f"wing {i} is already {' and '.join(does)}, which you did not order: it goes "
                       "on with that until you give it your own mission, region or base")
    return "; ".join(out)


class Standing:
    """The LLM's standing orders for wings and task forces it claimed (one claim per unit and
    field). :meth:`review` compares a later save: a claim the AI moved back is posted again at
    most once per AI planning cycle (``CYCLE_HOURS``); after ``MAX_UNDONE`` undos it is dropped
    and the LLM told that the order does not hold."""

    def __init__(self) -> None:
        self.claims: dict[tuple[str, int, str], Claim] = {}
        self.notes: list[str] = []
        self.lock = threading.Lock()
        #: splits posted whose new wing no save has shown yet: parent, planes, base, the wings
        #: there were before, the hour (#1235 P10R3: the AI merged a split wing back within a day)
        self.splits: list[dict] = []
        #: deploys posted whose new wing no save has shown yet: unit type, base, wing size, the
        #: country's wings there were before, the highest wing id there was, the hour (#1503: the
        #: AI rebased a wing the LLM had deployed and gave it a mission within 11 days)
        self.deploys: list[dict] = []
        #: U1459T: how each claim ended, by ENDS, and every undo with no explanation
        self.ends: dict[str, int] = dict.fromkeys(ENDS, 0)
        self.unexplained: list[dict] = []
        #: #1588: the last rebase the LLM ordered for a wing: the base, and the moment after
        #: its post. A save asked for before that moment is read with the move put over it
        #: (:func:`as_ordered`); the newest ``MOVES_KEPT``, the newest last
        self.moves: dict[int, tuple[int, object]] = {}

    def _hold(self, ident: int, what: str, hour: int | None, mark: object = None) -> None:
        """A wing kept as it is: the AI filter holds it (held_units), nothing is posted again."""
        self.claims[("wing", ident, "held")] = Claim("wing", ident, "", {}, ("held", None), what,
                                                     hour, held=True, after=mark)

    def claim(self, plan: Plan, hour: int | None, world: World | None = None,
              mark: object = None) -> str:
        """Take ``plan``, just posted, into the book. ``hour``: the hour of the save it was
        placed by. ``mark``: the moment after its post (:attr:`Claim.after`). What the LLM is
        to be told in the same answer ('' for nothing): U1459T, a rebase ends the wings' mission
        and region orders, since the move clears them in the game (FRA 74 lost its mission to
        its own rebase, and it was told as an undo by the AI)."""
        with self.lock:
            return self._claim(plan, hour, world, mark)

    def _claim(self, plan: Plan, hour: int | None, world: World | None, mark: object) -> str:
        if plan.release or plan.command == "CDeleteAirWingCommand":
            # a release, or a wing the LLM disbands: its claims end (a split's hold too)
            ids = plan.ids or tuple(plan.values.get("wing_id") or ())
            kind = plan.kind or "wing"
            for key in [k for k in self.claims if k[0] == kind and k[1] in ids]:
                if key[2] not in ("held", "split"):
                    self.ends["superseded"] += 1    # #1568: the LLM let the unit go
                del self.claims[key]
            self.splits = [p for p in self.splits if p["parent"] not in ids]
            if kind == "wing":
                for ident in ids:
                    self.moves.pop(ident, None)     # #1588: the save alone says where it is
            return ""
        if plan.check is not None and plan.check[0] == "split":
            planes, base = plan.check[1]
            parent = plan.ids[0]
            self._hold(parent, f"wing {parent} kept as split (the AI may not merge it back)",
                       hour, mark)
            self.splits.append({"parent": parent, "planes": planes, "base": base,
                                "before": set(world.wings) if world is not None else None,
                                "hour": hour})
            return ""
        if plan.check is not None and plan.check[0] == "deploy":
            unit, base, size = plan.check[1]
            self.deploys.append({
                "unit": unit, "base": base, "size": size, "hour": hour,
                "before": set(world.wings) if world is not None else None,
                "top": max(world.top_wing, max(world.wings, default=0)) if world is not None
                else 0})
            return ""
        if plan.check is not None and plan.check[0] == "held":
            for ident in plan.ids:
                self._hold(ident, f"wing {ident} kept at base {plan.check[1]} after its rebase "
                                  "was cancelled (the AI may not send it elsewhere)", hour, mark)
                self.moves.pop(ident, None)         # #1588: the move is off
            return ""
        if plan.kind == "wing" and plan.check is not None and plan.check[0] == "base":
            return self._rebased(plan, mark)
        if plan.check is None or not plan.kind or plan.check[0] in ("base", "moving_to"):
            return ""                       # a rebase is a transfer under way, not a standing state
        said = ""
        if plan.command == "CNavalMissionSetRegionsCommand":
            said = self._fleet_area(plan)
        for ident in plan.ids:
            values = dict(plan.values)
            if plan.kind == "wing" and isinstance(values.get("wing_id"), list):
                values.update(wing_type=[WING_TYPE], wing_id=[ident])
            elif plan.kind == "task_force" and isinstance(values.get("tf_id"), list):
                values.update(tf_type=[TF_TYPE], tf_id=[ident])
            key = (plan.kind, ident, plan.check[0])
            old = self.claims.get(key)
            if old is not None and old.check != plan.check:
                self.ends["superseded"] += 1          # the LLM gave that field another value
            x = world.wings.get(ident) if world is not None and plan.kind == "wing" else None
            moving = x.transferring if x is not None else None
            move = self.moves.get(ident) if plan.kind == "wing" else None
            if moving is None and x is not None and move is not None and x.base != move[0] \
                    and plan.check[0] in ("mission", "region"):
                # #1606: U1599A's ENG 323 was rebased to base 13, and the save the region
                # order was placed by did not show the transfer yet. The game took the region,
                # the wing arrived and the arrival cleared it; only the mission, which waited,
                # was posted again. The LLM's own rebase, not yet shown at its base, is waited for
                moving = move[0]
            self.claims[key] = Claim(plan.kind, ident, plan.command, values, plan.check,
                                     plan.what, hour, undone=old.undone if old and
                                     old.check == plan.check else 0, after=mark,
                                     base=x.base if x is not None else None, since=hour,
                                     waiting=moving)
            if moving is not None:
                said = "; ".join(p for p in (said, (
                    f"wing {ident} is on its way to air base {moving}, and the game clears a "
                    "wing's mission and region when it arrives: this order is kept and posted "
                    "again when it has arrived (until then it shows as waiting)")) if p)
        return said

    def _fleet_area(self, plan: Plan) -> str:
        """#1568: an area set is the whole fleet's (the region commands name the fleet): it ends
        the area orders of the fleet's other task forces. U1459T: FRA ordered fleet 6752's area
        to region 29 by task force 6753 and to region 68 by task force 6759, and the standing
        pass gave each again in turn, undoing the other, until both were dropped. Called with the
        lock held."""
        fleet = plan.values.get("tf_id")
        ended = []
        for key, c in list(self.claims.items()):
            if c.kind == "task_force" and c.check[0] == "has_region" and c.id not in plan.ids \
                    and c.values.get("tf_id") == fleet and c.check != plan.check:
                del self.claims[key]
                self.ends["superseded"] += 1
                ended.append(f"{c.what}")
        if not ended:
            return ""
        return ("an area is the whole fleet's, so this replaces the fleet's other area order: "
                + "; ".join(ended))

    #: #1588: the rebases kept to put over a save (one a wing, the newest)
    MOVES_KEPT = 256

    def _rebased(self, plan: Plan, mark: object = None) -> str:
        """A rebase the LLM ordered: the wings' mission and region orders end (superseded), and
        the LLM is told the move clears them. #1588: the move is kept with ``mark``, the moment
        after its post, for the orders placed by a save asked for before it. Called with the
        lock held."""
        ended = []
        for ident in plan.ids:
            for name in ("mission", "region"):
                c = self.claims.pop(("wing", ident, name), None)
                if c is not None:
                    self.ends["superseded"] += 1
                    ended.append(c.what)
            self.moves.pop(ident, None)
            if mark is not None:
                self.moves[ident] = (int(plan.check[1]), mark)
        for ident in list(self.moves)[:-self.MOVES_KEPT]:
            del self.moves[ident]
        said = ("the move to another base clears a wing's region, and may clear its mission: "
                "give them again once it has arrived if you want them")
        if ended:
            said += "; so these standing orders end now: " + "; ".join(dict.fromkeys(ended))
        return said

    #: hours after which a split whose new wing no save shows is given up
    SPLIT_WAIT_HOURS = 48

    def _resolve_splits(self, w: World) -> None:
        """Hold the wing each pending split made, once a save shows it for certain: a wing that
        was not there before, at the parent's base, with the planes split off. Two splits that
        could each be the other's (the same base and planes, before one save) or a split with
        two such wings hold neither new wing, and the LLM is told. Called with the lock held."""
        if not self.splits:
            return
        new = {i: x for i, x in w.wings.items()}
        cands = {}
        for n, p in enumerate(self.splits):
            before = p["before"]
            cands[n] = [i for i, x in new.items() if before is not None and i not in before
                        and x.base == p["base"] and x.planes == p["planes"]]
        keep = []
        for n, p in enumerate(self.splits):
            if p["parent"] not in w.wings:
                self.notes.append(f"wing {p['parent']} is gone: its split is not followed")
                continue
            mine = cands[n]
            shared = [i for i in mine if any(i in c for m, c in cands.items() if m != n)]
            if len(mine) == 1 and not shared:
                ident = mine[0]
                self._hold(ident, f"wing {ident}, split off wing {p['parent']}, kept as split "
                                  "(the AI may not merge it back)", w.hour)
                continue
            if mine:
                self.notes.append(
                    f"the save shows {len(mine)} new wing(s) ({', '.join(map(str, mine))}) that "
                    f"could be the {p['planes']} planes split off wing {p['parent']}, and cannot "
                    "tell which: neither is held, so the game's AI may merge them back; order "
                    "the wing you mean by its id to keep it yours")
                continue
            if p["before"] is None or (p["hour"] is not None and w.hour is not None
                                       and w.hour - p["hour"] > self.SPLIT_WAIT_HOURS):
                self.notes.append(f"no save shows the wing split off wing {p['parent']}: it is "
                                  "not held")
                continue
            keep.append(p)
        self.splits = keep

    def follow_splits(self, w: World) -> list[int]:
        """Resolve the pending splits against a save; the new wings now held."""
        with self.lock:
            had = {k[1] for k in self.claims if k[2] == "held"}
            self._resolve_splits(w)
            return sorted(k[1] for k in self.claims if k[2] == "held" and k[1] not in had)

    #: hours after which a deploy whose new wing no save shows is given up (#1503). The wing is
    #: in the first save after the order; this long covers a save that could not be read
    DEPLOY_WAIT_HOURS = 240

    def _resolve_deploys(self, w: World) -> list[int]:
        """Hold the wing each pending deploy made, once a save shows it for certain (#1503): a
        wing that was not the country's before the order, with an id above every wing's there
        was, of the ordered unit type, on the ordered base, with that unit's wing size. Deploys
        of one type onto one base are matched together, the lowest new id to the oldest order it
        fits. A fitting wing left without an order is one too many: the game's AI deployed it, or
        it came some other way, and which is the LLM's cannot be told, so none of them is held
        and the LLM is told. The wings now held. Called with the lock held."""
        if not self.deploys:
            return []
        groups: dict[tuple, list[dict]] = {}
        for p in self.deploys:
            groups.setdefault((p["unit"], p["base"], p["size"]), []).append(p)
        held = {k[1] for k in self.claims if k[0] == "wing" and k[2] == "held"}
        keep, out = [], []
        for (unit, base, size), orders in groups.items():
            def fits(i: int, p: dict) -> bool:
                return p["before"] is not None and i not in p["before"] and i > p["top"]

            cands = sorted(i for i, x in w.wings.items()
                           if i not in held and x.kind == unit and x.base == base
                           and x.planes == size and any(fits(i, p) for p in orders))
            free, match = list(orders), []
            for i in cands:
                mine = next((p for p in free if fits(i, p)), None)
                if mine is None:
                    match = None
                    break
                free.remove(mine)
                match.append(i)
            if match is None:
                self.notes.append(
                    f"your deploy of {unit} onto base {base}: the save shows {len(cands)} new "
                    f"wings ({', '.join(map(str, cands))}) that could be it where "
                    f"{len(orders)} {'was' if len(orders) == 1 else 'were'} deployed, and cannot "
                    "tell which is yours: none is held, so the game's AI may move them; order the "
                    "wing you mean by its id to keep it yours")
                continue
            for ident in match:
                self._hold(ident, f"wing {ident}, the {unit} wing you deployed onto base {base}, "
                                  "kept as deployed (the AI may not move it or give it a mission)",
                           w.hour)
                out.append(ident)
            for p in free:
                if p["before"] is None or (p["hour"] is not None and w.hour is not None
                                           and w.hour - p["hour"] > self.DEPLOY_WAIT_HOURS):
                    self.notes.append(f"your deploy of {unit} onto base {base}: no save shows "
                                      "the new wing, so it is not held; order it by its id (the "
                                      "air_navy_command view lists your wings) to keep it yours")
                    continue
                keep.append(p)
        self.deploys = keep
        return out

    def follow_deploys(self, w: World) -> list[int]:
        """Resolve the pending deploys against a save; the new wings now held."""
        with self.lock:
            return self._resolve_deploys(w)

    def repeats(self, plan: Plan) -> bool:
        """Whether ``plan`` is, for every unit it names, the standing order that unit already
        has: the same command, the same watched field and value, the same setting."""
        if plan.check is None or not plan.kind or not plan.ids or plan.check[0] not in STANDS:
            return False
        with self.lock:
            for ident in plan.ids:
                c = self.claims.get((plan.kind, ident, plan.check[0]))
                if c is None or c.command != plan.command or c.check != plan.check \
                        or _setting(c.values) != _setting(plan.values):
                    return False
        return True

    def posted(self, kind: str, ids: list[int], key: str, mark: object) -> None:
        """The standing orders of ``ids`` for the field ``key`` were posted again just before
        ``mark`` (a region order sets each wing's mission again)."""
        with self.lock:
            for ident in ids:
                c = self.claims.get((kind, ident, key))
                if c is not None:
                    c.after = mark

    def posted_after(self, plan: Plan) -> list:
        """The moment after the last post of each standing order ``plan`` repeats
        (:attr:`Claim.after`; None for one that has none)."""
        with self.lock:
            return [getattr(self.claims.get((plan.kind, i, plan.check[0])), "after", None)
                    for i in plan.ids]

    def _ai_ended(self, key, c: Claim, w: World, save: str, note: str) -> None:
        """U1573A: the game's AI changed the unit so that posting the order again cannot make it
        hold (a task force moved to another fleet or put in reserve, a wing sent elsewhere than
        the LLM's base): the order ends, counted and kept whole as the AI's undo, and the LLM is
        told why. Called with the lock held."""
        del self.claims[key]
        self.ends["undone_by_ai"] += 1
        self.unexplained.append({"kind": c.kind, "id": c.id, "ordered": c.what,
                                 "field": c.check[0], "want": c.check[1], "save": save,
                                 "hour": w.hour, "by": undone_by(w, c, 1),
                                 "seen_hour": c.seen_hour})
        self.notes.append(f"undone by the AI: {note}")

    def review(self, w: World, forgive: bool = False, served=None) -> list[Claim]:
        """The claims to post again now (their undo counted); drops the ones that do not hold.
        ``forgive``: the first pass after the LLM was offline (#1459). Its units were the game's
        AI's meanwhile, so what the AI changed is given again at once and not counted.
        ``served(claim)``: whether the save ``w`` was read from was asked for after that claim's
        last post (#1557). A claim it was not is left as it is: that save cannot show it yet,
        and reading it as undone would post it again and tell the LLM of an undo that never
        was. None: every claim is judged."""
        def judged(c: Claim) -> bool:
            return served is None or bool(served(c))

        due: list[Claim] = []
        with self.lock:
            self._resolve_splits(w)
            for ident in self._resolve_deploys(w):
                # a save later than the order's own showed it: the LLM is told now
                busy = not_ordered(w, [ident], self)
                self.notes.append(f"your deploy shows now: {self.claims['wing', ident, 'held'].what}"
                                  "; " + (busy or "its mission and region are yours to give"))
            moved: dict[tuple[str, int], int] = {}
            unseen: dict[tuple[str, str], list[str]] = {}   # not taken, one note per order
            for ident, (base, _mark) in list(self.moves.items()):
                x = w.wings.get(ident)
                if x is None or (x.transferring is None and x.base == base):
                    del self.moves[ident]   # #1606: arrived (or gone): the save alone says where
            for c in self.claims.values():
                if judged(c) and shows(w, c.kind, c.id, c.check) is False:
                    moved[(c.kind, c.id)] = moved.get((c.kind, c.id), 0) + 1
            for key, c in list(self.claims.items()):
                if not judged(c):
                    continue                    # posted after this save was asked for: the next
                got = shows(w, c.kind, c.id, c.check)
                if got is None:
                    del self.claims[key]
                    self.notes.append(f"{c.kind.replace('_', ' ')} {c.id} is gone: its standing "
                                      f"order ({c.what}) ends")
                    continue
                if got:
                    c.held, c.seen_hour = True, w.hour
                    if c.kind == "wing":
                        c.base = w.wings[c.id].base
                    continue
                x = w.wings.get(c.id) if c.kind == "wing" else None
                if x is not None and c.base is not None and x.base != c.base \
                        and lost_base(w, c.base):
                    # the country lost the base: the game moved the wing, as it does a person's
                    del self.claims[key]
                    self.ends["base_lost"] += 1
                    self.notes.append(
                        f"base lost: wing {c.id}'s air base {c.base} is no longer yours to use "
                        f"(the save no longer lists you among those who may), so the game moved "
                        f"it to base {x.base}; the move cleared what you ordered ({c.what}), "
                        "and that order ends. Give it again from the new base if you still "
                        "want it")
                    continue
                t = w.task_forces.get(c.id) if c.kind == "task_force" else None
                if t is not None and c.check[0] == "has_region":
                    fleet = c.values.get("tf_id")
                    fleet = fleet[0] if isinstance(fleet, list) and fleet else fleet
                    if isinstance(fleet, int) and t.fleet != fleet:
                        # U1573A: SOV's 571 went from fleet 89 to 9314; the area named fleet 89,
                        # so posting it again set that fleet's area, never 571's
                        self._ai_ended(key, c, w, f"task force {c.id} in fleet {t.fleet}", (
                            f"task force {c.id} is now in fleet {t.fleet}, not fleet {fleet} "
                            f"that your area order named ({c.what}); the game's naval AI moved "
                            "it, and the order ends. Give the new fleet its area if you want it"))
                        continue
                    if c.held is not None and t.mission == RESERVE:
                        # U1573A: seen in force once, then the AI put it in reserve, which keeps
                        # no area: an area posted again cannot show
                        self._ai_ended(key, c, w, "mission reserve fleet, no area", (
                            f"task force {c.id} was put in reserve ({c.what} was in force "
                            "before), and a fleet in reserve keeps no area, so the order ends. "
                            "Give it a mission that uses an area, and then its area, if you "
                            "want it"))
                        continue
                if c.held is None and t is not None and c.check[0] == "has_region" \
                        and t.mission == RESERVE and c.posted_hour is not None \
                        and w.hour is not None and w.hour - c.posted_hour >= 24:
                    # never shown: the game keeps no area for a fleet in reserve
                    del self.claims[key]
                    self.ends["not_taken"] += 1
                    self.notes.append(
                        f"not taken: {c.what}: the game took the command, but task force {c.id} "
                        "is in reserve and a fleet in reserve keeps no mission area, so no save "
                        "shows it; the order ends. Give the fleet a mission that uses an area "
                        "(patrol, strike force, convoy raiding, convoy escort) and then its area")
                    continue
                if c.waiting is not None and x is not None:
                    if x.transferring is not None:
                        continue                # still on its way: the order waits
                    if x.base == c.base and c.base != c.waiting and c.id in self.moves \
                            and self.moves[c.id][0] == c.waiting:
                        # #1606: the LLM's rebase is not under way in this save yet: the wing
                        # is still where the order found it. It waits (NOT_SEEN_HOURS bounds it)
                        since = c.since if c.since is not None else c.posted_hour
                        if since is None or w.hour is None \
                                or w.hour - since < NOT_SEEN_HOURS[c.kind]:
                            continue
                        del self.claims[key]            # the move never began: not taken
                        self.ends["not_taken"] += 1
                        unseen.setdefault((c.kind, c.what), []).append(
                            f"wing {c.id} still at base {x.base}: its rebase to base "
                            f"{c.waiting} never began")
                        continue
                    if x.base != c.waiting:
                        # U1573A: ENG's 23 was sent to base 164 and arrived at base 13: only the
                        # ordered base is an arrival, anywhere else is the AI's move
                        self._ai_ended(key, c, w, f"at base {x.base}, not {c.waiting}", (
                            f"wing {c.id} was sent to air base {c.waiting} but the save shows "
                            f"it at base {x.base}: the game's air AI changed the move. Its "
                            f"waiting order ({c.what}) is not posted there and ends; give it "
                            "again, or rebase the wing, if you still want it"))
                        continue
                    # arrived: the game cleared what the move clears; posted again, no undo
                    c.waiting, c.posted_hour = None, w.hour
                    c.again_why = f"wing {c.id} has arrived at air base {x.base}"
                    due.append(c)
                    continue
                if c.held is None:
                    # never shown in force: not an undo (#1568). It waits, then ends as not taken
                    since = c.since if c.since is not None else c.posted_hour
                    if since is None or w.hour is None \
                            or w.hour - since < NOT_SEEN_HOURS[c.kind]:
                        continue
                    del self.claims[key]
                    self.ends["not_taken"] += 1          # per unit, as every claim is
                    unseen.setdefault((c.kind, c.what), []).append(
                        f"{c.kind.replace('_', ' ')} {c.id} {seen_as(w, c)}")
                    continue
                if forgive:
                    c.again_why = ""
                    c.held, c.posted_hour = False, w.hour
                    c.by = "the game's AI while you were offline"
                    due.append(c)
                    continue
                cycle = CYCLE_HOURS[c.kind]
                if c.posted_hour is not None and w.hour is not None \
                        and w.hour - c.posted_hour < cycle:
                    continue                    # at most once per AI planning cycle
                c.undone += 1
                c.again_why = ""
                c.held = False
                c.by = undone_by(w, c, moved.get((c.kind, c.id), 0))
                c.now = seen_as(w, c)
                self.ends["undone_by_ai"] += 1
                self.unexplained.append({"kind": c.kind, "id": c.id, "ordered": c.what,
                                         "field": c.check[0], "want": c.check[1],
                                         "save": c.now, "hour": w.hour, "by": c.by,
                                         "seen_hour": c.seen_hour})
                if c.undone >= MAX_UNDONE:
                    del self.claims[key]
                    self.notes.append(
                        f"your order does not hold: {c.what}. {c.by[0].upper()}{c.by[1:]} moved "
                        f"{c.kind.replace('_', ' ')} {c.id} back {c.undone} times; it is no longer "
                        "posted again. Steer the AI instead (air_mission, naval_mission_priority) "
                        "or give another order")
                    continue
                c.posted_hour = w.hour
                due.append(c)
            for (kind, what), shown in unseen.items():
                self.notes.append(
                    f"not taken: {what}: the game took the command, but no save in "
                    f"{NOT_SEEN_HOURS[kind] // 24} game days has shown it in force (the last "
                    f"shows {'; '.join(shown)}); the order ends. Give it again if you still "
                    "want it")
        return due

    def text(self) -> list[str]:
        with self.lock:
            # #1459: an undo is said with what it means for the LLM: the order was posted again
            # (the next save says whether it holds), and a third of the orders of one full game
            # repeated such an order
            return [f"{c.what}: " + (
                f"waiting: wing {c.id} is on its way to air base {c.waiting}, and it is posted "
                "again when it arrives" if c.waiting is not None
                else "holding" if c.held else "not shown yet" if c.held is None
                else f"undone by {c.by or 'the game'}" + (f" {c.undone} time(s)" if c.undone else "")
                + ", posted again; the next save shows whether it holds, and giving it again "
                "yourself changes nothing")
                    for c in self.claims.values()]

    def take_notes(self) -> list[str]:
        with self.lock:
            out, self.notes = self.notes, []
            return out


def keep(tag: str) -> list[str]:
    """The responder's pass for ``tag``'s standing orders (see deskcmd.AirNavyRoute.keep)."""
    route = BOOKS.get(tag.upper())
    keep_fn = getattr(route, "keep", None)
    return keep_fn() if keep_fn is not None else []


# --- the orders and the view --------------------------------------------------------------------

def _routed(name: str, tag: str) -> None:
    if tag.upper() not in ROUTED:
        raise hooks.OrderError(
            f"{name} is carried only by the command DLL (the air and navy screens' own commands): "
            "this game has no air and navy route (air=command or navy=command with "
            "--command-dll). air_mission and steer_navy steer the game's AI instead")


def _carried(name: str, args: dict) -> list[str]:
    return [f"log = \"LLMB|v5|an|order|name={name}|action={str(args.get('action') or '')}\""]


@hooks.order("wing_order",
             "Order your own air wings as the air screen does, through its own command (DLL). "
             "action: mission (wings, mission), region (wings, region: put them on a strategic "
             "region, keeping their mission), rebase (wing, base: an air base you may use; the "
             "transfer takes days), cancel_rebase (wing), period (wing, period: day, night or "
             "both), aggressiveness (wing, level: no_retreat, normal or low), split (wing, planes), "
             "disband (wing), release (wings: hand them back to the game's AI), deploy (unit: an "
             "air unit type such as nuclear_missile or fighter, base: a base you may use; one wing "
             "of that type from your stock, missiles onto a rocket site, planes onto an air base, "
             "arriving in 2 days; where the game's AI is kept off your wings, the wing you "
             "deploy is kept from it too once a save shows it, and the answer gives its id: it "
             "gets no mission from the AI, so order it yourself). After a split the "
             "game's AI may merge the new wing back into the old one (in a test it did within a "
             "day). Ids are in the "
             "air_navy_command view. A mission or region order stands: if the game's AI moves the "
             "wing back it is given again, at most once per AI planning cycle, and after "
             f"{MAX_UNDONE} undos you are told it does not hold. You are told each time the AI "
             "changes one back. An order that stands need not be given again: a repeat of one "
             "that a save shows in force is answered and not sent. Refused with the reason when "
             "the screen would not offer it.",
             {"type": "object", "properties": {
                 "action": {"type": "string", "enum": list(WING_ACTIONS)},
                 "wings": {"type": "array", "items": {"type": "integer"}},
                 "wing": {"type": "integer"},
                 "mission": {"type": "string"}, "region": {"type": ["integer", "string"]},
                 "base": {"type": "integer"}, "period": {"type": "string", "enum": list(PERIODS)},
                 "level": {"type": "string", "enum": list(AGGRESSION)},
                 "planes": {"type": "integer", "minimum": 1},
                 "unit": {"type": "string"}},
              "required": ["action"]})
def wing_order(args: dict, tag: str, index) -> list[str]:
    _routed("wing_order", tag)
    if str(args.get("action") or "").lower() not in WING_ACTIONS:
        raise hooks.OrderError(f"wing_order: action is one of {', '.join(WING_ACTIONS)}")
    return _carried("wing_order", args)


@hooks.order("fleet_order",
             "Order your own task forces as the navy screen does, through its own command (DLL). "
             "action: mission (task_forces, mission: hold, patrol, strike_force, convoy_raiding, "
             "convoy_escort, mine_laying, mine_sweeping, training, reserve_fleet, "
             "naval_invasion_support), add_region / remove_region / set_regions (task_force, "
             "region: a sea region), engagement (task_forces, rule), repair (task_forces, mode), "
             "home_base (task_force, province: a naval base; move: sail there), move "
             "(task_forces, province, safe), release (task_forces: back to the game's AI). Ids "
             "are in the air_navy_command view. A mission or region order stands as wing_order's "
             "does. Refused with the reason when the screen would not offer it.",
             {"type": "object", "properties": {
                 "action": {"type": "string", "enum": list(FLEET_ACTIONS)},
                 "task_forces": {"type": "array", "items": {"type": "integer"}},
                 "task_force": {"type": "integer"},
                 "mission": {"type": "string"}, "region": {"type": ["integer", "string"]},
                 "rule": {"type": "integer", "minimum": 0}, "mode": {"type": "integer", "minimum": 0},
                 "province": {"type": "integer"}, "move": {"type": "boolean"},
                 "safe": {"type": "boolean"}},
              "required": ["action"]})
def fleet_order(args: dict, tag: str, index) -> list[str]:
    _routed("fleet_order", tag)
    if str(args.get("action") or "").lower() not in FLEET_ACTIONS:
        raise hooks.OrderError(f"fleet_order: action is one of {', '.join(FLEET_ACTIONS)}")
    return _carried("fleet_order", args)


def _missions(mask: int) -> str:
    return an.air_mission(mask) if mask else "idle"


@hooks.view("air_navy_command", "what you choose from to order your own wings and task forces "
            "(wing_order, fleet_order): ids, bases, regions, missions, standing orders")
def command_view(ctx, ident: str | None) -> dict:
    me = (ctx.tag or "").upper()
    out: dict = {"view": "air_navy_command", "country": me}
    if me not in ROUTED:
        out["note"] = ("no air and navy route in this game: wing_order and fleet_order are carried "
                       "only by the command DLL (air=command or navy=command with --command-dll)")
    w = world(ctx.text(), me)
    _p, names, sea = an.region_map(ctx.index)

    def region(rid: int) -> str:
        return f"{names.get(rid, 'region')} ({rid}{', sea' if rid in sea else ''})" if rid else "none"

    out["choose"] = ("wing_order: a wing id, then a mission its planes can fly (can_fly), a region "
                     "(land missions over land, naval ones over sea; a wing flies only within its "
                     "base's range, which the game checks), or a base you may use. fleet_order: a "
                     "task force id, then a mission and its sea regions, or a province to move "
                     "to: a sea province or a port you may use (ports_you_may_use), reachable by "
                     "sea; the game refuses a move it finds no route for and does not say why")
    out["wings"] = [f"wing {x.id} {x.name!r}: {x.planes} {an.PLANES.get(x.kind, x.kind)}, base "
                    f"{x.base} (state {w.bases.get(x.base, {}).get('state')}), "
                    f"{_missions(x.mission)} over {region(x.region)}, can_fly "
                    f"{an.air_mission(x.allowed) if x.allowed else '?'}"
                    for x in w.wings.values()][:80]
    out["ports_you_may_use"] = [f"province {p} (naval base {w.naval_bases.get(p)})"
                                for p in ports_you_may_use(w, ctx.index)][:60]
    bases = read_bases(ctx.text())
    out["deploy_onto"] = [f"{b.kind.replace('_', ' ')} {b.id} state {b.state}: {b.planes} of "
                          f"{b.capacity} in use" for b in bases.values()
                          if me in b.countries and not b.carrier][:60]
    out["air_bases_you_may_use"] = [
        f"base {b} state {w.bases.get(b, {}).get('state')} capacity "
        f"{w.bases.get(b, {}).get('capacity')} wings here "
        f"{sum(1 for x in w.wings.values() if x.base == b)}"
        for b in sorted(w.usable_bases) if b in w.bases][:60]
    out["task_forces"] = [f"task force {t.id} {t.name!r} (fleet {t.fleet} {t.fleet_name!r}): "
                          f"{an.naval_mission(t.mission)} in "
                          f"{', '.join(region(r) for r in t.regions[:6]) or 'no region'}; at "
                          f"province {t.location}; home {t.home}; engagement {t.engagement}; "
                          f"repair {t.repair}"
                          + (f"; OUT OF REACH of its home base: "
                             f"{', '.join(region(r) for r in t.out_of_reach)}" if t.out_of_reach
                             else "")
                          for t in w.task_forces.values()][:60]
    book = BOOKS.get(me)
    standing = getattr(book, "book", None)
    if standing is not None:
        out["standing_orders"] = standing.text() or ["none"]
        notes = standing.take_notes()
        if notes:
            out["news"] = notes
    out["ai"] = ("the game's AI still runs your country and re-plans its wings every 4 days and "
                 "its fleets every 5; a mission or region you order is paired with steering that "
                 "asks the AI for the same, and given again if it is undone")
    held = filter_text(book)
    if held:
        out["held_from_ai"] = held
        out["ai"] += ("; the units under held_from_ai are yours alone: the game's AI no longer "
                      "orders them at all")
    return out


def filter_text(route) -> list[str]:
    """What the LLM is told of the AI filter (#1275): the units it holds and what the game's AI
    no longer does for them; [] when the filter is off or holds nothing."""
    if not getattr(route, "filtered", None):
        return []
    units = route.held_units()
    # #1473: with air held, the game's AI deploys nothing from the stock
    deploy = ("your planes and missiles in stock are yours to deploy: the game's AI deploys none "
              "of them, so new planes stay in stock until you send wing_order action deploy")
    out = [deploy] if ("deploy", 0) in units else []
    blockers = (DEPLOY_STATE.get(str(getattr(route, "tag", "")).upper()) or {}).get("blockers")
    if not out and "air" in route.filtered and blockers:
        out = ["the game's AI still deploys planes from your stock, since wing_order deploy "
               "cannot place all of it: " + "; ".join(blockers)]
    units = [u for u in units if u[0] != "deploy"]
    if not units:
        return out + [f"the game's AI keeps off every {' and '.join(sorted(route.filtered))} unit "
                      "you order: none yet"]
    names = ", ".join(f"{kind.replace('_', ' ')} {ident}" for kind, ident in units)
    out.append(f"the game's AI no longer orders these, you do: {names}")
    if any(k != "wing" for k, _ in units):
        out.append("for these task forces and fleets the AI no longer sets missions, regions, "
                   "repair, engagement or home base, and no longer merges or splits them: send "
                   "them to repair (repair) and rebase them (home_base) yourself")
    if any(k == "wing" for k, _ in units):
        out.append("for these wings the AI no longer sets missions or regions, rebases, splits, "
                   "merges or disbands them: rebase them yourself when their base is lost or out "
                   "of range")
    out.append("release (fleet_order or wing_order, action release) gives a unit back to the AI")
    return out
