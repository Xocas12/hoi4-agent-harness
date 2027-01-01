"""The front model (Track 8): every front cut into sectors, each read the way a good player reads
it before deciding what that stretch of line should do.

A *front* is the line against one enemy. A *sector* is the part of it in one strategic region
(the game's own unit of air and naval orders, and about the size of a stretch a player gives one
army); without the region files each own front state is its own sector. For each sector:

* own divisions on the line, how many are weak (under half strength), low on organisation, short
  of supply or cut off, and how dug in they are (save; the live ``div`` lines replace the counts
  when they are newer);
* the enemy: the divisions seen in provinces next to own land and units (the save picture: what
  a human sees across the line), and the live whole-state count only through ``fog.show``, so
  the fog of war is the game's (the fog audit's row 7: the mod's count covers deep provinces a
  player does not see, so it is never printed exactly);
* the attack odds of the best approach into the sector (frontodds.py);
* momentum: states gained and lost in the last MOMENTUM_DAYS from the live ``ctl`` lines;
* encirclement risk (own divisions cut off, pockets.py; a salient: an own state whose neighbours
  are mostly enemy-held, from the live control map) and opportunities (cuts that would trap
  enemy divisions, enemy pockets);
* the air: the own share of fighters over the region, when known (airsup.py);
* the standing order and how long it has stood (front_orders.Standing);
* a suggested posture with its reason. The model decides; the suggestion is one line it can
  overrule, and "leave" means the game's AI keeps the stretch (the 12-15 bench, #304, found that
  holding everything the model did not order made the AI worse).

Everything is computed from what the caller passes (``FrontInputs``): the module reads no file,
so the world tree, the alert detectors and the S11 evaluation share one model, and tests build
it from small fakes.
"""

from __future__ import annotations

import weakref
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from . import front_compat as FC
from . import game_calendar

#: Days of live control changes that count as the sector's momentum.
MOMENTUM_DAYS = 7
#: A salient: an own front state with at least SALIENT_MIN neighbouring states, of which this
#: share or more are enemy-held.
SALIENT_SHARE = 0.75
SALIENT_MIN = 3
#: Own divisions in a sector below these shares count as weak / low organisation / short of supply.
WEAK = 0.5
LOW_ORG = 0.3
LOW_SUPPLY = 0.5
#: The enemy seen at or above this multiple of own divisions is an enemy superiority.
OUTNUMBERED = 2.0
#: States lost in MOMENTUM_DAYS from one sector that make it "collapsing".
COLLAPSE_LOST = 2
#: Enemy divisions a cut must trap to be offered as an opportunity.
CUT_MIN = 3


@dataclass
class FrontInputs:
    """What a model is built from. Only ``me`` is required; each other field adds what it knows."""

    me: str
    #: world.Picture of the newest save (own divisions, contact, battles, conditions).
    pic: object | None = None
    layer: object | None = None
    #: live_front.LiveFront (control map, div lines, enemies), when the log is read.
    live: object | None = None
    #: frontodds.by_sector output (enemy state -> SectorOdds) and pockets.Encirclement.
    odds: dict | None = None
    enc: object | None = None
    #: frontreport.report rows (per enemy movement over the report window, and its reading).
    report: list | None = None
    #: The intel ledger: tag -> world.Intel; and the fog module (Track 1, or the stand-in).
    intel: dict | None = None
    fog: object | None = None
    #: state -> (region id, region name).
    regions: dict | None = None
    #: state -> own share of the fighters over its region (airsup.py), None when unknown.
    air_by_state: dict | None = None
    #: front_orders.Standing orders (key -> order) and their stamps (key -> [order, date]).
    standing: dict | None = None
    since: dict | None = None
    name_of: object | None = None
    #: The country's faction partners: their land carries the line too.
    friends: frozenset = frozenset()
    #: sovereign.Gaps (armies without a front, divisions in no army), when the save was read.
    gaps: object | None = None


