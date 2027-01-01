"""What the raids screen lets a country run now, read from a text save and the game's files, and
the checks the screen makes before it offers a choice (#1023).

The raids screen builds a raid from four picks: the raid type, its target, the source it starts
from and the unit that flies or walks it. ``CCreateRaidCommand`` (#1022, docs/raid-commands.md)
carries those picks, and the engine's own check decides the rest. This module reads what the
screen shows before that check: the types (``common/raids``), the targets they take, the sources
and units the country has, its command power and bombs, its raids under way. The command route
(deskcmd.RaidRoute) refuses what the screen would not offer, from the same reading.

Where it comes from (checked 12-27 on a 1.20.2.1 rig autosave of 1942):

* a raid type's ``unit_requirements``: one block per way to qualify, either ``equipment = {
  type = { <unit type or equipment> } amount = { min max } }`` (planes in one air wing) or
  ``battalion_types = { <battalion> = { min max } }`` (one division); ``starting_point = {
  types = { air_base rocket_site naval_base carrier submarine } building_types = { ... } }``;
  ``target_type = { building = { tags type } | province = any|<id> | state = ... |
  captured_army_leader = yes }``; ``essential_equipment = { nukes = 1 }`` and ``nuke_type``.
* the save's ``strategic_air``: ``air_base = { id = { id type=65 } state | carrier }`` and, per
  country, ``air_wing_pool = { definition air_base air_wings = { id = { id type=69 } count } }``;
  ``common/units`` names each air definition's unit ``type`` and the equipment it ``need``\\ s.
* the country's ``division = { id = { id type } division_template_id location }`` and the
  top-level ``division_template = { id country regiments = { <battalion> = { x y } } }``.
* the save's ``states`` (``owner``, ``controller``, ``buildings.air_base|rocket_site``),
  ``provinces`` (``buildings.naval_base``, ``supply_node``), wars and factions (mapmodes).
* the raid phases, in the order of the executable's strings (0x2a0b1a0): NONE, ASSEMBLING,
  PREPARING, PREPARED, IN_PROGRESS, ENDED. The cancel check takes phases 1 to 3 (0x1bcea50);
  launching takes a PREPARED raid.

Never another country's raid, unit or source: the country is compared with the save's owner.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field

from . import savescan as S
from .adapters import savegame as sg

PHASES = ("NONE", "ASSEMBLING", "PREPARING", "PREPARED", "IN_PROGRESS", "ENDED")
CANCELLABLE = frozenset({"ASSEMBLING", "PREPARING", "PREPARED"})
LAUNCHABLE = frozenset({"PREPARED"})
#: The handle type of a raid instance (the save's ``id={ id type=84 }``), of an air wing (69),
#: and of a ship (51, a carrier's ``carrier={ id type=51 }``).
RAID_TYPE, WING_TYPE, SHIP_TYPE = 84, 69, 51
SOURCES = ("air_base", "rocket_site", "naval_base", "carrier", "submarine", "building")
ORDERS = ("plan_raid", "launch_raid", "cancel_raid", "set_raid_risk", "set_raid_auto_launch")
#: #1290: the risk dial's values (RAID_*_RISK_SETTING_* in the defines: low, medium, high)
RISK_LEVELS = {0: "low", 1: "medium", 2: "high"}

_COMMENT = re.compile(r"#[^\n]*")
_BLOCK_KEY = re.compile(r"\b([A-Za-z0-9_]+)\s*=\s*\{")


class Refused(ValueError):
    """The raids screen would not offer this choice; the reason is the screen's, in words."""


# --- the game files ---------------------------------------------------------------------------


