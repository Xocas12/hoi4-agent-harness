"""A fake hoi4.exe for the live mailbox: process memory laid out the way the 1.17+ engine lays
out script variables, plus a small interpreter of the mod's own generated script, so
memchannel.py is tested against what the mod actually says and what the game's memory holds.

* :class:`FakeMemory` is a ProcessMemory (regions, read, write) over bytearrays. Reads behave
  as ReadProcessMemory does: a range that runs into a decommitted page comes back short.
* Every country variable is a heap node as measured live on 2026-12-18 (docs/live-channel.md):
  ``[8 bytes of pointer][name, NUL-padded to 16][size u64][capacity u64 = 15][value i64 x100000]``.
  A country's nodes are allocated together in its own arena, as the live game's were.
* :class:`ScriptVM` runs scripted effects parsed from the mod's files (modcontext.script.parse):
  set/add/subtract/multiply/modulo variables, if/else_if/else, check_variable, tag, NOT/OR/AND,
  has_variable, flags, log with ``[?var]`` and ``[THIS.GetTag]``, country_event with an hours
  delay (fired one hour early, as 1.20 does), for_loop_effect, and calls of other scripted
  effects. Every variable lives in FakeMemory, so a helper's write is what the script reads
  next hour.
* :class:`FakeGame` adds what made the 12-17 run fail and what a live game does: thousands of
  copies of the names with garbage after them, full-header copies far from any beacon (the
  script parse copies seen live), a game rate in hours per (virtual) second, scans that take
  virtual time while the game runs on, game.log lines that reach the reader 0.4-4 s late and in
  bursts, pause, a reload that frees every node and allocates new ones elsewhere, and a page
  decommitted in the middle of a scan. ``io_s`` makes every read and write call cost wall time
  (a PC under load: 12-18, ten guarded writes took 0.86 s while the game ran 4 hours a second),
  and ``scan_s_normal`` models the locate worker's priority: a scan runs at ``scan_s`` until the
  worker is raised to normal priority (:meth:`FakeGame.set_priority`), then at ``scan_s_normal``.

Unknown effects or triggers are recorded in ``vm.unknown`` (a test asserts none for the mailbox).
"""

from __future__ import annotations

import random
import re
import struct
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import bundle
from .modcontext.script import parse

MOD = bundle.root() / "mod" / "llm_bridge"
FILES = ("common/scripted_effects/llm_bridge_mailbox.txt",
         "common/scripted_effects/llm_bridge_mb_slots.txt",
         "common/scripted_effects/llm_bridge_hourly.txt",
         "common/scripted_effects/llm_bridge_hourly_plan.txt",
         "common/scripted_effects/llm_bridge_mb_dispatch_tags.txt")
HEAP_BASE = 0x2_0000_0000
HEAP_SIZE = 8 << 20
#: Each country's arena (its variable nodes) starts at HEAP_BASE + ARENA0 + n * ARENA_STEP.
ARENA0, ARENA_STEP = 1 << 20, 1 << 20
NODE = 48
SCALE = 100_000
PAGE = 4096


#: The node layout the fake lays its variables out in (varnodes.NodeLayout); None is the measured
#: MSVC one, built by the code that always built it. A test of another platform's layout sets
#: this (#470); FakeMemory then names the layout, as a real process object does.
LAYOUT = None


def header_size() -> int:
    """Bytes from a node's string to its value in the fake's layout."""
    return LAYOUT.header if LAYOUT is not None else 32


def node_bytes(name: str, value: float, scale: int = SCALE, rng: random.Random | None = None,
               at: int = 0) -> bytes:
    """One variable node: 8 bytes of pointer, the std::string, the i64 value. ``at``: the
    node's address (a libstdc++ string points at itself)."""
    rng = rng or random.Random(0)
    pointer = struct.pack("<Q", 0x0000_01E7_0000_0000 + rng.randrange(1 << 28) * 16)
    if LAYOUT is not None:
        if len(name) <= LAYOUT.room:
            text = LAYOUT.header_bytes(name, at + 8)
        else:                               # a long name lives on the heap: a pointer and a size
            text = struct.pack("<QQ", 0x0000_7F12_0000_0000 + rng.randrange(1 << 28) * 16,
                               len(name)).ljust(LAYOUT.header, b"\0")
        return pointer + text + struct.pack("<q", int(round(value * scale)))
    if len(name) <= 15:
        text = name.encode("ascii").ljust(16, b"\0") + struct.pack("<QQ", len(name), 15)
    else:                                   # a long name lives on the heap: a pointer, cap 31
        text = struct.pack("<QQQQ", 0x0000_01E7_0000_0000 + rng.randrange(1 << 28) * 16, 0, len(name), 31)
    return pointer + text + struct.pack("<q", int(round(value * scale)))