@dataclass
class Sector:
    key: str
    enemy: str
    name: str
    region: int | None
    own_states: list[int] = field(default_factory=list)
    foe_states: list[int] = field(default_factory=list)
    #: Where a ``reserve`` posture buffers divisions: an own state behind the sector (next to its
    #: line states, not next to an enemy), else the line state with the fewest enemies next to it.
    reserve_state: int | None = None
    own_divs: int = 0
    own_weak: int = 0
    own_low_org: int = 0
    own_low_supply: int = 0
    own_cut_off: int = 0
    dig_in: float | None = None
    #: Enemy divisions seen across the line (save picture), and where the save is the source.
    foe_seen: int | None = None
    #: The live whole-state count of enemy divisions, through fog.show ("???" when hidden).
    foe_live: str | None = None
    odds: float | None = None
    odds_verdict: str | None = None
    odds_state: int | None = None
    gained: list[int] = field(default_factory=list)
    lost: list[int] = field(default_factory=list)
    risk: list[str] = field(default_factory=list)
    chances: list[str] = field(default_factory=list)
    air: float | None = None
    order: str | None = None
    order_days: int | None = None
    suggest: str = "leave"
    why: str = ""
    #: Source of the own counts: "save", "live" or "save+live".
    source: str = "save"

    @property
    def collapsing(self) -> bool:
        return len(self.lost) >= COLLAPSE_LOST

    @property
    def cut_off(self) -> bool:
        return self.own_cut_off > 0

    def all_states(self) -> list[int]:
        return sorted(set(self.own_states) | set(self.foe_states))


@dataclass
class Front:
    enemy: str
    sectors: list[Sector] = field(default_factory=list)
    #: The enemy's total, through fog.show; and the front report's reading, when given.
    enemy_total: str | None = None
    reading: str | None = None
    movement: str | None = None
    border: bool | None = None
    surrender: float | None = None

    @property
    def own_divs(self) -> int:
        return sum(s.own_divs for s in self.sectors)

    @property
    def foe_seen(self) -> int:
        return sum(s.foe_seen or 0 for s in self.sectors)


@dataclass
class FrontModel:
    me: str
    date: str | None
    save_date: str | None
    live_date: str | None
    fronts: dict[str, Front] = field(default_factory=dict)
    #: The countries at war with ``me`` at this look (capitulated ones dropped), front or not.
    enemies: frozenset = frozenset()
    #: Own divisions not on any front state, and armies with no front (sovereign mode).
    reserves: int | None = None
    idle_armies: list[str] = field(default_factory=list)
    unassigned: int | None = None
    own_pockets: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def sectors(self) -> list[Sector]:
        return [s for f in self.fronts.values() for s in f.sectors]

    def sector(self, key: str) -> Sector | None:
        return next((s for s in self.sectors() if s.key == key), None)

    def by_state(self) -> dict[int, Sector]:
        """State -> the sector it belongs to (own or enemy side)."""
        out: dict[int, Sector] = {}
        for s in self.sectors():
            for st in s.all_states():
                out.setdefault(st, s)
        return out


# --- geometry -------------------------------------------------------------------------------------

_GRAPHS: dict[int, tuple[object, dict[int, set[int]]]] = {}


def state_graph(layer) -> dict[int, set[int]]:
    """State -> neighbouring states over land borders and straits (cached per layer)."""
    if layer is None:
        return {}
    # Keyed by id() and checked by identity (#786): a dropped layer's id can be reused by a new
    # one, which then got the old layer's graph. The entry holds its layer, so few are kept.
    key = id(layer)
    got = _GRAPHS.get(key)
    if got is not None and got[0] is layer:
        return got[1]
    graph: dict[int, set[int]] = defaultdict(set)
    for p in getattr(layer, "provinces", {}) or {}:
        a = layer.state_of(p)
        if a is None:
            continue
        for n in layer.neighbours(p):
            b = layer.state_of(n)
            if b is not None and b != a:
                graph[a].add(b)
                graph[b].add(a)
    if len(_GRAPHS) > 4:
        _GRAPHS.clear()
    _GRAPHS[key] = (layer, dict(graph))
    return _GRAPHS[key][1]