def _blocks(text: str, key: str) -> list[str]:
    """The bodies of every ``key = { ... }`` in ``text`` (comments already gone), at any depth
    below the text's own top, outermost first."""
    out, at = [], 0
    pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(key)}\s*=\s*\{{")
    while True:
        m = pattern.search(text, at)
        if not m:
            return out
        end = _close(text, m.end() - 1)
        out.append(text[m.end():end - 1])
        at = end


def _close(text: str, brace: int) -> int:
    depth = 0
    for i in range(brace, len(text)):
        ch = text[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


def _words(body: str) -> list[str]:
    return re.findall(r"[A-Za-z0-9_]+", body)


def _num(body: str, key: str) -> float | None:
    m = re.search(rf"(?<![A-Za-z0-9_]){key}\s*=\s*(-?[\d.]+)", body)
    return float(m.group(1)) if m else None


def shape(body: str) -> dict:
    """The parts of one raid type the screen's picks depend on, from its script body."""
    body = _COMMENT.sub("", body)
    reqs = []
    for req in _blocks(body, "unit_requirements"):
        for eq in _blocks(req, "equipment"):
            types = _blocks(eq, "type")
            amount = _blocks(eq, "amount")
            reqs.append({"equipment": _words(types[0]) if types else [],
                         "min": _num(amount[0], "min") if amount else None,
                         "max": _num(amount[0], "max") if amount else None})
        for bat in _blocks(req, "battalion_types"):
            need = {}
            for m in _BLOCK_KEY.finditer(bat):
                inner = bat[m.end():_close(bat, m.end() - 1) - 1]
                need[m.group(1)] = (_num(inner, "min"), _num(inner, "max"))
            reqs.append({"battalions": need})
    starts, start_buildings = [], []
    for sp in _blocks(body, "starting_point"):
        for t in _blocks(sp, "types"):
            starts += _words(t)
        for t in _blocks(sp, "building_types"):
            start_buildings += _words(t)
    if start_buildings:
        starts.append("building")
    targets: dict[str, object] = {}
    for tt in _blocks(body, "target_type"):
        for b in _blocks(tt, "building"):
            targets["building"] = {"tags": re.findall(r"tags\s*=\s*([A-Za-z0-9_]+)", b),
                                   "types": re.findall(r"type\s*=\s*([A-Za-z0-9_]+)", b)}
        provinces = re.findall(r"(?<![A-Za-z0-9_])province\s*=\s*([A-Za-z0-9_]+)", tt)
        if provinces:
            targets["province"] = "any" if "any" in provinces else sorted({int(p) for p in provinces
                                                                           if p.isdigit()})
        if re.search(r"(?<![A-Za-z0-9_])state\s*=", tt):
            targets["state"] = True
        if re.search(r"captured_army_leader\s*=\s*yes", tt):
            targets["leader"] = True
    nukes = 0
    for ess in _blocks(body, "essential_equipment"):
        nukes = int(_num(ess, "nukes") or 0)
    return {"reqs": reqs, "starts": list(dict.fromkeys(starts)),
            "start_buildings": list(dict.fromkeys(start_buildings)), "target_kinds": targets,
            "nukes": nukes}


def air_units(index) -> dict[str, set[str]]:
    """Air definition (an air wing pool's ``definition``) -> the names a raid's equipment
    requirement can match it by: the definition, its unit ``type`` and the equipment it needs."""
    out: dict[str, set[str]] = {}
    for path in S.files(index, "common/units"):
        text = _COMMENT.sub("", S.read(path))
        for top in _blocks(text, "sub_units"):
            at = 0
            while (m := _BLOCK_KEY.search(top, at)) is not None:
                end = _close(top, m.end() - 1)
                body, at = top[m.end():end - 1], end
                names = {m.group(1)}
                names |= set(re.findall(r"(?<![A-Za-z0-9_])type\s*=\s*([A-Za-z0-9_]+)", body))
                for need in _blocks(body, "need"):
                    names |= set(re.findall(r"([A-Za-z0-9_]+)\s*=", need))
                out.setdefault(m.group(1), set()).update(names)
    return out


# --- the save ---------------------------------------------------------------------------------


@dataclass
class Wing:
    id: int
    definition: str
    planes: int
    #: the state of its air base, or the carrier's ship id
    state: int | None = None
    carrier: int | None = None
    #: #1439: a transfer under way: the STATE of the air base it goes to (the save's
    #: transferring_to, airnavy_cmd._transfer_base) and the save's transfer_progress. The wing is
    #: then at no base, so state and carrier are None and ``leaving`` holds the (state, carrier)
    #: the save still lists it under.
    transfer_to: int | None = None
    transfer_progress: float | None = None
    leaving: tuple[int | None, int | None] = (None, None)


@dataclass
class Division:
    id: int
    type: int
    template: str
    battalions: dict[str, int]
    location: int | None


@dataclass
class Raid:
    id: int
    tag: str
    type: str
    phase: str
    victim: str
    outcome: str = ""
    target: str = ""
    #: the target's province (a building's location or a province target) or state; the save
    #: writes victim_country only once a raid has ended (#1213), so a live raid's victim is
    #: read from here
    province: int | None = None
    state: int | None = None
    #: hours prepared so far (the type's days_to_prepare * 24 when done) and days since PREPARED
    prep_hours: float | None = None
    days_launchable: int | None = None
    #: #1274: bombs the game has already put on this raid (the raid record's ``nukes=``; V1-B's
    #: USA raid 535 carried nukes=1 from ASSEMBLING to its launch). They count for this raid only.
    bombs: int = 0
    #: #1322: the record's raid_source type and province, and its air wing
    source: str = ""
    source_province: int | None = None
    wing: int | None = None


NUKE_KINDS = ("nuclear_bomb", "thermonuclear_bomb")
#: #1265: the defines' NUCLEAR_BOMB_PRODUCTION_SCALE / THERMONUCLEAR_BOMB_PRODUCTION_SCALE in
#: vanilla 1.20 (a mod can change them: progress_scales reads the install's defines)
BOMB_SCALE = {"nuclear_bomb": 2555.0, "thermonuclear_bomb": 2555.0}
NO_CONFIRMED_COUNT = ("no confirmed count: the save has no nukes block of this kind for your "
                      "country, and the game's raid command does not check the stock itself")
#: #1332: the save's nukes amount per bomb. ``amount`` is 1000 x bombs + progress toward the next
#: one: cancelling USA raid 545 raised it by exactly 1000.00000 (270.44819 -> 1270.44819, same
#: date) and planning raid 549 took exactly 1000.00000 (1284.53820 + 4 daily ticks of 4.69667 -
#: 1000 = 303.32488). #1448: the second (thermonuclear) block too: planning USA's thermonuclear
#: raid 555 in EDIT-B2 took it from 1013.70 (B2_B) to 30.14 (B2_C), the fission block untouched,
#: and the raid hit (state 790, fallout_thermonuclear).
BOMB_UNIT = 1000.0
#: #1402: rig-only. Set to 1 to let plan_raid offer a nuclear strike from a rocket site (RIG_QUEUE
#: E5), which has not been seen in a running game. Never set in a player's game. The PR that
#: lifts that refusal after the check deletes this switch too.
MISSILE_STRIKE_ENV = "HOI4_RIG_MISSILE_STRIKE"
log = logging.getLogger(__name__)


def cp_as_of(w: World) -> str:
    """#1424: where a command-power number comes from: the last save, which may be weeks old, while
    the game adds command power every day (the brief's top line has today's)."""
    if not w.date:
        return ""
    return (f" (in the save of {w.date}; it grows every day, so you may have more now: the "
            "brief's top line has today's)")


def _strike_kind(raid_type: str) -> str:
    return "thermonuclear_bomb" if "thermonuclear" in raid_type else "nuclear_bomb"


#: #1332: (country, raid id) -> the save day this run first saw the raid carrying a bomb
_BOMB_SEEN: dict[tuple[str, int], str] = {}


def _save_day(text: str) -> str:
    found = re.search(r'\ndate="?(\d+)\.(\d+)\.(\d+)', text[:4096])
    return ".".join(found.groups()) if found else ""


def bombs_on_live_raids(scan, me: str, pending_only: bool = False) -> dict[str, int]:
    """#1332: bombs the game has put on ``me``'s raids that have not ended. ``pending_only``:
    only those that may still be in the amount too. A planned raid carries ``nukes=1`` at once,
    but the amount gives the bomb up at the next daily tick (V1-B: B5 at 8.6.10 still 1284.5 with
    raid 549 carrying it; P_1 at 8.10.1 down by exactly 1000). So a raid's bomb is pending on the
    save day this run first sees it carrying one, and taken from the amount on any later day. A
    raid first seen with a bomb already on it (planned before this run) is counted as pending for
    that one day: the lower count, for one day only."""
    day = _save_day(scan.text)
    out = {kind: 0 for kind in NUKE_KINDS}
    live = set()
    for raid in raids_of(scan):
        if raid.tag != me or raid.phase == "ENDED" or raid.bombs <= 0:
            continue
        key = (me, raid.id)
        live.add(key)
        first = _BOMB_SEEN.setdefault(key, day)
        if not pending_only or not day or first == day:
            out[_strike_kind(raid.type)] += raid.bombs
    for key in [k for k in _BOMB_SEEN if k[0] == me and k not in live]:
        del _BOMB_SEEN[key]
    return out


def is_nuclear(raid_type: str) -> bool:
    """A raid type that drops a bomb (vanilla: nuclear_strike, nuclear_missile_strike,
    thermonuclear_strike, each with ``essential_equipment = { nukes = 1 }``)."""
    return "nuclear" in str(raid_type)


def raids_awaiting_bomb(scan, me: str) -> dict[str, list[int]]:
    """#1332: per kind, ``me``'s nuclear raids that have not ended and carry no bomb yet. Seen
    live (NB2, USA raid 550): planned 1944.8.30 with no ``nukes`` field and the stock still at
    1397.3; on 9.3 ``nukes=1`` and the amount down by exactly 1000 (416.0). Each one claims a
    bomb of the stock: the game never checks the stock, so a bomb it has not taken yet would
    otherwise look free and a second strike could be planned on it."""
    out: dict[str, list[int]] = {kind: [] for kind in NUKE_KINDS}
    for raid in raids_of(scan):
        if raid.tag == me and raid.phase != "ENDED" and raid.bombs <= 0 and is_nuclear(raid.type):
            out[_strike_kind(raid.type)].append(raid.id)
    return out


def bomb_claims(scan, me: str) -> dict[str, dict[str, list[int]]]:
    """#1332: per kind, the raids awaiting a bomb, and those of them the stock cannot cover (the
    stock before the claims, less the earlier claims, in raid id order)."""
    awaiting = raids_awaiting_bomb(scan, me)
    before = _counts(scan, me)
    out = {}
    for kind, ids in awaiting.items():
        stock = before.get(kind)
        covered = len(ids) if stock is None else min(len(ids), stock)
        out[kind] = {"awaiting": sorted(ids), "uncovered": sorted(ids)[covered:]}
    return out


def save_bombs(scan, me: str) -> dict[str, int]:
    """#1332: floor(amount / BOMB_UNIT) per kind, as the save writes it (before the bombs on raids
    are taken off). Both blocks were seen live (#1332 fission, #1448 thermonuclear)."""
    block = scan.country(me, "nukes") or {}
    stocks = [e for e in S.items(block) if isinstance(e, dict)]
    return {kind: int(float(S.num(e.get("amount"))) // BOMB_UNIT)
            for kind, e in zip(NUKE_KINDS, stocks, strict=False)}


def bomb_counts(scan, me: str) -> dict[str, int | None]:
    """The country's free bombs (see _counts), less one for each of its nuclear raids that has
    not ended and carries no bomb yet (raids_awaiting_bomb, #1332)."""
    counts = _counts(scan, me)
    for kind, ids in raids_awaiting_bomb(scan, me).items():
        if counts.get(kind) is not None and ids:
            counts[kind] = max(0, counts[kind] - len(ids))
    return counts


def _counts(scan, me: str) -> dict[str, int | None]:
    """The country's free bombs, or None where no count is confirmed.

    #1332: the save's ``countries.<TAG>.nukes = { { amount nukes_ready } { ... } }`` (fission,
    then thermonuclear) holds the stock: ``amount`` is BOMB_UNIT x bombs + production progress.
    The fission count is floor(amount / 1000), cross-checked with the game's own num_of_nukes
    where the bridge stores it (``llmb_nukes``, countries the harness runs): a mismatch is logged
    and the LOWER count used (the bridge's value lags a refresh). A bomb put on one of our raids
    since the last daily tick is still in the amount and is taken off (bombs_on_live_raids,
    pending_only). With no nukes block and no llmb_nukes the count is None: the game does not check
    the stock, so a count the harness cannot read is a refusal, never a guess. The thermonuclear
    count is floor(second amount / 1000) less its pending bombs (#1448, seen live in EDIT-B2); with
    no second block it is None, because the game's raid create command does not check the stock
    (CCreateRaidCommand validity 0x1bceb30, 1.20.2.1)."""
    counted = save_bombs(scan, me)
    fission = counted.get("nuclear_bomb")
    variables = scan.country(me, "variables") or {}
    raw = variables.get("llmb_nukes") if isinstance(variables, dict) else None
    try:
        bridge = int(float(raw)) if raw is not None else None
    except (TypeError, ValueError):
        bridge = None
    if fission is None:
        fission = bridge
    elif bridge is not None and bridge != fission:
        log.warning("%s bombs: the save's nukes amount says %d, num_of_nukes (llmb_nukes) %d; "
                    "using the lower", me, fission, bridge)
        fission = min(fission, bridge)
    pending = bombs_on_live_raids(scan, me, pending_only=True)
    if fission is not None:
        fission = max(0, fission - pending["nuclear_bomb"])
    thermo = None
    if "thermonuclear_bomb" in counted:
        # #1448: seen live (EDIT-B2): the same 1000 a bomb, taken at the plan
        thermo = max(0, counted["thermonuclear_bomb"] - pending["thermonuclear_bomb"])
    return {"nuclear_bomb": fission, "thermonuclear_bomb": thermo}


def bomb_progress(scan, me: str) -> dict[str, float]:
    """#1332: per kind (fission first), production progress toward the next bomb: the save's
    ``nukes.amount`` less the whole bombs in it, 0 to BOMB_UNIT."""
    block = scan.country(me, "nukes") or {}
    stocks = [e for e in S.items(block) if isinstance(e, dict)]
    return {kind: float(S.num(e.get("amount"))) % BOMB_UNIT
            for kind, e in zip(NUKE_KINDS, stocks, strict=False)}


def bomb_short(have: int | None, need: int, kind: str) -> str | None:
    """#1265: why a raid needing ``need`` bombs of ``kind`` cannot go, or None when it can.
    Fails closed: no confirmed count is a refusal."""
    if not need:
        return None
    name = kind.replace("_", " ")
    if have is None and kind == "nuclear_bomb":
        return (f"it drops a {name} and the harness cannot read your stock from this save (no "
                "nukes block and no num_of_nukes); the game does not check the stock itself, so "
                "the harness refuses rather than guess")
    if have is None:
        return f"it drops a {name} and the harness has {NO_CONFIRMED_COUNT}"
    if have < need:
        return f"it drops a {name} and you have {have} in stock"
    return None


@dataclass
class World:
    """One country's side of the raids screen, from one text save."""
    tag: str
    command_power: float = 0.0
    #: #1265: confirmed bombs per kind; None when no count the game itself keeps is in the save
    nukes: dict[str, int | None] = field(default_factory=dict)
    #: #1332: per kind, our nuclear raids awaiting a bomb whose claim the stock covers (each is
    #: already taken off ``nukes``: launching one needs no further bomb)
    covered_claims: dict[str, list[int]] = field(default_factory=dict)
    #: #1265: the save's nukes.amount per kind: production progress, NOT bombs
    bomb_progress: dict[str, float] = field(default_factory=dict)
    wings: dict[int, Wing] = field(default_factory=dict)
    divisions: dict[int, Division] = field(default_factory=dict)
    raids: list[Raid] = field(default_factory=list)
    #: state -> (owner, controller)
    states: dict[int, tuple[str, str]] = field(default_factory=dict)
    #: state -> {building: level} for air_base and rocket_site
    state_buildings: dict[int, dict[str, int]] = field(default_factory=dict)
    #: province -> naval base level
    naval_bases: dict[int, int] = field(default_factory=dict)
    #: province -> its controller where it differs from the state's owner
    prov_ctl: dict[int, str] = field(default_factory=dict)
    supply_nodes: set[int] = field(default_factory=set)
    #: carrier ship id -> the country that holds it
    carriers: dict[int, str] = field(default_factory=dict)
    enemies: set[str] = field(default_factory=set)
    faction: set[str] = field(default_factory=set)
    date: str = ""

    def controls_state(self, state: int, who: set[str]) -> bool:
        owner, ctl = self.states.get(state, ("", ""))
        return (ctl or owner) in who


_STATE_HEAD = re.compile(r"\n\t(\d+)=\{")
_STATE_FIELD = re.compile(r'\n\t\t(owner|controller)="([A-Z0-9]{3})"')
_STATE_BUILDING = re.compile(r"\n\t\t\t(air_base|rocket_site)=\{\s*level=(\d+)")
_PROV_NAVAL = re.compile(r"\n\t\t\tnaval_base=\{\s*level=(\d+)")
_ID = re.compile(r"id=\{ id=(\d+) type=(\d+) \}")


def _top_span(text: str, key: str) -> tuple[int, int] | None:
    at = text.find(f"\n{key}={{")
    if at < 0:
        return None
    brace = at + len(key) + 2
    return brace, sg.matching_brace(text, brace)


def _states(text: str, world: World) -> None:
    span = _top_span(text, "states")
    if span is None:
        return
    heads = [(m.start(), int(m.group(1))) for m in _STATE_HEAD.finditer(text, *span)]
    for i, (at, sid) in enumerate(heads):
        stop = heads[i + 1][0] if i + 1 < len(heads) else span[1]
        fields = dict(_STATE_FIELD.findall(text, at, stop))
        world.states[sid] = (fields.get("owner", ""), fields.get("controller", ""))
        built = {k: int(v) for k, v in _STATE_BUILDING.findall(text, at, stop) if int(v) > 0}
        if built:
            world.state_buildings[sid] = built


def _provinces(text: str, world: World) -> None:
    span = _top_span(text, "provinces")
    if span is None:
        return
    heads = [(m.start(), int(m.group(1))) for m in _STATE_HEAD.finditer(text, *span)]
    for i, (at, pid) in enumerate(heads):
        stop = heads[i + 1][0] if i + 1 < len(heads) else span[1]
        m = _PROV_NAVAL.search(text, at, stop)
        if m and int(m.group(1)) > 0:
            world.naval_bases[pid] = int(m.group(1))


def _air(text: str, world: World, me: str) -> None:
    span = _top_span(text, "strategic_air")
    if span is None:
        return
    bases: dict[int, tuple[int | None, int | None]] = {}
    at = text.find("\n\tair_base={", *span)
    while at >= 0:
        brace = text.find("{", at)
        end = sg.matching_brace(text, brace)
        body = text[brace:end]
        ident = _ID.search(body)
        state = re.search(r"\n\t\tstate=(\d+)", body)
        carrier = re.search(r"\n\t\tcarrier=\{ id=(\d+) type=\d+ \}", body)
        holder = re.search(r'\n\t\t\tcountry="([A-Z0-9]{3})"', body)
        if ident:
            bases[int(ident.group(1))] = (int(state.group(1)) if state else None,
                                          int(carrier.group(1)) if carrier else None)
            if carrier and holder:
                world.carriers[int(carrier.group(1))] = holder.group(1)
        at = text.find("\n\tair_base={", end, span[1])
    mine = text.find(f"\n\t{me}={{", *span)
    if mine < 0:
        return
    brace = text.find("{", mine)
    end = sg.matching_brace(text, brace)
    at = text.find("\n\t\tair_wing_pool={", brace, end)
    while at >= 0:
        pbrace = text.find("{", at)
        pend = sg.matching_brace(text, pbrace)
        pool = text[pbrace:pend]
        definition = re.search(r"\n\t\t\tdefinition=([A-Za-z0-9_]+)", pool)
        base = re.search(r"\n\t\t\tair_base=\{ id=(\d+) type=\d+ \}", pool)
        state, carrier = bases.get(int(base.group(1)), (None, None)) if base else (None, None)
        w = pool.find("\n\t\t\tair_wings={")
        while w >= 0:
            wbrace = pool.find("{", w)
            wend = sg.matching_brace(pool, wbrace)
            wing = pool[wbrace:wend]
            ident = re.search(r"\n\t\t\t\tid=\{ id=(\d+) type=69 \}", wing)
            count = re.search(r"\n\t\t\t\tcount=(\d+)", wing)
            if ident:
                wid = int(ident.group(1))
                world.wings[wid] = found = Wing(wid, definition.group(1) if definition else "",
                                                int(count.group(1)) if count else 0, state, carrier)
                _in_transfer(found, wing)
            w = pool.find("\n\t\t\tair_wings={", wend)
        at = text.find("\n\t\tair_wing_pool={", pend, end)


def _in_transfer(wing: Wing, record: str) -> None:
    """#1439: mark a wing whose record has a transfer under way (not a cancelled one)."""
    to = re.search(r"\n\t\t\t\ttransferring_to=(\d+)", record)
    if not to or "\n\t\t\t\ttransfer_cancelled=yes" in record:
        return
    progress = re.search(r"\n\t\t\t\ttransfer_progress=([\d.]+)", record)
    wing.transfer_to = int(to.group(1))
    wing.transfer_progress = float(progress.group(1)) if progress else None
    wing.leaving = (wing.state, wing.carrier)
    wing.state = wing.carrier = None


def transfer_text(wing: Wing) -> str:
    """#1439: what a transferring wing is, in words ('' for a wing at a base)."""
    if wing.transfer_to is None:
        return ""
    progress = (f" (transfer progress {wing.transfer_progress:g} in the save)"
                if wing.transfer_progress is not None else "")
    return (f"air wing {wing.id} is in transfer to the air base in state {wing.transfer_to}"
            f"{progress}")


def transfer_note(args: dict, w: World) -> str:
    """#1439: plan_raid's word on a wing that is in the air; '' otherwise."""
    try:
        wing = w.wings.get(int(args.get("air_wing") or 0))
    except (TypeError, ValueError):
        return ""
    if wing is None or wing.transfer_to is None:
        return ""
    return (f"{transfer_text(wing)}: the game measures reach from where the wing is now, not from "
            "a base")


def _templates(text: str, me: str) -> dict[int, tuple[str, dict[str, int]]]:
    out = {}
    at = text.find("\n\tdivision_template={")
    while at >= 0:
        brace = text.find("{", at)
        end = sg.matching_brace(text, brace)
        body = text[brace:end]
        if f'\n\t\tcountry="{me}"' in body:
            ident = _ID.search(body)
            name = re.search(r'\n\t\tname="([^"]*)"', body)
            regs = body.find("\n\t\tregiments={")
            count: dict[str, int] = {}
            if regs >= 0:
                rend = sg.matching_brace(body, body.find("{", regs))
                for kind in re.findall(r"\n\t\t\t([A-Za-z0-9_]+)=\{", body[regs:rend]):
                    count[kind] = count.get(kind, 0) + 1
            if ident:
                out[int(ident.group(1))] = (name.group(1) if name else "", count)
        at = text.find("\n\tdivision_template={", end)
    return out


def _divisions(scan: S.SaveScan, world: World, me: str) -> None:
    scan._index()                        # noqa: SLF001 - the scan's own country spans
    span = (scan._spans or {}).get(me)   # noqa: SLF001
    if not span:
        return
    text = scan.text
    templates = _templates(text, me)
    at = text.find("\n\t\t\tdivision={", *span)
    while at >= 0:
        brace = text.find("{", at)
        end = sg.matching_brace(text, brace)
        body = text[brace:end]
        ident = re.search(r"\n\t\t\t\tid=\{ id=(\d+) type=(\d+) \}", body)
        template = re.search(r"\n\t\t\t\tdivision_template_id=\{ id=(\d+) type=\d+ \}", body)
        where = re.search(r"\n\t\t\t\tlocation=(\d+)", body)
        if ident:
            name, bats = templates.get(int(template.group(1)), ("", {})) if template else ("", {})
            world.divisions[int(ident.group(1))] = Division(
                int(ident.group(1)), int(ident.group(2)), name, bats,
                int(where.group(1)) if where else None)
        at = text.find("\n\t\t\tdivision={", end, span[1])


def raids_of(scan: S.SaveScan) -> list[Raid]:
    """Every raid instance in the save, each with its owner (``raids.countries.tag``)."""
    out = []
    top = scan.top("raids") or {}
    for entry in S.items(top.get("countries")):
        if not isinstance(entry, dict) or not entry.get("tag"):
            continue
        for raid in S.items(entry.get("raid_instance")):
            if not isinstance(raid, dict) or not isinstance(raid.get("id"), dict):
                continue
            try:
                rid = int(raid["id"].get("id"))
            except (TypeError, ValueError):
                continue
            target = raid.get("target") if isinstance(raid.get("target"), dict) else {}
            building = target.get("building") if isinstance(target.get("building"), dict) else {}
            where = (f"{building.get('template')} at province {building.get('location')}" if building
                     else f"province {target.get('province')}" if target.get("province")
                     else f"state {target.get('state')}" if target.get("state") else "?")
            province = building.get("location") if building else target.get("province")
            source = raid.get("raid_source") if isinstance(raid.get("raid_source"), dict) else {}
            unit = raid.get("unit") if isinstance(raid.get("unit"), dict) else {}
            wing = unit.get("air_wing") if isinstance(unit.get("air_wing"), dict) else {}
            out.append(Raid(rid, str(entry["tag"]), str(raid.get("type") or ""),
                            str(raid.get("phase") or ""), str(raid.get("victim_country") or ""),
                            str(raid.get("outcome") or ""), where, _maybe_int(province),
                            _maybe_int(target.get("state")), _maybe_float(raid.get("prep_time")),
                            _maybe_int(raid.get("nr_days_launchable")),
                            _maybe_int(raid.get("nukes")) or 0, str(source.get("type") or ""),
                            _maybe_int(source.get("province")), _maybe_int(wing.get("id"))))
    return out


#: #1322: days a raid of ours may assemble, its wing not yet at the source base, before it is
#: called stuck. A judgement, not a game number: an air transfer takes a few days.
STUCK_DAYS = 7


def stuck_reason(raid: Raid, w: World, index) -> str:
    """#1322: why a raid of ours that is ASSEMBLING will not, or does not, move on; '' when nothing
    says so from this save alone. The engine moves a raid to PREPARING at the daily update once its
    wing sits at the base the source names (matched by the source's province), its command power
    is there and the type's available trigger holds (0x1077400)."""
    if raid.phase != "ASSEMBLING" or raid.source not in BASE_SPAWN:
        return ""
    sid = province_state(index).get(raid.source_province) if raid.source_province is not None else None
    if sid is None:
        return ""
    want, _why = base_province(index, sid, raid.source)
    if want is not None and want != raid.source_province:
        return (f"for good: its source names province {raid.source_province}, but the "
                f"{raid.source.replace('_', ' ')} in state {sid} stands on province {want}, and the "
                "game starts preparing only once the wing is at the base the source names. "
                f"cancel_raid raid={raid.id}, then plan_raid again (it now names province {want})")
    wing = w.wings.get(raid.wing) if raid.wing is not None else None
    if raid.source == "air_base" and wing is not None and wing.state == sid:
        return (f"its wing {wing.id} already sits at the source air base (state {sid}), so the "
                "game should start preparing it at the next daily update. If a later save still "
                "shows it assembling, one of the game's other checks fails: the command power for "
                "it, or the type's available trigger")
    return ""



def _maybe_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _maybe_float(value) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def victim_of(raid: Raid, w: World, index) -> str:
    """The country a raid hits: the save's victim_country once written, else who holds the target
    now (the province's controller, else its state's controller or owner). '' when not known."""
    if raid.victim:
        return raid.victim
    sid = raid.state
    if raid.province is not None:
        if raid.province in w.prov_ctl:
            return w.prov_ctl[raid.province]
        sid = province_state(index).get(raid.province)
    if sid is None or sid not in w.states:
        return ""
    owner, ctl = w.states[sid]
    return ctl or owner


def world(text: str, me: str) -> World:
    """The raids screen's reading of ``me`` in a text save."""
    from . import mapmodes

    scan = S.SaveScan(text)
    text = scan.text
    out = World(me)
    try:
        out.command_power = float(scan.country_value(me, "command_power") or 0)
    except ValueError:
        out.command_power = 0.0
    out.nukes = bomb_counts(scan, me)
    out.covered_claims = {kind: [i for i in c["awaiting"] if i not in c["uncovered"]]
                          for kind, c in bomb_claims(scan, me).items()}
    out.bomb_progress = bomb_progress(scan, me)
    _states(text, out)
    _provinces(text, out)
    _air(text, out, me)
    _divisions(scan, out, me)
    out.raids = raids_of(scan)
    try:
        facts = mapmodes.read_save(text)
    except Exception:  # noqa: BLE001 - a save without the map facts has no wars or factions
        facts = None
    if facts is not None:
        out.prov_ctl = dict(facts.prov_ctl)
        out.supply_nodes = set(facts.supply_nodes)
        out.enemies = facts.enemies_of(me)
        found = facts.faction_of(me)
        out.faction = set(found.members) if found else set()
        out.date = facts.date
    return out


# --- what qualifies ---------------------------------------------------------------------------


def _province_state(index) -> dict[int, int]:
    out = {}
    for sid, info in (getattr(index, "states", None) or {}).items():
        for p in getattr(info, "provinces", ()):
            try:
                out[int(p)] = int(sid)
            except ValueError:
                continue
    return out


def province_state(index) -> dict[int, int]:
    return S.cached(index, "raid_province_state", _province_state) if index is not None else {}


#: #1322: the map/buildings.txt entry that places each raid source building in a state
BASE_SPAWN = {"air_base": "air_base", "rocket_site": "rocket_site_spawn"}


def _base_positions(index) -> dict[str, dict[int, list[int]]]:
    """#1322: ``{buildings.txt kind: {state: [province under each position]}}`` for the kinds in
    BASE_SPAWN, from the loaded playset's map. Empty when the map files cannot be read."""
    from . import mapdata

    playset = getattr(index, "playset", None)
    if playset is None:
        return {}
    try:
        names = mapdata._default_map_names(playset)   # noqa: SLF001 - the map's own file names
        bmp_path = mapdata.resolve_file(playset, "map/" + names["provinces"])
        defs_path = mapdata.resolve_file(playset, "map/" + names["definitions"])
        spots = mapdata.resolve_file(playset, "map/buildings.txt")
        if bmp_path is None or defs_path is None or spots is None:
            return {}
        bmp = mapdata.Bmp24.open(bmp_path)
        defs = mapdata.read_definitions(defs_path.read_text(encoding="utf-8-sig", errors="replace"))
        lines = spots.read_text(encoding="utf-8-sig", errors="replace").splitlines()
    except (OSError, mapdata.MapError):
        return {}
    by_colour = {p.colour: p.id for p in defs.values()}
    wanted = set(BASE_SPAWN.values())
    rows: dict[int, object] = {}
    out: dict[str, dict[int, list[int]]] = {}
    for line in lines:
        parts = line.split("#", 1)[0].strip().split(";")
        if len(parts) < 5 or parts[1] not in wanted:
            continue
        try:
            state, x, z = int(parts[0]), int(float(parts[2])), int(float(parts[4]))
        except ValueError:
            continue
        y = bmp.height - 1 - z            # buildings.txt counts z up from the map's bottom edge
        if not (0 <= x < bmp.width and 0 <= y < bmp.height):
            continue
        if y not in rows:
            rows[y] = bmp.row(y)
        province = by_colour.get(rows[y][x])
        if province is not None:
            out.setdefault(parts[1], {}).setdefault(state, []).append(province)
    return out


def base_positions(index) -> dict[str, dict[int, list[int]]]:
    return S.cached(index, "raid_base_positions", _base_positions) if index is not None else {}


def base_province(index, state: int, kind: str) -> tuple[int | None, str]:
    """#1322: the province a raid from ``state``'s ``kind`` (air_base or rocket_site) must name,
    or (None, why not). The engine matches the wing's base to the source by this province: the
    one under the building's map position (map/buildings.txt), the province the game's own AI
    names for every air base source in our saves (51 of 51 states). The state's lowest province,
    sent before #1322, left USA raid 549 (Sicily: 1009, base on 1156) assembling for good."""
    spawn = BASE_SPAWN.get(kind)
    if spawn is None:
        return None, f"{kind} is not a state building source"
    found = base_positions(index)
    if not found:
        return None, ("the map files that place the bases (map/buildings.txt, provinces.bmp, "
                      "definition.csv) could not be read, so the province the game needs is unknown")
    info = (getattr(index, "states", None) or {}).get(str(state))
    own = {int(p) for p in getattr(info, "provinces", ()) if str(p).isdigit()}
    spots = [p for p in found.get(spawn, {}).get(int(state), []) if not own or p in own]
    if not spots:
        return None, (f"the map places no {kind.replace('_', ' ')} in state {state}, so the game "
                      "cannot start a raid from it")
    # vanilla places exactly one per state; a map with more is not read in the game yet: the first
    return spots[0], ""


def wing_fits(d: dict, wing: Wing, air: dict[str, set[str]]) -> bool:
    names = air.get(wing.definition, set()) | {wing.definition}
    for req in d.get("reqs", ()):
        if "equipment" not in req or not names & set(req["equipment"]):
            continue
        lo, hi = req.get("min"), req.get("max")
        if (lo is None or wing.planes >= lo) and (hi is None or wing.planes <= hi):
            return True
    return False


def division_fits(d: dict, div: Division) -> bool:
    for req in d.get("reqs", ()):
        need = req.get("battalions")
        if not need:
            continue
        if all((lo is None or div.battalions.get(k, 0) >= lo)
               and (hi is None or div.battalions.get(k, 0) <= hi) for k, (lo, hi) in need.items()):
            return True
    return False


def qualifying(d: dict, w: World, air: dict[str, set[str]]) -> dict:
    wings = [x for x in w.wings.values() if wing_fits(d, x, air)]
    divs = [x for x in w.divisions.values() if division_fits(d, x)]
    return {"air_wings": [{"id": x.id, "definition": x.definition, "planes": x.planes,
                           **({"state": x.state} if x.state is not None else {}),
                           **({"carrier": x.carrier} if x.carrier is not None else {}),
                           **({"in_transfer": {"to_state": x.transfer_to,
                                               "progress": x.transfer_progress}}
                              if x.transfer_to is not None else {})}
                          for x in sorted(wings, key=lambda x: -x.planes)[:12]],
            "divisions": [{"id": x.id, "template": x.template, "location": x.location}
                          for x in divs[:12]]}


def sources(d: dict, w: World, index) -> dict:
    """The sources of the type's ``starting_point`` the country can launch from."""
    who = {w.tag} | w.faction
    out: dict[str, list] = {}
    prov_state = province_state(index)
    for kind in d.get("starts", ()):
        if kind in ("air_base", "rocket_site"):
            # #1284: every one, grouped by level (highest first): a cut at the 20 lowest state ids
            # hid USA's Iwo Jima base (state 645), the one its own nuclear strike flew from
            levels: dict[int, list[int]] = {}
            for s, b in sorted(w.state_buildings.items()):
                if b.get(kind) and w.controls_state(s, who):
                    levels.setdefault(int(b[kind]), []).append(s)
            out[kind] = {"count": sum(len(v) for v in levels.values()),
                         "states_by_level": {str(lv): levels[lv] for lv in sorted(levels, reverse=True)}}
        elif kind == "naval_base":
            rows = []
            for p, level in sorted(w.naval_bases.items()):
                owner, ctl = w.states.get(prov_state.get(p, -1), ("", ""))
                if w.prov_ctl.get(p, ctl or owner) in who:
                    rows.append({"province": p, "level": level})
            out[kind] = rows[:20]
        elif kind == "carrier":
            out[kind] = [{"ship": s} for s, t in sorted(w.carriers.items()) if t == w.tag][:20]
        elif kind == "submarine":
            out[kind] = "any submarine of yours that carries the missile: give its ship id"
        elif kind == "building":
            rows = []
            if "supply_node" in d.get("start_buildings", ()):
                for p in sorted(w.supply_nodes):
                    owner, ctl = w.states.get(prov_state.get(p, -1), ("", ""))
                    if w.prov_ctl.get(p, ctl or owner) == w.tag:
                        rows.append({"building": "supply_node", "province": p})
            out[kind] = rows[:20] or f"a {' or '.join(d.get('start_buildings') or ['building'])} you control"
    return out


# --- the screen's checks ----------------------------------------------------------------------


def _int(args: dict, key: str) -> int | None:
    value = args.get(key)
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise Refused(f"{key} {value!r} is not a number") from None
    if n <= 0:
        raise Refused(f"{key} {n} is not an id")
    return n


def _nuke_kind(d: dict) -> str:
    return d.get("nuke_type") or "nuclear_bomb"


def plan(args: dict, w: World, types: dict, index, air: dict[str, set[str]], tag_index) -> dict:
    """The values of ``CCreateRaidCommand`` (cmdchannel._raid_recipe) for a ``plan_raid`` order,
    or Refused with what the screen would show. ``tag_index(tag) -> int``."""
    rtype = str(args.get("type") or "")
    d = types.get(rtype)
    if d is None:
        raise Refused(f"there is no raid type {rtype!r} (open the raids view for the list)")
    if d.get("for_me") is False:
        raise Refused(f"{rtype} is another country's raid type")
    cost = float(d["command_power"]) if _isnum(d.get("command_power")) else 0.0
    if cost and w.command_power + 1e-6 < cost:
        raise Refused(f"{rtype} takes {cost:g} command power and you have {w.command_power:.1f}"
                      + cp_as_of(w))
    rig_missile = (os.environ.get(MISSILE_STRIKE_ENV) == "1"
                   and "rocket_site" in (d.get("starts") or ()))
    if d.get("nukes") and "air_base" not in (d.get("starts") or ()) and not rig_missile:
        # #1332: only the bomber's strikes from an air base have been seen live (NB2 raid 550,
        # fission; EDIT-B2 raid 555, thermonuclear, #1448); a missile from a rocket site or a
        # submarine has not (RIG_QUEUE E5), so it stays off
        why = (" No order of yours deploys a missile onto a rocket site yet, and the game's AI "
               "did not deploy one in a month of testing (#1447)."
               if "rocket_site" in (d.get("starts") or ()) else "")
        raise Refused(f"{rtype} is not offered yet: a nuclear strike from "
                      f"{' or '.join(d.get('starts') or ['its source'])} has not been seen in a "
                      "running game, only the bomber's from an air base." + why)
    if d.get("nukes"):
        kind = _nuke_kind(d)
        short = bomb_short(w.nukes.get(kind), int(d["nukes"]), kind)
        if short:
            raise Refused(f"{rtype}: {short}")
    values: dict = {"raid_type": rtype}
    values.update(_target(args, d, w, index))
    # the engine's check: "multiple raids same target" (docs/raid-commands.md)
    same = next((r for r in w.raids if r.tag == w.tag and r.phase in CANCELLABLE | {"IN_PROGRESS"}
                 and r.target == _target_text(args)), None)
    if same is not None:
        raise Refused(f"you already have raid {same.id} ({same.type}) on {same.target}")
    values.update(_unit(args, d, w, air))
    values.update(_source(args, d, w, index, values))
    if values.get("source_tag_name"):
        values["source_tag"] = tag_index(values.pop("source_tag_name"))
    risk = args.get("risk_level", 1)
    try:
        risk = int(risk)
    except (TypeError, ValueError):
        raise Refused(f"risk_level {risk!r} is not 0, 1 or 2") from None
    if risk not in (0, 1, 2):
        raise Refused(f"risk_level {risk} is not 0, 1 or 2")
    values["risk_level"] = risk
    values["auto_launch"] = 1 if args.get("auto_launch") in (True, 1, "yes", "true") else 0
    return values


def launch_note(d: dict, victim: str, w: World) -> str:
    """#1120: what a plan cannot tell by itself. A player may prepare a raid without a war; the
    launch then needs one when the type's launchable asks for it."""
    out = []
    if d.get("nukes"):
        # #1448: EDIT-B2 raid 555: the thermonuclear amount fell by 1000 between the plan and the
        # next save, weeks before the launch (as the fission one did for raid 549, #1332)
        kind = str(d.get("nuke_type") or "nuclear_bomb").replace("_", " ")
        out.append(f"the {kind} leaves your stock when the raid is planned (at the next daily "
                   "tick), not at the launch; cancelling the raid before it launches puts it back")
    if victim and "has_war_with" in str(d.get("launchable") or "") and victim not in w.enemies:
        out.append(f"you are not at war with {victim}: preparing is allowed, but launching this "
                   f"raid needs a war with {victim} (the type's launchable: has_war_with)")
    return "; ".join(out)


def _target_text(args: dict) -> str:
    if args.get("target_building"):
        return f"{args.get('target_building')} at province {args.get('target_province')}"
    if args.get("target_province"):
        return f"province {args.get('target_province')}"
    if args.get("target_state"):
        return f"state {args.get('target_state')}"
    return "?"


def _target(args: dict, d: dict, w: World, index) -> dict:
    kinds = d.get("target_kinds") or {}
    building = str(args.get("target_building") or "")
    province, state = _int(args, "target_province"), _int(args, "target_state")
    prov_state = province_state(index)
    if building:
        if "building" not in kinds:
            raise Refused(f"{args.get('type')} does not target a building (it takes "
                          f"{', '.join(kinds) or 'nothing named'})")
        if not province:
            raise Refused("a building target needs target_province, where the building stands")
        out = {"target": "building", "target_id": province, "target_template": building}
        sid = prov_state.get(province)
    elif province:
        if "province" not in kinds:
            raise Refused(f"{args.get('type')} does not target a province (it takes "
                          f"{', '.join(kinds) or 'nothing named'})")
        allowed = kinds["province"]
        if allowed != "any" and province not in allowed:
            raise Refused(f"{args.get('type')} targets only province {', '.join(map(str, allowed))}")
        out = {"target": "province", "target_id": province}
        sid = prov_state.get(province)
    elif state:
        if "state" not in kinds:
            raise Refused(f"{args.get('type')} does not target a state (it takes "
                          f"{', '.join(kinds) or 'nothing named'})")
        out = {"target": "state", "target_id": state}
        sid = state
    else:
        if "leader" in kinds:
            raise Refused("a captured general's rescue is not carried yet: the leader's handle is "
                          "not read from the save")
        raise Refused("plan_raid needs target_province, target_state or target_building with "
                      "target_province")
    if sid is not None and sid in w.states:
        owner, ctl = w.states[sid]
        held = w.prov_ctl.get(province, ctl or owner) if province else (ctl or owner)
        if held in {w.tag} | w.faction:
            raise Refused(f"the target is held by {held}, you or your faction: the screen does not "
                          "show it")
        out["victim"] = held
    return out


def _unit(args: dict, d: dict, w: World, air: dict[str, set[str]]) -> dict:
    wing, division = _int(args, "air_wing"), _int(args, "division")
    if bool(wing) == bool(division):
        raise Refused("a raid takes one unit: air_wing or division, by its id (raids view)")
    if wing:
        found = w.wings.get(wing)
        if found is None:
            raise Refused(f"air wing {wing} is not yours")
        if not wing_fits(d, found, air):
            raise Refused(f"air wing {wing} ({found.planes} {found.definition}) does not meet "
                          f"{args.get('type')}'s unit requirements")
        return {"air_wing": (WING_TYPE, wing), "_wing": found}
    found = w.divisions.get(division)
    if found is None:
        raise Refused(f"division {division} is not yours")
    if not division_fits(d, found):
        raise Refused(f"division {division} ({found.template}) does not meet {args.get('type')}'s "
                      "battalion requirements")
    return {"army": (found.type, division)}


def _source(args: dict, d: dict, w: World, index, values: dict) -> dict:
    kind = str(args.get("source") or "")
    starts = d.get("starts") or []
    wing = values.pop("_wing", None)
    moving = wing is not None and wing.transfer_to is not None
    if not kind and moving and "air_base" in starts:
        kind = "air_base"
    if not kind:
        # the unit's own base, as the screen offers it first
        if wing is not None and wing.carrier is not None and "carrier" in starts:
            kind = "carrier"
        elif wing is not None and wing.state is not None and "air_base" in starts:
            kind = "air_base"
        elif len(starts) == 1:
            kind = starts[0]
        else:
            raise Refused(f"name the source: one of {', '.join(starts) or 'none'}")
    if kind not in SOURCES:
        raise Refused(f"source {kind!r} is not one of {', '.join(SOURCES)}")
    if kind not in starts:
        raise Refused(f"{args.get('type')} starts only from {', '.join(starts) or 'nothing named'}")
    who = {w.tag} | w.faction
    if kind in ("air_base", "rocket_site"):
        state = _int(args, "source_state")
        if state is None and kind == "air_base" and wing is not None:
            state = wing.state
        if moving and kind == "air_base" and state in (None, wing.leaving[0]):
            # #1439: never the base it is leaving
            raise Refused(f"{transfer_text(wing)}, so it is at no base: the game measures reach "
                          "from where the wing is now. Name source_state, an air base other than "
                          f"the one it left (it is going to state {wing.transfer_to}), or plan the "
                          "raid once it has arrived")
        if state is None:
            raise Refused(f"a {kind} source needs source_state")
        if not w.state_buildings.get(state, {}).get(kind):
            raise Refused(f"state {state} has no {kind.replace('_', ' ')}")
        if not w.controls_state(state, who):
            raise Refused(f"state {state} is not controlled by you or your faction")
        province, why = base_province(index, state, kind)
        if province is None:
            raise Refused(why)
        owner, ctl = w.states[state]
        return {"source": kind, "source_province": province, "source_tag_name": ctl or owner}
    if kind == "naval_base":
        province = _int(args, "source_province")
        if province is None or not w.naval_bases.get(province):
            raise Refused("a naval base source needs source_province, a province with a naval base")
        owner, ctl = w.states.get(province_state(index).get(province, -1), ("", ""))
        held = w.prov_ctl.get(province, ctl or owner)
        if held not in who:
            raise Refused(f"the naval base at {province} is not controlled by you or your faction")
        return {"source": kind, "source_province": province, "source_tag_name": held}
    if kind in ("carrier", "submarine"):
        ship = _int(args, "source_ship") or (wing.carrier if wing is not None and kind == "carrier"
                                             else None)
        if moving and kind == "carrier" and ship in (None, wing.leaving[1]):
            raise Refused(f"{transfer_text(wing)}, so it is on no carrier: the game measures reach "
                          "from where the wing is now. Plan the raid once it has arrived")
        if ship is None:
            raise Refused(f"a {kind} source needs source_ship, the ship's id")
        if kind == "carrier" and w.carriers.get(ship) not in (None, w.tag):
            raise Refused(f"carrier {ship} is not yours")
        return {"source": kind, "ship": (SHIP_TYPE, ship)}
    building = str(args.get("source_building") or "")
    province = _int(args, "source_province")
    if not building or province is None:
        raise Refused("a building source needs source_building and source_province")
    if d.get("start_buildings") and building not in d["start_buildings"]:
        raise Refused(f"{args.get('type')} starts only from {', '.join(d['start_buildings'])}")
    owner, ctl = w.states.get(province_state(index).get(province, -1), ("", ""))
    held = w.prov_ctl.get(province, ctl or owner)
    if held != w.tag:
        raise Refused(f"the {building} at {province} is not yours")
    return {"source": "building", "source_province": province, "source_template": building}


def own_raid(args: dict, w: World, phases: frozenset, what: str) -> Raid:
    rid = _int(args, "raid")
    if rid is None:
        raise Refused(f"{what} needs raid, the raid's id (raids view)")
    found = next((r for r in w.raids if r.id == rid), None)
    if found is None:
        raise Refused(f"there is no raid {rid} in the save")
    if found.tag != w.tag:
        raise Refused(f"raid {rid} is {found.tag}'s, not yours")
    if found.phase not in phases:
        raise Refused(f"raid {rid} is {found.phase.lower().replace('_', ' ') or 'in no phase'}; "
                      f"{what} takes a raid that is {' or '.join(sorted(p.lower() for p in phases))}")
    return found


def launch(args: dict, w: World, types: dict, index=None) -> Raid:
    """``launch_raid``'s checks: the launch button's. The engine's own launch (0x1079d90) only
    asserts CanLaunch() and launches anyway, so these are the only guard (#1213)."""
    found = own_raid(args, w, LAUNCHABLE, "launch_raid")
    d = types.get(found.type) or {}
    if "has_war_with" in str(d.get("launchable") or ""):
        victim = victim_of(found, w, index)
        if not victim:
            raise Refused(f"raid {found.id}'s target ({found.target}) is held by no country the "
                          "save names, so the war its launch needs cannot be checked")
        if victim not in w.enemies:
            raise Refused(f"raid {found.id} is launched only at war with {victim}, and you are not")
    kind = _nuke_kind(d)
    need = bombs_to_find(found, d)
    if found.id in w.covered_claims.get(kind, ()):
        need = max(0, need - 1)        # its claim was taken off the free count (#1332)
    short = bomb_short(w.nukes.get(kind), need, kind)
    if short:
        raise Refused(f"raid {found.id}: {short}")
    return found


def bombs_to_find(raid: Raid, d: dict) -> int:
    """#1274: how many of the type's bombs a launch still needs from the country's stock. A bomb
    the game has already put on the raid (its record's ``nukes=``) is no longer in the stock the
    game counts, so it counts here, and for this raid only."""
    return max(0, int(d.get("nukes") or 0) - max(0, raid.bombs))


def candidates(text: str, types: dict, index, tags) -> list[dict]:
    """#1213, for the rig's launch and nuke checks, offline: per country in ``tags``, its raids
    not ended, under way included (#1305; with the phase, the victim, the war and how far
    prepared), its bombs and its strategic bomber wings."""
    out = []
    for tag in tags:
        w = world(text, tag)
        raids = []
        for r in w.raids:
            if r.tag != tag or r.phase not in CANCELLABLE | {"IN_PROGRESS"}:     # #1305
                continue
            d = types.get(r.type) or {}
            victim = victim_of(r, w, index)
            days = d.get("days_to_prepare")
            raids.append({"raid": r.id, "type": r.type, "phase": r.phase, "target": r.target,
                          "victim": victim, "at_war": bool(victim) and victim in w.enemies,
                          "prepared_days": None if r.prep_hours is None else round(r.prep_hours / 24, 1),
                          "days_to_prepare": days, "days_launchable": r.days_launchable,
                          "nukes": d.get("nukes") or 0, "bombs_on_raid": r.bombs})
        bombers = [{"wing": x.id, "planes": x.planes, "state": x.state}
                   for x in w.wings.values() if "strat" in x.definition.lower() and x.planes >= 10]
        out.append({"country": tag, "date": w.date, "command_power": round(w.command_power, 1),
                    "nukes": {k: v for k, v in w.nukes.items() if v is not None},
                    "bomb_progress": {k: round(v, 1) for k, v in w.bomb_progress.items() if v},
                    "raids": raids,
                    "strategic_bomber_wings": bombers, "enemies": sorted(w.enemies)})
    return out


def cancel(args: dict, w: World) -> Raid:
    return own_raid(args, w, CANCELLABLE, "cancel_raid")


def set_risk(args: dict, w: World) -> tuple[Raid, int]:
    """#1290: the risk dial of a raid of yours not yet under way, as the raids screen sets it."""
    raw = args.get("risk_level")
    if isinstance(raw, bool) or not str(raw).isdigit():
        raise Refused("set_raid_risk needs risk_level: 0 low, 1 medium, 2 high")
    level = int(raw)
    if level not in RISK_LEVELS:
        raise Refused(f"risk_level {level} is not 0 (low), 1 (medium) or 2 (high)")
    return own_raid(args, w, CANCELLABLE, "set_raid_risk"), level


#: #1469: the auto-launch thresholds the raids screen offers: the save's auto_launch_option (0
#: VERY_LOW to 4 VERY_HIGH) is read as "launch when the success chance is above option x 20%"
#: (0x1076bb0 from 0x1bc7e98).
AUTO_OPTIONS = ("VERY_LOW", "LOW", "MEDIUM", "HIGH", "VERY_HIGH")
AUTO_STEP = 20
DEFAULT_MIN_SUCCESS = 40


def auto_threshold(option: str | None) -> int | None:
    """The success chance (percent) a raid's auto_launch_option waits for; None when unknown."""
    name = str(option or "").strip('"').upper()
    return AUTO_OPTIONS.index(name) * AUTO_STEP if name in AUTO_OPTIONS else None


def set_auto_launch(args: dict, w: World) -> tuple[Raid, int, int | None]:
    """#1290, #1469: whether a raid of yours launches by itself once prepared, as the screen's
    toggle (CSetRaidAutoComplete), and, when on, above which success chance (the screen's
    threshold, CSetRaidAutoLaunchOption). Returns (raid, on, option or None when off)."""
    raw = args.get("auto_launch")
    if raw in (True, 1, "1", "yes", "true", "on"):
        value = 1
    elif raw in (False, 0, "0", "no", "false", "off"):
        value = 0
    else:
        raise Refused("set_raid_auto_launch needs auto_launch: true or false")
    option = None
    if value:
        want = args.get("min_success", DEFAULT_MIN_SUCCESS)
        try:
            pct = int(float(want))
        except (TypeError, ValueError):
            pct = -1
        if pct not in range(0, AUTO_STEP * len(AUTO_OPTIONS), AUTO_STEP):
            raise Refused(f"min_success is one of 0, 20, 40, 60 or 80 (the screen's thresholds), "
                          f"not {want!r}")
        option = pct // AUTO_STEP
    return own_raid(args, w, CANCELLABLE, "set_raid_auto_launch"), value, option


def _isnum(value) -> bool:
    try:
        float(value)
    except (TypeError, ValueError):
        return False
    return True
