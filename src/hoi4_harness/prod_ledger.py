"""The production ledger: what each production order did, month by month, over the whole war (#570).

Rehearsal 8 (review 4.5): rifle stock sat at 0 from 1942-04 to 1944-09 while ``production_target``
orders were acked, and nothing showed whether factories moved. The ack says the mod set its
minimum; it does not say the lines changed, and neither the model nor the review could tell.

One :class:`Ledger` per LLM country, kept in ``<run>/<tag>/production_ledger.json``:

* **Orders.** Every ``production_target`` in ``deliver.jsonl`` (the plan's rules and the decision
  desk both deliver through it): the target, its family, the factories asked for, who gave it,
  the route (the mod's minimum; the command route's line edits as ``decisions.jsonl`` reports
  them, #536/#551) and the ack: the game date of the mod's ``mb|ack ... op=21`` line, paired with
  the ``dequeued`` row by its arguments. An order that never reached the game says why (the
  ``plan`` channel's reason, or "never acked").
* **Months, from the log.** The mod's weekly ``equip`` lines (stockpile, equipment in the army,
  what the army needs) and ``res`` lines (production, use, trade, net). The newest of each when a
  month begins is that month's sample; fill is army against need.
* **Months, from the save.** Each text save read: the military and naval lines per family
  (factories requested and active, the best priority, output a day = the line's IC speed over
  one unit's cost) and each line's resource shortfall (``resources`` entries with ``need`` above 0).
* **Verdicts.** Each delivered order against the saves from its ack until the next order on the
  same family: **met** (a save shows at least that many factories active on the family's lines,
  and how many days after the ack), **partly** (more active than before it, fewer than asked),
  **not met**, or **not judged** when no save was read in its window. Active, not requested,
  factories count: in rehearsal 9's 1941-11-01 save the anti-air line asked for 23 and ran 1.

The surfaces: ``views/production.md`` in the model's tree (:meth:`Ledger.page`, kept short), the
debrief's "Production over the war" section (:meth:`Ledger.section`), and alerts on thresholds
the model sets itself with the ``production_watch`` tool (a family's fill below N percent; an
order not in effect N days after its ack). The harness sets no threshold: with none set nothing
alerts.

``hoi4-harness production-ledger`` builds the same ledger after the fact from a session folder,
a game.log and any saves (:func:`build`).
"""

from __future__ import annotations

import bisect
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from . import alerts as alerts_mod
from . import game_calendar
from .actions.registry import ToolSpec

LEDGER_FILE = "production_ledger.json"
VIEW_FILE = "views/production.md"
SECTION = "## Production over the war"
#: The page's limits: the model reads it in a turn, so it stays short.
PAGE_ORDERS = 12
PAGE_FAMILIES = 16
PAGE_SHORT = 6
#: Stock at or under this counts as empty (the mod logs -1.87 for a drained stockpile).
EMPTY = 1.0
#: Seconds between looks for a new save while the game runs.
SAVE_POLL_S = 60.0
#: Seconds between looks while the newest save is one the sight's watch has not read yet (#973):
#: a look is a few file heads and no read, and the watch reads a save within seconds of it.
WATCH_POLL_S = 5.0
#: How long a save is left to the watch before the ledger reads it itself (a watch that cannot
#: read it, or that has stopped), counted from when the ledger first saw it.
WATCH_WAIT_S = 180.0
#: Saves waited for at most (the game overwrites its autosave once a game month).
WAITING_KEPT = 8
#: A log date this many days before the newest one read is a save loaded: later months are dropped.
RELOAD_DAYS = 1
#: Notes kept per order (route reports, carried late, waits).
NOTES_KEPT = 4
#: How far an op 21 ack may be from the post it answers, in game days: before it (row dates come
#: from the timeline, which trailed the game by up to 69 days in rehearsal 8, #493) and after it.
ACK_BEFORE = 75
ACK_AFTER = 120
#: The mod's live production target op (baked live channel, op 21: family index, factories).
TARGET_OP = "21"

_DATE = re.compile(r"^\[[^\]]*\]\[(\d{4})\.(\d{1,2})\.(\d{1,2})")

#: Order words and save kinds that name the same family as the log's ``a=`` archetypes.
ALIASES = {
    "medium_tank": "medium_tank_chassis", "light_tank": "light_tank_chassis",
    "heavy_tank": "heavy_tank_chassis", "modern_tank": "modern_tank_chassis",
    "rifles": "infantry_equipment", "infantry": "infantry_equipment",
    # planes: the airframe (and pre-1.12 equipment) names the role a target uses
    "small_plane_airframe": "fighter", "small_plane_cas_airframe": "cas",
    "small_plane_naval_bomber_airframe": "naval_bomber", "small_plane_suicide_airframe": "suicide",
    "medium_plane_airframe": "tactical_bomber", "medium_plane_fighter_airframe": "heavy_fighter",
    "medium_plane_scout_plane_airframe": "scout_plane", "large_plane_airframe": "strategic_bomber",
    "large_plane_maritime_patrol_plane_airframe": "maritime_patrol_plane",
    "cv_small_plane_airframe": "cv_fighter", "cv_small_plane_cas_airframe": "cv_cas",
    "cv_small_plane_naval_bomber_airframe": "cv_naval_bomber",
    "cv_small_plane_suicide_airframe": "cv_suicide",
    "fighter_equipment": "fighter", "cv_fighter_equipment": "cv_fighter", "cas_equipment": "cas",
    "cv_cas_equipment": "cv_cas", "nav_bomber_equipment": "naval_bomber",
    "cv_nav_bomber_equipment": "cv_naval_bomber", "tac_bomber_equipment": "tactical_bomber",
    "strat_bomber_equipment": "strategic_bomber", "heavy_fighter_equipment": "heavy_fighter",
    "jet_fighter_equipment": "fighter", "scout_plane_equipment": "scout_plane",
    # ships: the hulls a role target covers
    "convoy": "convoy", "ship_hull_submarine": "submarine", "ship_hull_light": "screen_ship",
    "ship_hull_heavy": "capital_ship", "ship_hull_carrier": "carrier",
    "destroyer": "screen_ship", "destroyers": "screen_ship", "screens": "screen_ship",
    "battleship": "capital_ship", "battleships": "capital_ship", "capital_ships": "capital_ship",
    "fighters": "fighter", "close_air_support": "cas", "naval_bombers": "naval_bomber",
    "tactical_bombers": "tactical_bomber", "strategic_bombers": "strategic_bomber",
    "heavy_fighters": "heavy_fighter", "interceptors": "interceptor",
}
#: How a family reads in the page and the debrief.
LABELS = {"infantry_equipment": "infantry equipment (rifles)", "support_equipment": "support equipment",
          "artillery_equipment": "artillery", "anti_tank_equipment": "anti-tank",
          "anti_air_equipment": "anti-air", "motorized_equipment": "motorized (trucks)",
          "mechanized_equipment": "mechanized", "armored_car_equipment": "armored cars",
          "light_tank_chassis": "light tanks", "medium_tank_chassis": "medium tanks",
          "heavy_tank_chassis": "heavy tanks", "modern_tank_chassis": "modern tanks",
          "train_equipment": "trains"}