def regions_by_state(layer, regions) -> dict[int, tuple[int, str]]:
    """state -> (region id, name), the region holding most of the state's provinces."""
    if layer is None or not regions:
        return {}
    votes: dict[int, Counter] = defaultdict(Counter)
    names = {}
    for rid, region in regions.items():
        if getattr(region, "sea", False):
            continue
        names[rid] = getattr(region, "name", "") or f"region {rid}"
        for p in getattr(region, "provinces", ()):
            st = layer.state_of(p)
            if st is not None:
                votes[st][rid] += 1
    return {st: (c.most_common(1)[0][0], names[c.most_common(1)[0][0]]) for st, c in votes.items()}


def _days(a: str | None, b: str | None) -> int | None:
    try:
        return game_calendar.days_between(a[:10], b[:10])
    except (TypeError, ValueError):
        return None


def _iso(raw: str | None) -> str | None:
    if not raw:
        return None
    from .live_front import iso_date

    return iso_date(raw) or (raw[:10] if len(raw) >= 10 and raw[4] == "-" else None)


# --- control --------------------------------------------------------------------------------------


def controllers(inp: FrontInputs) -> tuple[dict[int, str], str]:
    """state -> controller: the live map when there is one (it starts from the save and lays the
    ``ctl`` lines on top), else the save's states. Returns the map and its source."""
    live = inp.live
    if live is not None and getattr(live, "control", None):
        return {int(s): c.controller for s, c in live.control.items()}, "live"
    world = getattr(inp.pic, "world", None)
    if world is not None and getattr(world, "states", None):
        return ({sid: (st.controller or st.owner) for sid, st in world.states.items()
                 if (st.controller or st.owner)}, "save")
    front = getattr(live, "front", None) if live is not None else None
    if front:
        # No save and no sweep yet: the div lines name the controller of every state on the line.
        return {fs.state: fs.controller for fs in front}, "div"
    return {}, "none"


def enemies_of(inp: FrontInputs) -> set[str]:
    world = getattr(inp.pic, "world", None)
    out: set[str] = set()
    if world is not None:
        out |= set(getattr(world, "enemies", None) or ())
        out -= {t for t, c in (getattr(world, "countries", None) or {}).items()
                if getattr(c, "capitulated", False)}
    live = inp.live
    if live is not None:
        out |= {e.tag for e in getattr(live, "enemies", ()) or () if getattr(e, "tag", None)}
    out.discard(inp.me)
    return out


# --- building -------------------------------------------------------------------------------------


