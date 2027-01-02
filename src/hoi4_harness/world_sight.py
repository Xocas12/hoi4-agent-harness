"""Live sight on demand (#496): the game as it is now, asked through the mailbox and read from the
log in under a second, for ``look view=now``.

A person at the screen sees any state's controller and the divisions on it, any country's public
numbers and the whole political map the moment they look. The model's other sources are a save
read (minutes old at best, about 72 s to parse an 86 MB save) and the daily telemetry. This module
asks the game instead: a mailbox op (``LIVE_OPS``, collected by mb_ops) runs one of the mod's
sight effects (``mod/llm_bridge/common/scripted_effects/llm_bridge_sight.txt``) inside the
country's hourly dispatch, the channel keeps the lines between the effect's header and the ack
(``memchannel.MemChannel.sights``), and :class:`LiveSight` turns them into an answer stamped with
the game hour and the wall seconds since.

Ops (``world_sight.<name>``):

* ``states``: up to 8 states, one per cell (``s0``..``s7``), each run in its own scope with
  ``var:llmb_mb_aN = { ... }`` (the state-scope form op 13 proved live in rehearsal 8, #456). The
  cells are values, not branches: one leaf for every state.
* ``country``: one country (``of``, the playset's tag table): one small leaf per tag.
* ``front``: this country's front picture now (``llm_bridge_emit_front``: the daily div lines).
* ``map``: the whole political map now (the owner sweep: about 1,081 own lines on 1.20).

Fog is the mod's for divisions (enemy and neutral divisions only where a person has eyes, an
enemy's strength only in contact) and :func:`fog.show` with the intel ledger for a foreign
country's divisions, factories and manpower. docs/live-sight.md has the limits.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass

from . import chanturn, city_names
from .identifiers import ambiguous_state
from .modlines import _fields

MODULE = "world_sight"
#: States one post carries (the mailbox's eight cells).
STATES_PER_POST = 8
#: The most states one look asks about (posts go one at a time: about a quarter second each).
MAX_STATES = 40
#: How long one post may wait for its ack (the responder's own bound for an order is 3 s).
POST_TIMEOUT_S = 3.0
#: How long a look keeps retrying a post the channel turned down for a moment (another op
#: pending: an order of the plan job going out).
BUSY_WAIT_S = 4.0
#: Under a clock hold's peek (#545): the game has just been let run (clock.PEEK_SPEED). The
#: channel takes a post once it has seen the clock move (one hour), and the mod runs it on the
#: next.
PEEK_WAIT_S = 2.5
PEEK_POST_TIMEOUT_S = 2.0
#: How long one look waits for the newest save's screen when it cannot be live (#614). Rendering
#: it reads the save, or waits for a read in progress: 200 to 700 s under a running game.
FALLBACK_WAIT_S = 3.0
#: How long one look waits for the channel while another post holds it (an order waits up to
#: 30 s for its ack).
LOCK_WAIT_S = 4.0
#: Lines of a map answer the look shows (the full sweep is ~1,081 states).
MAP_ROWS = 60
#: A look somebody waited for this long says in the log where its seconds went (#1624).
SLOW_LOOK_S = 2.0
#: The most orders a look names as still on their way to the game (#1624).
ORDERS_NAMED = 6
#: How long after its beginning a look somebody waits for still lets the front orders and
#: the urgent orders given before it be run first (#1624). They are the next posts of the
#: live queue, one a game hour: two seconds is two or three of them at the speed of a
#: four-country war. Longer, and a turn's looks do not fit their 10 s: in the live run
#: U1599A a front intent's ten orders took 21 s to go out.
ORDERS_FIRST_S = 2.0
ORDERS_POLL_S = 0.02
#: The seconds this thread's questions to the game have taken since it last asked for a count.
_SPENT = threading.local()


def spent_asking(reset: bool = False) -> float:
    """The seconds this thread has waited for the game's answers (``LiveSight.ask``) since the
    count was last started again (``reset``). A slow look says it in the log (#1572): a look
    waits up to ``LOCK_WAIT_S`` for the channel, ``BUSY_WAIT_S`` for a post the channel turned
    down and ``FALLBACK_WAIT_S`` for the save's screen, 11 s when every one runs out."""
    spent = getattr(_SPENT, "asked", 0.0)
    if reset:
        _SPENT.asked = 0.0
    return spent


#: The clock a look's parts are measured on. ``time.monotonic`` steps 15.6 ms on Windows
#: before Python 3.13, so a post of 2 ms counted as none and the parts did not add up.
_fine = time.perf_counter


def _count(part: str, seconds: float) -> None:
    parts = getattr(_SPENT, "parts", None)
    if parts is None:
        parts = _SPENT.parts = {}
    parts[part] = parts.get(part, 0.0) + max(0.0, seconds)


def spent_parts(reset: bool = False) -> dict[str, float]:
    """Where this thread's looks spent their seconds since the count was last started again
    (#1624): ``clock`` (a held game run for the look and paused again), ``line`` (waiting for
    the channel's turn), ``post`` (from the turn to the answer: the question written, the
    game's hour, the answer read), of which ``game`` is the game's own part (from the
    question complete to its ack), ``save`` (waiting for the newest save's screen) and
    ``orders`` (letting the front orders given before the look be run first)."""
    parts = dict(getattr(_SPENT, "parts", None) or {})
    if reset:
        _SPENT.parts = {}
    return parts


def count_into(parts: dict) -> None:
    """This thread's looks count their seconds into ``parts`` from now on. A turn's looks run
    in a thread of their own, and the turn reads the dict when it stops waiting for them."""
    _SPENT.parts = parts


def where_words(parts: dict[str, float]) -> str:
    """``spent_parts`` in words, for a log line."""
    clock, line, post, orders = (parts.get(key, 0.0) for key in ("clock", "line", "post", "orders"))
    game, save = min(parts.get("game", 0.0), post), parts.get("save", 0.0)
    return (f"{line:.2f} s in line for the channel, {post - game:.2f} s to write the "
            f"questions and read the answers, {game:.2f} s for the game to answer, "
            f"{clock:.2f} s for the clock, {save:.2f} s for the save's screens, "
            f"{orders:.2f} s for earlier front orders to be run")


def where_line(took: float, parts: dict[str, float]) -> str:
    """One line for the log: where a look's ``took`` seconds went (``spent_parts``)."""
    rest = max(0.0, took - sum(parts.get(key, 0.0) for key in ("clock", "line", "post", "save",
                                                                "orders")))
    return f"look now: where its {took:.2f} s went: {where_words(parts)}, {rest:.2f} s besides"


_ARG_NAMES = tuple(f"s{i}" for i in range(STATES_PER_POST))
#: The buildings the sights line carries a damaged level for (#829): ``<key>_d``.
DAMAGED = ("civ", "mil", "dock", "infra", "air", "aa", "radar")
#: The resources the sights line carries (``<field>``, resource name), #829.
RESOURCES = (("r_oil", "oil"), ("r_steel", "steel"), ("r_alu", "aluminium"), ("r_rub", "rubber"),
             ("r_tung", "tungsten"), ("r_chrom", "chromium"))
#: ``look view=now id=`` words for coasts, divisions off the line and thin fronts (#577,
#: coast_reserve.live_look): no op of its own, it asks front, country and states.
COAST_WORDS = ("coast", "coasts", "reserve", "reserves", "thin")
#: Ids that mean the harness country's own page (#618).
OWN_WORDS = ("top", "topbar", "top bar", "me", "self", "us", "economy", "industry", "production")
_TAG = re.compile(r"^[A-Z][A-Z0-9]{2}$")
_STAMP = re.compile(r"^\[[^\]]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})\.(\d{1,2})\]")
_LLMB = re.compile(r"LLMB\|v(?P<v>\d+)\|(?P<kind>\w+)\|(?P<rest>.*)$")


# --- the ops ---------------------------------------------------------------------------------


def _states_body(tag: str, args: dict) -> str:
    rows = ["llm_bridge_sight_head_s = yes"]
    for i in range(STATES_PER_POST):
        rows.append(f"if = {{ limit = {{ check_variable = {{ llmb_mb_a{i} > 0 }} }} "
                    f"var:llmb_mb_a{i} = {{ llm_bridge_sight_state = yes }} }}")
    return "\n".join(rows)


def _country_body(tag: str, args: dict) -> str:
    of = str(args["of"]).upper()
    if not _TAG.match(of):
        raise ValueError(f"not a tag: {of!r}")
    return f"llmb_sh_c = yes\n{of} = {{ llmb_sc = yes }}"


def _front_body(tag: str, args: dict) -> str:
    return "llm_bridge_sight_front = yes"


def _map_body(tag: str, args: dict) -> str:
    return "llm_bridge_sight_map = yes"


def _live_ops() -> list:
    from .mb_ops import VALUE_TABLE, Arg, LiveOp

    states = tuple(Arg(name, VALUE_TABLE, optional=True) for name in _ARG_NAMES)
    # routes=(): these are looks, not orders; no order kind goes live through them.
    return [LiveOp("states", states, _states_body, routes=()),
            LiveOp("country", (Arg("of", "tags"),), _country_body, routes=()),
            LiveOp("front", (), _front_body, routes=()),
            LiveOp("map", (), _map_body, routes=())]


LIVE_OPS = _live_ops()


def op_name(short: str) -> str:
    return f"{MODULE}.{short}"


# --- reading the answer ------------------------------------------------------------------------


def _stamp(line: str) -> str | None:
    m = _STAMP.match(line)
    return f"{m.group(1)}.{int(m.group(2)):02d}.{int(m.group(3)):02d}.{int(m.group(4))}" if m else None


def _num(value):
    if value is None or value == "" or str(value).startswith("[?"):
        return None
    try:
        f = float(value)
    except ValueError:
        return None
    return int(f) if f == int(f) else round(f, 2)


def parse(lines: list[str]) -> dict:
    """The rows of one sight block: ``{"date", "kind", "states", "countries", "wars", "front",
    "map"}``. A token the game did not expand (``[?...``) reads as None."""
    out: dict = {"date": None, "kind": None, "states": [], "countries": [], "wars": [], "front": [],
                 "map": [], "map_n": None, "front_n": None}
    for raw in lines:
        m = _LLMB.search(raw)
        if not m:
            continue
        kind = m.group("kind")
        fields = _fields(m.group("rest"))
        if kind == "sight":
            out["date"] = _stamp(raw)
            out["kind"] = fields.get("k")
        elif kind == "sights":
            out["states"].append(fields)
        elif kind == "sightc":
            out["countries"].append(fields)
        elif kind == "sightw":
            out["wars"].append(fields)
        elif kind == "div":
            out["front"].append(fields)
        elif kind == "divend":
            out["front_n"] = _num(fields.get("n"))
        elif kind == "own":
            out["map"].append(fields)
        elif kind == "ownend":
            out["map_n"] = _num(fields.get("n"))
    return out


# --- what a player can look at, and how each reaches the model -----------------------------------


@dataclass(frozen=True)
class Screen:
    """One area of the player's screen (docs/player-surface-checklist.md numbering) and its routes.

    ``words``: what the model may name to ask about it (``look view=now id=<word> ...``).
    ``live``: the facets the sight query answers now (seconds old), or empty. ``feed``: what the
    rolling telemetry keeps (and how old it gets). ``memory``: the direct-read route
    (docs/live-sight.md). ``screen``: the save-backed look view it falls back to. ``rank``: how
    often a player looks at it (1 = all the time). ``mem_view``: the memory view that answers it
    (memsight.VIEWS) once its offsets are confirmed for the running build (#574)."""
    area: int
    name: str
    words: tuple[str, ...]
    live: tuple[str, ...]
    feed: str
    memory: str
    screen: str | None
    rank: int
    mem_view: str | None = None


#: The memory route's standing (#574): the code is there, a field is read once it is confirmed.
_BUILT = "built, read once the calibration confirms the offsets for the build"

#: Every area of the checklist. The query answers the ``live`` facets now; anything else comes from
#: the rolling feed or the save with its as-of date, and the answer says which.
SCREENS: tuple[Screen, ...] = (
    Screen(2, "map and map modes", ("map", "world", "control"), ("controller", "owner", "occupied"),
           "ctl line per flip (seconds) + owner sweep after a peace/annexation", "-", "map", 1),
    Screen(16, "fronts, armies, battle plans", ("front", "fronts"), ("front_states", "divisions"),
           "div lines every telemetry tick (1 game day)", "army/plan objects: planned", "fronts", 1),
    Screen(3, "units on the map, outliner", ("state", "province", "division", "divisions", "units"),
           ("controller", "owner", "core", "contested", "divisions", "buildings", "damage",
            "resources", "population", "occupation"), "div lines for front states (1 game day)",
           "unit positions: planned",
           "divisions", 1),
    Screen(1, "top bar and alerts", ("top", "topbar", "me", "self"),
           ("stability", "war_support", "manpower", "divisions", "factories", "states", "war"),
           "state line every telemetry tick (political power, fuel, convoys, command power: 1 game day)",
           "exact political power, fuel, convoys, command power: " + _BUILT, "economy", 1, "top"),
    Screen(3, "battles in progress", ("battle", "battles", "combat"), (),
           "-", "land battles (province, sides, hours; the balance has no save value to confirm it): "
           + _BUILT, "battles", 2, "battles"),
    Screen(9, "production", ("production", "factories_lines"), (), "equip line weekly", "-",
           "economy", 2),
    Screen(10, "construction", ("construction", "build"), (), "-", "-", "economy", 2),
    Screen(8, "research, doctrines", ("research", "tech", "doctrine"), (), "probe line daily", "-",
           "research", 3),
    Screen(13, "logistics, supply, fuel", ("supply", "logistics", "fuel"), (),
           "fuel in the state line (1 game day); no supply trigger exists in 1.20 script",
           "division supply: " + _BUILT + "; supply per state or province: not reached (the save has "
           "no value to confirm an offset with)", "supply", 3, "supply"),
    Screen(22, "diplomacy, opinions", ("diplomacy", "opinion", "country"),
           ("war", "enemies", "in_your_faction", "surrender_progress"),
           "diplo line per change (guarantee, pact, access, lend-lease)", "-", "diplomacy", 3),
    Screen(4, "politics, laws, advisors", ("politics", "laws", "advisors"), ("stability", "war_support"),
           "-", "-", "politics", 4),
    Screen(17, "naval warfare", ("navy", "fleet", "ships"), (), "-", "fleet objects: planned", "navy", 4),
    Screen(18, "air warfare", ("air", "wings", "planes"), (), "-", "air wing objects: planned", "air", 4),
    Screen(19, "intelligence, operatives, operations", ("intel", "operation", "operations", "agent",
                                                         "operatives", "spy"), (),
           "intelb line weekly; spy lines per capture", "running operations (days, target): " + _BUILT,
           "intel", 4, "operations"),
    Screen(26, "occupation, resistance", ("occupation", "resistance"), ("occupation",),
           "garrison line weekly", "-", "occupation", 5),
    Screen(11, "trade and resources", ("trade", "resources"), (), "res line weekly", "-", "economy", 5),
    Screen(23, "factions", ("faction",), ("in_your_faction",), "diplo faction lines per change", "-",
           "faction", 5),
    Screen(6, "decisions and missions", ("decision", "decisions", "mission", "missions"), (),
           "-", "mission and timed-decision days left: " + _BUILT, "politics", 5, "missions"),
    Screen(5, "national focus", ("focus",), (), "focus line per completion", "-", "focus", 5),
    Screen(15, "designers and MIOs", ("mio", "mios", "design", "designs"), (), "-", "-", "projects", 6),
    Screen(21, "special projects, scientists", ("project", "projects", "scientist"), (), "-",
           "project progress: " + _BUILT, "projects", 6, "projects"),
    Screen(25, "peace conference", ("peace",), (), "peace line open/close", "-", "public", 6),
    Screen(24, "war goals, tension", ("wargoal", "tension"), (), "tension line weekly", "-", "public", 6),
    Screen(7, "events and news", ("events", "news"), (), "evt lines per event", "-", "news", 6),
    Screen(12, "international market", ("market",), (), "-", "-", "economy", 7),
    Screen(14, "recruit and deploy", ("deploy", "recruit", "training"), (), "mpdep in the state line",
           "-", "divisions", 7),
    Screen(20, "raids, railway guns, nukes", ("raid", "raids", "nuke", "railway_guns"), (), "-", "-",
           "railway_guns", 7),
    Screen(27, "subjects, exiles", ("subject", "subjects", "exile"), (), "-", "-", "public", 7),
    Screen(28, "volunteers, lend-lease", ("volunteers", "lendlease"), (), "diplo lend-lease lines", "-",
           "public", 7),
    Screen(29, "civil wars, ideology", ("ideology", "civil_war"), (), "-", "-", "politics", 7),
    Screen(30, "characters and traits", ("character", "leader", "general", "commanders"), (), "-", "-",
           "commanders", 7),
)

#: The facets the live query answers for each subject kind, and the facet names the model may ask.
FACETS = {
    "states": ("control", "divisions", "buildings", "damage", "resources", "population", "occupation"),
    "country": ("politics", "army", "industry", "territory", "war"),
    "front": ("front_states",),
    "map": ("controller", "occupied"),
}
#: A comma list mixing countries and states (#618) takes the facets of both.
FACETS["list"] = FACETS["states"] + FACETS["country"]
_STATE_FACET = {"control": ("controller", "owner", "your_core", "contested"),
                "divisions": ("divisions",), "buildings": ("buildings",),
                "damage": ("damaged", "damaged_note"), "resources": ("resources",),
                "population": ("population_k",), "occupation": ("resistance", "compliance")}
_COUNTRY_FACET = {"politics": ("stability_pct", "war_support_pct"),
                  "army": ("divisions", "manpower_k"), "industry": ("factories",),
                  "territory": ("states_owned", "states_controlled"),
                  "war": ("at_war", "at_war_with_you", "in_your_faction", "capitulated", "enemies",
                          "surrender_progress_pct")}


def screen_for(word: str) -> Screen | None:
    w = str(word or "").strip().lower().replace(" ", "_")
    for screen in SCREENS:
        if w in screen.words:
            return screen
    return None


def coverage_rows() -> list[tuple]:
    """``(area, screen, route now, freshness, status)`` for every area, most looked-at first."""
    out = []
    for s in sorted(SCREENS, key=lambda x: (x.rank, x.area, x.name)):
        if s.live:
            route, fresh, status = "query op", "seconds (asked on demand)", "live: " + ", ".join(s.live)
        elif s.feed != "-":
            route, fresh, status = "rolling feed + save", s.feed, "feed; query planned"
        else:
            route, fresh, status = "save", "the newest save (minutes to a game month)", "save only"
        if s.memory != "-":
            status += f"; memory read: {s.memory}"
        out.append((s.area, s.name, route, fresh, status))
    return out


def coverage_markdown() -> str:
    rows = ["| Area | Screen | Route now | Freshness | Status |", "|---|---|---|---|---|"]
    rows += [f"| {a} | {n} | {r} | {f} | {st} |" for a, n, r, f, st in coverage_rows()]
    return "\n".join(rows)


def pick(row: dict, facets, table: dict) -> dict:
    """``row`` cut to the facets asked (all when none); unknown facet names are reported."""
    if not facets:
        return row
    keep = {"state", "name", "tag"}
    for facet in facets:
        keep |= set(table.get(facet, ()))
    return {k: v for k, v in row.items() if k in keep}


def _unknown(parts: list[str]) -> str:
    return (f"no state, province or country {', '.join(map(repr, parts))}: give a state id or "
            "name, a province (p123), a tag, front or map")


# --- the look ---------------------------------------------------------------------------------


@dataclass
class Answer:
    """One query's outcome: ``block`` the parsed lines, or ``why`` it could not be asked."""
    block: dict | None
    why: str | None = None
    wall: float = 0.0          # time.time() when the ack was read


class LiveSight:
    """``look(ident)`` for one harness country.

    ``post(op_name, args, timeout_s)``: the channel's post (Session.post bound to the tag);
    returns memchannel's Ack, Timeout or NotReady. ``block(seq)``: the sight block whose header
    carried ``seq`` (MemChannel.sight). ``why_not``: None when the channel can take a post now,
    else why not. ``index``: the playset index (names, provinces). ``intel()``: the ledger,
    ``{tag: {"civilian", "army", "navy", "air"}}`` (fog.intel_for). ``memory()``: the game's
    memory route (memsight.MemSight) or None; it answers a screen only with fields the calibration
    confirmed for the running build, and says which it could not. ``block`` may also give
    ``{"why": ...}`` when the answer could not be read (#1624). ``log``: a line for the
    responder's log. ``orders(ago, first)``: the names of this country's orders given
    ``ago`` seconds ago or longer that the game has not run yet; with ``first`` only the front
    orders and the urgent ones, which the live queue posts before anything else."""

    def __init__(self, tag: str, post: Callable, block: Callable[[int], dict | None], *,
                 why_not: Callable[[], str | None] = lambda: None, index=None,
                 intel: Callable[[], dict] | None = None, clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic,
                 memory: Callable[[], object] | None = None,
                 wait: Callable[[threading.Event, float], bool] = threading.Event.wait,
                 log: Callable[[str], None] | None = None,
                 orders: Callable[[float, bool], list[str]] | None = None):
        self.tag = tag.upper()
        self.log, self.orders = log, orders
        #: The memory route (#574): ``memory()`` gives a memsight.MemSight, or None.
        self.memory = memory
        self.post, self.block, self.why_not = post, block, why_not
        self.index = index
        self.intel = intel or (lambda: {})
        self.clock, self.sleep, self.monotonic = clock, sleep, monotonic
        #: ``wait(event, seconds)``: every bounded wait of a look and of a turn's looks (#614).
        self.wait = wait
        #: Save screens being rendered, and the last good one of each, by ``(view, ident)``.
        self._rendering: dict[tuple, tuple[threading.Event, dict]] = {}
        self._rendered: dict[tuple, dict] = {}
        self._render_lock = threading.Lock()
        self.asked = 0
        #: clock.ClockPeek (#545), or None: lets a game the harness holds paused run for the
        #: hours a look needs. Only looks that ask for it (``peek=True``) use it: a chat turn's
        #: looks and the model's own ``look view=now``, never the watch list's cadence.
        self.peek = None
        self.peeks = 0
        #: Per thread: the ``peeking()`` context a turn's looks run in, if any.
        self._batch = threading.local()

    # -- asking ---------------------------------------------------------------------------------

    def peeking(self, why: str = ""):
        """A context for several looks in a row under one peek (a chat turn's looks): the game
        is let run once for all of them. When that peek is shut by its watchdog before the looks
        are through, the rest are not live: a turn never opens a second one."""
        return _Peeking(self, why)

    def ask(self, short: str, args: dict, peek: bool = False) -> Answer:
        """One question to the game. The seconds it takes are added up for the thread's look
        (``spent_asking``, #1572: a slow look says how long it waited for the game)."""
        began = time.monotonic()
        try:
            # #1624: on the channel a question somebody waits for is a look's, and any other
            # (the watch list's cadence) a background post. Inside a look or a turn's looks
            # the lane is theirs already.
            with chanturn.look() if peek else chanturn.background():
                return self._ask_or_peek(short, args, peek)
        finally:
            _SPENT.asked = getattr(_SPENT, "asked", 0.0) + time.monotonic() - began

    def _ask_or_peek(self, short: str, args: dict, peek: bool = False) -> Answer:
        batch = getattr(self._batch, "now", None)
        if peek and batch is not None:
            # inside a turn's one peek: live while it is open, and no new one after it
            if batch.opened and self.peek.is_open():
                return self._ask(short, args, wait_s=PEEK_WAIT_S, timeout_s=PEEK_POST_TIMEOUT_S,
                                 keep=self.peek.keep)
            answer = self._ask(short, args)
            if answer.block is None and batch.opened:
                answer.why = f"{answer.why}; the turn's looks had used the game time one peek may"
            elif answer.block is None and self.peek.refused:
                answer.why = f"{answer.why}; {self.peek.refused}"
            return answer
        opened = False
        if peek and self.peek is not None:
            began = _fine()
            opened = bool(self.peek.open(f"look {short}"))
            _count("clock", _fine() - began)
        if not opened:
            answer = self._ask(short, args)
            refused = getattr(self.peek, "refused", "") if peek and self.peek is not None else ""
            if answer.block is None and refused:
                answer.why = f"{answer.why}; {refused}"
            return answer
        self.peeks += 1
        session = getattr(self.peek, "session", None)
        try:
            return self._ask(short, args, wait_s=PEEK_WAIT_S, timeout_s=PEEK_POST_TIMEOUT_S,
                             keep=self.peek.keep)
        finally:
            began = _fine()
            self.peek.shut(session)
            _count("clock", _fine() - began)

    def _ask(self, short: str, args: dict, wait_s: float = BUSY_WAIT_S,
             timeout_s: float = POST_TIMEOUT_S, keep: Callable[[], None] | None = None) -> Answer:
        deadline = self.monotonic() + wait_s
        while True:
            why = self.why_not()
            if why is not None:
                if keep is not None and not self._peek_open():
                    return Answer(None, why)      # no more game time: at once (#614)
                # Under a peek the channel still says "game paused" until it sees the clock move.
                # Any other reason (a write breaker, a channel still locating) is not the
                # pause's: the look fails now and no game time is spent waiting.
                if keep is None or "game paused" not in why or self.monotonic() >= deadline:
                    return Answer(None, why)
                self.sleep(0.1)
                keep()
                continue
            got = self.post(op_name(short), args, timeout_s)
            name = type(got).__name__
            if name == "Ack":
                if getattr(got, "ok", 0) != 1:
                    return Answer(None, f"the game did not run the look (ok={getattr(got, 'ok', None)}: "
                                        "is the installed mod older than this harness?)")
                self._answered()
                block = self.block(int(got.seq))
                if block is None or "lines" not in block:
                    # ``why``: the answer could not be read, which is another thing than
                    # lines the log does not have (#1624)
                    return Answer(None, (block or {}).get("why")
                                  or "the game answered but its lines were not in the log")
                self.asked += 1
                return Answer(parse(block["lines"]), None, self.clock())
            if name == "NotReady" and getattr(got, "transient", False) and self.monotonic() < deadline:
                self.sleep(0.1)
                if keep is not None:
                    keep()
                continue
            if (name == "Timeout" and getattr(got, "retracted", False) and keep is not None
                    and self._peek_open() and self.monotonic() < deadline):
                continue                    # taken back before the game ran it: ask again
            return Answer(None, getattr(got, "reason", None) or name)

    def _peek_open(self) -> bool:
        is_open = getattr(self.peek, "is_open", None)
        return True if is_open is None else bool(is_open())

    # -- the save behind a look (#614) ----------------------------------------------------------

    def _bounded(self, fallback):
        """``fallback`` for one look: all its screens together wait at most FALLBACK_WAIT_S. A
        screen not ready by then is rendered on in its thread, for a later look; this one gets
        the last one rendered before (with that save's date), or says it was not ready."""
        if fallback is None or getattr(fallback, "bounded", False):
            return fallback
        deadline: list[float] = []

        def screen(view, ident):
            if not deadline:
                deadline.append(self.monotonic() + FALLBACK_WAIT_S)
            key = (view, ident)
            with self._render_lock:
                running = self._rendering.get(key)
                if running is None:
                    running = self._rendering[key] = (threading.Event(), {})
                    threading.Thread(target=self._render, args=(fallback, key, *running),
                                     name="look-save-screen", daemon=True).start()
            done, box = running
            began = _fine()
            ready = done.is_set() or self.wait(done, max(0.0, deadline[0] - self.monotonic()))
            _count("save", _fine() - began)
            if ready:
                if "error" in box:
                    raise box["error"]
                return box["screen"]
            if key in self._rendered:
                return self._rendered[key]
            return {"error": f"the newest save's screen was not ready within {FALLBACK_WAIT_S:.0f} s "
                             "(the save is still being read)", "late": True}

        screen.bounded = True
        return screen

    def prefetch(self, fallback, keys) -> int:
        """Start rendering the save screens ``keys`` (``(view, ident)``, as ``_bounded`` keys
        them) now, all together, without waiting (#816): a turn whose looks will all fall back to
        the save starts them at once, and each look then waits for its own screen already under
        way. The number started (a screen already rendering is not started twice)."""
        if fallback is None or getattr(fallback, "bounded", False):
            return 0
        started = 0
        for key in keys:
            key = (str(key[0]), None if key[1] is None else str(key[1]))
            with self._render_lock:
                if key in self._rendering:
                    continue
                running = self._rendering[key] = (threading.Event(), {})
            threading.Thread(target=self._render, args=(fallback, key, *running),
                             name="look-save-screen", daemon=True).start()
            started += 1
        return started

    def _render(self, fallback, key, done, box) -> None:
        try:
            got = box["screen"] = fallback(*key)
            if isinstance(got, dict) and "error" not in got:
                self._rendered[key] = got
        except Exception as exc:  # noqa: BLE001 - raised again in the look that waits
            box["error"] = exc
        finally:
            with self._render_lock:
                self._rendering.pop(key, None)
            done.set()

    # -- what the model asked for ---------------------------------------------------------------

    def resolve(self, ident) -> tuple[str, list[int] | str | dict | Screen | None, str | None]:
        """``(kind, target, error)``: kind is states, country, front, map, coast (#577), screen
        (an area the query does not reach yet: answered from the feed or the save, and said so),
        or list (#618: ``{"states", "countries", "unknown"}``)."""
        text = str(ident or "").strip()
        text = re.sub(r"^(?:the|my|our)\s+", "", text, flags=re.I)
        low = text.lower()
        if low in ("", "front", "fronts"):
            return "front", None, None
        if low in ("map", "world", "control"):
            return "map", None, None
        if low in COAST_WORDS:
            return "coast", None, None
        if low in OWN_WORDS:
            return "country", self.tag, None
        word, _, rest = text.partition(" ")
        if word.lower() in ("state", "states") and rest:
            text, low = rest.strip(), rest.strip().lower()
        elif word.lower() == "country" and rest:
            text, low = rest.strip(), rest.strip().lower()
        if _TAG.match(text.upper()) and not text.isdigit() and self._is_tag(text.upper()):
            return "country", text.upper(), None
        screen = screen_for(low)
        if screen is not None and not screen.live:
            return "screen", screen, None
        if low in ("divisions", "division", "units"):
            return "front", None, None
        if screen is not None and screen.area in (4, 22, 23):
            return "country", self.tag, None
        if screen is not None and screen.area == 26:
            return "screen", screen, None
        states: list[int] = []
        countries: list[str] = []
        unknown: list[str] = []
        for part in [p.strip() for p in re.split(r"[,;]", text) if p.strip()]:
            name = re.sub(r"^(?:(?:the|my|our|country)\s+)+", "", part, flags=re.I)
            if name.lower() in OWN_WORDS:
                found, into = self.tag, countries
            elif _TAG.match(name.upper()) and not name.isdigit() and self._is_tag(name.upper()):
                found, into = name.upper(), countries
            else:
                bare = re.sub(r"^states?\s+", "", name, flags=re.I)
                shared = ambiguous_state(self.index, bare)
                if shared:
                    return "states", None, shared     # a name two states share (#659)
                found = self._state(bare)
                into = states
            if found is None:
                unknown.append(part)
            elif found not in into:
                into.append(found)
        if unknown and not (states or countries):
            return "states", None, _unknown(unknown)
        if len(states) > MAX_STATES:
            return "states", None, f"{len(states)} states is more than {MAX_STATES} in one look"
        if len(countries) > STATES_PER_POST:
            return "states", None, (f"{len(countries)} countries is more than {STATES_PER_POST} "
                                    "in one look")
        if len(countries) == 1 and not (states or unknown):
            return "country", countries[0], None
        if countries or unknown:
            return "list", {"states": states, "countries": countries, "unknown": unknown}, None
        return "states", states, None

    def _is_tag(self, tag: str) -> bool:
        tags = getattr(self.index, "tags", None)
        return True if not tags else tag in {str(t).upper() for t in tags}

    def _state(self, part: str) -> int | None:
        m = re.fullmatch(r"(?:p|prov|province)\s*(\d+)", part, re.I)
        states = getattr(self.index, "states", None) or {}
        if m:
            wanted = m.group(1)
            for sid, info in states.items():
                if wanted in getattr(info, "provinces", ()):
                    return int(sid)
            return None
        if part.isdigit():
            return int(part) if (not states or part in states) else None
        resolve = getattr(self.index, "resolve_state", None)
        info = resolve(part) if resolve else None
        if info is not None:
            return int(info.id)
        return city_names.state_of(part, self.index)     # "Paris": its state (#565)

    def _name(self, sid) -> str | None:
        info = (getattr(self.index, "states", None) or {}).get(str(sid))
        return getattr(info, "name", None)

    # -- the answer -----------------------------------------------------------------------------

    def look(self, ident, fallback: Callable[[str, str | None], dict] | None = None,
             facets=None, peek: bool = False) -> dict:
        """The answer to ``look view=now id=<ident>``: always with ``as_of`` and ``source``.

        ``peek``: somebody waits for this look (the model's own, a turn's). When the harness
        holds the game paused, it is let run for the look (#545). On the channel the look
        goes ahead of the background posts and of the orders that ask for it after the look
        began (#1624, chanturn.py). The front orders and urgent orders given before it are
        let run first (``_orders_first``), and every order given before it that the game
        had not run when it was answered is named in the answer, so that it is not read as
        what those orders did. A slow look says in the log where its seconds went. When the
        look still cannot be answered live, the answer is the newest save's, for every
        state asked, and says so with that save's date: never nothing."""
        if not peek:
            return self._answer(ident, fallback, facets, peek)
        inside = self.__dict__.setdefault("_waited_for", threading.local())
        if getattr(inside, "on", False):
            return self._answer(ident, fallback, facets, peek)     # a part of a list look
        began, before = chanturn.clock(), spent_parts()
        inside.on, inside.names = True, None
        try:
            with chanturn.look(began):
                # one of a turn's looks counts from the beginning of them all
                inside.since = chanturn.lane()[1] or began
                self._orders_first(inside.since)
                out = self._answer(ident, fallback, facets, peek)
                names = inside.names if inside.names is not None else self._pending(inside.since)
        finally:
            inside.on = False
        out = self._with_orders(out, names)
        took = chanturn.clock() - began
        log = getattr(self, "log", None)
        if took >= SLOW_LOOK_S and log is not None:
            now = spent_parts()
            log(where_line(took, {key: now[key] - before.get(key, 0.0) for key in now}))
        return out

    def _orders_first(self, since: float) -> None:
        """#1624: the front orders and the urgent orders of this country given before this
        look began (``since``, ``chanturn.clock()``) are the live queue's next posts. The
        look lets them be run first, until ``ORDERS_FIRST_S`` after its beginning, so that
        it shows what they did. Not while the channel takes no post (a paused game, a
        channel still locating): the orders wait for that, a look does not."""
        orders = getattr(self, "orders", None)
        if orders is None:
            return
        monotonic = getattr(self, "monotonic", time.monotonic)
        began, left = monotonic(), ORDERS_FIRST_S - (chanturn.clock() - since)
        try:
            while (monotonic() - began < left and orders(chanturn.clock() - since, True)
                   and self.why_not() is None):
                getattr(self, "sleep", time.sleep)(ORDERS_POLL_S)
        except Exception:  # noqa: BLE001 - a courtesy to the orders, never a failed look
            pass
        if monotonic() > began:
            _count("orders", monotonic() - began)

    def _pending(self, since: float) -> list[str]:
        """The orders of this country given before the look that began at ``since`` and not
        run by the game now, by name."""
        orders = getattr(self, "orders", None)
        if orders is None:
            return []
        try:
            return [str(name) for name in orders(chanturn.clock() - since, False)]
        except Exception:  # noqa: BLE001 - a note, never a failed look
            return []

    def _answered(self) -> None:
        """A question of this thread's look has its answer (called under the question's own
        hold of the channel, ``for_responder``): the orders the game had not run then are
        the ones the look names. The first answer's, because a later question may show an
        order the first one does not."""
        inside = self.__dict__.get("_waited_for")
        if inside is not None and getattr(inside, "on", False) and inside.names is None:
            inside.names = self._pending(inside.since)

    @staticmethod
    def _with_orders(out, names: list[str]):
        """#1624: ``out`` with the orders given before the look that the game had not run
        when it was answered, right after its as-of (an answer cut for its length keeps
        them). Such an order may still wait behind others in the live queue, and the answer
        must not be read as what it did."""
        if not names or not isinstance(out, dict) or set(out) == {"error"}:
            return out
        head = {key: out[key] for key in ("as_of", "source") if key in out}
        note = {"count": len(names), "orders": names[:ORDERS_NAMED],
                "note": "given before this look and not run by the game when it was answered "
                        "(they wait for the live channel): nothing in this answer shows what "
                        "they do; look again in a few seconds"}
        return {**head, "orders_on_their_way": note,
                **{key: value for key, value in out.items() if key not in head}}

    def _answer(self, ident, fallback, facets, peek: bool) -> dict:
        if isinstance(ident, str) and ":" in ident and facets is None:
            ident, _, tail = ident.partition(":")
            facets = [f.strip() for f in tail.split(",") if f.strip()]
        facets = [str(f).strip().lower() for f in (facets or ()) if str(f).strip()]
        fallback = self._bounded(fallback)
        kind, target, error = self.resolve(ident)
        if error:
            return {"error": error}
        if kind in FACETS:
            unknown = [f for f in facets if f not in FACETS[kind]]
            if unknown:
                return {"error": f"facet(s) {', '.join(unknown)} are not answered for a {kind} look; "
                                 f"the live facets: {', '.join(FACETS[kind])} (or none for all)"}
        if kind == "screen":
            return self._screen(target, fallback)
        if kind == "list":
            return self._list(str(ident), target, fallback, facets, peek)
        if kind == "coast":
            # #577: composed from the front, country and states ops below, plus the save screen
            from . import coast_reserve

            return coast_reserve.live_look(self, fallback)
        if kind == "states":
            rows, date, wall = [], None, None
            for i in range(0, len(target), STATES_PER_POST):
                chunk = target[i:i + STATES_PER_POST]
                answer = self.ask("states", dict(zip(_ARG_NAMES, chunk, strict=False)), peek)
                if answer.block is None:
                    return self._not_live(answer.why, "state", chunk[0], fallback, partial=rows,
                                          date=date, wall=wall, idents=target[i:])
                self._reading = self._reading_for(answer.block["date"])
                rows += [pick(self._state_row(r), facets, _STATE_FACET) for r in answer.block["states"]]
                date, wall = answer.block["date"] or date, answer.wall
            return self._stamped({"view": "now", "id": str(ident), "states": rows}, date, wall)
        if kind == "country":
            answer = self.ask("country", {"of": target}, peek)
            if answer.block is None:
                return self._not_live(answer.why, "country", target, fallback)
            block = answer.block
            if not block["countries"]:
                body = {"view": "now", "id": target, "country": target,
                        "exists": False, "note": f"{target} does not exist in the game now"}
                last = self._last_word(target, fallback)
                if last:
                    body["last_word"] = last
            else:
                row = self._country_row(block["countries"][0], block["wars"], block["date"])
                body = {"view": "now", "id": target, "country": pick(row, facets, _COUNTRY_FACET)}
                if target == self.tag:
                    exact = self._memory("top")
                    if exact.get("ok") and exact["rows"]:
                        body["exact"] = {**exact["rows"][0], "source": self._memory_source(exact)}
                    rest = exact.get("not_confirmed") if exact.get("ok") else None
                    if rest is None or rest:
                        names = ", ".join(n.replace("_", " ") for n in rest) if rest else \
                            "political power, fuel, convoys and command power"
                        body["not_in_this_answer"] = (f"{names}: the top bar's daily state line "
                                                      "(look view=economy)")
                        if not exact.get("ok") and exact.get("why"):
                            body["memory"] = f"not read: {exact['why']}"
            return self._stamped(body, block["date"], answer.wall)
        short = "front" if kind == "front" else "map"
        answer = self.ask(short, {}, peek)
        if answer.block is None:
            return self._not_live(answer.why, "fronts" if kind == "front" else "map", None, fallback)
        block = answer.block
        self._reading = self._reading_for(block["date"])
        body = self._front(block) if kind == "front" else self._map(block)
        return self._stamped({"view": "now", "id": kind, **body}, block["date"], answer.wall)

    def _list(self, ident: str, target: dict, fallback, facets: list[str], peek: bool) -> dict:
        """A comma list with countries or unknown parts (#618): each part is looked up on its
        own, under one peek, and the unknown ones are named."""
        out: dict = {"view": "now", "id": ident}
        with self.peeking(f"look {ident}") if peek else nullcontext():
            if target["states"]:
                got = self.look(", ".join(map(str, target["states"])), fallback,
                                [f for f in facets if f in FACETS["states"]], peek)
                out.update({k: v for k, v in got.items() if k not in ("view", "id")})
            rows = [self.look("me" if tag == self.tag else tag, fallback,
                              [f for f in facets if f in FACETS["country"]], peek)
                    for tag in target["countries"]]
        if rows:
            out["countries"] = rows
            out.setdefault("as_of", rows[0].get("as_of"))
            out.setdefault("source", rows[0].get("source"))
            missed = next((r for r in rows if r.get("live") is False), None)
            if missed is not None:
                out["live"] = False
                out.setdefault("why", missed.get("why"))
        if target["unknown"]:
            out["not_found"] = _unknown(target["unknown"])
        return out

    def _last_word(self, tag: str, fallback) -> str | None:
        """What the newest save says about a country the game no longer has (#618)."""
        if fallback is None:
            return None
        try:
            got = fallback("country", tag)
        except Exception:  # noqa: BLE001 - the save is a help, never a crash
            return None
        if not isinstance(got, dict) or "error" in got:
            return None
        saved = got.get("save_date")
        when = f"save of {saved}" if saved else "the newest save"
        if got.get("exists") is False:
            return f"{when}: {got.get('note')}"
        return f"{when} still had it (that save is older than this answer)"

    def _memory(self, key: str | None) -> dict:
        """The memory view ``key`` for this country: ``{"ok": True, "rows", ...}`` or why not."""
        if not key or self.memory is None:
            return {"ok": False, "why": None}
        try:
            sight = self.memory()
            if sight is None:
                return {"ok": False, "why": None}
            return sight.view(key, self.tag)
        except Exception as exc:  # noqa: BLE001 - the memory route is a help, never a crash
            return {"ok": False, "why": f"{type(exc).__name__}: {exc}"}

    def _memory_source(self, got: dict) -> str:
        ago = max(0.0, self.clock() - got["read_at"])
        text = (f"memory read: the engine's own values, read {ago:.1f} s ago; offsets confirmed against "
                "a save for this build")
        if got.get("listed_at") is not None:
            listed = max(0.0, self.clock() - got["listed_at"])
            text += f"; the list of objects is from a scan {listed:.0f} s ago"
        return text

    def _screen(self, screen: Screen, fallback) -> dict:
        got = self._memory(screen.mem_view)
        if got.get("ok"):
            out: dict = {"view": "now", "id": screen.name, "live": True,
                         "as_of": "now (" + self._memory_source(got).partition(": ")[2] + ")",
                         "source": "memory read: the game as it is now, not a save",
                         "about": f"{self.tag} only (what its own screens show)",
                         "fields": got["fields"], "rows": got["rows"]}
            if got.get("note"):
                out["note"] = got["note"]
            if got["not_confirmed"]:
                out["not_confirmed"] = (", ".join(got["not_confirmed"]) + ": not read from memory (offsets "
                                        "not confirmed); see the save screen below, with its own as-of")
            if fallback is not None and screen.screen and got["not_confirmed"]:
                out["save_screen"], out["save_screen_as_of"] = self._fallback(screen, fallback)
            return out
        out = {"view": "now", "id": screen.name, "live": False,
                     "why": (f"the live query does not reach {screen.name} yet ("
                             + (f"memory route: {screen.memory}" if screen.memory != "-"
                                else "planned: a query facet") + ")"),
                     "source": (f"rolling feed: {screen.feed}; " if screen.feed != "-" else "")
                     + f"the {screen.screen} screen from the newest save, with its own as-of date"}
        if got.get("why"):
            out["memory"] = f"not read: {got['why']}"
        if fallback is not None and screen.screen:
            out["screen"], out["as_of"] = self._fallback(screen, fallback)
        return out

    @staticmethod
    def _fallback(screen: Screen, fallback) -> tuple[dict, str]:
        """The save-backed screen and its as-of (the save's date when the screen gives one)."""
        try:
            got = fallback(screen.screen, None)
        except Exception as exc:  # noqa: BLE001 - the fallback is a help, never a crash
            got = {"error": f"{type(exc).__name__}: {exc}"}
        saved = got.get("save_date") if isinstance(got, dict) else None
        return got, f"save of {saved}" if saved else "the newest save (date in the screen)"

    def _stamped(self, body: dict, date, wall) -> dict:
        ago = max(0.0, self.clock() - wall) if wall else None
        when = f"game hour {date}" if date else "the game's current hour"
        return {"as_of": f"{when} (live: asked the game {ago:.1f} s ago)" if ago is not None else when,
                "source": "live query: the game as it is now, not a save", **body}

    def _not_live(self, why, view, ident, fallback, partial=(), date=None, wall=None,
                  idents=()) -> dict:
        """``idents``: every state the look still owed an answer for (``ident`` is the first)."""
        out: dict = {"view": "now", "live": False,
                     "why": f"the live query could not run: {why}",
                     "note": "below is the newest screen with its own as-of date; ask again in a "
                             "few seconds for the live answer"}
        if partial:
            out["states_live"] = list(partial)
            if date:
                out["states_live_as_of"] = f"game hour {date}"

        def screen_of(one):
            try:
                return fallback(view, None if one is None else str(one))
            except Exception as exc:  # noqa: BLE001 - the fallback is a help, never a crash
                return {"error": f"{type(exc).__name__}: {exc}"}

        if fallback is not None:
            out["screen"] = screen_of(ident)
            if len(idents) > 1:
                out["screens"] = [out["screen"]] + [screen_of(one) for one in idents[1:]]
            saved = out["screen"].get("save_date") if isinstance(out["screen"], dict) else None
            if isinstance(out["screen"], dict) and out["screen"].get("late"):
                out["save_late"] = True
                out["why"] += f"; {out['screen']['error']}"
            # Never without an as-of (#545): the reader must be able to say how old this is.
            out["as_of"] = (f"the save of {saved} (not live)" if saved else
                            "the newest save (not live; its date is not known)")
            out["source"] = "the newest save, not the game as it is now"
        else:
            out["as_of"] = "nothing: no live answer and no save to fall back on"
        return out

    def _reading_for(self, date):
        """#840: the fog-of-war reading of the newest save read, when fresh for ``date``."""
        from .micro import foe_sight
        from .watch import game_hour

        try:
            hour = game_hour(date) if date else None
        except Exception:  # noqa: BLE001 - an odd stamp means no gate, said in the answer
            hour = None
        return foe_sight.current(self.tag, hour)

    def _foe(self, f: dict, sid, out: dict, key: str = "enemy") -> int | None:
        """``out[key]``: the enemy count a player sees in the state (#840, #1150): exact only
        where every province is in sight, else the last fresh save read's enemies next to our
        lines, else the intel range for the controller, else presence only. Returns the number
        the caller may use (1 for presence), never the mod's whole-state count."""
        from . import fog
        from .micro import foe_sight

        foe = _num(f.get("foe"))
        if foe is None or sid is None:
            out[key] = foe
            return foe
        ctl = str(f.get("ctl") or "").upper()
        intel = None
        try:
            intel = (self.intel() or {}).get(ctl) if hasattr(self, "intel") else None
        except Exception:  # noqa: BLE001 - no ledger: the intel step is skipped
            intel = None
        got = foe_sight.fog_count(int(sid), ctl, int(foe), getattr(self, "_reading", None),
                                  me=self.tag, cont=_num(f.get("cont")), intel=intel,
                                  seed=fog.seed_date(self.tag, ""),
                                  border=foe_sight.border_fields(f))
        if got.basis == "exact":
            out[key] = got.count
        elif got.basis == "seen":
            out[key] = got.count
            out[f"{key}_note"] = ("only the enemy divisions in provinces you can see: next to "
                                  "provinces you hold or stand in, as of the last save read")
        else:
            out[key] = got.shown
        return got.count

    def _neutral(self, f: dict, sid) -> int | str | None:
        """Divisions of countries not at war with us (``other``): the same whole-state count as
        ``foe``, so the same sight rule (#1150), without the intel step."""
        other = _num(f.get("other"))
        if other is None or sid is None:
            return other
        from .micro import foe_sight

        reading = getattr(self, "_reading", None)
        ctl = str(f.get("ctl") or "").upper()
        if (ctl == self.tag and _num(f.get("cont")) == 0) or (
                reading is not None and int(sid) in reading.full):
            return other
        if reading is not None:
            foes = foe_sight.enemies_of(self.tag) or frozenset()
            by = reading.seen_by.get(int(sid), {})
            return min(other, sum(n for t, n in by.items() if t.upper() not in foes))
        return foe_sight.NONE_SEEN if other == 0 else "present (how many is not visible from here)"

    def _state_row(self, f: dict) -> dict:
        sid = _num(f.get("state"))
        row: dict = {"state": sid}
        name = self._name(sid)
        if name:
            row["name"] = name
        row["controller"] = f.get("ctl")
        row["owner"] = f.get("owner")
        row["your_core"] = _num(f.get("core")) == 1
        row["contested"] = _num(f.get("cont")) == 1
        divs: dict = {"yours": _num(f.get("own")), "allied": _num(f.get("ally"))}
        weak = _num(f.get("own_weak"))
        if weak:
            divs["yours_weak"] = weak
        org = _num(f.get("own_org"))
        if org:
            divs["yours_low_org"] = org
        seen = _num(f.get("vis")) == 1
        if seen:
            shown = self._foe(f, sid, divs)
            foe_weak = _num(f.get("foe_weak"))
            if isinstance(divs.get("enemy"), str):
                foe_weak = None                     # no count, so no weak count either (#1150)
            elif foe_weak is not None and shown is not None:
                foe_weak = min(foe_weak, shown)
            divs["enemy_weak"] = foe_weak if foe_weak is not None and foe_weak >= 0 else \
                "unknown (no contact: no division of yours or an ally's in the state)"
            divs["neutral"] = self._neutral(f, sid)
        else:
            divs["enemy"] = divs["neutral"] = ("unseen: no eyes there (not held by you or an ally, "
                                               "not next to such a state, none of your divisions in it)")
        row["divisions"] = divs
        buildings = {k: _num(f.get(k)) for k in ("infra", "civ", "mil", "dock", "fort", "cfort", "air",
                                                 "aa", "radar", "hub", "rail", "port")}
        row["buildings"] = {k: v for k, v in buildings.items() if v}
        row["buildings_note"] = ("levels above 0 only; fort, cfort, port, hub and rail are province "
                                 "buildings read at state level (not yet checked live)")
        # Bombing damage (#829): the state view shows a damaged building in red, for any state.
        damaged = {k: _num(f.get(f"{k}_d")) for k in DAMAGED}
        damaged = {k: v for k, v in damaged.items() if v}
        if damaged:
            row["damaged"] = {k: f"{v:g} of {buildings.get(k) or 0:g} out of action"
                              for k, v in damaged.items()}
            row["damaged_note"] = ("levels damaged by bombing (shown red in the state view); "
                                   "they produce nothing until repaired")
        resources = {name: _num(f.get(key)) for key, name in RESOURCES}
        resources = {k: v for k, v in resources.items() if v}
        if resources:
            row["resources"] = resources
        row["population_k"] = _num(f.get("pop_k"))
        res, comp = _num(f.get("res")), _num(f.get("comp"))
        # The resistance and compliance map modes show every occupied state (#829); the line
        # carries them for any state, and the answer keeps them where a person sees them: a state
        # whose controller is not its owner, or one the asking country holds.
        occupied = bool(row["controller"]) and row["controller"] != row["owner"]
        if res is not None and res >= 0 and (occupied or row["controller"] == self.tag):
            row["resistance"], row["compliance"] = res, comp
        return row

    def _country_row(self, f: dict, wars: list[dict], date) -> dict:
        from . import fog

        of = str(f.get("of") or "").upper()
        mine = of == self.tag
        intel = (self.intel() or {}).get(of)
        seed = fog.day(date)

        def fogged(item: str, value):
            if value is None:
                return None
            return value if mine else fog.show(item, value, of, intel, seed)

        civ, mil, dock = _num(f.get("civ")), _num(f.get("mil")), _num(f.get("dock"))
        row = {"tag": of,
               "stability_pct": _num(f.get("stab")), "war_support_pct": _num(f.get("ws")),
               "divisions": fogged("divisions", _num(f.get("divs"))),
               "manpower_k": fogged("manpower", _num(f.get("mp_k"))),
               "factories": {"civilian": fogged("factories", civ), "military": fogged("factories", mil),
                             "naval": fogged("factories", dock)},
               "states_owned": _num(f.get("owned")), "states_controlled": _num(f.get("ctl")),
               "surrender_progress_pct": _num(f.get("surr")),
               "at_war": _num(f.get("war")) == 1, "at_war_with_you": _num(f.get("foe")) == 1,
               "in_your_faction": _num(f.get("ally")) == 1, "capitulated": _num(f.get("capit")) == 1,
               "enemies": sorted({str(w.get("enemy")) for w in wars if w.get("enemy")})}
        if not mine:
            row["fog"] = ("divisions, manpower and factories are shown as your intel allows "
                          "(??? or a range below full intel)")
        return row

    def _front(self, block: dict) -> dict:
        rows = []
        for f in block["front"]:
            sid = _num(f.get("state"))
            row = {"state": sid, "controller": f.get("ctl"), "owner": f.get("owner"),
                   "yours": _num(f.get("own")), "yours_weak": _num(f.get("own_weak"))}
            shown = self._foe(f, sid, row)
            name = self._name(sid)
            if name:
                row["name"] = name
            if _num(f.get("own")) and not isinstance(row.get("enemy"), str):
                weak = _num(f.get("foe_weak"))
                row["enemy_weak"] = min(weak, shown) if weak is not None and shown is not None \
                    else weak
            if _num(f.get("cont")) == 1:
                row["contested"] = True
            rows.append(row)
        complete = block["front_n"] is not None and block["front_n"] == len(rows)
        out: dict = {"front_states": rows,
                     "note": ("every state on your fronts: held by the enemy and bordering yours, or "
                              "yours and bordering theirs; enemy counts are what you can see there")}
        if not rows:
            out["note"] = "no front: you are not at war, or no state of yours borders an enemy's"
        if not complete:
            out["complete"] = False
        return out

    def _map(self, block: dict) -> dict:
        held: dict[str, int] = {}
        occupied: list[dict] = []
        for f in block["map"]:
            ctl, owner = str(f.get("ctl") or "?"), str(f.get("owner") or "?")
            held[ctl] = held.get(ctl, 0) + 1
            if ctl != owner:
                sid = _num(f.get("state"))
                occupied.append({"state": sid, "name": self._name(sid), "owner": owner, "controller": ctl})
        top = dict(sorted(held.items(), key=lambda kv: (-kv[1], kv[0]))[:MAP_ROWS])
        mine = [o for o in occupied if self.tag in (o["owner"], o["controller"])]
        rest = [o for o in occupied if o not in mine]
        return {"states_on_the_map": len(block["map"]), "complete": block["map_n"] == len(block["map"]),
                "states_controlled_by": top,
                "occupied_involving_you": mine[:MAP_ROWS],
                "occupied_elsewhere": rest[:MAP_ROWS],
                "note": "controller differs from owner = occupied; one state's detail: look now "
                        "id=<state>"}


class _Peeking:
    """``with sight.peeking():`` one peek for the looks inside (nothing when there is none)."""

    def __init__(self, sight, why: str):
        self.sight, self.peek, self.why, self.opened = sight, sight.peek, why, False
        self.session = None

    def __enter__(self) -> bool:
        if self.peek is None or getattr(self.sight._batch, "now", None) is not None:
            return False                               # no peek, or already inside a turn's
        began = _fine()
        self.opened = bool(self.peek.open(self.why))
        _count("clock", _fine() - began)
        if self.opened:
            self.sight.peeks += 1
            self.session = getattr(self.peek, "session", None)
        self.sight._batch.now = self
        return self.opened

    def __exit__(self, *exc) -> None:
        if getattr(self.sight._batch, "now", None) is self:
            self.sight._batch.now = None
            if self.opened:
                began = _fine()
                self.peek.shut(self.session)
                _count("clock", _fine() - began)


def for_responder(tag: str, delivery, index=None) -> LiveSight:
    """A LiveSight over a responder's Delivery (baked.Delivery: ``session``, ``why_not_live``)."""
    from . import fog
    from .memchannel import NotReady

    #: Per thread: the answer to its last question, ``(seq, block)``, read under the hold of
    #: the channel the question was asked under.
    kept = threading.local()

    def post(name, args, timeout_s):
        session = delivery.session
        kept.answer = None
        lock = getattr(session, "lock", None)
        if lock is None:
            return session.post(tag, name, args, timeout_s=timeout_s)
        began = _fine()
        if not lock.acquire(timeout=LOCK_WAIT_S):          # re-entrant: post takes it again (#614)
            _count("line", _fine() - began)
            return NotReady(f"the live channel was busy with another post for {LOCK_WAIT_S:.0f} s",
                            transient=False)
        try:
            mine = _fine()
            _count("line", mine - began)
            got = session.post(tag, name, args, timeout_s=timeout_s)
            _count("post", _fine() - mine)
            if type(got).__name__ in ("Ack", "Timeout"):
                _count("game", float(getattr(got, "wall_s", 0.0) or 0.0))
            if type(got).__name__ == "Ack":
                # #1624: the answer's lines are read here, under the question's own hold. Read
                # under a second one, the look stood in line again behind whatever had asked
                # meanwhile: twice in the live run U1599A for 4 s, after which the answer
                # the game had given was dropped for the save's picture.
                channel = getattr(session, "channels", {}).get(tag.upper())
                if channel is not None:
                    kept.answer = (int(got.seq), channel.sight(int(got.seq)))
                sight._answered()       # and which orders the game had not run by now
            return got
        finally:
            lock.release()

    def block(seq):
        answer, kept.answer = getattr(kept, "answer", None), None
        if answer is not None and answer[0] == seq:
            return answer[1]
        session = delivery.session
        channel = getattr(session, "channels", {}).get(tag.upper()) if session is not None else None
        if channel is None:
            return None
        # a question not asked through ``post`` above; the poll thread's _feed appends to
        # the same deque
        if not session.lock.acquire(timeout=LOCK_WAIT_S):
            return {"why": "the game answered, but the live channel was busy with another post "
                           f"for {LOCK_WAIT_S:.0f} s and the answer could not be read"}
        try:
            return channel.sight(seq)
        finally:
            session.lock.release()

    def orders(ago: float, first: bool = False) -> list[str]:
        """The orders of this country given ``ago`` seconds ago or longer that the game has
        not run (``LiveQueue.given_ago``), by name."""
        given = getattr(getattr(delivery, "queue", None), "given_ago", None)
        if given is None:
            return []
        return [str((item.order or {}).get("name") or "?") for item in given(ago, first)]

    def memory():
        from . import memsight

        return memsight.for_session(delivery.session, tags=getattr(index, "tags", None))

    sight = LiveSight(tag, post, block, why_not=delivery.why_not_live, index=index,
                      intel=lambda: fog.intel_for(tag), memory=memory,
                      log=getattr(delivery, "_log", None), orders=orders)
    return sight