def family(name) -> str:
    """The family an order, a save line's equipment or a log line names, as one key: the log's
    archetype for land equipment (``medium_tank_chassis``), the role for planes, convoys and the
    ship hulls a role covers (``fighter``, ``convoy``, ``submarine``)."""
    low = str(name or "").strip().lower()
    if low in ALIASES:
        return ALIASES[low]
    base = re.sub(r"_\d+$", "", low)
    return ALIASES.get(base, base)


def label(fam: str) -> str:
    return LABELS.get(fam, fam.replace("_", " "))


def iso(day: str) -> str:
    """``1941.11.1.3`` or ``1941-11-01`` as ``1941-11-01``; '' when it is not a date."""
    parts = re.findall(r"\d+", str(day or ""))
    if len(parts) < 3:
        return ""
    return f"{int(parts[0]):04d}-{int(parts[1]):02d}-{int(parts[2]):02d}"


def days(a: str, b: str) -> int | None:
    """Days from ISO ``a`` to ISO ``b``."""
    try:
        return game_calendar.days_between(a[:10], b[:10])
    except (TypeError, ValueError):
        return None


def _fields(line: str) -> dict[str, str]:
    body = line.split("LLMB|", 1)[-1].rstrip()
    out = {}
    for part in body.split("|"):
        key, sep, value = part.partition("=")
        if sep:
            out[key] = value
    return out