def build(inp: FrontInputs) -> FrontModel:
    """The model of every front ``inp.me`` has, from whatever ``inp`` carries."""
    fog = inp.fog or FC.fog_module()
    pic = inp.pic
    world = getattr(pic, "world", None)
    live = inp.live
    save_date = _iso(getattr(pic, "date", None))
    live_date = _iso(getattr(live, "date", None)) if live is not None else None
    today = max([d for d in (save_date, live_date) if d], default=None)
    model = FrontModel(inp.me, today, save_date, live_date)
    ctl, ctl_source = controllers(inp)
    graph = state_graph(inp.layer)
    if not graph and live is not None:
        # Without the map files the live div lines are all there is: each listed state is a sector.
        graph = {}
    side = {inp.me, *inp.friends}
    foes = enemies_of(inp)
    model.enemies = frozenset(foes)
    if not foes:
        return model
    # Own front states: held by me, next to a state an enemy holds.
    pairs: dict[str, dict[int, set[int]]] = defaultdict(lambda: defaultdict(set))
    for st, holder in ctl.items():
        if holder != inp.me:
            continue
        for n in graph.get(st, ()):
            enemy = ctl.get(n)
            if enemy in foes:
                pairs[enemy][st].add(n)
    if not graph and live is not None:
        _pairs_from_div_lines(live, inp.me, foes, pairs)
    region_of = inp.regions or {}
    own_by_state, cond_by_state = _own_divisions(pic)
    live_front = {fs.state: fs for fs in (getattr(live, "front", ()) or ())}
    live_newer = bool(live_date and (not save_date or live_date >= save_date) and live_front)
    contact_by_state = _contact(pic, inp.layer)
    standing = inp.standing or {}
    since = inp.since or {}
    changes = _recent_changes(live, today)
    enemy_lines = {e.tag: e for e in (getattr(live, "enemies", ()) or ())}
    name_of = inp.name_of or (lambda s: f"state {s}")
    for enemy in sorted(pairs):
        front = Front(enemy)
        line = enemy_lines.get(enemy)
        if line is not None:
            front.border, front.surrender = line.border, line.surr
            if line.divs is not None:
                front.enemy_total = FC.fog_show(fog, FC.FOG_DIVISIONS, line.divs, enemy,
                                                (inp.intel or {}).get(enemy), save_date or today)
        elif world is not None and enemy in getattr(world, "countries", {}):
            total = len(world.countries[enemy].divisions)
            front.enemy_total = FC.fog_show(fog, FC.FOG_DIVISIONS, total, enemy,
                                            (inp.intel or {}).get(enemy), save_date or today)
        groups: dict[object, list[int]] = defaultdict(list)
        for st in sorted(pairs[enemy]):
            reg = region_of.get(st)
            groups[("R", reg[0]) if reg else ("S", st)].append(st)
        for (kind, ident), own_states in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1])):
            foe_states = sorted(set().union(*(pairs[enemy][s] for s in own_states)))
            if kind == "R":
                name = region_of[own_states[0]][1]
                key = f"{enemy}:R{ident}"
            else:
                name = name_of(ident)
                key = f"{enemy}:S{ident}"
            sec = Sector(key, enemy, name, ident if kind == "R" else None, own_states, foe_states)
            _fill_own(sec, own_by_state, cond_by_state, live_front if live_newer else {}, pic)
            _fill_foe(sec, contact_by_state, live_front if live_newer else {}, fog, inp, save_date or today)
            _fill_odds(sec, inp.odds)
            _fill_momentum(sec, changes, side, foes)
            _fill_risk(sec, inp.enc, graph, ctl, foes)
            sec.reserve_state = _reserve_state(sec, graph, ctl, inp.me, foes)
            _fill_air(sec, inp.air_by_state)
            _fill_order(sec, standing, since, today)
            suggest(sec)
            front.sectors.append(sec)
        front.sectors.sort(key=_urgency)
        model.fronts[enemy] = front
    _fill_report(model, inp.report)
    _fill_rear(model, own_by_state, inp)
    if ctl_source == "none":
        model.notes.append("no control map: neither a save nor a live sweep has been read")
    return model


def _pairs_from_div_lines(live, me, foes, pairs) -> None:
    """No map: the div lines name the front states and their controllers; an own state is paired
    with every enemy-held state of the same run (coarse, said so in the page)."""
    front = list(getattr(live, "front", ()) or ())
    for fs in front:
        if fs.controller != me:
            continue
        for other in front:
            if other.controller in foes:
                pairs[other.controller][fs.state].add(other.state)


def _own_divisions(pic) -> tuple[dict[int, int], dict[int, list]]:
    counts: Counter = Counter()
    conds: dict[int, list] = defaultdict(list)
    if pic is None:
        return {}, {}
    for d in getattr(pic, "own", ()) or ():
        if getattr(d, "state", None) is not None:
            counts[d.state] += 1
    for c in getattr(pic, "conditions", ()) or ():
        if getattr(c, "state", None) is not None:
            conds[c.state].append(c)
    return dict(counts), dict(conds)


