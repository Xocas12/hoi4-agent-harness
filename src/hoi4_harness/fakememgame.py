"""A fake hoi4.exe for the live mailbox: process memory plus a small interpreter of the mod's
own generated script, so memchannel.py is tested against what the mod actually says.

* :class:`FakeMemory` is a ProcessMemory (regions, read, write) over bytearrays: one heap where
  country variables live, noise regions with planted decoys (static values inside the mailbox
  ranges, cells that wander inside them, a copy that lags one hour behind a register), and a
  read-only region that ``regions()`` does not offer (the real one skips non-RW pages too).
* :class:`ScriptVM` runs scripted effects parsed from the mod's files (modcontext.script.parse):
  set/add/subtract/multiply/modulo variables, if/else_if/else, check_variable, tag, NOT/OR/AND,
  has_variable, flags, log with ``[?var]`` and ``[THIS.GetTag]``, country_event with an hours
  delay (fired one hour early, as 1.20 does), for_loop_effect, and calls of other scripted
  effects. Every variable lives in FakeMemory in the chosen encoding, so a helper's write is
  what the script reads next hour.
* A country's variable map rehashes when it grows past a power of two: every variable moves and
  the old cells keep their last value, the nasty case for a scanner. ``reload()`` is a save and
  load: new addresses and on_startup again.

Unknown effects or triggers are recorded in ``vm.unknown`` (a test asserts none for the mailbox).
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from .memchannel import ENCODINGS, decode, encode
from .modcontext.script import parse

MOD = Path(__file__).resolve().parents[2] / "mod" / "llm_bridge"
FILES = ("common/scripted_effects/llm_bridge_mailbox.txt",
         "common/scripted_effects/llm_bridge_hourly.txt",
         "common/scripted_effects/llm_bridge_hourly_plan.txt",
         "common/scripted_effects/llm_bridge_mb_dispatch_tags.txt")
HEAP_BASE = 0x2_0000_0000


class FakeMemory:
    def __init__(self, seed: int = 1, heap_size: int = 1 << 20, noise_regions: int = 3,
                 noise_size: int = 1 << 20, pid: int = 4242):
        self.pid = pid
        self.image = "C:\\Games\\HOI4\\hoi4.exe"
        self.rng = random.Random(seed)
        self.blocks: list[tuple[int, bytearray, bool]] = []     # (base, data, readwrite)
        self.heap = bytearray(heap_size)
        self.blocks.append((HEAP_BASE, self.heap, True))
        for i in range(noise_regions):
            data = bytearray(self.rng.randbytes(noise_size))
            self.blocks.append((0x1_0000_0000 + i * 0x1000_0000, data, True))
        self.blocks.append((0x3_0000_0000, bytearray(noise_size), False))
        self.on_read: Callable[[int], None] | None = None
        self.reads = 0
        self.writes: list[tuple[int, bytes]] = []

    def regions(self) -> list[tuple[int, int]]:
        return [(base, len(data)) for base, data, rw in self.blocks if rw]

    def _find(self, address: int, size: int) -> tuple[bytearray, int]:
        for base, data, _ in self.blocks:
            if base <= address and address + size <= base + len(data):
                return data, address - base
        raise ValueError(f"no memory at {address:#x}")

    def read(self, address: int, size: int) -> bytes:
        self.reads += 1
        data, off = self._find(address, size)
        out = bytes(data[off:off + size])
        if self.on_read is not None:
            self.on_read(size)
        return out

    def write(self, address: int, data: bytes) -> None:
        block, off = self._find(address, len(data))
        block[off:off + len(data)] = data
        self.writes.append((address, bytes(data)))

    def plant(self, region: int, offset: int, value: float, encoding: str) -> int:
        base, data, _ = self.blocks[region]
        raw = encode(value, encoding)
        data[offset:offset + len(raw)] = raw
        return base + offset


@dataclass
class Country:
    tag: str
    is_ai: bool = True
    flags: set[str] = field(default_factory=set)
    vars: dict[str, int] = field(default_factory=dict)        # name -> address
    capacity: int = 16
    pp: float = 500.0


class ScriptVM:
    """Runs the mod's scripted effects for one or more countries over FakeMemory."""

    def __init__(self, mem: FakeMemory, encoding: str = "i32x1000", texts: Iterable[str] = (),
                 start_hour: int = 0, start_date: tuple[int, int, int] = (1941, 5, 1)):
        self.mem = mem
        self.encoding = encoding
        self.width = ENCODINGS[encoding][2]
        self.effects: dict[str, list] = {}
        self.triggers: dict[str, list] = {}
        for text in texts:
            self.load(text)
        self.hour = start_hour
        self.start = start_date
        self.log: list[str] = []
        self.unknown: list[str] = []
        self.queue: list[tuple[int, str, str]] = []           # (fire hour, tag, event id)
        self.events: dict[str, str] = {}                      # event id -> immediate effect name
        self.countries: dict[str, Country] = {}
        self._free = 64
        self.temps: dict[str, float] = {}
        self.rehashes = 0
        self.ops_run: list[tuple[str, int]] = []

    # --- loading ---------------------------------------------------------------------------

    def load(self, text: str, triggers: bool = False) -> None:
        for key, _, value in parse(text):
            if key and isinstance(value, list):
                (self.triggers if triggers else self.effects)[key] = value

    def event(self, event_id: str, effect: str) -> None:
        self.events[event_id] = effect

    # --- memory-backed variables -------------------------------------------------------------

    def _alloc(self, country: Country) -> int:
        for _ in range(1000):
            slot = self.mem.rng.randrange(64, len(self.mem.heap) // 16 - 1)
            address = HEAP_BASE + slot * 16
            if address not in {a for c in self.countries.values() for a in c.vars.values()}:
                return address
        raise RuntimeError("fake heap full")

    def _insert(self, country: Country, name: str) -> int:
        if len(country.vars) + 1 > country.capacity:
            country.capacity *= 2
            self.rehash(country)
        address = self._alloc(country)
        country.vars[name] = address
        self.mem.write(address, encode(0, self.encoding))
        self.mem.writes.pop()
        return address

    def rehash(self, country: Country) -> None:
        """Every variable moves; the old cells keep their last value (left behind)."""
        self.rehashes += 1
        for name, old in list(country.vars.items()):
            value = self.mem.read(old, self.width)
            self.mem.reads -= 1
            new = self._alloc(country)
            country.vars[name] = new
            self.mem.write(new, value)
            self.mem.writes.pop()

    def get(self, country: Country, name: str) -> float:
        if name in self.temps:
            return self.temps[name]
        address = country.vars.get(name)
        if address is None:
            return 0.0
        data, off = self.mem._find(address, self.width)
        return decode(bytes(data[off:off + self.width]), self.encoding)

    def set(self, country: Country, name: str, value: float, temp: bool = False) -> None:
        if temp:
            self.temps[name] = value
            return
        address = country.vars.get(name)
        if address is None:
            address = self._insert(country, name)
        data, off = self.mem._find(address, self.width)
        raw = encode(value, self.encoding)
        data[off:off + len(raw)] = raw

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
        self._call(country, effect)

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
                 "add_to_temp_variable": "+"}
        if key in arith:
            (name, _, raw), = [n for n in value if n[0]]
            temp = "temp" in key
            current = self.get(country, name)
            rhs = self._value(country, raw)
            new = {"=": rhs, "+": current + rhs, "-": current - rhs, "*": current * rhs,
                   "%": current % rhs if rhs else current}[arith[key]]
            self.set(country, name, new, temp=temp)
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
            country.pp += float(value)
            return
        if op == "=" and value == "yes" and key in self.effects:
            self._call(country, key)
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
            if token in ("THIS.GetTag", "ROOT.GetTag"):
                return country.tag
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
            return country.tag == value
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
    ``hours_per_mb``: game hours that pass per MB the helper reads (a slow scan at speed)."""

    def __init__(self, tags=("SOV",), *, encoding: str = "i32x1000", seed: int = 1, live: bool = True,
                 extra_texts: Iterable[str] = (), hours_per_mb: float = 0.0, decoys: bool = True,
                 mod_dir: Path = MOD):
        self.mem = FakeMemory(seed=seed)
        from . import modgen

        texts = mod_texts(mod_dir, extra_texts)
        self.vm = ScriptVM(self.mem, encoding, texts)
        self.vm.load(modgen.mailbox_config(live))
        self.vm.event("llmb_hour.1", "llm_bridge_hour_fire")
        for tag in tags:
            self.vm.countries[tag] = Country(tag, is_ai=True, flags={"llmb_harness"})
        self._carry = 0.0
        self.hours_per_mb = hours_per_mb
        self.mem.on_read = self._on_read if hours_per_mb else None
        self._log_pos = 0
        self.lagging: list[tuple[int, str, str]] = []           # (address, tag, register)
        self.wandering: list[int] = []
        if decoys:
            self._plant_decoys(tags, encoding)
        self.startup()

    def _plant_decoys(self, tags, encoding) -> None:
        from . import modgen

        rng = self.mem.rng
        width = ENCODINGS[encoding][2]
        for tag in tags:
            slot = modgen.mb_slot(tag)
            d0 = modgen.DISC_BASE + modgen.DISC_SLOT * slot
            b0 = modgen.BEACON_BASE + modgen.BEACON_SLOT * slot
            for region in (1, 2, 3):
                for _ in range(40):          # static values in every register's range
                    value = d0 + rng.randrange(modgen.DISC_STRIDE,
                                               modgen.DISC_STRIDE * len(modgen.MB_REGISTERS))
                    self.mem.plant(region, rng.randrange(0, (1 << 20) // width - 1) * width, value, encoding)
                for _ in range(10):
                    self.mem.plant(region, rng.randrange(0, (1 << 20) // width - 1) * width,
                                   b0 + rng.randrange(0, 1000), encoding)
                for _ in range(5):           # cells that wander inside the ranges every hour
                    self.wandering.append(self.mem.plant(
                        region, rng.randrange(0, (1 << 20) // width - 1) * width, d0 + 13, encoding))
            for register in ("llmb_mb_op", "llmb_mb_a3", "llmb_mb_spare", "llmb_mb_beacon"):
                address = self.mem.plant(2, rng.randrange(0, (1 << 20) // width - 1) * width, 0, encoding)
                self.lagging.append((address, tag, register))
        # the same values in the read-only region: never offered by regions()
        self.mem.plant(4, 64, modgen.DISC_BASE + 13, encoding)

    def _on_read(self, size: int) -> None:
        self._carry += size / (1 << 20) * self.hours_per_mb
        while self._carry >= 1:
            self._carry -= 1
            self.advance(1)

    def startup(self) -> None:
        """on_startup for every harness country (new game or a load)."""
        for tag in self.vm.countries:
            self.vm.run(tag, "llm_bridge_mb_startup")
            self.vm.run(tag, "llm_bridge_hour_start")

    def daily(self) -> None:
        for tag in self.vm.countries:
            self.vm.run(tag, "llm_bridge_hour_watchdog")

    def advance(self, hours: int = 1) -> None:
        from . import modgen

        for _ in range(hours):
            # the lagging copies hold what their register held an hour ago
            snapshot = [(a, self.vm.get(self.vm.countries[t], r)) for a, t, r in self.lagging]
            on_read, self.mem.on_read = self.mem.on_read, None
            self.vm.advance(1)
            if self.vm.hour % 24 == 0:
                self.daily()
            for address, value in snapshot:
                self.mem.write(address, encode(value, self.vm.encoding))
                self.mem.writes.pop()
            for address in self.wandering:
                tag = next(iter(self.vm.countries))
                d0 = modgen.DISC_BASE + modgen.DISC_SLOT * modgen.mb_slot(tag)
                value = d0 + self.mem.rng.randrange(modgen.DISC_STRIDE,
                                                    modgen.DISC_STRIDE * len(modgen.MB_REGISTERS))
                self.mem.write(address, encode(value, self.vm.encoding))
                self.mem.writes.pop()
            self.mem.on_read = on_read

    def new_lines(self) -> list[str]:
        out = self.vm.log[self._log_pos:]
        self._log_pos = len(self.vm.log)
        return out

    def reload(self) -> None:
        """Save and load: every variable at a new address, on_startup again."""
        for country in self.vm.countries.values():
            self.vm.rehash(country)
        self.startup()

    def grow(self, tag: str, n: int) -> None:
        """Other mod code adds ``n`` new country variables (may rehash the map)."""
        country = self.vm.countries[tag]
        for i in range(n):
            self.vm.set(country, f"llmb_other_{len(country.vars)}_{i}", 1)

    def sleeper(self, hours_per_call: int = 1) -> Callable[[float], None]:
        """A ``sleep`` for memchannel that lets ``hours_per_call`` game hours pass."""
        def sleep(_seconds: float) -> None:
            self.advance(hours_per_call)
        return sleep

    def clock(self) -> Callable[[], float]:
        """A clock in game hours (wall time stands still otherwise)."""
        return lambda: float(self.vm.hour)