def _num(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _pct(army: float, need: float) -> float | None:
    return None if need <= 0 else max(0.0, min(100.0, 100.0 * army / need))


# --- the save ------------------------------------------------------------------------------------


def lines_from(industry) -> dict:
    """``{family: {lines, requested, active, priority, output, short, designs}}`` and the totals,
    from an industry_save.Industry: what the production screen shows, per family."""
    from . import industry_save as save

    fams: dict[str, dict] = {}
    totals = {"military": [0, 0], "naval": [0, 0]}
    for key, body in industry.production or []:
        if key not in ("military_lines", "naval_lines") or not isinstance(body, list):
            continue
        design = save.ref(save.get(body, "equipment_variant_index")) or ""
        kind, name, _creator = industry.designs.get(design, ("", "", ""))
        fam = family(kind) if kind else f"design #{design or '?'}"
        active = int(save.num(save.get(body, "active_factories")))
        requested = int(save.num(save.get(body, "requested_factories")))
        speed, cost = save.num(save.get(body, "speed")), save.num(save.get(body, "cost"))
        row = fams.setdefault(fam, {"lines": 0, "requested": 0, "active": 0, "priority": None,
                                    "output": 0.0, "short": {}, "designs": []})
        row["lines"] += 1
        row["requested"] += requested
        row["active"] += active
        priority = int(save.num(save.get(body, "priority"), -1))
        if priority >= 0 and (row["priority"] is None or priority < row["priority"]):
            row["priority"] = priority
        if active and cost > 0:
            row["output"] = round(row["output"] + speed / cost, 2)
        for _k, entry in save.get(body, "resources") or []:
            if isinstance(entry, list) and save.num(save.get(entry, "need")) > 0:
                res = str(save.get(entry, "resource", "?"))
                row["short"][res] = round(row["short"].get(res, 0.0) + save.num(save.get(entry, "need")), 2)
        shown = name or kind
        if shown and shown not in row["designs"]:
            row["designs"].append(shown)
        side = totals["military" if key == "military_lines" else "naval"]
        side[0] += active
        side[1] += requested
    return {"families": fams,
            "totals": {k: {"active": v[0], "requested": v[1]} for k, v in totals.items()}}


def watched(sight, tag: str) -> tuple | None:
    """What a ledger of ``tag`` takes from the sight's watch in place of its own read of the
    save (#973): ``(key, read)``. ``key`` names the file version the watch's save is, as
    ``(path, mtime, size)``, and is None while the watch holds none or is in the middle of a
    read. ``read()`` is the industry of ``tag`` in that save, the very one the country's own
    line was made from in the watch's pass (industry_save.from_context), or None for a save
    the ledger's own read leaves (not text, or not whole by prodcmd.whole).

    None when the sight has no watch reading the save folder for this country: the ledger
    then reads the newest save itself, as it always did.

    The ledger's own read decoded the file a second time and parsed three of its blocks whole
    on a text with no index: 3.8 s of the responder's CPU for a 1941 save, for every save."""
    watch = getattr(sight, "watch", None)
    context = getattr(watch, "context", None)
    if context is None or not getattr(watch, "polling", False):
        return None
    if str(getattr(watch, "me", "") or "").upper() != str(tag).upper():
        return None
    seen = getattr(watch, "save_key", None)
    ctx = context()
    key = getattr(ctx, "save_key", None)
    # the key of the bytes the context reads is set before the pass publishes the save: until
    # the two agree the watch is still reading it, and its industry is the pass's to read
    if not seen or not key or tuple(key) != tuple(seen) or not getattr(ctx, "save_path", None):
        return None, None

    def read():
        from . import industry_save
        from .prodcmd import whole

        text = ctx.text()
        if not text.startswith("HOI4txt") or not whole(text):
            return None
        return industry_save.from_context(ctx)

    return tuple(key), read


def newest_save(sight, game_date: str | None) -> Path | None:
    """The newest text save of this campaign (world.newest_save) in the sight's save folder."""
    folder = getattr(getattr(sight, "watch", None), "save_dir", None)
    if folder is None:
        return None
    from . import world

    return world.newest_save(Path(folder), game_date)


# --- the tool -------------------------------------------------------------------------------------

WATCH_TOOL = ToolSpec(
    "production_watch",
    "Set your own production alerts; the harness sets none, so with none set nothing about "
    "production wakes you. family + fill_below: wake you when that family's fill (equipment in "
    "the army against what it needs, from the weekly log) falls below this percent, checked each "
    "month. order_days: wake you when a production order has not taken effect (a save does not "
    "show at least the factories you asked for active on the family's lines) this many game days "
    "after the game acked it. clear: true with a family drops its fill alert; clear: true alone "
    "drops the order-day limit. The ledger itself (families, lines, orders and whether each took "
    "effect, shortages) is views/production.md.",
    {"type": "object",
     "properties": {"family": {"type": "string",
                               "description": "an equipment family or role as in production_target "
                                              "(infantry_equipment, support_equipment, medium_tank_chassis, "
                                              "fighter, ...)"},
                    "fill_below": {"type": "integer", "minimum": 1, "maximum": 100},
                    "order_days": {"type": "integer", "minimum": 1, "maximum": 730},
                    "clear": {"type": "boolean"}},
     "required": [],
     "additionalProperties": False})


# --- the ledger -----------------------------------------------------------------------------------


class Ledger:
    """One country's production record. ``feed(lines)`` takes game.log lines and returns the
    alerts they raise; ``read_orders()`` tails the session's deliver.jsonl and decisions.jsonl;
    ``observe(industry)`` takes a save; ``poll()`` looks for a new save (``save_fn``) on a thread.
    ``held_fn`` (:func:`watched`) is the save the sight's watch has read: with one, the ledger
    takes that read and makes none of its own (#973).
    Every public call takes the lock; the file is written after each change of substance."""

    def __init__(self, tag: str, run_dir: Path | None = None, *, tree_dir: Path | None = None,
                 save_fn: Callable[[], Path | None] | None = None, log=None,
                 clock: Callable[[], float] | None = time.time, persist: bool = True,
                 held_fn: Callable[[], tuple | None] | None = None):
        self.tag = tag.upper()
        self.run_dir = Path(run_dir) if run_dir else None
        self.tree_dir = Path(tree_dir) if tree_dir else None
        self.save_fn = save_fn
        self.held_fn = held_fn
        self._log = log or (lambda message: None)
        self.clock = clock
        self.persist = persist and self.run_dir is not None
        self.lock = threading.RLock()
        self.date = ""
        #: "YYYY-MM" -> {"date", "stock": {fam: {stock, army, need}}, "res": {r: {...}},
        #: "save": {"date", "families", "totals"} or absent}
        self.months: dict[str, dict] = {}
        self.stock: dict[str, dict] = {}       # newest equip line per family
        self.res: dict[str, dict] = {}         # newest res line per resource
        self.orders: list[dict] = []
        self.watch: dict = {"fill_below": {}, "order_days": None}
        self.alerted: dict[str, str] = {}
        self.offsets: dict[str, int] = {}
        self.acks: list[dict] = []             # op 21 acks no order has claimed yet
        self.stamps: list[tuple[float, str]] = []   # (wall ts, game date): dates for rows with ts only
        self._save_key = None
        self._save_at = float("-inf")
        #: file version -> when poll first saw it as the newest, for the ones left to the watch
        self._waiting: dict[tuple, float] = {}
        self._save_thread: threading.Thread | None = None
        self._ready: list[alerts_mod.Alert] = []
        #: rule id -> the production targets the launch plan baked into it (:meth:`launch`)
        self.baked: dict[str, list[dict]] = {}
        self._dirty = True
        self._load()

    # --- the file ---------------------------------------------------------------------------------

    def _path(self) -> Path | None:
        return self.run_dir / LEDGER_FILE if self.run_dir else None

    def _load(self) -> None:
        path = self._path()
        if path is None or not path.exists():
            return
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get("tag", self.tag) != self.tag:
            return
        self.date = str(raw.get("date") or "")
        self.months = dict(raw.get("months") or {})
        self.stock = dict(raw.get("stock") or {})
        self.res = dict(raw.get("res") or {})
        self.orders = list(raw.get("orders") or [])
        self.watch = {"fill_below": dict((raw.get("watch") or {}).get("fill_below") or {}),
                      "order_days": (raw.get("watch") or {}).get("order_days")}
        self.alerted = dict(raw.get("alerted") or {})
        self.offsets = dict(raw.get("offsets") or {})
        self.acks = list(raw.get("acks") or [])
        self.stamps = [tuple(s) for s in raw.get("stamps") or []][-2000:]

    def save(self) -> None:
        self._dirty = True
        path = self._path()
        if not self.persist or path is None:
            return
        raw = {"tag": self.tag, "date": self.date, "months": self.months, "stock": self.stock,
               "res": self.res, "orders": self.orders, "watch": self.watch, "alerted": self.alerted,
               "offsets": self.offsets, "acks": self.acks[-200:], "stamps": self.stamps[-2000:]}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(raw, ensure_ascii=False, default=str), encoding="utf-8")
            os.replace(tmp, path)
        except OSError as exc:
            self._log(f"production ledger {self.tag}: not saved: {exc}")

    def launch(self, plan: dict | None) -> None:
        """The plan the game was launched with: its rules' production targets are in the strategy
        files, not the live channel, so they become orders when the mod logs the rule done."""
        baked: dict[str, list[dict]] = {}
        for rule in (plan or {}).get("rules") or []:
            if not isinstance(rule, dict) or not rule.get("id"):
                continue
            for action in rule.get("do") or []:
                if isinstance(action, dict) and action.get("name") == "production_target":
                    baked.setdefault(str(rule["id"]), []).append(dict(action.get("arguments") or {}))
        with self.lock:
            self.baked = baked

    def _baked_done(self, rule: str) -> None:
        for args in self.baked.get(rule, []):
            same = json.dumps(args, sort_keys=True)
            if self._find(lambda o, same=same: o.get("_key") == same and o.get("ack") == self.date
                          and o.get("rule") == rule):
                continue                    # the same rule logged twice on one day
            order = self._new({"rule": rule, "channel": "baked"}, args)
            order.update({"_key": same, "ack": self.date, "ack_ok": True, "sent": self.date,
                          "source": f"launch plan rule {rule}",
                          "route": "mod order baked into the launch plan's strategy file"})

    # --- the log ----------------------------------------------------------------------------------

    def feed(self, lines: Iterable[str]) -> list[alerts_mod.Alert]:
        """Game.log lines: dates, the equip and res lines, the op 21 acks. The alerts they raise
        (a family's fill under the model's threshold when a month begins)."""
        out: list[alerts_mod.Alert] = []
        changed = False
        with self.lock:
            for line in lines:
                if "LLMB|" not in line:
                    continue
                m = _DATE.match(line)
                if m:
                    day = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
                    if day != self.date:
                        if self.date and (days(day, self.date) or 0) > RELOAD_DAYS:
                            self._rewind(day)
                            changed = True
                        elif self.date and day[:7] != self.date[:7]:
                            out += self._close_month(day)
                            changed = True
                        self.date = day
                        if self.clock is not None:
                            self.stamps.append((round(self.clock(), 1), day))
                if f"tag={self.tag}|" not in line:
                    continue
                if "|equip|" in line:
                    f = _fields(line)
                    fam = family(f.get("a"))
                    self.stock[fam] = {"stock": _num(f.get("stock")), "army": _num(f.get("army")),
                                       "need": _num(f.get("need")), "date": self.date}
                elif "|res|" in line:
                    f = _fields(line)
                    self.res[str(f.get("r"))] = {k: _num(f.get(k)) for k in
                                                 ("prod", "cons", "imp", "exp", "net")} | {"date": self.date}
                elif "|plan|" in line and line.rstrip().endswith("|done") and self.baked:
                    rule = _fields(line).get("rule")
                    if rule in self.baked:
                        self._baked_done(rule)
                        changed = True
                elif "|mb|ack|" in line:
                    f = _fields(line)
                    if f.get("op") == TARGET_OP:
                        self._ack({"a0": f.get("a0"), "a1": f.get("a1"), "date": self.date,
                                   "ok": f.get("ok") == "1", "seq": f.get("seq")})
                        changed = True
            if changed:             # a month closed, a reload, an ack: one write per batch
                self.save()
        return out

    def _rewind(self, day: str) -> None:
        """An earlier save was loaded: the months after its day are another timeline."""
        key = day[:7]
        for month in [m for m in self.months if m > key]:
            del self.months[month]
        if key in self.months and self.months[key].get("date", "") > day:
            del self.months[key]
        self.stock = {k: v for k, v in self.stock.items() if v.get("date", "") <= day}
        self.alerted = {k: v for k, v in self.alerted.items() if v <= day}
        self.res = {k: v for k, v in self.res.items() if v.get("date", "") <= day}
        self._save_key = None
        self._waiting = {}

    def _close_month(self, day: str) -> list[alerts_mod.Alert]:
        """A month begins: the newest equip and res lines are its sample; the fill thresholds
        the model set are checked against it."""
        key = day[:7]
        if not self.stock and not self.res:
            return []                       # no equip or res line yet: nothing to sample
        month = self.months.setdefault(key, {})
        month["date"] = day
        month["stock"] = {k: {x: v[x] for x in ("stock", "army", "need")} for k, v in self.stock.items()}
        month["res"] = {k: {x: v[x] for x in ("prod", "cons", "imp", "exp", "net")}
                        for k, v in self.res.items()}
        return self._fill_alerts(key)

    def _fill_alerts(self, key: str) -> list[alerts_mod.Alert]:
        out = []
        for fam, below in (self.watch.get("fill_below") or {}).items():
            row = (self.months.get(key) or {}).get("stock", {}).get(fam) or self.stock.get(fam)
            if not row:
                continue
            fill = _pct(row["army"], row["need"])
            if fill is None or fill >= below:
                continue
            ident = f"production|fill|{self.tag}|{fam}|{key}"
            if ident in self.alerted:
                continue
            self.alerted[ident] = self.date
            stock = "empty" if row["stock"] <= EMPTY else f"{row['stock']:.0f} in stock"
            out.append(alerts_mod.Alert(
                "production", alerts_mod.WAKE, self.tag,
                f"{label(fam)} fill is {fill:.0f}%, under the {below}% you set "
                f"({row['army']:.0f} in the army of {row['need']:.0f} needed, {stock})",
                self.date, ident))
        return out

    # --- orders -----------------------------------------------------------------------------------

    def _tail(self, name: str) -> list[dict]:
        if self.run_dir is None:
            return []
        path = self.run_dir / name
        try:
            size = path.stat().st_size
        except OSError:
            return []
        start = self.offsets.get(name, 0)
        if size < start:
            start = 0                       # a new file: read from the top
        if size == start:
            return []
        with path.open("rb") as handle:
            handle.seek(start)
            data = handle.read()
        end = data.rfind(b"\n") + 1         # a row still being written waits for the next read
        self.offsets[name] = start + end
        rows = []
        for raw in data[:end].splitlines():
            try:
                row = json.loads(raw)
            except ValueError:
                continue
            if isinstance(row, dict):
                rows.append(row)
        return rows

    def read_orders(self) -> int:
        """New rows of the session's timeline, decisions and deliveries; how many orders changed."""
        with self.lock:
            for row in self._tail("timeline.jsonl"):
                if row.get("ts") and row.get("date"):
                    self.stamps.append((float(row["ts"]), iso(row["date"])))
            desk = []
            for row in self._tail("decisions.jsonl"):
                if row.get("t") and row.get("date"):
                    self.stamps.append((float(row["t"]), iso(row["date"])))
                if row.get("kind") == "production":
                    desk.append(row)
            self.stamps.sort()
            if self.persist and len(self.stamps) > 4000:     # a rebuild keeps every one
                self.stamps = self.stamps[-2000:]
            n = 0
            for row in self._tail("deliver.jsonl"):
                n += self._deliver_row(row)
            for row in desk:
                n += self._desk_row(row)
            if n:
                self.save()
            return n

    def _date_at(self, ts) -> str:
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            return self.date
        if not self.stamps:
            return self.date
        i = bisect.bisect_right(self.stamps, (ts, "\uffff")) - 1
        if i < 0:
            return ""                       # older than every stamp: not known
        return self.stamps[i][1] or self.date

    def _find(self, pred) -> dict | None:
        for order in self.orders:
            if pred(order):
                return order
        return None

    def _new(self, row: dict, args: dict) -> dict:
        order = {"id": len(self.orders) + 1, "ts": row.get("ts"), "sent": self._date_at(row.get("ts")),
                 "equipment": str(args.get("equipment") or "?"),
                 "family": family(args.get("equipment")),
                 "factories": 0 if args.get("clear") else int(_num(args.get("factories"))),
                 "clear": bool(args.get("clear")), "rule": row.get("rule") or None,
                 "source": f"plan rule {row['rule']}" if row.get("rule") else "plan or chat",
                 "item": row.get("item"), "channel": row.get("channel"), "args": None,
                 "ack": None, "why": "", "route": "mod order (the AI's minimum on the family)",
                 "notes": []}
        self.orders.append(order)
        return order

    def _deliver_row(self, row: dict) -> int:
        order_json = row.get("order") if isinstance(row.get("order"), dict) else {}
        if order_json.get("name") != "production_target":
            return 0
        args = order_json.get("arguments") or {}
        channel, item = row.get("channel"), row.get("item")
        same = json.dumps(args, sort_keys=True)
        found = self._find(lambda o: item and o.get("item") == item) if item else None
        if channel in ("live", "plan") and found is None:
            # the closing row has no item: the order dequeued last with the same arguments (the
            # one just posted), else the oldest still queued one
            dequeued = [o for o in self.orders if o.get("channel") == "dequeued" and o.get("_key") == same]
            found = dequeued[-1] if dequeued else self._find(
                lambda o: o.get("channel") == "queued" and o.get("_key") == same)
        if found is None:
            found = self._new(row, args)
            found["_key"] = same
        if row.get("rule") and not found.get("rule"):
            found["rule"], found["source"] = row["rule"], f"plan rule {row['rule']}"
        if channel == "dequeued" and str(row.get("op")) == TARGET_OP and row.get("args"):
            found["args"] = [str(int(_num(a))) for a in list(row["args"])[:2]]
            found["posted"] = self._date_at(row.get("ts")) or found.get("sent") or ""
            self._pair(found)
        if row.get("why"):
            found["why"] = str(row["why"])
        if channel == "live" and not row.get("ok", True):
            channel = "refused"
        if channel != "dequeued" or found.get("channel") in (None, "queued"):
            found["channel"] = channel
        return 1

    @staticmethod
    def _gap(order: dict, ack: dict) -> int | None:
        """Days from the order's post to the ack when the ack can be its own, else None: no more
        than ACK_BEFORE days before the post (the dates rows get from the timeline trail the game,
        #493) and ACK_AFTER after it. An order whose post date is not known takes any."""
        posted = order.get("posted") or order.get("sent") or ""
        if not posted:
            return 0
        gap = days(posted, ack["date"])
        if gap is None or gap < -ACK_BEFORE or gap > ACK_AFTER:
            return None
        return gap

    def _ack(self, ack: dict) -> None:
        best = None
        for order in self.orders:
            if order.get("args") == [ack["a0"], ack["a1"]] and order.get("ack") is None:
                gap = self._gap(order, ack)
                if gap is not None and (best is None or abs(gap) < best[0]):
                    best = (abs(gap), order)
        if best is not None:
            best[1]["ack"], best[1]["ack_ok"] = ack["date"], ack["ok"]
            return
        self.acks = [a for a in self.acks if (days(a["date"], ack["date"]) or 0) <= ACK_AFTER] + [ack]

    def _pair(self, order: dict) -> None:
        best = None
        for n, ack in enumerate(self.acks):
            if [ack["a0"], ack["a1"]] == order["args"]:
                gap = self._gap(order, ack)
                if gap is not None and (best is None or abs(gap) < best[0]):
                    best = (abs(gap), n)
        if best is not None:
            ack = self.acks.pop(best[1])
            order["ack"], order["ack_ok"] = ack["date"], ack["ok"]

    def _desk_row(self, row: dict) -> int:
        """The decision desk's production rows: who gave the order, and what the command route
        did on the lines (#536), carried late, waited or gave up (#544)."""
        what, text = row.get("what"), str(row.get("text") or "")
        if what == "delivered":
            args = ((row.get("order") or {}).get("arguments")) or {}
            same = json.dumps(args, sort_keys=True)
            t = _num(row.get("t"))
            best = None
            for order in self.orders:
                if order.get("_key") == same and order.get("source") != "decision desk":
                    gap = abs(_num(order.get("ts")) - t)
                    if gap <= 5 and (best is None or gap < best[0]):
                        best = (gap, order)
            if best is None:
                return 0
            order = best[1]
            order["source"] = "decision desk"
            if "on the lines:" in text:
                order["route"] = "mod order + command route: " + text.split("on the lines:", 1)[1].strip()
            elif "the lines were not edited:" in text:
                why = text.split("the lines were not edited:", 1)[1].strip().rstrip(")")
                order["route"] = "mod order only (the command route did not edit the lines: " + why + ")"
            return 1
        if what in ("carried late", "waits", "given up", "failed"):
            m = re.match(r"\s*([A-Za-z0-9_]+)\s*->\s*(\d+)", text)
            if not m:
                return 0
            fam, want = family(m.group(1)), int(m.group(2))
            for order in reversed(self.orders):
                if order["family"] == fam and order["factories"] == want:
                    note = f"{iso(row.get('date')) or '?'}: {what}: {text}"
                    if note not in order["notes"]:
                        order["notes"] = (order["notes"] + [note])[-NOTES_KEPT:]
                    if what == "carried late":
                        order["route"] = "mod order + command route (carried late): " + text
                    return 1
        return 0

    # --- saves ------------------------------------------------------------------------------------

    def observe(self, industry) -> list[alerts_mod.Alert]:
        """A save's lines: kept under its month (a later save of the same month replaces it). The
        order-day alerts are checked against it."""
        day = iso(getattr(industry, "date", ""))
        if not day or industry.production is None:
            return []
        snap = lines_from(industry)
        with self.lock:
            month = self.months.setdefault(day[:7], {"date": day})
            if (month.get("save") or {}).get("date", "") > day:
                return []                   # an older save of the month (the one a load came from)
            if self.date and (days(day, self.date) or 0) < -45:
                return []                   # a save of a timeline the log has left (a reload since)
            month["save"] = {"date": day, **snap}
            out = self._order_alerts(day)
            self.save()
        return out

    def observe_file(self, path: Path) -> list[alerts_mod.Alert]:
        from . import heavy, industry_save
        from .adapters import savegame as sg
        from .prodcmd import whole

        # #1553: one heavy job of the process at a time, and the text every reader of this
        # save shares, read through a shared handle (#1554)
        with heavy.turn(f"{self.tag}'s production ledger's read of a save"):
            text = sg.opened_text(Path(path))
            if not text.startswith("HOI4txt") or not whole(text):
                return []
            industry = industry_save.read(text, self.tag)
        return self.observe(industry)

    def _held(self) -> tuple | None:
        if self.held_fn is None:
            return None
        try:
            return self.held_fn()
        except Exception:  # noqa: BLE001 - a sight that cannot say: the save is read here
            return None

    def poll(self) -> list[alerts_mod.Alert]:
        """Look for a new save at most every SAVE_POLL_S; a new one is read on a thread (a 70 MB
        save takes seconds). The alerts of a read that finished since the last poll.

        With a watch reading the save folder for this country (``held_fn``, #973) the save is
        not read here: the watch reads every save, and the ledger takes the industry its pass
        read. Which save is still ``save_fn``'s to say. One the watch has not read yet is
        looked for again WATCH_POLL_S later; it is read here only when the watch has still not
        read it WATCH_WAIT_S after the ledger first saw it. A watch that is a save behind at
        every look still gives the ledger each save it looked for, one look late."""
        with self.lock:
            out, self._ready = self._ready, []
        if self.save_fn is None or self.clock is None:
            return out
        now = time.monotonic()
        every = WATCH_POLL_S if self._waiting else SAVE_POLL_S
        if now - self._save_at < every or (self._save_thread and self._save_thread.is_alive()):
            return out
        self._save_at = now
        try:
            path = self.save_fn()
            stat = Path(path).stat() if path else None
        except OSError:
            return out
        if path is None or stat is None:
            return out
        key = (str(path), stat.st_mtime, stat.st_size)
        if key == self._save_key:
            self._waiting = {}
            return out
        held = self._held()
        read = None
        if held is not None:
            mark, read = held
            if key not in self._waiting:
                self._waiting[key] = now
                for old in sorted(self._waiting, key=self._waiting.get)[:-WAITING_KEPT]:
                    del self._waiting[old]
            if mark is not None and mark in self._waiting and mark != self._save_key:
                # a save this ledger looked for, and the watch has read it
                since = self._waiting[mark]
                self._waiting = {k: t for k, t in self._waiting.items() if t > since}
                key = mark
            elif now - min(self._waiting.values()) < WATCH_WAIT_S:
                return out                  # the watch's to read: looked for again soon
            else:
                read = None                 # the watch has not read it in all that time
        if read is None:
            self._waiting = {}
        self._save_key = key

        def work():
            try:
                if read is None:
                    found = self.observe_file(Path(path))
                else:
                    industry = read()
                    found = self.observe(industry) if industry is not None else []
                with self.lock:
                    self._ready = self._ready + found
            except Exception as exc:  # noqa: BLE001 - a save that cannot be read is skipped
                self._log(f"production ledger {self.tag}: save {path}: {type(exc).__name__}: {exc}")

        self._save_thread = threading.Thread(target=work, name=f"prodledger-{self.tag}", daemon=True)
        self._save_thread.start()
        return out

    def tick(self, lines: Iterable[str]) -> list[alerts_mod.Alert]:
        """The responder's pass: the new log lines, new order rows, a new save. Never raises."""
        out: list[alerts_mod.Alert] = []
        for step in (lambda: self.feed(lines), self.read_orders, self.poll):
            try:
                got = step()
                if isinstance(got, list):
                    out += got
            except Exception as exc:  # noqa: BLE001 - the ledger must never stop the tick
                self._log(f"production ledger {self.tag}: {type(exc).__name__}: {exc}")
        if self.tree_dir is not None and self._dirty:
            try:
                with self.lock:
                    self._dirty = False     # a save read finishing meanwhile marks it again
                    self.write_page()
            except Exception as exc:  # noqa: BLE001 - the page must never stop the tick
                self._dirty = True
                self._log(f"production ledger {self.tag}: page: {type(exc).__name__}: {exc}")
        return out

    # --- verdicts ---------------------------------------------------------------------------------

    def _saves(self) -> list[dict]:
        return sorted((m["save"] for m in self.months.values() if m.get("save")), key=lambda s: s["date"])

    def judge(self) -> list[dict]:
        """Every order with its verdict: ``verdict`` (met, partly, not met, not judged, dropped),
        ``took`` (days from the ack to the first save that showed it met), ``seen`` (the save's
        factories active and requested on the family), ``window`` (until the next order)."""
        saves = self._saves()
        orders = [dict(o) for o in self.orders]
        # the window of an order ends where the next delivered order on the same family begins
        for n, order in enumerate(orders):
            start = order.get("ack") or order.get("sent") or ""
            order["start"] = start
            later = [o for o in orders[n + 1:] if o["family"] == order["family"] and o.get("ack")]
            order["until"] = later[0]["ack"] if later else None
        for order in orders:
            order.update(self._verdict(order, saves))
        return orders

    @staticmethod
    def _active(save: dict, fam: str) -> tuple[int, int]:
        row = (save.get("families") or {}).get(fam) or {}
        return int(row.get("active", 0)), int(row.get("requested", 0))

    def _verdict(self, order: dict, saves: list[dict]) -> dict:
        if order.get("clear"):
            return {"verdict": "dropped", "reason": "a clear: the minimum was taken off"}
        channel = order.get("channel")
        if not order.get("ack"):
            if channel == "plan":
                return {"verdict": "not delivered", "reason": "never reached the game: "
                        + (order.get("why") or "kept in the plan only")}
            if channel == "superseded":
                return {"verdict": "not delivered",
                        "reason": "replaced by a later order before it was sent"}
            if channel == "refused":
                return {"verdict": "not delivered", "reason": "refused: " + (order.get("why") or "?")}
            if channel in ("live",) and not order.get("args"):
                return {"verdict": "not judged", "reason": "acked live, but no ack line was paired"}
            return {"verdict": "not delivered", "reason": "sent, no ack from the game was seen"}
        if order.get("ack_ok") is False:
            return {"verdict": "not met",
                    "reason": f"the game's ack of {order['ack']} said it did not take it"}
        start, until, want, fam = order["start"], order.get("until"), order["factories"], order["family"]
        before = [s for s in saves if s["date"] < start]
        inside = [s for s in saves if s["date"] >= start and (until is None or s["date"] < until)]
        base = self._active(before[-1], fam)[0] if before else None
        if not inside:
            end = f" and {until}" if until else ""
            return {"verdict": "not judged", "reason": f"no save was read between {start}{end}"}
        best = (-1, 0, "", {})
        short_on = None                     # the last save in the window that did not show it
        for s in inside:
            active, requested = self._active(s, fam)
            if active >= want:
                took = days(start, s["date"])
                low = days(start, short_on) if short_on else 0
                if took == 0:
                    when = "already so on the day it was acked"
                elif low:
                    when = f"between {low} and {took} days after the ack"
                else:
                    when = f"at most {took} days after the ack (the first save read after it)"
                return {"verdict": "met", "took": took, "took_min": low,
                        "seen": {"date": s["date"], "active": active, "requested": requested},
                        "reason": f"{active} active on the {s['date']} save, {when}"}
            short_on = s["date"]
            if active > best[0]:
                best = (active, requested, s["date"], s)
        active, requested, when, s = best
        seen = {"date": when, "active": active, "requested": requested}
        why = f"{active} of {want} active on the {when} save"
        side = _side(fam)
        total = (s.get("totals") or {}).get(side) or {}
        row = (s.get("families") or {}).get(fam)
        if row is None:
            why += f" (no {side} line of this family in the save)"
            hulls = [f for f in (s.get("families") or {}) if f in AMBIGUOUS_HULLS]
            if fam in ("screen_ship", "capital_ship") and hulls:
                why += (f"; {', '.join(sorted(hulls))} lines are not counted: a cruiser hull may be "
                        "either role")
        elif requested >= want > active:
            # facts only: whether priority, lost factories or resources hold it back is not shown
            why += (f" (its lines ask for {requested}; all the {side} lines ask for "
                    f"{total.get('requested', '?')} and {total.get('active', '?')} factories run"
                    + (f"; its best line is number {row['priority'] + 1} in the list"
                       if row.get("priority") is not None else "") + ")")
        elif requested < want:
            why += f" (its lines ask for only {requested})"
        short = (row or {}).get("short") or {}
        if short:
            why += "; its lines are short of " + ", ".join(f"{r} by {v:g}" for r, v in sorted(short.items()))
        if base is not None and active > base:
            return {"verdict": "partly", "seen": seen, "reason": why + f", up from {base}"}
        if base is None:
            why += "; no save from before the order, so what it changed is not known"
        return {"verdict": "not met", "seen": seen, "reason": why
                + (f", {base} before the order" if base is not None else "")}

    def _order_alerts(self, day: str) -> list[alerts_mod.Alert]:
        limit = self.watch.get("order_days")
        if not limit:
            return []
        out = []
        for order in self.judge():
            if order["verdict"] not in ("partly", "not met") or not order.get("ack"):
                continue
            if order.get("until") is not None:
                continue                    # a later order on the family replaced it
            age = days(order["ack"], day)
            if age is None or age < int(limit):
                continue
            ident = f"production|order|{self.tag}|{order['id']}"
            if ident in self.alerted:
                continue
            self.alerted[ident] = day
            out.append(alerts_mod.Alert(
                "production", alerts_mod.WAKE, self.tag,
                f"your production order {label(order['family'])} {order['factories']} factories "
                f"(acked {order['ack']}) is not in effect {age} days later: {order['reason']}",
                day, ident))
        return out

    # --- the tool ---------------------------------------------------------------------------------

    def tool(self, args: dict) -> tuple[bool, str]:
        """``production_watch``: ``(ok, text)``."""
        with self.lock:
            fam = family(args.get("family")) if args.get("family") else None
            fills = self.watch.setdefault("fill_below", {})
            if args.get("clear"):
                if fam:
                    gone = fills.pop(fam, None)
                    text = (f"fill alert on {label(fam)} dropped" if gone is not None
                            else f"there was no fill alert on {label(fam)}")
                else:
                    self.watch["order_days"] = None
                    text = "order-day limit dropped"
            else:
                said = []
                if args.get("fill_below") is not None:
                    if not fam:
                        return False, "fill_below needs a family"
                    fills[fam] = int(args["fill_below"])
                    row = self.stock.get(fam)
                    fill = _pct(row["army"], row["need"]) if row else None
                    now = (f"; now {fill:.0f}% ({row['army']:.0f} of {row['need']:.0f})" if fill is not None
                           else "; no fill reading for it yet (the log has equip lines for land "
                                "equipment only)")
                    said.append(f"alert when {label(fam)} fill is under {fills[fam]}%{now}")
                if args.get("order_days") is not None:
                    self.watch["order_days"] = int(args["order_days"])
                    said.append(f"alert when an order is not in effect {self.watch['order_days']} "
                                "days after its ack")
                if not said:
                    return False, "give family and fill_below, order_days, or clear"
                text = "; ".join(said)
            self.save()
            return True, text + ". Standing: " + self.watch_text()

    def watch_text(self) -> str:
        fills = self.watch.get("fill_below") or {}
        parts = [f"{label(f)} fill under {v}%" for f, v in sorted(fills.items())]
        if self.watch.get("order_days"):
            parts.append(f"orders not in effect after {self.watch['order_days']} days")
        return "; ".join(parts) if parts else "no production alert set (production_watch sets them)"

    # --- the page ---------------------------------------------------------------------------------

    def page(self) -> str:
        """``views/production.md``: families, the orders standing and shortages, short."""
        with self.lock:
            saves = self._saves()
            last = saves[-1] if saves else None
            out = [f"# Production ledger: {self.tag}",
                   f"source: save+log | as of {self.date or '?'} | file: {VIEW_FILE}", "",
                   f"Alerts you set: {self.watch_text()}."]
            if last:
                t = last.get("totals", {}).get("military", {})
                out.append(f"Lines from the save of {last['date']}: military factories active "
                           f"{t.get('active', 0)} of {t.get('requested', 0)} the lines ask for.")
            else:
                out.append("No save read yet: lines, factories and output are not known.")
            out += ["", "## Families (fill = equipment in the army / needed; stock and fill from the log)",
                    "family | factories active/asked | output a day | stock | fill | trend"]
            fams = sorted(set(self.stock) | set((last or {}).get("families", {})),
                          key=lambda f: (-(self.stock.get(f, {}).get("need", 0)), f))
            for fam in fams[:PAGE_FAMILIES]:
                row = self.stock.get(fam)
                line = (last or {}).get("families", {}).get(fam)
                fac = f"{line['active']}/{line['requested']}" if line else ("-" if last else "?")
                output = f"{line['output']:.1f}" if line else ("-" if last else "?")
                stock = ("empty" if row["stock"] <= EMPTY else f"{row['stock']:.0f}") if row else "-"
                fill = _pct(row["army"], row["need"]) if row else None
                out.append(f"{label(fam)} | {fac} | {output} | {stock} | "
                           f"{f'{fill:.0f}%' if fill is not None else '-'} | {self._trend(fam)}")
            if len(fams) > PAGE_FAMILIES:
                out.append(f"(+{len(fams) - PAGE_FAMILIES} more families)")
            judged = [o for o in self.judge() if not o.get("clear")]
            standing = [o for o in judged if o.get("until") is None][-PAGE_ORDERS:]
            out += ["", "## Your orders standing, and whether each took effect"]
            for o in standing:
                out.append(f"- {o.get('start') or '?'} {label(o['family'])} {o['factories']}: "
                           f"{o['verdict']} ({o['reason']})")
            if not standing:
                out.append("(none)")
            short = self._shortages(last)
            out += ["", "## Shortages"]
            out += [f"- {s}" for s in short[:PAGE_SHORT]] or ["(none)"]
            return "\n".join(out) + "\n"

    def write_page(self) -> Path | None:
        if self.tree_dir is None:
            return None
        path = self.tree_dir / VIEW_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.page(), encoding="utf-8")
        return path

    def _trend(self, fam: str) -> str:
        """Stock against three months before: up, down or flat, from the monthly samples."""
        keys = sorted(k for k, m in self.months.items() if fam in (m.get("stock") or {}))
        if len(keys) < 2:
            return "-"
        now = self.months[keys[-1]]["stock"][fam]
        then = self.months[keys[max(0, len(keys) - 4)]]["stock"][fam]
        a, b = then["stock"] + then["army"], now["stock"] + now["army"]
        if abs(b - a) <= max(1.0, 0.02 * max(a, b)):
            return "flat"
        return "up" if b > a else "down"

    def _shortages(self, last: dict | None) -> list[str]:
        out = []
        for fam, line in sorted(((last or {}).get("families") or {}).items()):
            for res, need in sorted((line.get("short") or {}).items()):
                out.append(f"{label(fam)} lines short of {res} by {need:g} (save {last['date']})")
        for res, row in sorted(self.res.items()):
            if row.get("net", 0) < 0:
                out.append(f"{res}: net {row['net']:+.0f} a day (made {row['prod']:.0f}, used "
                           f"{row['cons']:.0f}, imported {row['imp']:.0f}) ({row.get('date', '?')})")
        if last is not None and not any("lines short" in s for s in out):
            out.insert(0, f"no line is short of a resource on the {last['date']} save")
        return out

    # --- the debrief ------------------------------------------------------------------------------

    def samples(self) -> dict[str, dict]:
        """The monthly stock samples, with the month running now (its newest lines) when it has none."""
        out = {k: m["stock"] for k, m in self.months.items() if m.get("stock")}
        if self.stock and self.date and self.date[:7] not in out:
            out[self.date[:7]] = {k: {x: v[x] for x in ("stock", "army", "need")}
                                  for k, v in self.stock.items()}
        return out

    def runs(self, fam: str) -> list[tuple[str, str]]:
        """Runs of months the family's stock was empty while the army was short of it."""
        out: list[list[str]] = []
        samples = self.samples()
        for key in sorted(samples):
            row = samples[key].get(fam)
            dry = bool(row) and row["stock"] <= EMPTY and row["army"] < row["need"]
            if dry and out and out[-1][1] == _prev(key):
                out[-1][1] = key
            elif dry:
                out.append([key, key])
        return [(a, b) for a, b in out]

    def section(self) -> str:
        """The debrief's "Production over the war": a per-family table and the orders' verdicts."""
        with self.lock:
            samples = self.samples()
            keys = sorted(samples)
            orders = [o for o in self.judge() if not o.get("clear")]
            if not keys and not orders:
                return ""
            out = [f"{SECTION} ({self.tag})", ""]
            if keys:
                out.append(f"Monthly samples {keys[0]} to {keys[-1]}; saves read: "
                           + (", ".join(s["date"] for s in self._saves()) or "none") + ".")
            out += ["", "| family | stock (first, min, last) | fill (first, min, last) | "
                        "empty while short | orders (met/partly/not met/not judged/not delivered) |",
                    "|---|---|---|---|---|"]
            fams = {f for k in keys for f in samples[k]} | {o["family"] for o in orders}
            for fam in sorted(fams, key=lambda f: (-max([samples[k].get(f, {}).get("need", 0)
                                                         for k in keys] or [0]), f)):
                rows = [samples[k][fam] for k in keys if fam in samples[k]]
                now = self.stock.get(fam)
                month = self.months.get(self.date[:7]) or {}
                if (rows and now and month.get("stock") and now.get("date", "") >= month.get("date", "")
                        and [now[x] for x in ("stock", "army", "need")]
                        != [rows[-1][x] for x in ("stock", "army", "need")]):
                    rows.append(now)            # the month running now, read after its sample
                if rows and max(r["need"] for r in rows) <= 0 and max(r["stock"] for r in rows) <= EMPTY \
                        and not any(o["family"] == fam for o in orders):
                    continue
                stock = ("-" if not rows else
                         f"{_k(rows[0]['stock'])}, {_k(min(r['stock'] for r in rows))}, "
                         f"{_k(rows[-1]['stock'])}")
                fills = [_pct(r["army"], r["need"]) for r in rows]
                fills = [f for f in fills if f is not None]
                fill = "-" if not fills else f"{fills[0]:.0f}%, {min(fills):.0f}%, {fills[-1]:.0f}%"
                dry = "; ".join(a if a == b else f"{a} to {b}" for a, b in self.runs(fam)) or "-"
                mine = [o for o in orders if o["family"] == fam]
                tally = "/".join(str(sum(1 for o in mine if o["verdict"] == v))
                                 for v in ("met", "partly", "not met", "not judged", "not delivered"))
                out.append(f"| {label(fam)} | {stock} | {fill} | {dry} | {tally if mine else '-'} |")
            if orders:
                out += ["", "Orders (date in effect, family, factories: verdict):"]
                for o in orders:
                    out.append(f"- {o.get('start') or '?'} {label(o['family'])} {o['factories']} "
                               f"({o['source']}; {o['route']}): {o['verdict']}: {o['reason']}")
            return "\n".join(out) + "\n"