def _contact(pic, layer) -> dict[int, dict[str, int]]:
    """state -> {enemy: divisions seen} from the save picture's contact (provinces next to own land
    and units: what a player sees across the line)."""
    out: dict[int, dict[str, int]] = defaultdict(Counter)
    if pic is None:
        return {}
    for tag, divs in (getattr(pic, "contact", None) or {}).items():
        for d in divs:
            st = getattr(d, "state", None)
            if st is None and layer is not None:
                st = layer.state_of(d.province)
            if st is not None:
                out[st][tag] += 1
    return out


def _fill_own(sec: Sector, own_by_state, cond_by_state, live_front, pic) -> None:
    conds = [c for st in sec.own_states for c in cond_by_state.get(st, ())]
    sec.own_divs = sum(own_by_state.get(st, 0) for st in sec.own_states)
    sec.own_weak = sum(1 for c in conds if c.strength_share is not None and c.strength_share < WEAK)
    sec.own_low_org = sum(1 for c in conds if c.org_share is not None and c.org_share < LOW_ORG)
    sec.own_low_supply = sum(1 for c in conds if c.supply_share is not None and c.supply_share < LOW_SUPPLY)
    sec.own_cut_off = sum(1 for c in conds if (c.out_of_supply_days or 0) > 0)
    digs = [c.dig_in for c in conds if c.dig_in is not None]
    sec.dig_in = round(sum(digs) / len(digs), 1) if digs else None
    # ``live_front`` is passed only when the live sweep is newer than the save, and it holds only
    # complete runs (live_front.FrontState: the divend's n matched). The sweep covers every own
    # state next to an enemy-held one and prints a line only where a division stands
    # (llm_bridge_divisions.txt), so an own line state with no line has none left: 0, not the
    # save's stale count. The worst case, a sector emptied, would otherwise hide itself.
    if live_front:
        seen_live = [live_front[st] for st in sec.own_states if st in live_front]
        sec.own_divs = sum(fs.own for fs in seen_live)
        sec.own_weak = sum(fs.own_weak for fs in seen_live)
        sec.source = "save+live" if pic is not None else "live"
    elif pic is None:
        sec.source = "live"


def _fill_foe(sec: Sector, contact_by_state, live_front, fog, inp: FrontInputs, seed_date) -> None:
    if contact_by_state:
        sec.foe_seen = sum(contact_by_state.get(st, {}).get(sec.enemy, 0)
                           for st in sec.all_states())
    rows = [live_front[st] for st in sec.foe_states if st in live_front]
    if rows:
        # #1150: the rows are already cut to what a player sees; a state with no visible number
        # adds nothing to the total and is named, never counted as empty or as one
        total = sum(fs.foe for fs in rows if fs.foe is not None)
        unknown = sum(1 for fs in rows if fs.foe is None)
        sec.foe_live = FC.fog_show(fog, FC.FOG_DIVISIONS, total, sec.enemy,
                                   (inp.intel or {}).get(sec.enemy), seed_date)
        if unknown:
            sec.foe_live = f"{sec.foe_live} (plus {unknown} state(s) where how many is not visible)"


def _fill_odds(sec: Sector, odds) -> None:
    if not odds:
        return
    from .frontodds import verdict

    best = None
    for st in sec.foe_states:
        so = odds.get(st)
        if so is None or so.best is None:
            continue
        r = so.best.ratio
        if best is None or r > best[0]:
            best = (r, st)
    if best is None:
        return
    r, st = best
    sec.odds = None if r == float("inf") else round(r, 2)
    sec.odds_verdict = verdict(r)
    sec.odds_state = st