class FakeMemory:
    def __init__(self, seed: int = 1, heap_size: int = HEAP_SIZE, noise_regions: int = 3,
                 noise_size: int = 1 << 20, pid: int = 4242):
        self.pid = pid
        self.image = "C:\\Games\\HOI4\\hoi4.exe"
        self.create_time = 133_000_000_000_000_000 + pid
        if LAYOUT is not None:
            self.layout = LAYOUT
        self.rng = random.Random(seed)
        self.blocks: list[tuple[int, bytearray, bool]] = []     # (base, data, readwrite)
        self.heap = bytearray(self.rng.randbytes(heap_size))
        self.blocks.append((HEAP_BASE, self.heap, True))
        for i in range(noise_regions):
            data = bytearray(self.rng.randbytes(noise_size))
            self.blocks.append((0x1_0000_0000 + i * 0x1000_0000, data, True))
        self.blocks.append((0x3_0000_0000, bytearray(noise_size), False))
        #: page addresses decommitted since regions() was called: reads stop short there
        self.holes: set[int] = set()
        self.on_read: Callable[[int], None] | None = None
        self.on_write: Callable[[], None] | None = None
        self.reads = 0
        self.read_bytes = 0
        self.writes: list[tuple[int, bytes]] = []

    def regions(self) -> list[tuple[int, int]]:
        return [(base, len(data)) for base, data, rw in self.blocks if rw]

    def _find(self, address: int, size: int) -> tuple[bytearray, int]:
        for base, data, _ in self.blocks:
            if base <= address and address + size <= base + len(data):
                return data, address - base
        raise ValueError(f"no memory at {address:#x}")

    def read(self, address: int, size: int) -> bytes:
        """As ReadProcessMemory: the bytes up to the first page that cannot be read."""
        self.reads += 1
        try:
            data, off = self._find(address, size)
        except ValueError:
            return b""
        if self.holes:
            page = address - address % PAGE
            while page < address + size:
                if page in self.holes:
                    size = max(0, page - address)
                    break
                page += PAGE
        out = bytes(data[off:off + size])
        self.read_bytes += len(out)
        if self.on_read is not None:
            self.on_read(len(out))
        return out

    def write(self, address: int, data: bytes) -> None:
        if any((address + i) - (address + i) % PAGE in self.holes for i in (0, len(data) - 1)):
            raise ValueError(f"write into a decommitted page at {address:#x}")
        block, off = self._find(address, len(data))
        block[off:off + len(data)] = data
        self.writes.append((address, bytes(data)))
        if self.on_write is not None:
            self.on_write()

    def poke(self, address: int, data: bytes) -> None:
        """The game's own store (not counted as a helper write)."""
        block, off = self._find(address, len(data))
        block[off:off + len(data)] = data

    def peek(self, address: int, size: int) -> bytes:
        block, off = self._find(address, size)
        return bytes(block[off:off + size])


@dataclass
class Country:
    tag: str
    is_ai: bool = True
    flags: set[str] = field(default_factory=set)
    vars: dict[str, int] = field(default_factory=dict)        # name -> value address
    arena: int = 0                                             # next free node address
    pp: float = 500.0
    #: What the condition op (mb_ops op 25) asks about, as the test sets it (#349).
    wars: set[str] = field(default_factory=set)
    focuses: set[str] = field(default_factory=set)
    controls: set[int] = field(default_factory=set)
    #: Politics (#416): ideas held (an advisor's idea token while hired), doctrines, experience,
    #: the advisors hired (their idea tokens) and the default occupation law.
    ideas: set[str] = field(default_factory=set)
    #: Characters the country has recruited (has_character).
    characters: set[str] = field(default_factory=set)
    #: Of those, the ones hired as advisors (is_hired_as_advisor, #1238): the save's
    #: appointed_advisors; a faction intelligence slot holder keeps its idea but is not here.
    hired: set[str] = field(default_factory=set)
    doctrines: set[str] = field(default_factory=set)
    xp: dict[str, float] = field(default_factory=lambda: {"army": 0.0, "navy": 0.0, "air": 0.0})
    advisors: set[str] = field(default_factory=set)
    #: The faction screen's goals (#486), as the leader's: held, and of those completed.
    faction_leader: bool = False
    faction_goals: set[str] = field(default_factory=set)
    completed_faction_goals: set[str] = field(default_factory=set)
    occupation_law: str = ""
    #: Live sight (#496): the country's dynamic variables (stability is 0-1, as the game's),
    #: its faction (a name; None: in none), and whether it has capitulated.
    stats: dict[str, float] = field(default_factory=dict)
    faction: str | None = None
    capitulated: bool = False
    #: The country's modifier totals, read as ``modifier@<name>`` (#487: advisor cost factors).
    modifiers: dict[str, float] = field(default_factory=dict)


@dataclass
class FakeDivision:
    """A division standing in a state (#496): its owner, strength and organisation (0-1)."""
    owner: str
    strength: float = 1.0
    org: float = 1.0
    values: dict[str, float] = field(default_factory=dict)


@dataclass
class FakeState:
    """A state scope for the sight effects (#496): who owns and controls it, its cores, its
    neighbours, the divisions in it, the state's dynamic variables (``infrastructure_level``,
    ``building_level@bunker``, ``resistance`` ...) and the variables the script sets on it."""
    id: int
    owner: str
    controller: str
    cores: set[str] = field(default_factory=set)
    neighbors: set[int] = field(default_factory=set)
    divisions: list[FakeDivision] = field(default_factory=list)
    contested: bool = False
    dynamic: dict[str, float] = field(default_factory=dict)
    values: dict[str, float] = field(default_factory=dict)


#: Blocks whose ``province =`` 1.20 reads as a literal id only (#456, rehearsal 8).
PROVINCE_LITERAL_BLOCKS = ("add_building_construction", "free_building_slots")