#: Hulls built for more than one role: a cruiser is a screen or a capital ship by its modules.
AMBIGUOUS_HULLS = frozenset({"ship_hull_cruiser"})
NAVAL = frozenset({"convoy", "submarine", "screen_ship", "capital_ship", "carrier", "support_ship"})


def _side(fam: str) -> str:
    """Which lines a family is built on: dockyards (naval) or military factories."""
    return "naval" if fam in NAVAL or fam.startswith("ship_hull") else "military"


def _prev(key: str) -> str:
    y, m = int(key[:4]), int(key[5:7])
    return f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"


def _k(value: float) -> str:
    if value <= EMPTY:
        return "0"
    return f"{value / 1000:.1f}k" if value >= 10000 else f"{value:.0f}"


# --- after the fact -------------------------------------------------------------------------------


def build(run: Path, tag: str, game_log: Path | None = None, saves: Iterable[Path] = (),
          tree_dir: Path | None = None) -> Ledger:
    """The ledger of a session that has ended: ``run`` is the country's folder (``<run>/<tag>``,
    with deliver.jsonl, decisions.jsonl, timeline.jsonl), ``game_log`` the session's game.log,
    ``saves`` any text saves of it. Nothing is written but the page, when ``tree_dir`` is given."""
    led = Ledger(tag, Path(run), tree_dir=tree_dir, clock=None, persist=False)
    led.months, led.orders, led.offsets, led.acks, led.stamps = {}, [], {}, [], []
    led.stock, led.res, led.date = {}, {}, ""
    led.read_orders()                   # first: the stamps date the rows; acks pair either way
    if game_log is not None:
        with Path(game_log).open(encoding="utf-8", errors="replace") as handle:
            batch: list[str] = []
            for line in handle:
                batch.append(line)
                if len(batch) >= 5000:
                    led.feed(batch)
                    batch = []
            led.feed(batch)
    for path in sorted((Path(p) for p in saves), key=_save_day):
        led.observe_file(path)
    if tree_dir is not None:
        led.write_page()
    return led


def _save_day(path: Path) -> str:
    """A save's date from its header, for reading saves in game order."""
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as handle:
            return iso(re.search(r'date="?([\d.]+)', handle.read(4000)).group(1))
    except (OSError, AttributeError):
        return ""


def section_for(run_dir: Path, tag: str) -> str:
    """The debrief's section from the ledger file a session kept, '' when there is none."""
    folder = Path(run_dir) / tag.lower()
    if not (folder / LEDGER_FILE).exists():
        return ""
    led = Ledger(tag, folder, clock=None, persist=False)
    return led.section()