def _recent_changes(live, today) -> list:
    if live is None or not hasattr(live, "changes_since"):
        return []
    out = []
    for ch in live.changes_since(0):
        age = _days(_iso(ch.date), today)
        if age is not None and 0 <= age <= MOMENTUM_DAYS:
            out.append(ch)
    return out


def _fill_momentum(sec: Sector, changes, side: set[str], foes: set[str]) -> None:
    states = set(sec.all_states())
    for ch in changes:
        if ch.state not in states:
            continue
        if ch.to in side and ch.frm in foes:
            sec.gained.append(ch.state)
        elif ch.frm in side and ch.to in foes:
            sec.lost.append(ch.state)
    sec.gained = sorted(set(sec.gained))
    sec.lost = sorted(set(sec.lost) - set(sec.gained))


def _fill_risk(sec: Sector, enc, graph, ctl, foes) -> None:
    if enc is not None:
        for pk in getattr(enc, "own_pockets", ()) or ():
            if set(pk.states) & set(sec.own_states):
                days = f", {pk.out_of_supply_days} days out of supply" if pk.out_of_supply_days else ""
                sec.risk.append(f"CUT OFF: {pk.divisions} own divisions{days}")
        for cut in getattr(enc, "cuts", ()) or ():
            if cut.trapped >= CUT_MIN and set(cut.states) & set(sec.foe_states):
                sec.chances.append(f"cut through state(s) {', '.join(map(str, cut.states))} would trap "
                                   f"{cut.trapped} enemy divisions ({cut.defenders} defend the cut)")
        for pk in getattr(enc, "enemy_pockets", ()) or ():
            near = set(pk.states) & set(sec.foe_states)
            if near:
                sec.chances.append(f"enemy pocket: {pk.divisions} divisions cut off in state(s) "
                                   f"{', '.join(map(str, sorted(near)))}")
    for st in sec.own_states:
        nbrs = graph.get(st, ())
        if len(nbrs) < SALIENT_MIN:
            continue
        hostile = sum(1 for n in nbrs if ctl.get(n) in foes)
        if hostile / len(nbrs) >= SALIENT_SHARE:
            sec.risk.append(f"salient: state {st} has {hostile} of {len(nbrs)} neighbours enemy-held")


def _reserve_state(sec: Sector, graph, ctl, me: str, foes) -> int | None:
    """An own state behind the sector: held by ``me``, next to at least one of the sector's line
    states, with no enemy-held neighbour; the one touching most line states first. Without one
    (no map, or the line is one state deep), the line state with the fewest enemy neighbours."""
    if not sec.own_states:
        return None
    line = set(sec.own_states)

    def hostile(st):
        return sum(1 for n in graph.get(st, ()) if ctl.get(n) in foes)

    rear = {n for st in line for n in graph.get(st, ())
            if n not in line and ctl.get(n) == me and hostile(n) == 0}
    if rear:
        return min(rear, key=lambda n: (-len(set(graph.get(n, ())) & line), n))
    return min(sec.own_states, key=lambda st: (hostile(st), st))


def _fill_air(sec: Sector, air_by_state) -> None:
    if not air_by_state:
        return
    vals = [air_by_state[s] for s in sec.own_states if air_by_state.get(s) is not None]
    if vals:
        sec.air = round(sum(vals) / len(vals), 2)


def _fill_order(sec: Sector, standing, since, today) -> None:
    for st in sec.all_states():
        order = standing.get(str(st))
        if order:
            sec.order = order
            got = since.get(str(st))
            if got and today:
                sec.order_days = _days(got[1], today)
            return