def load_errors(nodes: list, inside: str = "") -> list[str]:
    """The error.log lines 1.20's parser writes for script it rejects at load, of the forms this
    harness has generated and a live game refused. Rehearsal 8 (#456): ``province =
    var:ROOT.llmb_mb_a0`` in add_building_construction / free_building_slots logged "Malformed
    token: var:ROOT.llmb_mb_a0" and the effect then "Province id is required for building type".
    A state scope from a variable (``var:llmb_mb_a0 = { ... }``) loaded and ran in the same run."""
    out: list[str] = []
    for key, _op, value in nodes:
        if isinstance(value, list):
            within = inside
            if key in PROVINCE_LITERAL_BLOCKS:
                fields = {k: v for k, _o, v in value if not isinstance(v, list)}
                within = str(fields.get("type") or fields.get("building") or key)
            out += load_errors(value, within)
        elif inside and key == "province" and not str(value).isdigit():
            out.append(f"Malformed token: {value}")
            out.append(f"Province id is required for building type: {inside}")
    return out


class ScriptVM:
    """Runs the mod's scripted effects for one or more countries over FakeMemory."""

    def __init__(self, mem: FakeMemory, texts: Iterable[str] = (), scale: int = SCALE,
                 start_hour: int = 0, start_date: tuple[int, int, int] = (1939, 9, 1)):
        self.mem = mem
        self.scale = scale
        self.effects: dict[str, list] = {}
        self.triggers: dict[str, list] = {}
        #: What the game's parser writes to error.log for the loaded files (:func:`load_errors`).
        self.errors: list[str] = []
        for text in texts:
            self.load(text)
        self.hour = start_hour
        self.start = start_date
        self.log: list[str] = []
        self.unknown: list[str] = []
        self.queue: list[tuple[int, str, str]] = []           # (fire hour, tag, event id)
        self.events: dict[str, str] = {}                      # event id -> immediate effect name
        self.countries: dict[str, Country] = {}
        #: Live sight (#496): the states a ``var:llmb_mb_aN = { }`` scope can reach.
        self.states: dict[int, FakeState] = {}
        #: ROOT of the effect running, and the scopes entered (PREV is the one before THIS).
        self.root: Country | None = None
        self._scopes: list = []
        self.temps: dict[str, float] = {}
        self.ops_run: list[tuple[str, int]] = []
        self._arena_next = HEAP_BASE + ARENA0
        #: Every country's nodes in one arena, allocated in the order the script creates them
        #: (two harness countries set up in the same every_country pass): their mailbox nodes
        #: then sit side by side, within a few KB of each other's beacons.
        self.shared_arena = False
        self._shared: Country | None = None

    # --- loading ---------------------------------------------------------------------------

    def load(self, text: str, triggers: bool = False) -> None:
        nodes = parse(text)
        self.errors.extend(load_errors(nodes))
        for key, _, value in nodes:
            if key and isinstance(value, list):
                (self.triggers if triggers else self.effects)[key] = value

    def event(self, event_id: str, effect: str) -> None:
        self.events[event_id] = effect

    # --- memory-backed variables: one node each, in the country's arena --------------------------

    def new_arena(self, country: Country) -> None:
        """A fresh place for the country's nodes (a game start, or a load)."""
        top = HEAP_BASE + len(self.mem.heap) - ARENA_STEP
        if self._arena_next > top:
            self._arena_next = HEAP_BASE + ARENA0 // 2
        country.arena = self._arena_next + self.mem.rng.randrange(0, 4096) * 16
        self._arena_next += ARENA_STEP

    def _insert(self, country: Country, name: str) -> int:
        owner = country
        if self.shared_arena:
            if self._shared is None:
                self._shared = Country("---")
                self.new_arena(self._shared)
            owner = self._shared
        if not owner.arena:
            self.new_arena(owner)
        node = owner.arena + self.mem.rng.randrange(0, 24) * 16       # small allocator gaps
        owner.arena = node + (NODE if LAYOUT is None else -(-(16 + header_size()) // 16) * 16)
        self.mem.poke(node, node_bytes(name, 0, self.scale, self.mem.rng, node))
        address = node + 8 + header_size()
        country.vars[name] = address
        return address

    def free(self, country: Country) -> None:
        """A load frees every node: the allocator writes its free-list pointers over the name."""
        for address in country.vars.values():
            self.mem.poke(address - header_size(), self.mem.rng.randbytes(16))
        country.vars.clear()
        self.new_arena(country)

    def get(self, country: Country, name: str) -> float:
        if name in self.temps:
            return self.temps[name]
        if name.startswith("ROOT.") and self.root is not None:
            return self.get(self.root, name[5:])
        if not isinstance(country, Country):           # a state or a division (#496)
            if name in country.values:
                return country.values[name]
            return float(getattr(country, "dynamic", {}).get(name, 0.0))
        if name in country.stats and name not in country.vars:
            return float(country.stats[name])
        address = country.vars.get(name)
        if address is None:
            return 0.0
        return struct.unpack("<q", self.mem.peek(address, 8))[0] / self.scale

    def set(self, country: Country, name: str, value: float, temp: bool = False) -> None:
        if temp:
            self.temps[name] = value
            return
        if not isinstance(country, Country):
            country.values[name] = value
            return
        address = country.vars.get(name)
        if address is None:
            address = self._insert(country, name)
        self.mem.poke(address, struct.pack("<q", int(round(value * self.scale))))

    def saved(self, country: Country) -> dict[str, float]:
        """The country's own variables as its memory holds them (never a temp of the last run)."""
        return {name: struct.unpack("<q", self.mem.peek(address, 8))[0] / self.scale
                for name, address in sorted(country.vars.items())}

    def save_text(self) -> str:
        """The variables a save written now would carry, in the save's shape: every country's
        and every state's ``variables={...}``. Temp variables are not part of a save (#700)."""
        def block(values: dict[str, float]) -> list[str]:
            return ["\t\tvariables={", *(f"\t\t\t{n}={v:g}" for n, v in values.items()), "\t\t}"]

        out = ["countries={"]
        for tag in sorted(self.countries):
            out += [f"\t{tag}={{", *block(self.saved(self.countries[tag])), "\t}"]
        out += ["}", "states={"]
        for sid in sorted(self.states):
            out += [f"\t{sid}={{", *block(dict(sorted(self.states[sid].values.items()))), "\t}"]
        return "\n".join(out + ["}", ""])

    # --- time --------------------------------------------------------------------------------

    def date(self, hour: int | None = None) -> str:
        hour = self.hour if hour is None else hour
        # The engine stamps hours 1..24: hour 24 closes a day (game.log: 1936.06.09.24).
        days, h = divmod(hour - 1, 24)
        h += 1
        y, m, d = self.start
        month_days = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
        d += days
        while d > month_days[m - 1]:
            d -= month_days[m - 1]
            m += 1
            if m > 12:
                m, y = 1, y + 1
        return f"{y}.{m:02d}.{d:02d}.{h}"

    def advance(self, hours: int = 1) -> None:
        for _ in range(hours):
            self.hour += 1
            due = sorted(e for e in self.queue if e[0] <= self.hour)
            self.queue = [e for e in self.queue if e[0] > self.hour]
            for _, tag, event_id in due:
                effect = self.events.get(event_id)
                if effect is None:
                    self.unknown.append(f"event {event_id}")
                    continue
                self.run(tag, effect)

    # --- running -----------------------------------------------------------------------------

    def run(self, tag: str, effect: str) -> None:
        country = self.countries[tag]
        self.temps = {}
        self.root, self._scopes = country, [country]
        self._call(country, effect)

    def _in(self, scope, block: list) -> None:
        """Run ``block`` in another scope (THIS = ``scope``, PREV = the one it was entered from)."""
        self._scopes.append(scope)
        try:
            self._block(scope, [n for n in block if n[0] != "limit"])
        finally:
            self._scopes.pop()

    def _prev(self):
        return self._scopes[-2] if len(self._scopes) > 1 else None

    def _target(self, value) -> str:
        """A trigger's country target as a tag (ROOT, PREV or a tag)."""
        if value == "ROOT" and self.root is not None:
            return self.root.tag
        if value == "PREV" and self._prev() is not None:
            return getattr(self._prev(), "tag", "")
        return str(value)

    def _check_in(self, scope, value: list) -> bool:
        self._scopes.append(scope)
        try:
            return self._all(scope, value)
        finally:
            self._scopes.pop()

    def _call(self, country: Country, name: str) -> None:
        body = self.effects.get(name)
        if body is None:
            self.unknown.append(f"effect {name}")
            return
        self._block(country, body)

    def _value(self, country: Country, raw: str) -> float:
        try:
            return float(raw)
        except ValueError:
            if raw == "political_power":          # the game variable (#459's guarantee price)
                return country.pp
            if raw.startswith("modifier@"):          # the country's modifier total (#487)
                return country.modifiers.get(raw[len("modifier@"):], 0.0)
            return self.get(country, raw)

    def _block(self, country: Country, nodes: list) -> None:
        chain_done = None                    # None: not in an if chain
        for key, op, value in nodes:
            if key in ("if", "else_if", "else"):
                if key == "if":
                    chain_done = False
                if key != "if" and chain_done is None:
                    self.unknown.append(f"{key} without if")
                    continue
                if chain_done:
                    continue
                limit = next((v for k, _, v in value if k == "limit"), None) if key != "else" else None
                if key == "else" or self._all(country, limit or []):
                    chain_done = True
                    self._block(country, [n for n in value if n[0] != "limit"])
                continue
            chain_done = None
            self._effect(country, key, op, value)

    def _effect(self, country: Country, key, op, value) -> None:
        arith = {"set_variable": "=", "add_to_variable": "+", "subtract_from_variable": "-",
                 "multiply_variable": "*", "modulo_variable": "%", "set_temp_variable": "=",
                 "add_to_temp_variable": "+", "multiply_temp_variable": "*"}
        if key in arith:
            (name, _, raw), = [n for n in value if n[0]]
            temp = "temp" in key
            current = self.get(country, name)
            rhs = self._value(country, raw)
            new = {"=": rhs, "+": current + rhs, "-": current - rhs, "*": current * rhs,
                   "%": current % rhs if rhs else current}[arith[key]]
            self.set(country, name, new, temp=temp)
            return
        if key == "clear_variable":                # #487: the price variables
            self.set(country, str(value), 0.0)
            return
        if key == "log":
            self.log.append(f"[00:00:00][{self.date()}]: {self._expand(country, value)}")
            return
        if key == "country_event":
            fields = {k: v for k, _, v in value}
            # The game fires a delayed event one hour early (modgen.EVENT_HOUR_EARLY, live 11-29).
            self.queue.append((self.hour + int(fields.get("hours", 0)) - 1, country.tag, fields["id"]))
            return
        if key == "set_country_flag":
            country.flags.add(value if isinstance(value, str) else dict(
                (k, v) for k, _, v in value).get("flag", ""))
            return
        if key == "clr_country_flag":
            country.flags.discard(value)
            return
        if key == "for_loop_effect":
            fields = {k: v for k, _, v in value if k and not isinstance(v, list)}
            end = self._value(country, str(fields.get("end", "0")).removeprefix("var:"))
            body = [n for n in value if n[0] not in ("start", "end", "compare", "add", "value", "break")]
            i = float(fields.get("start", 0))
            while i < end:
                self.temps[fields.get("value", "v")] = i
                self._block(country, body)
                i += float(fields.get("add", 1))
            return
        if key == "add_political_power":
            country.pp += self._value(country, str(value))
            return
        if key in ("army_experience", "navy_experience", "air_experience"):
            country.xp[key.split("_")[0]] += float(value)
            return
        if key in ("set_grand_doctrine", "set_sub_doctrine"):
            if isinstance(value, list):             # the extended form (#459): sub_doctrine = id
                value = next((v for k, _o, v in value if k == "sub_doctrine"), "")
            country.doctrines.add(str(value))
            return
        if key == "add_faction_goal":
            country.faction_goals.add(str(value))
            return
        if key == "activate_advisor":                 # the role's idea token
            country.advisors.add(str(value))
            country.ideas.add(str(value))
            return
        if key == "deactivate_advisor":
            country.advisors.discard(str(value))
            country.ideas.discard(str(value))
            return
        if key in ("set_occupation_law", "set_occupation_law_where_available") and isinstance(value, str):
            # the fake keeps the default only; where_available also clears the overrides (#416)
            country.occupation_law = value
            return
        if op == "=" and value == "yes" and key in self.effects:
            self._call(country, key)
            return
        if isinstance(key, str) and key.startswith("var:") and isinstance(value, list):
            state = self.states.get(int(self.get(country, key[4:])))
            if state is None:
                self.unknown.append(f"scope {key} = no such state")
            else:
                self._in(state, value)
            return
        if isinstance(key, str) and re.fullmatch(r"[A-Z][A-Z0-9]{2}", key) and isinstance(value, list):
            # a tag scope; a tag nobody holds is a country that does not exist
            self._in(self.countries.get(key) or Country(key), value)
            return
        if key == "every_state_division" and isinstance(country, FakeState):
            limit = next((v for k, _o, v in value if k == "limit"), [])
            for division in list(country.divisions):
                if self._check_in(division, limit):
                    self._in(division, value)
            return
        if key == "every_state" and isinstance(country, Country):      # #700: the front picture
            limit = next((v for k, _o, v in value if k == "limit"), [])
            for sid in sorted(self.states):
                if self._check_in(self.states[sid], limit):
                    self._in(self.states[sid], value)
            return
        if key == "every_controlled_state" and isinstance(country, Country):     # #829
            limit = next((v for k, _o, v in value if k == "limit"), [])
            for sid in sorted(self.states):
                state = self.states[sid]
                if state.controller == country.tag and self._check_in(state, limit):
                    self._in(state, value)
            return
        if key == "every_enemy_country" and isinstance(country, Country):
            for other in list(self.countries.values()):
                if other.tag in country.wars:
                    self._in(other, value)
            return
        if key == "llmb_test_op":                     # the fake ops' marker (see tests)
            self.ops_run.append((country.tag, int(float(value))))
            return
        self.unknown.append(f"effect {key}")

    def _expand(self, country: Country, text: str) -> str:
        def repl(m):
            token = m.group(1)
            if token.startswith("?"):
                value = self.get(country, token[1:])
                return str(int(value)) if value == int(value) else f"{value:g}"
            if token == "ROOT.GetTag":
                return (self.root or country).tag
            if token == "THIS.GetTag":
                return getattr(country, "tag", m.group(0))
            if token == "PREV.GetTag":
                return getattr(self._prev(), "tag", m.group(0))
            if isinstance(country, FakeState):
                if token == "THIS.GetID":
                    return str(country.id)
                if token == "THIS.Controller.GetTag":
                    return country.controller
                if token == "THIS.Owner.GetTag":
                    return country.owner
            if token == "GetDateText":
                return self.date()
            return m.group(0)
        return re.sub(r"\[([^\]]+)\]", repl, text)

    def _all(self, country: Country, nodes: list) -> bool:
        return all(self._trigger(country, k, op, v) for k, op, v in nodes)

    def _trigger(self, country: Country, key, op, value) -> bool:
        if key == "check_variable":
            (name, cmp, raw), = [n for n in value if n[0]]
            a, b = self.get(country, name), self._value(country, raw)
            return {"=": a == b, "<": a < b, ">": a > b, "<=": a <= b, ">=": a >= b}[cmp]
        if key == "NOT":
            return not any(self._trigger(country, k, o, v) for k, o, v in value)
        if key == "OR":
            return any(self._trigger(country, k, o, v) for k, o, v in value)
        if key == "AND":
            return self._all(country, value)
        if key == "tag":
            return getattr(country, "tag", None) == self._target(value)
        if key == "OWNER" and isinstance(country, FakeDivision):
            return self._check_in(self.countries.get(country.owner) or Country(country.owner), value)
        if key == "CONTROLLER" and isinstance(country, FakeState):
            held = self.countries.get(country.controller) or Country(country.controller)
            return self._check_in(held, value)
        if key in ("unit_strength", "unit_organization") and isinstance(country, FakeDivision):
            have = country.strength if key == "unit_strength" else country.org
            return {">": have > float(value), "<": have < float(value)}[op]
        if key == "days_since_last_strategic_bombing" and isinstance(country, FakeState):
            # #829: the state's dynamic value; a state never bombed is a long time ago
            have = float(country.dynamic.get(key, 9999.0))
            return {">": have > float(value), "<": have < float(value)}[op]
        if key == "is_controlled_by" and isinstance(country, FakeState):
            return country.controller == self._target(value)
        if key == "any_neighbor_state" and isinstance(country, FakeState):
            return any(self._check_in(self.states[n], value) for n in sorted(country.neighbors)
                       if n in self.states)
        if key == "any_state_division" and isinstance(country, FakeState):
            return any(self._check_in(d, value) for d in country.divisions)
        if key == "is_neighbor_of" and isinstance(country, Country):
            # a state THIS controls borders one the target controls (#700's war line)
            other = self._target(value)
            return any(s.controller == country.tag and any(
                self.states[n].controller == other for n in s.neighbors if n in self.states)
                for s in self.states.values())
        if key == "is_core_of" and isinstance(country, FakeState):
            return self._target(value) in country.cores
        if key == "is_fully_controlled_by" and isinstance(country, FakeState):
            target = country.controller if value == "CONTROLLER" else self._target(value)
            return country.controller == target and not country.contested
        if key == "is_in_faction_with":
            other = self.countries.get(self._target(value))
            return bool(other is not None and country.faction and country.faction == other.faction)
        if key == "has_capitulated":
            return country.capitulated == (value == "yes")
        if key == "has_variable":
            return value in country.vars
        if key == "has_country_flag":
            return value in country.flags
        if key == "is_ai":
            return country.is_ai == (value == "yes")
        if key == "always":
            return value == "yes"
        if key == "has_political_power":
            return {">": country.pp > float(value), "<": country.pp < float(value)}[op]
        if key == "has_war_support":                  # #1211: 0-1, as the game's
            held = country.stats.get("war_support", 0.0)
            return {">": held > float(value), "<": held < float(value)}[op]
        if key == "has_war":
            return bool(country.wars) == (value == "yes")
        if key == "has_war_with":
            return self._target(value) in country.wars
        if key == "has_completed_focus":
            return str(value) in country.focuses
        if key == "controls_state":
            return int(value) in country.controls
        if key == "exists":
            return (getattr(country, "tag", None) in self.countries) == (value == "yes")
        if key == "country_exists":
            return str(value) in self.countries
        if key == "has_idea":
            return str(value) in country.ideas
        if key == "has_character":                    # #1152: a recruited character
            return str(value) in country.characters
        if isinstance(value, list) and isinstance(country, Country) and str(key) in country.characters:
            # #1238: the character's scope, by its token; what the probe and the count ask there
            for k, _o, v in value:
                if k == "is_hired_as_advisor":
                    if (str(key) in country.hired) != (v == "yes"):
                        return False
                else:
                    self.unknown.append(f"character trigger {k}")
                    return False
            return True
        if key == "is_faction_leader":
            return country.faction_leader == (value == "yes")
        if key == "has_faction_goal":
            return str(value) in country.faction_goals
        if key == "has_completed_faction_goal":
            return str(value) in country.completed_faction_goals
        if key == "has_doctrine":
            return str(value) in country.doctrines
        if key in ("has_army_experience", "has_navy_experience", "has_air_experience"):
            held = country.xp[key.split("_")[1]]
            return {">": held > float(value), "<": held < float(value)}[op]
        if key == "original_tag":
            return country.tag == value
        if key == "count_triggers":
            amount = next(int(v) for k, _o, v in value if k == "amount")
            return sum(self._trigger(country, k, o, v) for k, o, v in value if k != "amount") >= amount
        if key == "llm_bridge_is_harness":
            return (not country.is_ai) or "llmb_harness" in country.flags
        if key in self.triggers and value == "yes":
            return self._all(country, self.triggers[key])
        self.unknown.append(f"trigger {key}")
        return False


def mod_texts(mod_dir: Path = MOD, extra: Iterable[str] = ()) -> list[str]:
    out = [(Path(mod_dir) / rel).read_text(encoding="utf-8-sig") for rel in FILES]
    # The hourly chain also calls the domain hooks (front, navy, air, spy, dlc: modgen.HOURLY_HOOKS)
    # the mod defines; their bodies are game effects this VM does not model, so each is an empty
    # effect here, and the mailbox's own effects stay checked for unknowns.
    from .modgen import defined_hooks

    out.append("\n".join(f"llm_bridge_{hook}_hourly = {{ }}" for hook in defined_hooks(mod_dir)))
    return out + list(extra)


class FakeGame:
    """The mod's mailbox and hourly chain running over FakeMemory, with a growing game.log.

    ``tags``: the harness countries. ``live``: whether the installed mailbox switch is on.
    Time: ``t`` is virtual wall time in seconds. ``rate``: game hours per second while not
    paused (None: the game moves only by :meth:`advance`). ``scan_s``: the virtual seconds one
    pass over every region takes (reads cost time in proportion to their size, and the game runs
    on meanwhile); ``scan_s_normal``: the same once the locate worker runs at normal priority
    (default: ``scan_s``). ``io_s``: the virtual seconds every read or write call costs.
    ``log_lag``: (low, high) seconds a line takes to reach the reader; with ``bursts`` the game
    also holds lines back and flushes them together. ``menu``: the process is up but no game is
    loaded yet (the main menu, then the loading screen): no mailbox nodes, no lines, no game
    time until :meth:`launch`. ``chatter``: the rest of the mod logs too, one dated
    ``LLMB|v5|state`` line per country per game hour (a real game logs thousands of them)."""

    def __init__(self, tags=("SOV",), *, seed: int = 1, live: bool = True,
                 extra_texts: Iterable[str] = (), decoys: bool = True, mod_dir: Path = MOD,
                 rate: float | None = None, scan_s: float = 0.0,
                 log_lag: tuple[float, float] | None = None, bursts: bool = False,
                 shared_arena: bool = False, io_s: float = 0.0, scan_s_normal: float | None = None,
                 menu: bool = False, chatter: bool = False):
        self.mem = FakeMemory(seed=seed)
        from . import modgen

        texts = mod_texts(mod_dir, extra_texts)
        self.vm = ScriptVM(self.mem, texts)
        self.vm.shared_arena = shared_arena
        self.vm.load(modgen.mailbox_config(live))
        self.vm.event("llmb_hour.1", "llm_bridge_hour_fire")
        for tag in tags:
            country = Country(tag, is_ai=True, flags={"llmb_harness"})
            self.vm.countries[tag] = country
            self.vm.new_arena(country)
        self.t = 0.0
        self.rate = rate
        self.paused = False
        self.in_menu = menu
        self.chatter = chatter
        self._carry = 0.0
        total = sum(size for _, size in self.mem.regions())
        self.per_byte = scan_s / total if scan_s else 0.0
        self.per_byte_normal = self.per_byte if scan_s_normal is None else scan_s_normal / total
        self.priorities: list[int] = []
        self.io_s = io_s
        self.mem.on_read = self._on_read
        self.mem.on_write = self._on_write
        self.log_lag = log_lag
        self.bursts = bursts
        self._stamped = 0
        self._release: list[float] = []
        self._log_pos = 0
        self.lrng = random.Random(seed * 7919 + 1)
        self.decoy_nodes: list[int] = []
        self.decommit_at: int | None = None           # read bytes after which a page goes away
        self.decommitted: list[int] = []
        if decoys:
            self._plant_decoys()
        if not menu:
            self.startup()
        self._stamp()

    # --- decoys --------------------------------------------------------------------------------

    def _plant_decoys(self) -> None:
        """What the live 12-18 game held besides the real nodes: thousands of name copies with
        garbage after them (aligned and not), and full-header copies far from any beacon,
        some of them beacons with a value inside a slot's range."""
        from . import modgen
        from .varnodes import CELL_NAMES

        rng = self.mem.rng
        noise = [i for i, (_, _, rw) in enumerate(self.mem.blocks) if rw][1:]
        names = [*CELL_NAMES, "llmb_mb_k", "llmb_mb_base", "llmb_mb_ok", "llmb_mb_dh"]
        span = header_size() + 8                     # 40 in the measured layout
        for name in names:
            raw = name.encode("ascii")
            for _ in range(120):
                base, data, _ = self.mem.blocks[rng.choice(noise)]
                off = rng.randrange(0, len(data) - 64)
                data[off:off + len(raw) + 1] = raw + b"\0"
            for _ in range(4):                       # full header, unaligned
                base, data, _ = self.mem.blocks[rng.choice(noise)]
                off = rng.randrange(0, (len(data) - 64) // 8) * 8 + rng.choice((1, 2, 4, 5))
                data[off:off + span] = node_bytes(name, rng.randrange(0, 50), SCALE, rng, base + off - 8)[8:]
            for _ in range(3):                       # full header, aligned, far from any beacon
                base, data, _ = self.mem.blocks[rng.choice(noise)]
                off = rng.randrange(0, (len(data) - 64) // 8) * 8
                data[off:off + span] = node_bytes(name, rng.randrange(0, 50), SCALE, rng, base + off - 8)[8:]
                self.decoy_nodes.append(base + off + span - 8)
        for tag in self.vm.countries:                # static beacons inside the slot's range
            b0 = modgen.BEACON_BASE + modgen.BEACON_SLOT * modgen.mb_slot(tag)
            for _ in range(2):
                base, data, _ = self.mem.blocks[rng.choice(noise)]
                off = rng.randrange(0, (len(data) - 64) // 8) * 8
                data[off:off + span] = node_bytes("llmb_mb_beacon", b0 + rng.randrange(1000), SCALE, rng,
                                                  base + off - 8)[8:]
                self.decoy_nodes.append(base + off + span - 8)

    # --- time ------------------------------------------------------------------------------------

    def set_priority(self, level: int) -> None:
        """The locate worker's thread priority (memchannel.Locator ``set_priority``): -1 below
        normal, 0 normal. At normal the scan reads at ``scan_s_normal``."""
        self.priorities.append(level)
        if level >= 0:
            self.per_byte = self.per_byte_normal

    def _on_write(self) -> None:
        if self.io_s:
            self.run(self.io_s)

    def _on_read(self, size: int) -> None:
        if self.per_byte or self.io_s:
            self.run(size * self.per_byte + self.io_s)
        if self.decommit_at is not None and self.mem.read_bytes >= self.decommit_at:
            self.decommit_at = None
            base, data, _ = self.mem.blocks[2]
            page = base + (len(data) // 2) - (len(data) // 2) % PAGE
            self.mem.holes.add(page)
            self.decommitted.append(page)

    def run(self, seconds: float) -> None:
        """Let ``seconds`` of wall time pass: the game advances at ``rate`` unless paused."""
        self.t += seconds
        if self.rate and not self.paused and not self.in_menu:
            self._carry += seconds * self.rate
            whole = int(self._carry)
            if whole:
                self._carry -= whole
                self.advance(whole)

    def advance(self, hours: int = 1) -> None:
        on_read, self.mem.on_read = self.mem.on_read, None
        on_write, self.mem.on_write = self.mem.on_write, None
        try:
            for _ in range(hours):
                self.vm.advance(1)
                if self.chatter:
                    for tag in self.vm.countries:
                        self.vm.log.append(f"[00:00:00][{self.vm.date()}]: LLMB|v5|state|tag={tag}|pp=1")
                if self.vm.hour % 24 == 0:
                    self.daily()
        finally:
            self.mem.on_read = on_read
            self.mem.on_write = on_write
        self._stamp()

    def _stamp(self) -> None:
        """Give each new log line the virtual time it reaches the reader."""
        prev = self._release[-1] if self._release else 0.0
        for _ in range(self._stamped, len(self.vm.log)):
            at = self.t
            if self.log_lag:
                lo, hi = self.log_lag
                at += self.lrng.uniform(lo, hi)
                if self.bursts and self.lrng.random() < 0.05:
                    at += hi                          # the game holds a batch back, then flushes
            prev = max(prev, at)                      # lines never overtake each other
            self._release.append(prev)
        self._stamped = len(self.vm.log)

    def clock(self) -> Callable[[], float]:
        return lambda: self.t

    def sleeper(self, hours_per_call: int | None = None) -> Callable[[float], None]:
        """A ``sleep`` for memchannel: with a rate, wall time passes and the game follows; without
        one, ``hours_per_call`` game hours pass per call (default 1) and the clock moves too."""
        def sleep(seconds: float) -> None:
            if self.rate:
                self.run(seconds)
            else:
                self.t += seconds
                if not self.paused and not self.in_menu:
                    self.advance(hours_per_call or 1)
        return sleep

    def new_lines(self) -> list[str]:
        """The lines that have reached the reader by now (game.log as LogFollower sees it)."""
        end = self._log_pos
        while end < len(self.vm.log) and self._release[end] <= self.t:
            end += 1
        out = self.vm.log[self._log_pos:end]
        self._log_pos = end
        return out

    # --- the game --------------------------------------------------------------------------------

    def startup(self) -> None:
        """on_startup for every harness country (new game or a load)."""
        for tag in self.vm.countries:
            self.vm.run(tag, "llm_bridge_mb_startup")
            self.vm.run(tag, "llm_bridge_hour_start")
        self._stamp()

    def launch(self) -> None:
        """Leave the menu: the game is loaded and on_startup runs (a new game)."""
        self.in_menu = False
        self.startup()

    def daily(self) -> None:
        for tag in self.vm.countries:
            self.vm.run(tag, "llm_bridge_hour_watchdog")

    def reload(self, *, keep_old: bool = False) -> None:
        """Save and load: every node is freed (its name overwritten, unless ``keep_old``: the
        old nodes then stay intact and frozen) and the variables come back at new addresses
        with the values they had. A load does not run on_startup (12-16 game.log)."""
        for country in self.vm.countries.values():
            values = {name: self.vm.get(country, name) for name in country.vars}
            if keep_old:
                country.vars = {}
                self.vm.new_arena(country)
            else:
                self.vm.free(country)
            for name, value in values.items():
                self.vm.set(country, name, value)

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def grow(self, tag: str, n: int) -> None:
        """Other mod code adds ``n`` new country variables (nodes; the old ones do not move)."""
        country = self.vm.countries[tag]
        for i in range(n):
            self.vm.set(country, f"llmb_x{len(country.vars)}_{i}", 1)

    def move(self, tag: str, *names: str, step: int = 0x30) -> dict[str, int]:
        """The game frees one variable's node and makes it again ``step`` bytes on, keeping its
        value (#1148: live in V1-A, GER's h and op and SOV's h each moved 48 bytes while every
        other cell stayed put). The old node's name is overwritten, as a freed node's is. A
        ``step`` that would land on another node goes to the arena's next free node instead.
        Returns each name's new value address."""
        country = self.vm.countries[tag]
        taken = {a for c in self.vm.countries.values() for a in c.vars.values()}
        span = NODE if LAYOUT is None else -(-(16 + header_size()) // 16) * 16
        out = {}
        for name in names:
            old = country.vars[name]
            raw = self.mem.peek(old, 8)
            self.mem.poke(old - header_size(), self.mem.rng.randbytes(16))
            new = old + step
            clash = any(abs(new - a) < span for a in taken if a != old)
            if clash:
                del country.vars[name]
                new = self.vm._insert(country, name)
            else:
                node = new - 8 - header_size()
                self.mem.poke(node, node_bytes(name, 0, self.vm.scale, self.mem.rng, node))
                country.vars[name] = new
            self.mem.poke(new, raw)
            taken.discard(old)
            taken.add(new)
            out[name] = new
        return out

    def cells(self, tag: str) -> dict[str, int]:
        from .varnodes import CELL_NAMES

        country = self.vm.countries[tag]
        return {name: country.vars[name] for name in CELL_NAMES}

    def value(self, tag: str, name: str) -> float:
        return self.vm.get(self.vm.countries[tag], name)