def suggest(sec: Sector) -> None:
    """One posture and why, from the sector's own numbers. The model is free to overrule it."""
    from .frontodds import ATTACK, PROBE, STRONG

    own, foe = sec.own_divs, sec.foe_seen
    if sec.cut_off:
        sec.suggest, sec.why = "exploit", "own divisions cut off: break out toward the line now"
        return
    if sec.collapsing:
        sec.suggest, sec.why = "hold", (f"{len(sec.lost)} states lost in {MOMENTUM_DAYS} days: hold and "
                                        "send reserves (order reserve on a state behind it)")
        return
    if foe is not None and own and foe >= OUTNUMBERED * own:
        sec.suggest, sec.why = "hold", f"outnumbered {foe} to {own} across the line"
        return
    if own == 0 and (foe or 0) > 0:
        sec.suggest, sec.why = "hold", "no own division on this stretch and the enemy is there"
        return
    if sec.chances and sec.odds is not None and sec.odds >= ATTACK:
        sec.suggest, sec.why = "exploit", f"an encirclement is on and the odds are {sec.odds:.2f}"
        return
    if sec.odds_verdict == "empty province: walk in":
        sec.suggest, sec.why = "attack", "an approach is undefended"
        return
    if sec.odds is None:
        sec.suggest, sec.why = "leave", "no odds read (no save picture of this stretch)"
        return
    if sec.odds >= STRONG:
        sec.suggest, sec.why = "push", f"odds {sec.odds:.2f}"
    elif sec.odds >= ATTACK:
        sec.suggest, sec.why = "attack", f"odds {sec.odds:.2f}"
    elif sec.odds >= PROBE:
        sec.suggest, sec.why = "careful", f"odds {sec.odds:.2f}: wear it down, no big push"
    else:
        sec.suggest, sec.why = "hold", f"odds {sec.odds:.2f}: do not attack here"


def _urgency(sec: Sector) -> tuple:
    return (not sec.cut_off, not sec.collapsing, -len(sec.lost), -(sec.foe_seen or 0),
            -len(sec.chances), sec.key)


def _fill_report(model: FrontModel, report) -> None:
    for row in report or ():
        front = model.fronts.get(row.get("enemy"))
        if front is None:
            continue
        reading = row.get("reading")
        if reading:
            front.reading = f"{reading.get('kind')}: {reading.get('brief') or ''}".rstrip(": ")
        move = row.get("movement") or {}
        window = move.get("window") if move.get("known") else None
        if window:
            front.movement = (f"+{window.get('gained', 0)}/-{window.get('lost', 0)} provinces in "
                              f"{window.get('days', 0)} days")
            if move.get("unchanged_days") is not None:
                front.movement += f"; line unchanged for {move['unchanged_days']} days"


def _fill_rear(model: FrontModel, own_by_state, inp: FrontInputs) -> None:
    on_line = {st for s in model.sectors() for st in s.own_states}
    if own_by_state:
        model.reserves = sum(n for st, n in own_by_state.items() if st not in on_line)
    gaps = inp.gaps
    if gaps is not None:
        model.idle_armies = list(getattr(gaps, "no_front", ()) or ())
        model.unassigned = getattr(gaps, "unassigned", None)
    enc = inp.enc
    for pk in getattr(enc, "own_pockets", ()) or ():
        model.own_pockets.append(f"{pk.divisions} divisions in state(s) "
                                 f"{', '.join(map(str, pk.states[:4]))}")


# --- from a world-tree page context ---------------------------------------------------------------

#: key -> (the context, its model), the last KEPT built. The context is held weakly (#1418): it
#: carries its save (the text, the worlds), and held here it kept the saves of the last four
#: builds alive: up to four saves, when few builds came between them. The world tree holds the
#: two contexts it still asks with (this build's and the one before), so every model that was
#: found here is still found.
_CACHE: dict = {}
KEPT = 4


def _held(ctx):
    """``ctx`` as the cache keeps it: a weak reference, or the object itself when its type
    cannot be referred to weakly (a test's stand-in)."""
    try:
        return weakref.ref(ctx)
    except TypeError:
        return ctx


def _is(held, ctx) -> bool:
    return (held() if isinstance(held, weakref.ref) else held) is ctx


def from_context(ctx) -> FrontModel:
    """The model for a world-tree ``PageContext`` (Track 1) or anything with the same attributes:
    ``tag``, ``world`` (world.World of the newest save, own), ``live``, ``intel``, ``fog``, and
    optionally ``pic``, ``layer``, ``observer`` (world.WorldObserver), ``index``, ``run_dir``.
    Missing pieces are skipped, never re-parsed from disk: the tree must not parse the save twice.
    Cached per (world, live seq) so the pages and the detectors of one build share one model."""
    me = getattr(ctx, "tag", None) or getattr(ctx, "me", None)
    world = getattr(ctx, "world", None)
    live = getattr(ctx, "live", None)
    key = (me, id(world), getattr(live, "seq", None), getattr(live, "date", None),
           id(getattr(ctx, "pic", None)), id(ctx))
    got = _CACHE.get(key)
    if got is not None and _is(got[0], ctx):
        return got[1]
    model = build(inputs_from_context(ctx))
    # the models of contexts that are gone first (nobody can ask with them), then the oldest
    for old in [k for k, (held, _model) in list(_CACHE.items())
                if isinstance(held, weakref.ref) and held() is None]:
        _CACHE.pop(old, None)
    while len(_CACHE) >= KEPT:
        try:
            _CACHE.pop(next(iter(_CACHE)), None)
        except (StopIteration, RuntimeError):     # another thread's build changed it meanwhile
            break
    _CACHE[key] = (_held(ctx), model)
    return model


def inputs_from_context(ctx) -> FrontInputs:
    me = getattr(ctx, "tag", None) or getattr(ctx, "me", None)
    live = getattr(ctx, "live", None)
    observer = getattr(ctx, "observer", None)
    layer = getattr(ctx, "layer", None) or getattr(observer, "layer", None)
    pic = getattr(ctx, "pic", None)
    world = getattr(ctx, "world", None)
    intel = getattr(ctx, "intel", None) or {}
    if pic is None and world is not None and layer is not None:
        from . import world as W

        try:
            pic = W.picture(world, me, intel, layer)
        except Exception:  # noqa: BLE001 - the live half still stands
            pic = None
    odds = enc = report = None
    air = None
    if observer is not None and pic is not None:
        try:
            odds = observer.front_odds(pic)
            enc = observer.encirclement(pic)
            from . import frontreport as FR

            report = FR.report(observer.history, pic, layer)
            per_province = observer.air_by_province(pic)
            if per_province and layer is not None:
                acc: dict[int, list] = defaultdict(list)
                for p, share in per_province.items():
                    st = layer.state_of(p)
                    if st is not None and share is not None:
                        acc[st].append(share)
                air = {st: sum(v) / len(v) for st, v in acc.items()}
        except Exception:  # noqa: BLE001
            pass
    elif pic is not None and layer is not None:
        from . import pockets as PK

        try:
            enc = PK.read(pic, layer)
        except Exception:  # noqa: BLE001
            enc = None
    regions = None
    index = getattr(ctx, "index", None) or getattr(observer, "index", None)
    if layer is not None and observer is not None:
        try:
            regions = regions_by_state(layer, observer.strategic_regions())
        except Exception:  # noqa: BLE001
            regions = None
    standing, since = {}, {}
    run_dir = getattr(ctx, "run_dir", None) or getattr(observer, "run_dir", None)
    if run_dir:
        from .front_orders import Standing

        st = Standing(run_dir)
        standing = dict(st.orders)
        since = st.stamp(None)
    name_of = getattr(ctx, "name_of", None)
    if name_of is None:
        from .world import _state_name

        def name_of(sid, index=index):
            return _state_name(index, sid)
    return FrontInputs(me=me, pic=pic, layer=layer, live=live, odds=odds, enc=enc, report=report,
                       intel=intel, fog=getattr(ctx, "fog", None), regions=regions,
                       air_by_state=air, standing=standing, since=since, name_of=name_of)
